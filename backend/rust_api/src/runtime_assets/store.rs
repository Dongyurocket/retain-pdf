//! Cache records, progress, cross-process lock, and bundled-resource detection.

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::time::{Duration, SystemTime};

use anyhow::{Context, Result};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

use super::manifest::{safe_relative_path, AssetSpec, VerifyMode};

pub(crate) const ROOT_DIR_NAME: &str = "runtime-assets";
const CURRENT_FILE: &str = "current.json";
const PROGRESS_FILE: &str = "progress.json";
const LOCK_FILE: &str = ".download.lock";
pub(crate) const STALE_AFTER: Duration = Duration::from_secs(120);

pub(crate) fn root(data_root: &Path) -> PathBuf {
    data_root.join(ROOT_DIR_NAME)
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub(crate) struct CurrentEntry {
    pub version: String,
    pub dir: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub bin: Option<String>,
}

#[derive(Debug, Default, Serialize, Deserialize)]
struct CurrentFile {
    #[serde(default)]
    schema: String,
    #[serde(default)]
    assets: BTreeMap<String, CurrentEntry>,
}

pub(crate) fn read_current(data_root: &Path) -> BTreeMap<String, CurrentEntry> {
    std::fs::read_to_string(root(data_root).join(CURRENT_FILE))
        .ok()
        .and_then(|text| serde_json::from_str::<CurrentFile>(&text).ok())
        .map(|file| file.assets)
        .unwrap_or_default()
}

pub(crate) fn record_current(data_root: &Path, id: &str, entry: CurrentEntry) -> Result<()> {
    let mut assets = read_current(data_root);
    assets.insert(id.to_string(), entry);
    let file = CurrentFile {
        schema: "runtime_assets.current.v1".into(),
        assets,
    };
    write_atomically(
        &root(data_root).join(CURRENT_FILE),
        &serde_json::to_vec_pretty(&file)?,
    )
}

/// Return a cache directory only when every manifest file still matches its
/// declared byte length and SHA-256 digest.
pub(crate) fn installed_dir(data_root: &Path, spec: &AssetSpec) -> Option<PathBuf> {
    let entry = read_current(data_root).remove(spec.id)?;
    let expected_dir = format!("{}/{}", spec.id, spec.dir_name);
    if entry.version != spec.version || entry.dir != expected_dir {
        return None;
    }
    let cache_root = root(data_root);
    let canonical_root = cache_root.canonicalize().ok()?;
    let dir = cache_root.join(&entry.dir);
    let canonical_dir = dir.canonicalize().ok()?;
    if canonical_dir == canonical_root || !canonical_dir.starts_with(&canonical_root) {
        return None;
    }

    if spec.package.verify_mode == VerifyMode::ArchiveTree {
        spec.validate_archive_tree().ok()?;
        let marker = contained_file(&dir, ".verified-sha256")?;
        if std::fs::read_to_string(marker).ok()? != spec.package.archive_sha256 {
            return None;
        }
        return spec
            .package
            .required_entries
            .iter()
            .all(|entry| contained_file(&dir, entry).is_some())
            .then_some(dir);
    }

    if spec.package.files.is_empty() {
        return None;
    }
    let complete = spec.package.files.iter().all(|file| {
        if !safe_relative_path(&file.path, false) {
            return false;
        }
        let candidate = dir.join(&file.path);
        let Ok(canonical_candidate) = candidate.canonicalize() else {
            return false;
        };
        if !canonical_candidate.starts_with(&canonical_dir) {
            return false;
        }
        let Ok(metadata) = std::fs::metadata(&canonical_candidate) else {
            return false;
        };
        if !metadata.is_file() || metadata.len() != file.size {
            return false;
        }
        let Ok(bytes) = std::fs::read(canonical_candidate) else {
            return false;
        };
        let digest = Sha256::digest(bytes)
            .iter()
            .map(|byte| format!("{byte:02x}"))
            .collect::<String>();
        digest == file.sha256
    });
    complete.then_some(dir)
}

/// Canonical containment also rejects entries redirected outside by a symlink
/// or Windows junction, including the verification marker itself.
pub(crate) fn contained_file(dir: &Path, relative: &str) -> Option<PathBuf> {
    if !safe_relative_path(relative, false) {
        return None;
    }
    let root = dir.canonicalize().ok()?;
    let candidate = dir.join(relative).canonicalize().ok()?;
    (candidate != root && candidate.starts_with(&root) && candidate.is_file()).then_some(candidate)
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct AssetProgress {
    /// `downloading` or `failed`; ready assets are represented by current.json.
    pub state: String,
    pub bytes_done: u64,
    pub bytes_total: u64,
    #[serde(default)]
    pub source: String,
    #[serde(default)]
    pub error: String,
    #[serde(default)]
    pub updated_at: String,
}

pub(crate) fn read_progress(data_root: &Path) -> BTreeMap<String, AssetProgress> {
    std::fs::read_to_string(root(data_root).join(PROGRESS_FILE))
        .ok()
        .and_then(|text| serde_json::from_str(&text).ok())
        .unwrap_or_default()
}

pub(crate) fn write_progress(
    data_root: &Path,
    id: &str,
    progress: Option<AssetProgress>,
) -> Result<()> {
    let mut all = read_progress(data_root);
    match progress {
        Some(progress) => {
            all.insert(id.to_string(), progress);
        }
        None => {
            all.remove(id);
        }
    }
    write_atomically(
        &root(data_root).join(PROGRESS_FILE),
        &serde_json::to_vec_pretty(&all)?,
    )
}

fn write_atomically(path: &Path, bytes: &[u8]) -> Result<()> {
    use std::io::Write;

    let parent = path.parent().context("runtime assets path has no parent")?;
    std::fs::create_dir_all(parent)?;
    let file_name = path.file_name().unwrap_or_default().to_string_lossy();
    let temp = parent.join(format!(".{file_name}.{:016x}.tmp", fastrand::u64(..)));
    let result = (|| -> Result<()> {
        let mut file = std::fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&temp)?;
        file.write_all(bytes)?;
        file.sync_all()?;
        std::fs::rename(&temp, path)?;
        Ok(())
    })();
    if result.is_err() {
        let _ = std::fs::remove_file(&temp);
    }
    result
}

/// A lock token prevents an old downloader from deleting a newer process's
/// lock after its stale lock was reclaimed.
pub(crate) struct DownloadLock {
    path: PathBuf,
    token: String,
}

impl Drop for DownloadLock {
    fn drop(&mut self) {
        if std::fs::read_to_string(&self.path)
            .map(|token| token == self.token)
            .unwrap_or(false)
        {
            let _ = std::fs::remove_file(&self.path);
        }
    }
}

pub(crate) fn try_lock(data_root: &Path) -> Result<Option<DownloadLock>> {
    let dir = root(data_root);
    std::fs::create_dir_all(&dir)?;
    let path = dir.join(LOCK_FILE);
    for _ in 0..2 {
        let token = format!("{:016x}", fastrand::u64(..));
        match std::fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&path)
        {
            Ok(mut file) => {
                use std::io::Write;
                file.write_all(token.as_bytes())?;
                file.sync_all()?;
                return Ok(Some(DownloadLock { path, token }));
            }
            Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => {
                if lock_is_stale(data_root) {
                    let _ = std::fs::remove_file(&path);
                    continue;
                }
                return Ok(None);
            }
            Err(error) => return Err(error.into()),
        }
    }
    Ok(None)
}

