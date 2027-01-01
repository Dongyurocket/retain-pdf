//! Download and verify npm files or complete archive trees before publishing
//! them into the runtime-assets cache.

use std::collections::HashMap;
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::Duration;

use anyhow::{anyhow, bail, Context, Result};
use sha2::{Digest, Sha256};
use tokio::io::AsyncWriteExt;

use super::manifest::{
    safe_relative_path, without_dot_prefix, AssetSpec, FileSpec, Registry, VerifyMode, MANIFEST,
};
use super::store::{self, AssetProgress, CurrentEntry};

pub(crate) const REGISTRY_OVERRIDE_ENV: &str = "RETAIN_PDF_RUNTIME_ASSETS_REGISTRY";
const MAX_PAX_HEADER_BYTES: u64 = 1024 * 1024;
const ARCHIVE_OVERHEAD_ALLOWANCE: u64 = 16 * 1024 * 1024;
const LOCK_HEARTBEAT_INTERVAL: Duration = Duration::from_secs(30);

/// Prefer npmmirror in UTC+8 and npmjs elsewhere, with the other registry as
/// the fallback. A comma-separated override is useful for private mirrors.
pub(crate) fn registry_order() -> Vec<Registry> {
    if let Ok(raw) = std::env::var(REGISTRY_OVERRIDE_ENV) {
        let custom = raw
            .split(',')
            .map(str::trim)
            .filter(|url| !url.is_empty())
            .map(|url| Registry {
                name: url.to_string(),
                url: url.to_string(),
                preferred_time_zones: Vec::new(),
            })
            .collect::<Vec<_>>();
        if !custom.is_empty() {
            return custom;
        }
    }

    let prefer_mirror = chrono::Local::now().offset().local_minus_utc() == 8 * 60 * 60;
    let mut registries = MANIFEST.registries.clone();
    registries.sort_by_key(|registry| {
        !(prefer_mirror
            && registry
                .preferred_time_zones
                .iter()
                .any(|zone| zone == "Asia/Shanghai"))
    });
    registries
}

pub(crate) fn tarball_url(registry: &str, package: &str, version: &str) -> String {
    let bare = package.rsplit('/').next().unwrap_or(package);
    format!(
        "{}/{package}/-/{bare}-{version}.tgz",
        registry.trim_end_matches('/')
    )
}

/// Caller must hold the per-asset cross-process download lock.
#[cfg(test)]
pub(crate) async fn install(
    data_root: &Path,
    spec: &AssetSpec,
    client: &reqwest::Client,
    registries: &[Registry],
) -> Result<PathBuf> {
    install_with_lock(data_root, spec, client, registries, None).await
}

pub(crate) async fn install_with_lock(
    data_root: &Path,
    spec: &AssetSpec,
    client: &reqwest::Client,
    registries: &[Registry],
    lock: Option<&store::DownloadLock>,
) -> Result<PathBuf> {
    if spec.package.verify_mode == VerifyMode::ArchiveTree {
        spec.validate_archive_tree()?;
    }
    let mut last_error = anyhow!("no runtime asset source configured");
    for (source, url) in download_sources(spec, registries) {
        // Test builds must never follow a manifest release URL or an inherited
        // mirror setting. Tests explicitly provide loopback sources instead.
        if cfg!(test) && !is_loopback_url(&url) {
            last_error = anyhow!("non-loopback runtime asset downloads are disabled in tests");
            continue;
        }
        match install_from(data_root, spec, client, &source, &url, lock).await {
            Ok(dir) => return Ok(dir),
            Err(error) => {
                tracing::warn!(
                    "runtime asset {} from {} failed: {error:#}",
                    spec.id,
                    source
                );
                last_error = error.context(format!("source {source} failed"));
            }
        }
    }
    Err(last_error)
}

