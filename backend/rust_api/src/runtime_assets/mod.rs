//! Opt-in runtime assets (fonts, Typst, and optional rendering engines).
//!
//! Core assets require `RETAIN_PDF_RUNTIME_ASSETS=download`. Optional assets
//! require `RETAIN_PDF_OPTIONAL_ASSETS=on_demand` and an explicit API request.
//! Unit-test entrypoints are always offline.

mod download;
mod manifest;
mod store;

use std::collections::HashSet;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant};

use anyhow::Result;
use serde::Serialize;

use manifest::{AssetSpec, VerifyMode};
pub use store::AssetProgress;

pub const DOWNLOAD_SWITCH_ENV: &str = "RETAIN_PDF_RUNTIME_ASSETS";
pub const OPTIONAL_SWITCH_ENV: &str = "RETAIN_PDF_OPTIONAL_ASSETS";
pub const RENDER_WAIT: Duration = Duration::from_secs(300);

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct RuntimeAssetView {
    pub id: String,
    pub title: String,
    pub version: String,
    pub optional: bool,
    pub downloadable: bool,
    /// `bundled`, `ready`, `missing`, `downloading`, or `failed`.
    pub state: String,
    pub bytes_done: u64,
    pub bytes_total: u64,
    pub source: String,
    pub error: String,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct RuntimeAssetsView {
    pub downloads_enabled: bool,
    pub assets: Vec<RuntimeAssetView>,
}

/// Tests are deliberately forced offline even if the parent shell exports the
/// opt-in switch. Local mock-server tests call the internal installer directly.
pub fn downloads_enabled() -> bool {
    if cfg!(test) {
        return false;
    }
    switch_is_enabled(std::env::var(DOWNLOAD_SWITCH_ENV).ok().as_deref())
}

fn switch_is_enabled(value: Option<&str>) -> bool {
    value.is_some_and(|value| value.trim() == "download")
}

#[derive(Clone, Copy)]
struct DownloadPolicy {
    core: bool,
    optional: bool,
}

impl DownloadPolicy {
    fn from_values(core: Option<&str>, optional: Option<&str>, offline: bool) -> Self {
        Self {
            core: !offline && switch_is_enabled(core),
            optional: !offline && optional.is_some_and(|value| value.trim() == "on_demand"),
        }
    }

    fn current() -> Self {
        Self::from_values(
            std::env::var(DOWNLOAD_SWITCH_ENV).ok().as_deref(),
            std::env::var(OPTIONAL_SWITCH_ENV).ok().as_deref(),
            cfg!(test),
        )
    }

    fn allows(self, spec: &AssetSpec) -> bool {
        if spec.package.optional {
            self.optional
        } else {
            self.core
        }
    }
}

fn env_override_configured(spec: &AssetSpec) -> bool {
    spec.package
        .url_env
        .as_deref()
        .and_then(|name| std::env::var(name).ok())
        .is_some_and(|value| !value.trim().is_empty())
}

/// Archive trees are downloadable only when both verification metadata and a
/// concrete source are configured. Release packages can be absent until they
/// are uploaded, so this keeps `scan_ocr` listed but not downloadable.
fn archive_source_configured(spec: &AssetSpec) -> bool {
    if spec.package.verify_mode != VerifyMode::ArchiveTree {
        return true;
    }
    spec.validate_archive_tree().is_ok()
        && (!spec.package.urls.is_empty() || env_override_configured(spec))
}

fn download_allowed(spec: &AssetSpec, policy: DownloadPolicy) -> bool {
    policy.allows(spec) && archive_source_configured(spec)
}

fn core_specs() -> Vec<AssetSpec> {
    manifest::assets_for_this_machine()
        .into_iter()
        .filter(|spec| !spec.package.optional)
        .collect()
}

pub fn runtime_assets_status(data_root: &Path, project_root: Option<&Path>) -> RuntimeAssetsView {
    RuntimeAssetsView {
        downloads_enabled: downloads_enabled(),
        assets: status_of(
            data_root,
            project_root,
            &manifest::assets_for_this_machine(),
        ),
    }
}

fn queued_download_assets() -> &'static Mutex<HashSet<(PathBuf, String)>> {
    static QUEUED: OnceLock<Mutex<HashSet<(PathBuf, String)>>> = OnceLock::new();
    QUEUED.get_or_init(|| Mutex::new(HashSet::new()))
}