pub(crate) fn lock_held(data_root: &Path) -> bool {
    root(data_root).join(LOCK_FILE).exists() && !lock_is_stale(data_root)
}

fn lock_is_stale(data_root: &Path) -> bool {
    let dir = root(data_root);
    let newest = [dir.join(LOCK_FILE), dir.join(PROGRESS_FILE)]
        .iter()
        .filter_map(|path| {
            std::fs::metadata(path)
                .and_then(|metadata| metadata.modified())
                .ok()
        })
        .max();
    match newest {
        Some(time) => SystemTime::now()
            .duration_since(time)
            .map(|age| age > STALE_AFTER)
            .unwrap_or(false),
        None => true,
    }
}

pub(crate) fn remove_other_versions(data_root: &Path, spec: &AssetSpec) {
    let dir = root(data_root).join(spec.id);
    let Ok(entries) = std::fs::read_dir(&dir) else {
        return;
    };
    for entry in entries.flatten() {
        if entry.file_name().to_string_lossy() != spec.dir_name {
            let _ = std::fs::remove_dir_all(entry.path());
        }
    }
}

pub(crate) fn bundled_elsewhere(spec: &AssetSpec, project_root: Option<&Path>) -> bool {
    match spec.id {
        "fonts" => bundled_fonts(spec, project_root),
        "typst" => bundled_typst(project_root),
        "rpr_fit" => bundled_rpr(project_root),
        _ => false,
    }
}