pub(crate) fn download_sources(spec: &AssetSpec, registries: &[Registry]) -> Vec<(String, String)> {
    // Ignore environment overrides in tests; a mock URL must be supplied in
    // the test's spec or registry argument.
    let override_url = if !cfg!(test) {
        let default_env = if spec.id == "rpr_fit" {
            "RETAIN_PDF_RPR_ASSET_URL".to_string()
        } else {
            format!("RETAIN_PDF_{}_ASSET_URL", spec.id.to_ascii_uppercase())
        };
        let env = spec.package.url_env.as_deref().unwrap_or(&default_env);
        std::env::var(env).ok()
    } else {
        None
    };
    sources_with_override(spec, registries, override_url.as_deref())
}

pub(super) fn sources_with_override(
    spec: &AssetSpec,
    registries: &[Registry],
    override_url: Option<&str>,
) -> Vec<(String, String)> {
    if let Some(raw) = override_url {
        let sources = direct_sources(raw.split(',').map(str::trim));
        if !sources.is_empty() {
            return sources;
        }
    }
    if !spec.package.urls.is_empty() {
        return direct_sources(spec.package.urls.iter().map(String::as_str));
    }
    registries
        .iter()
        .map(|registry| {
            (
                registry.name.clone(),
                tarball_url(
                    &registry.url,
                    &spec.package.package,
                    &spec.package.package_version,
                ),
            )
        })
        .collect()
}

fn direct_sources<'a>(urls: impl Iterator<Item = &'a str>) -> Vec<(String, String)> {
    urls.filter(|url| !url.is_empty())
        .map(|url| (url.to_string(), url.to_string()))
        .collect()
}

fn is_loopback_url(raw: &str) -> bool {
    reqwest::Url::parse(raw).ok().is_some_and(|url| {
        matches!(url.scheme(), "http" | "https")
            && url.host_str().is_some_and(|host| {
                host.trim_matches(['[', ']'])
                    .parse::<std::net::IpAddr>()
                    .is_ok_and(|ip| ip.is_loopback())
            })
    })
}

fn partial_tarball_path(root: &Path, spec: &AssetSpec) -> PathBuf {
    let safe_dir = spec
        .dir_name
        .chars()
        .map(|ch| {
            if ch.is_ascii_alphanumeric() || matches!(ch, '.' | '_' | '-') {
                ch
            } else {
                '_'
            }
        })
        .collect::<String>();
    root.join(format!(".{}-{safe_dir}.tgz", spec.id))
}

fn choose_immutable_target_dir(asset_root: &Path, spec: &AssetSpec) -> (String, PathBuf) {
    let canonical_target = asset_root.join(&spec.dir_name);
    if !canonical_target.exists() {
        return (spec.dir_name.clone(), canonical_target);
    }
    loop {
        let dir_name = format!("{}-{:08x}", spec.dir_name, fastrand::u32(..));
        let candidate = asset_root.join(&dir_name);
        if !candidate.exists() {
            return (dir_name, candidate);
        }
    }
}

