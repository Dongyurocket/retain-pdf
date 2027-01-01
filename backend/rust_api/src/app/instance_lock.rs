use std::fs::{self, File, OpenOptions};
use std::io::{Read, Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};

use anyhow::{anyhow, Context, Result};
use serde_json::json;

use crate::db::documents::sha256_hex;
use crate::models::domain::now_iso;

pub const BACKEND_EDITION: &str = "lite";
pub const BACKEND_LOCK_FILE_NAME: &str = ".retainpdf-backend.lock";

/// Normalizes `data_root` into a canonical platform-consistent string before
/// hashing, matching desktop Node.js (`fs.realpathSync.native` + strip `\\?\`
/// verbatim prefix + `/` separators + trim trailing `/` + Windows lowercase).
pub fn normalize_data_root_for_id(data_root: &Path) -> String {
    let resolved = fs::canonicalize(data_root).unwrap_or_else(|_| data_root.to_path_buf());
    normalize_path_str_for_id(&resolved.to_string_lossy(), cfg!(windows))
}

fn normalize_path_str_for_id(raw: &str, lowercase_for_windows: bool) -> String {
    let stripped = if let Some(rest) = raw.strip_prefix(r"\\?\UNC\") {
        format!(r"\\{rest}")
    } else if let Some(rest) = raw.strip_prefix(r"\\?\") {
        rest.to_string()
    } else {
        raw.to_string()
    };
    let mut normalized = stripped.replace('\\', "/");
    while normalized.len() > 1 && normalized.ends_with('/') {
        if normalized.len() == 3 && normalized.as_bytes()[1] == b':' {
            break;
        }
        normalized.pop();
    }
    if lowercase_for_windows {
        normalized = normalized.to_lowercase();
    }
    normalized
}

pub fn compute_data_root_id(data_root: &Path) -> String {
    let normalized = normalize_data_root_for_id(data_root);
    sha256_hex(normalized.as_bytes())
}

/// Returns `(instance_id, data_root_id)` derived from normalized `data_root`.
pub fn compute_instance_id(data_root: &Path) -> (String, String) {
    let data_root_id = compute_data_root_id(data_root);
    let prefix = &data_root_id[..16.min(data_root_id.len())];
    let instance_id = format!("{BACKEND_EDITION}:{prefix}");
    (instance_id, data_root_id)
}

pub fn generate_runtime_id() -> String {
    format!("{:016x}{:016x}", fastrand::u64(..), fastrand::u64(..))
}

/// Process-scoped exclusive OS file lock rooted in `<data_root>/.retainpdf-backend.lock`.
///
/// Prevents two backend processes from concurrently serving the same `data_root`
/// and corrupting SQLite. On Windows, the handle is opened with `FILE_SHARE_READ`
/// (excluding write/delete sharing) so another backend fails immediately while
/// the desktop launcher can still read the lock metadata JSON. On Unix, an
/// exclusive non-blocking `flock(2)` is held for the lifetime of the guard.
pub struct DataRootLock {
    path: PathBuf,
    file: Option<File>,
    pub instance_id: String,
    pub data_root_id: String,
    pub runtime_id: String,
}

impl DataRootLock {
    pub fn acquire(data_root: &Path) -> Result<Self> {
        Self::acquire_with_runtime_id(data_root, generate_runtime_id())
    }

    pub fn acquire_with_runtime_id(data_root: &Path, runtime_id: String) -> Result<Self> {
        fs::create_dir_all(data_root)
            .with_context(|| format!("create data root dir: {}", data_root.display()))?;
        let (instance_id, data_root_id) = compute_instance_id(data_root);
        let runtime_id = if runtime_id.trim().is_empty() {
            generate_runtime_id()
        } else {
            runtime_id.trim().to_string()
        };
        let lock_path = data_root.join(BACKEND_LOCK_FILE_NAME);

        let mut file = open_exclusive_lock_file(&lock_path)?;
        let metadata = json!({
            "pid": std::process::id(),
            "edition": BACKEND_EDITION,
            "instance_id": instance_id,
            "data_root_id": data_root_id,
            "runtime_id": runtime_id,
            "started_at": now_iso(),
        });
        let text = serde_json::to_string_pretty(&metadata)?;
        file.set_len(0)
            .with_context(|| format!("truncate data root lock: {}", lock_path.display()))?;
        file.seek(SeekFrom::Start(0))
            .with_context(|| format!("seek data root lock: {}", lock_path.display()))?;
        file.write_all(text.as_bytes())
            .with_context(|| format!("write data root lock: {}", lock_path.display()))?;
        file.flush()
            .with_context(|| format!("flush data root lock: {}", lock_path.display()))?;

        Ok(Self {
            path: lock_path,
            file: Some(file),
            instance_id,
            data_root_id,
            runtime_id,
        })
    }

    pub fn path(&self) -> &Path {
        &self.path
    }
}

impl Drop for DataRootLock {
    fn drop(&mut self) {
        if let Some(mut file) = self.file.take() {
            let _ = file.seek(SeekFrom::Start(0));
            let _ = file.set_len(0);
            let _ = file.flush();
            #[cfg(unix)]
            {
                use std::os::unix::io::AsRawFd;
                unsafe {
                    let _ = libc::flock(file.as_raw_fd(), libc::LOCK_UN);
                }
            }
            drop(file);
        }
    }
}