fn bundled_rpr(project_root: Option<&Path>) -> bool {
    bundled_rpr_in(
        std::env::var("RETAIN_RPR_ENGINE_DIR").ok().as_deref(),
        project_root,
    )
}

pub(super) fn bundled_rpr_in(configured: Option<&str>, project_root: Option<&Path>) -> bool {
    let mut dirs = Vec::new();
    if let Some(raw) = configured {
        if !raw.trim().is_empty() {
            dirs.push(PathBuf::from(raw.trim()));
        }
    }
    if let Some(root) = project_root {
        dirs.push(root.join("backend/rendering-engine"));
        dirs.push(root.join("rendering-engine"));
    }
    dirs.iter().any(|dir| {
        [
            "engine/bin/rpr-fit.js",
            "node_modules/fontkit/package.json",
            "node_modules/mathjax-full/package.json",
        ]
        .iter()
        .all(|relative| dir.join(relative).is_file())
    })
}

fn bundled_fonts(spec: &AssetSpec, project_root: Option<&Path>) -> bool {
    let Some(probe) = spec
        .package
        .files
        .iter()
        .find(|file| file.path.ends_with(".otf") || file.path.ends_with(".ttf"))
    else {
        return false;
    };
    if let Ok(path) = std::env::var("RETAIN_PDF_FONT_PATH") {
        let path = PathBuf::from(path.trim());
        if path.file_name() == Path::new(&probe.path).file_name() && path.is_file() {
            return true;
        }
    }

    let mut dirs = Vec::new();
    for name in ["RETAIN_PDF_FONTS_DIR", "RETAIN_PDF_TYPST_FONT_DIRS"] {
        if let Ok(raw) = std::env::var(name) {
            let separator = if cfg!(windows) { ';' } else { ':' };
            dirs.extend(
                raw.split([',', separator])
                    .map(str::trim)
                    .filter(|part| !part.is_empty())
                    .map(PathBuf::from),
            );
        }
    }
    if let Some(root) = project_root {
        for relative in [
            "backend/fonts",
            "fonts",
            "resources/fonts",
            "backend/resources/fonts",
            "services/fonts",
            "infra/fonts",
        ] {
            dirs.push(root.join(relative));
        }
    }
    dirs.iter()
        .any(|dir: &PathBuf| dir.join(&probe.path).is_file())
}

fn bundled_typst(project_root: Option<&Path>) -> bool {
    for name in ["RETAIN_PDF_TYPST_BIN", "TYPST_BIN"] {
        if let Ok(path) = std::env::var(name) {
            let path = path.trim();
            if !path.is_empty() && Path::new(path).is_file() {
                return true;
            }
        }
    }
    if let Some(root) = project_root {
        let executable = if cfg!(windows) { "typst.exe" } else { "typst" };
        for relative in [
            "backend/typst-win32/bin",
            "typst-win32/bin",
            "resources/typst-win32/bin",
            "backend/typst-linux-x64/bin",
            "typst-linux-x64/bin",
        ] {
            if root.join(relative).join(executable).is_file() {
                return true;
            }
        }
    }
    let executable = if cfg!(windows) { "typst.exe" } else { "typst" };
    std::env::var_os("PATH")
        .map(|paths| std::env::split_paths(&paths).any(|dir| dir.join(executable).is_file()))
        .unwrap_or(false)
}