async fn install_from(
    data_root: &Path,
    spec: &AssetSpec,
    client: &reqwest::Client,
    source: &str,
    url: &str,
    lock: Option<&store::DownloadLock>,
) -> Result<PathBuf> {
    if !safe_relative_path(&format!("{}/{}", spec.id, spec.dir_name), false) {
        bail!("unsafe runtime asset cache path");
    }
    let root = store::root(data_root);
    tokio::fs::create_dir_all(&root).await?;
    let tarball = partial_tarball_path(&root, spec);
    let staging = root.join(format!(".{}-{:016x}.staging", spec.id, fastrand::u64(..)));
    let mut keep_partial_tarball = false;

    let result = async {
        match fetch(data_root, spec, client, source, url, &tarball, lock).await {
            Ok(()) => {}
            Err(FetchError::Resumable(err)) => {
                keep_partial_tarball = true;
                return Err(err);
            }
            Err(FetchError::Fatal(err)) => {
                return Err(err);
            }
        }

        let lock_lost = Arc::new(AtomicBool::new(false));
        let unpacked = {
            let (tarball, staging, spec) = (tarball.clone(), staging.clone(), spec.clone());
            let lock_lost_flag = lock_lost.clone();
            let heartbeat_task = lock.map(|guard| {
                let heartbeat = guard.heartbeat();
                tokio::spawn(async move {
                    let mut ticker = tokio::time::interval(LOCK_HEARTBEAT_INTERVAL);
                    ticker.tick().await;
                    loop {
                        ticker.tick().await;
                        if !heartbeat.refresh() {
                            lock_lost_flag.store(true, Ordering::Release);
                            break;
                        }
                    }
                })
            });
            let outcome =
                tokio::task::spawn_blocking(move || unpack_and_verify(&tarball, &staging, &spec))
                    .await;
            if let Some(handle) = heartbeat_task {
                handle.abort();
                let _ = handle.await;
            }
            outcome?
        };
        if let Err(error) = unpacked {
            let _ = std::fs::remove_dir_all(&staging);
            return Err(error);
        }

        if lock_lost.load(Ordering::Acquire) {
            bail!(
                "runtime asset download lock heartbeat failed for {} during unpack; aborting publish",
                spec.id
            );
        }
        if let Some(guard) = lock {
            if !guard.refresh_heartbeat() {
                bail!(
                    "runtime asset download lock lost for {} before publish; aborting publish",
                    spec.id
                );
            }
        }

        // Publish into an immutable version directory and switch `current.json`
        // atomically BEFORE best-effort pruning of older directories, so an
        // existing working install is never deleted prior to publish.
        let asset_root = root.join(spec.id);
        std::fs::create_dir_all(&asset_root)?;
        let (published_dir_name, target) = choose_immutable_target_dir(&asset_root, spec);
        std::fs::rename(&staging, &target)?;
        if let Err(err) = store::record_current(
            data_root,
            spec.id,
            CurrentEntry {
                version: spec.version.clone(),
                dir: format!("{}/{}", spec.id, published_dir_name),
                bin: spec.bin.clone(),
            },
        ) {
            let _ = std::fs::remove_dir_all(&target);
            return Err(err);
        }
        store::remove_other_versions_except(data_root, spec.id, &published_dir_name);
        Ok(target)
    }
    .await;

    if !keep_partial_tarball {
        let _ = tokio::fs::remove_file(&tarball).await;
    }
    if result.is_err() {
        let _ = tokio::fs::remove_dir_all(&staging).await;
    }
    result
}

enum FetchError {
    Resumable(anyhow::Error),
    Fatal(anyhow::Error),
}

fn parse_content_range_start_and_total(header_value: &str) -> Option<(u64, Option<u64>)> {
    let rest = header_value.trim().strip_prefix("bytes ")?;
    let (range_part, total_part) = rest.split_once('/')?;
    let (start_str, _end_str) = range_part.split_once('-')?;
    let start = start_str.trim().parse::<u64>().ok()?;
    let total = if total_part.trim() == "*" {
        None
    } else {
        Some(total_part.trim().parse::<u64>().ok()?)
    };
    Some((start, total))
}

async fn hash_existing_prefix(path: &Path, expected_len: u64) -> Result<Sha256> {
    let path = path.to_path_buf();
    tokio::task::spawn_blocking(move || -> Result<Sha256> {
        let mut file = std::fs::File::open(&path)?;
        let mut hasher = Sha256::new();
        let mut buf = [0_u8; 64 * 1024];
        let mut read_total = 0_u64;
        loop {
            let n = file.read(&mut buf)?;
            if n == 0 {
                break;
            }
            hasher.update(&buf[..n]);
            read_total += n as u64;
        }
        if read_total != expected_len {
            bail!("partial file size changed while resuming");
        }
        Ok(hasher)
    })
    .await?
}