struct QueuedAssetGuard {
    key: (PathBuf, String),
}

impl Drop for QueuedAssetGuard {
    fn drop(&mut self) {
        let mut set = queued_download_assets()
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        set.remove(&self.key);
    }
}

fn is_asset_queued_in_process(data_root: &Path, asset_id: &str) -> bool {
    let key = (data_root.to_path_buf(), asset_id.to_string());
    let set = queued_download_assets()
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner());
    set.contains(&key)
}

fn reserve_queued_assets(
    data_root: &Path,
    specs: &[AssetSpec],
) -> Result<Vec<(AssetSpec, QueuedAssetGuard)>, Vec<String>> {
    let mut set = queued_download_assets()
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner());
    let mut conflicts = Vec::new();
    for spec in specs {
        let key = (data_root.to_path_buf(), spec.id.to_string());
        if set.contains(&key) || store::lock_held_for_asset(data_root, spec.id) {
            conflicts.push(spec.id.to_string());
        }
    }
    if !conflicts.is_empty() {
        return Err(conflicts);
    }
    let mut guards = Vec::with_capacity(specs.len());
    for spec in specs {
        let key = (data_root.to_path_buf(), spec.id.to_string());
        set.insert(key.clone());
        guards.push((spec.clone(), QueuedAssetGuard { key }));
    }
    Ok(guards)
}

fn status_of(
    data_root: &Path,
    project_root: Option<&Path>,
    specs: &[AssetSpec],
) -> Vec<RuntimeAssetView> {
    let progress = store::read_progress(data_root);
    specs
        .iter()
        .map(|spec| {
            let downloading = store::lock_held_for_asset(data_root, spec.id)
                || is_asset_queued_in_process(data_root, spec.id);
            let mut view = RuntimeAssetView {
                id: spec.id.to_string(),
                title: spec.title.clone(),
                version: spec.version.clone(),
                optional: spec.package.optional,
                downloadable: download_allowed(spec, DownloadPolicy::current()),
                state: String::new(),
                bytes_done: 0,
                bytes_total: spec.total_bytes(),
                source: String::new(),
                error: String::new(),
            };
            if store::bundled_elsewhere(spec, project_root) {
                view.state = "bundled".into();
                view.bytes_done = view.bytes_total;
            } else if store::installed_dir(data_root, spec).is_some() {
                view.state = "ready".into();
                view.bytes_done = view.bytes_total;
            } else if let Some(progress) = progress.get(spec.id) {
                view.state = if progress.state == "downloading" && !downloading {
                    "failed".into()
                } else {
                    progress.state.clone()
                };
                view.bytes_done = progress.bytes_done;
                view.bytes_total = progress.bytes_total.max(1);
                view.source = progress.source.clone();
                view.error = if view.state == "failed" && progress.error.is_empty() {
                    "download interrupted".into()
                } else {
                    progress.error.clone()
                };
            } else {
                view.state = "missing".into();
            }
            view
        })
        .collect()
}

fn needs_download(view: &RuntimeAssetView) -> bool {
    matches!(view.state.as_str(), "missing" | "failed")
}

/// Start a download only when explicitly enabled. Per-asset failures are
/// recorded in progress.json and do not prevent the remaining assets running.
pub async fn ensure_runtime_assets(data_root: &Path, project_root: Option<&Path>) -> Result<bool> {
    if !downloads_enabled() {
        return Ok(false);
    }
    ensure_specs(
        data_root,
        project_root,
        &core_specs(),
        &download::registry_order(),
    )
    .await
}

async fn ensure_specs(
    data_root: &Path,
    project_root: Option<&Path>,
    specs: &[AssetSpec],
    registries: &[manifest::Registry],
) -> Result<bool> {
    let client = reqwest::Client::builder()
        .connect_timeout(Duration::from_secs(15))
        .build()?;
    ensure_specs_with_client(data_root, project_root, specs, registries, &client).await
}

