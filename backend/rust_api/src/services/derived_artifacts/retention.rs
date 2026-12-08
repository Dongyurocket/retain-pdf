//! TTL pruning for succeeded-job render preparation caches.

use std::path::{Path, PathBuf};
use std::time::SystemTime;

use crate::models::domain::{JobSnapshot, JobStatusKind};

use super::intermediates::IntermediatesPruned;

const RENDER_CACHE_DIRS: [&str; 2] = ["render_prepare", "render_prewarm"];
const RENDER_PREWARM_MANIFEST: &str = "render_source_prewarm_manifest.json";

pub(crate) fn prune_succeeded_job_render_cache(
    data_root: &Path,
    job: &JobSnapshot,
    older_than: SystemTime,
) -> IntermediatesPruned {
    let mut pruned = IntermediatesPruned::default();
    if job.status != JobStatusKind::Succeeded {
        return pruned;
    }
    let Some(job_root) = own_job_root(data_root, &job.job_id) else {
        return pruned;
    };
    let artifacts_dir = job_root.join("artifacts");
    if has_symlink_component(&job_root, &artifacts_dir) {
        return pruned;
    }
    for cache_name in RENDER_CACHE_DIRS {
        let cache_dir = artifacts_dir.join(cache_name);
        if has_symlink_component(&job_root, &cache_dir) {
            continue;
        }
        let Ok(metadata) = cache_dir.symlink_metadata() else {
            continue;
        };
        if !metadata.is_dir() || metadata.file_type().is_symlink() {
            continue;
        }
        prune_cache_tree(
            &job_root,
            &cache_dir,
            older_than,
            cache_name == "render_prewarm",
            &mut pruned,
        );
    }
    pruned
}

fn own_job_root(data_root: &Path, job_id: &str) -> Option<PathBuf> {
    if job_id.trim().is_empty() || job_id.starts_with('.') || job_id.contains(['/', '\\']) {
        return None;
    }
    let jobs_root = data_root.join("jobs");
    let jobs_metadata = jobs_root.symlink_metadata().ok()?;
    if !jobs_metadata.is_dir() || jobs_metadata.file_type().is_symlink() {
        return None;
    }
    let job_root = jobs_root.join(job_id);
    let job_metadata = job_root.symlink_metadata().ok()?;
    if !job_metadata.is_dir() || job_metadata.file_type().is_symlink() {
        return None;
    }
    let canonical_jobs = jobs_root.canonicalize().ok()?;
    let canonical_job = job_root.canonicalize().ok()?;
    (canonical_job.parent()? == canonical_jobs).then_some(job_root)
}

fn has_symlink_component(root: &Path, path: &Path) -> bool {
    let Ok(relative) = path.strip_prefix(root) else {
        return true;
    };
    let mut current = root.to_path_buf();
    for component in relative.components() {
        current.push(component.as_os_str());
        if current
            .symlink_metadata()
            .is_ok_and(|metadata| metadata.file_type().is_symlink())
        {
            return true;
        }
    }
    false
}

fn prune_cache_tree(
    job_root: &Path,
    dir: &Path,
    older_than: SystemTime,
    preserve_prewarm_manifest: bool,
    pruned: &mut IntermediatesPruned,
) {
    let Ok(entries) = std::fs::read_dir(dir) else {
        return;
    };
    for entry in entries.flatten() {
        let path = entry.path();
        let Ok(file_type) = entry.file_type() else {
            continue;
        };
        if file_type.is_symlink() || has_symlink_component(job_root, &path) {
            continue;
        }
        if file_type.is_dir() {
            prune_cache_tree(
                job_root,
                &path,
                older_than,
                preserve_prewarm_manifest,
                pruned,
            );
            if std::fs::read_dir(&path).is_ok_and(|mut entries| entries.next().is_none()) {
                let _ = std::fs::remove_dir(&path);
            }
            continue;
        }
        if !file_type.is_file()
            || (preserve_prewarm_manifest
                && path
                    .file_name()
                    .is_some_and(|name| name == RENDER_PREWARM_MANIFEST))
        {
            continue;
        }
        let Ok(metadata) = path.symlink_metadata() else {
            continue;
        };
        if !metadata
            .modified()
            .is_ok_and(|modified| modified < older_than)
        {
            continue;
        }
        match std::fs::remove_file(&path) {
            Ok(()) => {
                pruned.files += 1;
                pruned.bytes += metadata.len();
            }
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => {}
            Err(_) => pruned.failed += 1,
        }
    }
}

#[cfg(test)]
mod tests {
    use std::fs;
    use std::path::PathBuf;
    use std::time::{Duration, SystemTime};