async fn fetch(
    data_root: &Path,
    spec: &AssetSpec,
    client: &reqwest::Client,
    source: &str,
    url: &str,
    into: &Path,
    lock: Option<&store::DownloadLock>,
) -> std::result::Result<(), FetchError> {
    let archive_tree = spec.package.verify_mode == VerifyMode::ArchiveTree;
    let max_download_bytes = if archive_tree {
        spec.package.archive_size
    } else {
        spec.total_bytes()
            .checked_add(ARCHIVE_OVERHEAD_ALLOWANCE)
            .ok_or_else(|| FetchError::Fatal(anyhow!("asset download size overflow")))?
    };

    let mut existing_len = tokio::fs::metadata(into)
        .await
        .ok()
        .filter(|meta| meta.is_file())
        .map(|meta| meta.len())
        .unwrap_or(0);
    if existing_len > max_download_bytes {
        let _ = tokio::fs::remove_file(into).await;
        existing_len = 0;
    }

    let mut req = client.get(url);
    if existing_len > 0 {
        req = req.header(reqwest::header::RANGE, format!("bytes={existing_len}-"));
    }
    let mut response = req
        .send()
        .await
        .map_err(|err| FetchError::Resumable(err.into()))?;

    // If the server rejected the Range (416), discard the stale partial file
    // and retry once with a clean full GET.
    if existing_len > 0 && response.status() == reqwest::StatusCode::RANGE_NOT_SATISFIABLE {
        let _ = tokio::fs::remove_file(into).await;
        existing_len = 0;
        response = client
            .get(url)
            .send()
            .await
            .map_err(|err| FetchError::Resumable(err.into()))?;
    }

    let status = response.status();
    let response = response
        .error_for_status()
        .map_err(|err| FetchError::Fatal(err.into()))?;

    let resuming = existing_len > 0
        && status == reqwest::StatusCode::PARTIAL_CONTENT
        && response
            .headers()
            .get(reqwest::header::CONTENT_RANGE)
            .and_then(|value| value.to_str().ok())
            .and_then(parse_content_range_start_and_total)
            .is_some_and(|(start, total)| {
                start == existing_len
                    && (!archive_tree || total.is_none_or(|t| t == spec.package.archive_size))
            });

    let (mut file, mut done, mut hasher, total) = if resuming {
        let range_total = response
            .headers()
            .get(reqwest::header::CONTENT_RANGE)
            .and_then(|value| value.to_str().ok())
            .and_then(parse_content_range_start_and_total)
            .and_then(|(_, total)| total);
        let expected_total = if archive_tree {
            spec.package.archive_size
        } else {
            range_total
                .or_else(|| response.content_length().map(|rem| existing_len + rem))
                .unwrap_or_else(|| spec.total_bytes())
        };
        if expected_total > max_download_bytes {
            return Err(FetchError::Fatal(anyhow!(
                "asset archive exceeds the allowed download size"
            )));
        }
        let hasher = hash_existing_prefix(into, existing_len)
            .await
            .map_err(FetchError::Fatal)?;
        let file = tokio::fs::OpenOptions::new()
            .write(true)
            .append(true)
            .open(into)
            .await
            .map_err(|err| FetchError::Fatal(err.into()))?;
        (file, existing_len, hasher, expected_total)
    } else {
        let expected_total = if archive_tree {
            spec.package.archive_size
        } else {
            response
                .content_length()
                .unwrap_or_else(|| spec.total_bytes())
        };
        if archive_tree
            && response
                .content_length()
                .is_some_and(|size| size != expected_total)
        {
            return Err(FetchError::Fatal(anyhow!(
                "asset archive size does not match the manifest"
            )));
        }
        if expected_total > max_download_bytes {
            return Err(FetchError::Fatal(anyhow!(
                "asset archive exceeds the allowed download size"
            )));
        }
        let file = tokio::fs::File::create(into)
            .await
            .map_err(|err| FetchError::Fatal(err.into()))?;
        (file, 0_u64, Sha256::new(), expected_total)
    };

    let mut response = response;
    let mut last_report = std::time::Instant::now() - Duration::from_secs(10);
    let mut last_heartbeat = std::time::Instant::now();

    loop {
        let chunk = match tokio::time::timeout(Duration::from_secs(60), response.chunk()).await {
            Ok(Ok(chunk)) => chunk,
            Ok(Err(err)) => {
                let _ = file.flush().await;
                return Err(FetchError::Resumable(err.into()));
            }
            Err(_) => {
                let _ = file.flush().await;
                return Err(FetchError::Resumable(anyhow!(
                    "timed out waiting 60 seconds for download data"
                )));
            }
        };
        let Some(chunk) = chunk else {
            break;
        };
        if done.saturating_add(chunk.len() as u64) > max_download_bytes {
            return Err(FetchError::Fatal(anyhow!(
                "asset archive exceeds the allowed download size"
            )));
        }
        file.write_all(&chunk)
            .await
            .map_err(|err| FetchError::Fatal(err.into()))?;
        hasher.update(&chunk);
        done += chunk.len() as u64;
        if last_report.elapsed() >= Duration::from_millis(500) {
            last_report = std::time::Instant::now();
            report(data_root, spec.id, "downloading", done, total, source, "");
        }
        if last_heartbeat.elapsed() >= LOCK_HEARTBEAT_INTERVAL {
            last_heartbeat = std::time::Instant::now();
            if let Some(guard) = lock {
                if !guard.refresh_heartbeat() {
                    return Err(FetchError::Fatal(anyhow!(
                        "runtime asset download lock lost for {} during download",
                        spec.id
                    )));
                }
            }
        }
    }
    file.flush()
        .await
        .map_err(|err| FetchError::Fatal(err.into()))?;
    if archive_tree
        && (done != spec.package.archive_size
            || hex_digest(&hasher.finalize()) != spec.package.archive_sha256)
    {
        return Err(FetchError::Fatal(anyhow!(
            "asset archive size or sha256 does not match the manifest"
        )));
    }
    report(
        data_root,
        spec.id,
        "downloading",
        done,
        total.max(done),
        source,
        "",
    );
    Ok(())
}