async fn ensure_specs_with_client(
    data_root: &Path,
    project_root: Option<&Path>,
    specs: &[AssetSpec],
    registries: &[manifest::Registry],
    client: &reqwest::Client,
) -> Result<bool> {
    let pending = specs
        .iter()
        .filter(|spec| {
            !store::bundled_elsewhere(spec, project_root)
                && store::installed_dir(data_root, spec).is_none()
        })
        .cloned()
        .collect::<Vec<_>>();
    if pending.is_empty() {
        return Ok(true);
    }

    // Lock and install one asset at a time so later assets in a batch never
    // hold idle cross-process locks that go stale while earlier assets install.
    let mut acquired_any = false;
    for spec in pending {
        if store::bundled_elsewhere(&spec, project_root)
            || store::installed_dir(data_root, &spec).is_some()
        {
            continue;
        }
        let Some(lock) = store::try_lock_asset(data_root, spec.id)? else {
            continue;
        };
        acquired_any = true;
        install_one_locked_spec(data_root, project_root, &spec, &lock, registries, client).await;
    }
    Ok(acquired_any)
}

async fn install_one_locked_spec(
    data_root: &Path,
    project_root: Option<&Path>,
    spec: &AssetSpec,
    lock: &store::DownloadLock,
    registries: &[manifest::Registry],
    client: &reqwest::Client,
) {
    if store::bundled_elsewhere(spec, project_root)
        || store::installed_dir(data_root, spec).is_some()
    {
        return;
    }
    download::report(
        data_root,
        spec.id,
        "downloading",
        0,
        spec.total_bytes(),
        "",
        "",
    );
    match download::install_with_lock(data_root, spec, client, registries, Some(lock)).await {
        Ok(dir) => {
            tracing::info!(
                "runtime asset {} {} ready at {}",
                spec.id,
                spec.version,
                dir.display()
            );
            let _ = store::write_progress(data_root, spec.id, None);
        }
        Err(error) => {
            tracing::warn!("runtime asset {} download failed: {error:#}", spec.id);
            download::report(
                data_root,
                spec.id,
                "failed",
                0,
                spec.total_bytes(),
                "",
                &format!("{error:#}"),
            );
        }
    }
}

/// Removes orphaned `.tgz` and `.staging` files left in `runtime-assets/` from
/// crashed downloads. Safe to run at startup; active locked assets are skipped.
pub fn cleanup_orphaned_runtime_asset_artifacts(data_root: &Path) -> usize {
    store::cleanup_orphaned_staging(data_root)
}

/// Wait briefly for enabled downloads before rendering. If assets are still
/// unavailable at the deadline, the existing Python fallback remains usable.
pub async fn wait_for_runtime_assets(
    data_root: &Path,
    project_root: Option<&Path>,
    timeout: Duration,
) {
    if !downloads_enabled() {
        return;
    }
    wait_for_specs(
        data_root,
        project_root,
        &core_specs(),
        &download::registry_order(),
        timeout,
    )
    .await;
}

async fn wait_for_specs(
    data_root: &Path,
    project_root: Option<&Path>,
    specs: &[AssetSpec],
    registries: &[manifest::Registry],
    timeout: Duration,
) {
    let started = Instant::now();
    let mut tried = false;
    loop {
        let views = status_of(data_root, project_root, specs);
        let downloading = views.iter().any(|view| view.state == "downloading");
        let wanting = views.iter().any(needs_download);
        if !downloading && (!wanting || tried) {
            return;
        }
        if started.elapsed() >= timeout {
            tracing::warn!(
                "runtime assets are not ready after {:?}; rendering with available assets",
                timeout
            );
            return;
        }
        if wanting && !downloading && !tried {
            tried = true;
            let remaining = timeout.saturating_sub(started.elapsed());
            match tokio::time::timeout(
                remaining,
                ensure_specs(data_root, project_root, specs, registries),
            )
            .await
            {
                Ok(Ok(true)) => continue,
                Ok(Ok(false)) => {}
                Ok(Err(error)) => {
                    tracing::warn!("runtime asset ensure failed: {error:#}");
                    return;
                }
                Err(_) => return,
            }
        }
        tokio::time::sleep(Duration::from_secs(1)).await;
    }
}

pub fn spawn_runtime_assets_prefetch(data_root: PathBuf, project_root: Option<PathBuf>) {
    if !downloads_enabled() {
        return;
    }
    tokio::spawn(async move {
        if let Err(error) = ensure_runtime_assets(&data_root, project_root.as_deref()).await {
            tracing::warn!("runtime assets prefetch failed: {error:#}");
        }
    });
}

