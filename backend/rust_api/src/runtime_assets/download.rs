//! Download npm tarballs, extract only manifest-listed files, and verify each
//! extracted file before publishing it into the runtime-assets cache.

use std::collections::HashMap;
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::time::Duration;

use anyhow::{anyhow, bail, Context, Result};
use sha2::{Digest, Sha256};
use tokio::io::AsyncWriteExt;

use super::manifest::{safe_relative_path, AssetSpec, FileSpec, Registry, MANIFEST};
use super::store::{self, AssetProgress, CurrentEntry};

pub(crate) const REGISTRY_OVERRIDE_ENV: &str = "RETAIN_PDF_RUNTIME_ASSETS_REGISTRY";
const MAX_PAX_HEADER_BYTES: u64 = 1024 * 1024;
const ARCHIVE_OVERHEAD_ALLOWANCE: u64 = 16 * 1024 * 1024;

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

/// Caller must hold the cross-process download lock.
pub(crate) async fn install(
    data_root: &Path,
    spec: &AssetSpec,
    client: &reqwest::Client,
    registries: &[Registry],
) -> Result<PathBuf> {
    let mut last_error = anyhow!("no runtime asset registry configured");
    for registry in registries {
        match install_from(data_root, spec, client, registry).await {
            Ok(dir) => return Ok(dir),
            Err(error) => {
                tracing::warn!(
                    "runtime asset {} from {} failed: {error:#}",
                    spec.id,
                    registry.name
                );
                last_error = error.context(format!("registry {} failed", registry.name));
            }
        }
    }
    Err(last_error)
}

async fn install_from(
    data_root: &Path,
    spec: &AssetSpec,
    client: &reqwest::Client,
    registry: &Registry,
) -> Result<PathBuf> {
    if !safe_relative_path(&format!("{}/{}", spec.id, spec.dir_name), false) {
        bail!("unsafe runtime asset cache path");
    }
    let root = store::root(data_root);
    tokio::fs::create_dir_all(&root).await?;
    let url = tarball_url(
        &registry.url,
        &spec.package.package,
        &spec.package.package_version,
    );
    let tarball = root.join(format!(".{}-{:016x}.tgz", spec.id, fastrand::u64(..)));
    let staging = root.join(format!(".{}-{:016x}.staging", spec.id, fastrand::u64(..)));

    let result = async {
        fetch(data_root, spec, client, &registry.name, &url, &tarball).await?;

        let unpacked = {
            let (tarball, staging, spec) = (tarball.clone(), staging.clone(), spec.clone());
            tokio::task::spawn_blocking(move || unpack_and_verify(&tarball, &staging, &spec))
                .await?
        };
        if let Err(error) = unpacked {
            let _ = std::fs::remove_dir_all(&staging);
            return Err(error);
        }

        let target = root.join(spec.id).join(&spec.dir_name);
        if target.exists() {
            std::fs::remove_dir_all(&target)?;
        }
        std::fs::create_dir_all(target.parent().context("asset directory has no parent")?)?;
        std::fs::rename(&staging, &target)?;
        store::record_current(
            data_root,
            spec.id,
            CurrentEntry {
                version: spec.version.clone(),
                dir: format!("{}/{}", spec.id, spec.dir_name),
                bin: spec.bin.clone(),
            },
        )?;
        store::remove_other_versions(data_root, spec);
        Ok(target)
    }
    .await;

    let _ = tokio::fs::remove_file(&tarball).await;
    if result.is_err() {
        let _ = tokio::fs::remove_dir_all(&staging).await;
    }
    result
}

async fn fetch(
    data_root: &Path,
    spec: &AssetSpec,
    client: &reqwest::Client,
    source: &str,
    url: &str,
    into: &Path,
) -> Result<()> {
    let mut response = client.get(url).send().await?.error_for_status()?;
    let max_download_bytes = spec
        .total_bytes()
        .checked_add(ARCHIVE_OVERHEAD_ALLOWANCE)
        .context("asset download size overflow")?;
    let total = response
        .content_length()
        .unwrap_or_else(|| spec.total_bytes());
    if total > max_download_bytes {
        bail!("asset archive exceeds the allowed download size");
    }
    let mut file = tokio::fs::File::create(into).await?;
    let mut done = 0_u64;
    let mut last_report = std::time::Instant::now() - Duration::from_secs(10);

    loop {
        let chunk = tokio::time::timeout(Duration::from_secs(60), response.chunk())
            .await
            .map_err(|_| anyhow!("timed out waiting 60 seconds for download data"))??;
        let Some(chunk) = chunk else {
            break;
        };
        if done.saturating_add(chunk.len() as u64) > max_download_bytes {
            bail!("asset archive exceeds the allowed download size");
        }
        file.write_all(&chunk).await?;
        done += chunk.len() as u64;
        if last_report.elapsed() >= Duration::from_millis(500) {
            last_report = std::time::Instant::now();
            report(data_root, spec.id, "downloading", done, total, source, "");
        }
    }
    file.flush().await?;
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
                let normalized_name = name.trim_start_matches("./");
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

        match kind {
            b'x' => {
                let payload = read_metadata_body(&mut reader, header_size)?;
                let overrides = parse_pax(&payload)?;
                next_path = overrides.path;
                next_size = overrides.size;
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

        let name = next_path.take().unwrap_or_else(|| header_name.clone());
        let allow_trailing_slash = kind == b'5';
        if !safe_relative_path(&header_name, allow_trailing_slash)
            || !safe_relative_path(&name, allow_trailing_slash)
        {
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