pub(crate) fn report(
    data_root: &Path,
    id: &str,
    state: &str,
    done: u64,
    total: u64,
    source: &str,
    error: &str,
) {
    let progress = AssetProgress {
        state: state.to_string(),
        bytes_done: done,
        bytes_total: total,
        source: source.to_string(),
        error: error.to_string(),
        updated_at: crate::models::domain::now_iso(),
    };
    if let Err(error) = store::write_progress(data_root, id, Some(progress)) {
        tracing::warn!("write runtime asset progress failed: {error:#}");
    }
}

/// Extract only files explicitly declared by the manifest, then verify exact
/// byte count and SHA-256 before the caller can publish the staging directory.
pub(crate) fn unpack_and_verify(tarball: &Path, staging: &Path, spec: &AssetSpec) -> Result<()> {
    if spec.package.verify_mode == VerifyMode::ArchiveTree {
        return unpack_archive_tree(tarball, staging, spec);
    }
    let mut wanted = HashMap::<String, &FileSpec>::new();
    for file in &spec.package.files {
        if !safe_relative_path(&file.path, false) {
            bail!("unsafe manifest path: {}", file.path);
        }
        if wanted.insert(file.path.clone(), file).is_some() {
            bail!("duplicate manifest path: {}", file.path);
        }
    }

    let max_archive_bytes = spec
        .total_bytes()
        .checked_add(ARCHIVE_OVERHEAD_ALLOWANCE)
        .context("asset package size overflow")?;
    let reader =
        flate2::read::GzDecoder::new(std::io::BufReader::new(std::fs::File::open(tarball)?));
    std::fs::create_dir_all(staging)?;
    for_each_tar_entry(reader, max_archive_bytes, |name, kind, body| {
        match kind {
            b'0' | 0 => {
                let normalized_name = without_dot_prefix(name);
                if let Some(relative) = normalized_name.strip_prefix("package/") {
                    if let Some(file) = wanted.remove(relative) {
                        let target = staging.join(&file.path);
                        if let Some(parent) = target.parent() {
                            std::fs::create_dir_all(parent)?;
                        }
                        let mut out = std::fs::OpenOptions::new()
                            .write(true)
                            .create_new(true)
                            .open(&target)?;
                        let mut hasher = Sha256::new();
                        let mut size = 0_u64;
                        let mut buffer = [0_u8; 64 * 1024];
                        loop {
                            let read = body.read(&mut buffer)?;
                            if read == 0 {
                                break;
                            }
                            size += read as u64;
                            if size > file.size {
                                bail!("{} is larger than its manifest size", file.path);
                            }
                            hasher.update(&buffer[..read]);
                            out.write_all(&buffer[..read])?;
                        }
                        out.sync_all()?;
                        let digest_bytes = hasher.finalize();
                        let digest = hex_digest(&digest_bytes[..]);
                        if size != file.size || digest != file.sha256 {
                            bail!(
                                "{} does not match the manifest: size {size} (expected {}), \
                                 sha256 {digest} (expected {})",
                                file.path,
                                file.size,
                                file.sha256
                            );
                        }
                        #[cfg(unix)]
                        if file.executable {
                            use std::os::unix::fs::PermissionsExt;
                            std::fs::set_permissions(
                                &target,
                                std::fs::Permissions::from_mode(0o755),
                            )?;
                        }
                    }
                }
            }
            b'5' => {}
            b'1' | b'2' => bail!("tar hard links and symlinks are not allowed: {name}"),
            _ => bail!("unsupported tar entry type {kind:#x}: {name}"),
        }
        Ok(())
    })?;

    if !wanted.is_empty() {
        let mut missing = wanted.keys().map(String::as_str).collect::<Vec<_>>();
        missing.sort_unstable();
        bail!("package is missing manifest files: {missing:?}");
    }
    Ok(())
}