#[cfg(windows)]
fn open_exclusive_lock_file(lock_path: &Path) -> Result<File> {
    use std::os::windows::fs::OpenOptionsExt;
    const FILE_SHARE_READ: u32 = 0x0000_0001;

    OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .share_mode(FILE_SHARE_READ)
        .open(lock_path)
        .map_err(|err| format_lock_busy_error(lock_path, err))
}

#[cfg(unix)]
fn open_exclusive_lock_file(lock_path: &Path) -> Result<File> {
    use std::os::unix::io::AsRawFd;

    let file = OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .open(lock_path)
        .with_context(|| format!("open data root lock file: {}", lock_path.display()))?;
    let rc = unsafe { libc::flock(file.as_raw_fd(), libc::LOCK_EX | libc::LOCK_NB) };
    if rc != 0 {
        let err = std::io::Error::last_os_error();
        return Err(format_lock_busy_error(lock_path, err));
    }
    Ok(file)
}

#[cfg(not(any(windows, unix)))]
fn open_exclusive_lock_file(lock_path: &Path) -> Result<File> {
    OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .open(lock_path)
        .map_err(|err| format_lock_busy_error(lock_path, err))
}

fn format_lock_busy_error(lock_path: &Path, err: std::io::Error) -> anyhow::Error {
    let holder_note = read_lock_holder_summary(lock_path)
        .map(|summary| format!(" (holder: {summary})"))
        .unwrap_or_default();
    anyhow!(
        "data root is already locked by another RetainPDF backend instance: {}{holder_note}: {err}",
        lock_path.display()
    )
}

fn read_lock_holder_summary(lock_path: &Path) -> Option<String> {
    let mut file = File::open(lock_path).ok()?;
    let mut raw = String::new();
    file.read_to_string(&mut raw).ok()?;
    let value: serde_json::Value = serde_json::from_str(raw.trim()).ok()?;
    let pid = value.get("pid").and_then(serde_json::Value::as_u64);
    let edition = value.get("edition").and_then(serde_json::Value::as_str);
    let instance_id = value.get("instance_id").and_then(serde_json::Value::as_str);
    Some(format!(
        "pid={}, edition={}, instance_id={}",
        pid.map(|v| v.to_string())
            .unwrap_or_else(|| "unknown".to_string()),
        edition.unwrap_or("unknown"),
        instance_id.unwrap_or("unknown"),
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn normalize_path_handles_windows_verbatim_case_and_trailing_slashes() {
        let a = normalize_path_str_for_id(r"\\?\C:\Users\Test\Data\", true);
        let b = normalize_path_str_for_id(r"c:/users/test/data///", true);
        assert_eq!(a, "c:/users/test/data");
        assert_eq!(a, b);

        let unc = normalize_path_str_for_id(r"\\?\UNC\Server\Share\Data\", true);
        assert_eq!(unc, "//server/share/data");
    }

    #[test]
    fn data_root_lock_blocks_duplicate_instance_and_releases_on_drop() {
        let root = std::env::temp_dir().join(format!(
            "rust-api-data-root-lock-{}-{}",
            std::process::id(),
            fastrand::u64(..)
        ));
        let data_root = root.join("data");
        fs::create_dir_all(&data_root).expect("create data root");

        let lock1 = DataRootLock::acquire(&data_root).expect("first lock should succeed");
        assert_eq!(lock1.data_root_id.len(), 64);
        assert_eq!(
            lock1.instance_id,
            format!("lite:{}", &lock1.data_root_id[..16])
        );

        // Lock metadata JSON must be readable by desktop/external probes while held.
        let raw = fs::read_to_string(lock1.path()).expect("read lock metadata while held");
        let parsed: serde_json::Value = serde_json::from_str(&raw).expect("parse lock metadata");
        assert_eq!(parsed["pid"], std::process::id());
        assert_eq!(parsed["edition"], "lite");
        assert_eq!(parsed["instance_id"], lock1.instance_id);
        assert_eq!(parsed["data_root_id"], lock1.data_root_id);
        assert_eq!(parsed["runtime_id"], lock1.runtime_id);
        assert_eq!(lock1.runtime_id.len(), 32);

        // Second concurrent lock on the same data_root must fail cleanly.
        let err = DataRootLock::acquire(&data_root)
            .err()
            .expect("second lock on same data_root must fail");
        let msg = err.to_string();
        assert!(
            msg.contains("already locked"),
            "unexpected lock error: {msg}"
        );

        // A different data_root must not be blocked.
        let other_root = root.join("data-other");
        let lock_other = DataRootLock::acquire(&other_root).expect("separate data_root lock");
        assert_ne!(lock_other.data_root_id, lock1.data_root_id);
        assert_ne!(lock_other.runtime_id, lock1.runtime_id);
        drop(lock_other);

        // Dropping the first lock releases it so a subsequent instance can acquire it
        // with a fresh per-startup runtime_id.
        let first_runtime_id = lock1.runtime_id.clone();
        drop(lock1);
        let lock2 = DataRootLock::acquire(&data_root).expect("re-acquire after drop");
        assert_ne!(lock2.runtime_id, first_runtime_id);
        drop(lock2);

        let _ = fs::remove_dir_all(&root);
    }
}