/// Validate the whole selection before starting any download. An empty legacy
/// request selects every asset allowed by policy; an explicit [] selects none.
fn select_download_specs(
    specs: Vec<AssetSpec>,
    asset_ids: Option<&[String]>,
    policy: DownloadPolicy,
) -> Result<Vec<AssetSpec>, DownloadRequestError> {
    if let Some(ids) = asset_ids {
        for id in ids {
            if !specs.iter().any(|spec| spec.id == id) {
                return Err(DownloadRequestError::UnknownAsset(id.clone()));
            }
        }
        for id in ids {
            let spec = specs
                .iter()
                .find(|spec| spec.id == id)
                .expect("asset ids validated above");
            if !policy.allows(spec) {
                return Err(DownloadRequestError::Disabled(id.clone()));
            }
            if !archive_source_configured(spec) {
                return Err(DownloadRequestError::Disabled(format!(
                    "{id} (archive source or verification metadata is not configured)"
                )));
            }
        }
    }
    Ok(specs
        .into_iter()
        .filter(|spec| {
            download_allowed(spec, policy)
                && asset_ids.is_none_or(|ids| ids.iter().any(|id| id == spec.id))
        })
        .collect())
}

#[derive(Debug, thiserror::Error)]
pub enum DownloadRequestError {
    #[error("unknown runtime asset: {0}")]
    UnknownAsset(String),
    #[error("runtime asset download is disabled: {0}")]
    Disabled(String),
    #[error("runtime asset download already in progress: {0}")]
    AlreadyDownloading(String),
    #[error("{0:#}")]
    Storage(#[from] anyhow::Error),
}

pub fn trigger_runtime_assets_download(
    data_root: PathBuf,
    project_root: Option<PathBuf>,
    asset_ids: Option<&[String]>,
) -> Result<(), DownloadRequestError> {
    let specs = select_download_specs(
        manifest::assets_for_this_machine(),
        asset_ids,
        DownloadPolicy::current(),
    )?;
    trigger_specs_download(data_root, project_root, specs)
}

fn trigger_specs_download(
    data_root: PathBuf,
    project_root: Option<PathBuf>,
    specs: Vec<AssetSpec>,
) -> Result<(), DownloadRequestError> {
    let specs = specs
        .into_iter()
        .filter(|spec| {
            !store::bundled_elsewhere(spec, project_root.as_deref())
                && store::installed_dir(&data_root, spec).is_none()
        })
        .collect::<Vec<_>>();
    if specs.is_empty() {
        return Ok(());
    }
    // Reserve assets in-process up front so duplicate requests return 409
    // immediately, while acquiring each asset's cross-process disk lock only
    // when that asset's own install starts (preventing idle locks from expiring
    // while earlier assets in the batch are still downloading/unpacking).
    let reserved = reserve_queued_assets(&data_root, &specs)
        .map_err(|conflicts| DownloadRequestError::AlreadyDownloading(conflicts.join(", ")))?;
    for (spec, _) in &reserved {
        download::report(
            &data_root,
            spec.id,
            "downloading",
            0,
            spec.total_bytes(),
            "",
            "",
        );
    }
    tokio::spawn(async move {
        match reqwest::Client::builder()
            .connect_timeout(Duration::from_secs(15))
            .build()
        {
            Ok(client) => {
                let registries = download::registry_order();
                for (spec, _queue_guard) in reserved {
                    if store::bundled_elsewhere(&spec, project_root.as_deref())
                        || store::installed_dir(&data_root, &spec).is_some()
                    {
                        let _ = store::write_progress(&data_root, spec.id, None);
                        continue;
                    }
                    match store::try_lock_asset(&data_root, spec.id) {
                        Ok(Some(lock)) => {
                            install_one_locked_spec(
                                &data_root,
                                project_root.as_deref(),
                                &spec,
                                &lock,
                                &registries,
                                &client,
                            )
                            .await;
                        }
                        Ok(None) => {
                            tracing::info!(
                                "runtime asset {} already locked by another process; skipping duplicate install",
                                spec.id
                            );
                        }
                        Err(error) => {
                            download::report(
                                &data_root,
                                spec.id,
                                "failed",
                                0,
                                spec.total_bytes(),
                                "",
                                &format!("{error:#}"),
                            );
                        }
                    }
                }
            }
            Err(error) => {
                for (spec, _queue_guard) in reserved {
                    download::report(
                        &data_root,
                        spec.id,
                        "failed",
                        0,
                        spec.total_bytes(),
                        "",
                        &error.to_string(),
                    );
                }
            }
        }
    });
    Ok(())
}

#[cfg(test)]
mod tests;