fn unpack_archive_tree(tarball: &Path, staging: &Path, spec: &AssetSpec) -> Result<()> {
    spec.validate_archive_tree()?;
    // Recheck when called directly (and before writing any extracted files).
    let mut archive = std::fs::File::open(tarball)?;
    if archive.metadata()?.len() != spec.package.archive_size {
        bail!("asset archive size does not match the manifest");
    }
    let mut hasher = Sha256::new();
    let mut buffer = [0_u8; 64 * 1024];
    loop {
        let read = archive.read(&mut buffer)?;
        if read == 0 {
            break;
        }
        hasher.update(&buffer[..read]);
    }
    if hex_digest(&hasher.finalize()) != spec.package.archive_sha256 {
        bail!("asset archive sha256 does not match the manifest");
    }
    let reader =
        flate2::read::GzDecoder::new(std::io::BufReader::new(std::fs::File::open(tarball)?));
    // A fresh staging directory prevents extraction through pre-existing links.
    std::fs::create_dir(staging)?;
    let prefix = without_dot_prefix(&spec.package.strip_prefix).trim_end_matches('/');
    for_each_tar_entry(
        reader,
        spec.package.max_unpacked_bytes,
        |name, kind, body| {
            if matches!(kind, b'1' | b'2') {
                bail!("tar hard links and symlinks are not allowed: {name}");
            }
            if !matches!(kind, b'0' | 0 | b'5') {
                bail!("unsupported tar entry type {kind:#x}: {name}");
            }
            let name = without_dot_prefix(name);
            let relative = if prefix.is_empty() {
                name
            } else {
                if kind == b'5' && name.trim_end_matches('/') == prefix {
                    return Ok(());
                }
                name.strip_prefix(prefix)
                    .and_then(|rest| rest.strip_prefix('/'))
                    .context("tar entry is outside strip_prefix")?
            };
            if !safe_relative_path(relative, kind == b'5') || relative == ".verified-sha256" {
                bail!("unsafe tar path: {relative}");
            }
            let target = staging.join(relative);
            if kind == b'5' {
                std::fs::create_dir_all(target)?;
            } else {
                std::fs::create_dir_all(target.parent().context("tar entry has no parent")?)?;
                let mut out = std::fs::OpenOptions::new()
                    .write(true)
                    .create_new(true)
                    .open(target)?;
                std::io::copy(body, &mut out)?;
                out.sync_all()?;
            }
            Ok(())
        },
    )?;
    for entry in &spec.package.required_entries {
        if store::contained_file(staging, entry).is_none() {
            bail!("package is missing required entry: {entry}");
        }
    }
    std::fs::write(
        staging.join(".verified-sha256"),
        &spec.package.archive_sha256,
    )?;
    Ok(())
}

