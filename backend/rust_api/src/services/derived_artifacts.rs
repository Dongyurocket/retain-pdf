use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex, OnceLock, Weak};

use tokio::sync::Mutex as AsyncMutex;

use crate::error::AppError;
use crate::models::domain::JobSnapshot;

pub(crate) mod intermediates;
pub(crate) mod pdf;
pub(crate) mod preview;
pub(crate) mod retention;
pub(crate) mod side_by_side;

fn derived_path_locks() -> &'static Mutex<HashMap<PathBuf, Weak<AsyncMutex<()>>>> {
    static LOCKS: OnceLock<Mutex<HashMap<PathBuf, Weak<AsyncMutex<()>>>>> = OnceLock::new();
    LOCKS.get_or_init(|| Mutex::new(HashMap::new()))
}

/// Returns a per-output-path async mutex so concurrent requests for the same
/// derived artifact deduplicate work without blocking Tokio worker threads.
pub(crate) fn path_lock(path: &Path) -> Arc<AsyncMutex<()>> {
    let mut map = derived_path_locks()
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner());
    if map.len() >= 256 {
        map.retain(|_, weak| weak.strong_count() > 0);
    }
    if let Some(existing) = map.get(path).and_then(Weak::upgrade) {
        return existing;
    }
    let lock = Arc::new(AsyncMutex::new(()));
    map.insert(path.to_path_buf(), Arc::downgrade(&lock));
    lock
}

pub(crate) fn replace_file_atomically(tmp_path: &Path, target_path: &Path) -> Result<(), AppError> {
    if std::fs::rename(tmp_path, target_path).is_ok() {
        return Ok(());
    }
    // Windows `rename` fails with AlreadyExists when replacing an existing file.
    if target_path.exists() {
        let _ = std::fs::remove_file(target_path);
    }
    if let Err(err) = std::fs::rename(tmp_path, target_path) {
        let _ = std::fs::remove_file(tmp_path);
        return Err(err.into());
    }
    Ok(())
}

#[derive(Clone, Copy)]
pub(crate) struct DerivedArtifactDeps<'a> {
    pub(crate) scripts_dir: &'a Path,
    pub(crate) python_bin: &'a str,
}

impl<'a> DerivedArtifactDeps<'a> {
    pub(crate) fn new(scripts_dir: &'a Path, python_bin: &'a str) -> Self {
        Self {
            scripts_dir,
            python_bin,
        }
    }
}

pub(crate) fn job_artifacts_dir(data_root: &Path, job: &JobSnapshot) -> Result<PathBuf, AppError> {
    let output_dir = data_root.join("jobs").join(&job.job_id).join("artifacts");
    std::fs::create_dir_all(&output_dir)?;
    Ok(output_dir)
}

/// 文档级缓存目录（无 job 时封面/缩略图仍可落盘）。
pub(crate) fn document_artifacts_dir(
    data_root: &Path,
    document_id: &str,
) -> Result<PathBuf, AppError> {
    let output_dir = data_root.join("documents").join(document_id);
    std::fs::create_dir_all(&output_dir)?;
    Ok(output_dir)
}

pub(crate) fn cached_output_is_fresh(
    output_path: &Path,
    inputs: &[&Path],
) -> Result<bool, AppError> {
    if !output_path.exists() || !output_path.is_file() {
        return Ok(false);
    }
    let output_modified = std::fs::metadata(output_path)?.modified().ok();
    Ok(inputs.iter().all(|input| {
        let input_modified = std::fs::metadata(input)
            .and_then(|meta| meta.modified())
            .ok();
        output_modified >= input_modified
    }))
}