    use super::prune_succeeded_job_render_cache;
    use crate::models::domain::{JobSnapshot, JobStatusKind};
    use crate::models::request::CreateJobInput;

    struct TestFs {
        root: PathBuf,
        data_root: PathBuf,
        job_root: PathBuf,
    }

    impl TestFs {
        fn new(name: &str, status: JobStatusKind) -> (Self, JobSnapshot) {
            let root = std::env::temp_dir().join(format!(
                "rust-api-render-retention-{name}-{}",
                fastrand::u64(..)
            ));
            let data_root = root.join("data");
            let job_root = data_root.join("jobs/job-render-cache");
            fs::create_dir_all(&job_root).expect("create job root");
            let job = JobSnapshot::new(
                "job-render-cache".to_string(),
                CreateJobInput::default(),
                vec!["noop".to_string()],
            );
            let mut job = job;
            job.status = status;
            (
                Self {
                    root,
                    data_root,
                    job_root,
                },
                job,
            )
        }
    }

    impl Drop for TestFs {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.root);
        }
    }

    fn write_aged(path: &PathBuf, age: Duration) {
        fs::create_dir_all(path.parent().expect("parent")).expect("create parent");
        fs::write(path, b"cache").expect("write cache");
        let modified = SystemTime::now() - age;
        fs::File::options()
            .write(true)
            .open(path)
            .expect("open cache")
            .set_times(fs::FileTimes::new().set_modified(modified))
            .expect("age cache");
    }

    #[test]
    fn render_cache_ttl_removes_old_entries_but_keeps_fresh_entries_and_manifest() {
        let (fs, job) = TestFs::new("succeeded", JobStatusKind::Succeeded);
        let old = fs
            .job_root
            .join("artifacts/render_prewarm/old-profile.json");
        let fresh = fs
            .job_root
            .join("artifacts/render_prewarm/fresh-profile.json");
        let manifest = fs
            .job_root
            .join("artifacts/render_prewarm/render_source_prewarm_manifest.json");
        write_aged(&old, Duration::from_secs(40 * 86400));
        write_aged(&fresh, Duration::from_secs(2 * 86400));
        write_aged(&manifest, Duration::from_secs(90 * 86400));
        let previous = fs.job_root.join("rendered/book.previous.pdf");
        fs::create_dir_all(previous.parent().expect("previous parent")).expect("dir");
        fs::write(&previous, b"previous").expect("write previous");
        let final_pdf = fs.job_root.join("rendered/book.pdf");
        fs::write(&final_pdf, b"final").expect("write final");

        let pruned = prune_succeeded_job_render_cache(
            &fs.data_root,
            &job,
            SystemTime::now() - Duration::from_secs(30 * 86400),
        );

        assert_eq!(pruned.files, 1);
        assert!(!old.exists());
        assert!(fresh.exists());
        assert!(manifest.exists());
        assert!(previous.exists());
        assert!(final_pdf.exists());
    }

    #[test]
    fn render_cache_ttl_never_touches_failed_or_active_job_directories() {
        for status in [
            JobStatusKind::Failed,
            JobStatusKind::Running,
            JobStatusKind::Queued,
        ] {
            let (fs, job) = TestFs::new(&format!("{status:?}").to_lowercase(), status);
            let old = fs.job_root.join("artifacts/render_prewarm/old.json");
            write_aged(&old, Duration::from_secs(90 * 86400));
            let pruned = prune_succeeded_job_render_cache(
                &fs.data_root,
                &job,
                SystemTime::now() - Duration::from_secs(30 * 86400),
            );
            assert_eq!(pruned.files, 0);
            assert!(old.exists());
        }
    }

    #[test]
    fn render_cache_ttl_does_not_follow_symlink_directories() {
        let (fs, job) = TestFs::new("symlink", JobStatusKind::Succeeded);
        let cache_dir = fs.job_root.join("artifacts/render_prepare");
        fs::create_dir_all(&cache_dir).expect("cache dir");
        let outside = fs.root.join("outside");
        fs::create_dir_all(&outside).expect("outside dir");
        let outside_file = outside.join("old.json");
        write_aged(&outside_file, Duration::from_secs(90 * 86400));
        #[cfg(unix)]
        std::os::unix::fs::symlink(&outside, cache_dir.join("linked")).expect("symlink dir");
        #[cfg(windows)]
        if std::os::windows::fs::symlink_dir(&outside, cache_dir.join("linked")).is_err() {
            return;
        }

        let _ = prune_succeeded_job_render_cache(
            &fs.data_root,
            &job,
            SystemTime::now() - Duration::from_secs(30 * 86400),
        );

        assert!(outside_file.exists());
    }
}