fn hex_digest(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

struct TarBody<'a, R> {
    reader: &'a mut R,
    remaining: u64,
}

impl<R: Read> Read for TarBody<'_, R> {
    fn read(&mut self, buffer: &mut [u8]) -> std::io::Result<usize> {
        if self.remaining == 0 || buffer.is_empty() {
            return Ok(0);
        }
        let limit = buffer.len().min(self.remaining as usize);
        let read = self.reader.read(&mut buffer[..limit])?;
        self.remaining -= read as u64;
        Ok(read)
    }
}

impl<R: Read> TarBody<'_, R> {
    fn drain_exact(&mut self) -> Result<()> {
        let mut buffer = [0_u8; 8192];
        while self.remaining > 0 {
            let read = self.read(&mut buffer)?;
            if read == 0 {
                bail!("truncated tar member body");
            }
        }
        Ok(())
    }
}

#[derive(Default)]
struct PaxOverrides {
    path: Option<String>,
    size: Option<u64>,
}

fn for_each_tar_entry<R: Read>(
    mut reader: R,
    max_archive_bytes: u64,
    mut visit: impl FnMut(&str, u8, &mut dyn Read) -> Result<()>,
) -> Result<()> {
    let mut header = [0_u8; 512];
    let mut next_path: Option<String> = None;
    let mut next_size: Option<u64> = None;
    let mut expanded_bytes = 0_u64;

    loop {
        if !read_block(&mut reader, &mut header)? || header.iter().all(|byte| *byte == 0) {
            return Ok(());
        }
        verify_header_checksum(&header)?;

        let header_name = header_path(&header);
        let header_size = parse_octal(&header[124..136])
            .context("tar member size is not a valid octal number")?;
        let kind = header[156];

        if matches!(kind, b'x' | b'g' | b'L') {
            expanded_bytes = expanded_bytes
                .checked_add(header_size)
                .context("expanded tar size overflow")?;
            if expanded_bytes > max_archive_bytes {
                bail!("tar archive exceeds the allowed expanded size");
            }
        }
        match kind {
            b'x' => {
                let payload = read_metadata_body(&mut reader, header_size)?;
                let overrides = parse_pax(&payload)?;
                if let Some(path) = overrides.path {
                    next_path = Some(path);
                }
                if let Some(size) = overrides.size {
                    next_size = Some(size);
                }
                continue;
            }
            b'g' => {
                let payload = read_metadata_body(&mut reader, header_size)?;
                let overrides = parse_pax(&payload)?;
                if overrides.path.is_some() || overrides.size.is_some() {
                    bail!("global tar path and size overrides are not supported");
                }
                continue;
            }
            b'L' => {
                let payload = read_metadata_body(&mut reader, header_size)?;
                let end = payload
                    .iter()
                    .position(|byte| *byte == 0)
                    .unwrap_or(payload.len());
                let path = std::str::from_utf8(&payload[..end])
                    .context("GNU long-name entry is not UTF-8")?
                    .to_string();
                next_path = Some(path);
                continue;
            }
            b'K' => bail!("tar hard-link metadata is not allowed"),
            _ => {}
        }

        let size = next_size.take().unwrap_or(header_size);
        expanded_bytes = expanded_bytes
            .checked_add(size)
            .context("expanded tar size overflow")?;
        if expanded_bytes > max_archive_bytes {
            bail!("tar archive exceeds the allowed expanded size");
        }

        let name = next_path.take().unwrap_or(header_name);
        let allow_trailing_slash = kind == b'5';
        if !safe_relative_path(&name, allow_trailing_slash) {
            bail!("unsafe tar path: {name}");
        }

        let mut body = TarBody {
            reader: &mut reader,
            remaining: size,
        };
        visit(&name, kind, &mut body)?;
        body.drain_exact()?;
        let padding = (512 - (size % 512)) % 512;
        if padding > 0 {
            let mut padding_bytes = vec![0_u8; padding as usize];
            reader.read_exact(&mut padding_bytes)?;
        }
    }
}

fn read_metadata_body<R: Read>(reader: &mut R, size: u64) -> Result<Vec<u8>> {
    if size > MAX_PAX_HEADER_BYTES {
        bail!("tar metadata header is too large");
    }
    let mut body = TarBody {
        reader,
        remaining: size,
    };
    let mut payload = Vec::with_capacity(size as usize);
    body.read_to_end(&mut payload)?;
    body.drain_exact()?;
    let padding = (512 - (size % 512)) % 512;
    if padding > 0 {
        let mut padding_bytes = vec![0_u8; padding as usize];
        body.reader.read_exact(&mut padding_bytes)?;
    }
    Ok(payload)
}

fn parse_pax(payload: &[u8]) -> Result<PaxOverrides> {
    let mut overrides = PaxOverrides::default();
    let mut position = 0;
    while position < payload.len() {
        let space = payload[position..]
            .iter()
            .position(|byte| *byte == b' ')
            .map(|offset| position + offset)
            .context("malformed PAX record length")?;
        let record_len = std::str::from_utf8(&payload[position..space])?
            .parse::<usize>()
            .context("malformed PAX record length")?;
        let end = position
            .checked_add(record_len)
            .context("PAX record length overflow")?;
        if end > payload.len() || end <= space + 1 || payload[end - 1] != b'\n' {
            bail!("malformed PAX record");
        }
        let record = std::str::from_utf8(&payload[space + 1..end - 1])?;
        let (key, value) = record.split_once('=').context("malformed PAX key/value")?;
        match key {
            "path" => overrides.path = Some(value.to_string()),
            "size" => overrides.size = Some(value.parse::<u64>().context("invalid PAX size")?),
            "linkpath" => bail!("tar link paths are not allowed"),
            _ => {}
        }
        position = end;
    }
    Ok(overrides)
}

fn verify_header_checksum(header: &[u8; 512]) -> Result<()> {
    let expected = parse_octal(&header[148..156]).context("tar checksum is invalid")?;
    let actual = header
        .iter()
        .enumerate()
        .map(|(index, byte)| {
            if (148..156).contains(&index) {
                b' ' as u64
            } else {
                *byte as u64
            }
        })
        .sum::<u64>();
    if expected != actual {
        bail!("tar header checksum mismatch");
    }
    Ok(())
}

fn header_path(header: &[u8; 512]) -> String {
    let name = field_str(&header[0..100]);
    let prefix = field_str(&header[345..500]);
    if prefix.is_empty() {
        name
    } else if name.is_empty() {
        prefix
    } else {
        format!("{prefix}/{name}")
    }
}

fn read_block<R: Read>(reader: &mut R, block: &mut [u8; 512]) -> Result<bool> {
    let mut filled = 0;
    while filled < block.len() {
        let read = reader.read(&mut block[filled..])?;
        if read == 0 {
            return if filled == 0 {
                Ok(false)
            } else {
                Err(anyhow!("tar ended in the middle of a header"))
            };
        }
        filled += read;
    }
    Ok(true)
}

fn field_str(bytes: &[u8]) -> String {
    let end = bytes
        .iter()
        .position(|byte| *byte == 0)
        .unwrap_or(bytes.len());
    String::from_utf8_lossy(&bytes[..end]).trim().to_string()
}

fn parse_octal(bytes: &[u8]) -> Option<u64> {
    let text = field_str(bytes);
    let text = text.trim();
    if text.is_empty() {
        return Some(0);
    }
    u64::from_str_radix(text, 8).ok()
}
