//! Prune succeeded-job intermediates while preserving published and downloadable artifacts.

use std::collections::{BTreeSet, HashMap};
use std::path::{Component, Path, PathBuf};
use std::sync::{Condvar, Mutex, OnceLock};

use crate::models::domain::{JobSnapshot, JobStatusKind};
use crate::storage_paths::{published_markdown_path, resolve_data_path, resolve_output_pdf};

#[derive(Default)]
struct JobCleanupSyncState {
    protectors: usize,
    cleaning: bool,
}

struct JobCleanupSyncRegistry {
    states: Mutex<HashMap<String, JobCleanupSyncState>>,
    cv: Condvar,
}

fn job_cleanup_sync() -> &'static JobCleanupSyncRegistry {
    static REGISTRY: OnceLock<JobCleanupSyncRegistry> = OnceLock::new();
    REGISTRY.get_or_init(|| JobCleanupSyncRegistry {
        states: Mutex::new(HashMap::new()),
        cv: Condvar::new(),
    })
}

/// RAII guard marking a specific `job_id` as undergoing an in-place rerun or
/// derived-job creation. Atomically mutually exclusive with
/// [`try_lock_job_for_cleanup`]: if background cleanup is currently pruning
/// this exact `job_id`, this waits for that job's prune to finish, then blocks
/// cleanup from starting on this `job_id` until the guard is dropped.
pub(crate) struct CleanupProtectedJobGuard {
    job_id: String,
}

impl Drop for CleanupProtectedJobGuard {
    fn drop(&mut self) {
        let sync = job_cleanup_sync();
        let mut map = sync
            .states
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        if let Some(entry) = map.get_mut(&self.job_id) {
            entry.protectors = entry.protectors.saturating_sub(1);
            if entry.protectors == 0 && !entry.cleaning {
                map.remove(&self.job_id);
            }
        }
        sync.cv.notify_all();
    }
}

/// RAII guard held by background cleanup while verifying DB state and pruning
/// disk artifacts for a single `job_id`. Prevents any concurrent rerun or
/// derived-job creation on the same `job_id` from racing with disk deletion.
pub(crate) struct CleanupExclusiveJobGuard {
    job_id: String,
}

impl Drop for CleanupExclusiveJobGuard {
    fn drop(&mut self) {
        let sync = job_cleanup_sync();
        let mut map = sync
            .states
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        if let Some(entry) = map.get_mut(&self.job_id) {
            entry.cleaning = false;
            if entry.protectors == 0 {
                map.remove(&self.job_id);
            }
        }
        sync.cv.notify_all();
    }
}

pub(crate) fn protect_job_from_cleanup(job_id: &str) -> CleanupProtectedJobGuard {
    let sync = job_cleanup_sync();
    let mut map = sync
        .states
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner());
    while map
        .get(job_id)
        .is_some_and(|entry| entry.cleaning)
    {
        map = sync
            .cv
            .wait(map)
            .unwrap_or_else(|poisoned| poisoned.into_inner());
    }
    map.entry(job_id.to_string()).or_default().protectors += 1;
    CleanupProtectedJobGuard {
        job_id: job_id.to_string(),
    }
}

/// Non-blocking exclusive cleanup acquisition for `job_id`. Returns `None` if
/// an in-place rerun, derived job creation, or another cleanup sweep currently
/// holds `job_id`.
pub(crate) fn try_lock_job_for_cleanup(job_id: &str) -> Option<CleanupExclusiveJobGuard> {
    let sync = job_cleanup_sync();
    let mut map = sync
        .states
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner());
    let entry = map.entry(job_id.to_string()).or_default();
    if entry.protectors > 0 || entry.cleaning {
        return None;
    }
    entry.cleaning = true;
    Some(CleanupExclusiveJobGuard {
        job_id: job_id.to_string(),
    })
}

pub(crate) fn cleanup_protected_job_ids_snapshot() -> BTreeSet<String> {
    let map = job_cleanup_sync()
        .states
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner());
    map.iter()
        .filter(|(_, entry)| entry.protectors > 0)
        .map(|(job_id, _)| job_id.clone())
        .collect()
}

#[cfg(test)]
pub(crate) fn is_job_protected_from_cleanup(job_id: &str) -> bool {
    let map = job_cleanup_sync()
        .states
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner());
    map.get(job_id).is_some_and(|entry| entry.protectors > 0)
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub(crate) struct IntermediatesPruned {
    pub(crate) files: usize,
    pub(crate) bytes: u64,
    pub(crate) failed: usize,
    pub(crate) record_changed: bool,
}

impl IntermediatesPruned {
    pub(crate) fn add(&mut self, other: Self) {
        self.files += other.files;
        self.bytes += other.bytes;
        self.failed += other.failed;
        self.record_changed |= other.record_changed;
    }
}

/// Delete redundant files in a succeeded MinerU job after its Markdown copy exists.
pub(crate) fn prune_succeeded_job_intermediates(
    data_root: &Path,
    job: &mut JobSnapshot,
    busy_job_dirs: &BTreeSet<String>,
) -> IntermediatesPruned {
    let mut pruned = IntermediatesPruned::default();
    if job.status != JobStatusKind::Succeeded || busy_job_dirs.contains(&job.job_id) {
        return pruned;
    }
    let Some(job_root) = own_job_root(data_root, &job.job_id) else {
        return pruned;
    };
    if job
        .request_payload
        .ocr
        .provider
        .trim()
        .eq_ignore_ascii_case("mineru")
    {
        let raw_dir = job
            .artifacts
            .as_ref()
            .and_then(|artifacts| artifacts.provider_raw_dir.as_deref())
            .and_then(|raw| resolve_data_path(data_root, raw).ok());
        if let Some(raw_dir) = raw_dir {
            let expected_raw_dir = job_root.join("ocr").join("unpacked");
            let published_markdown = published_markdown_path(&job_root);
            let metadata = raw_dir.symlink_metadata().ok();
            if raw_dir == expected_raw_dir
                && !has_symlink_component(&job_root, &raw_dir)
                && is_regular_file_without_symlink(&job_root, &published_markdown)
                && metadata
                    .is_some_and(|metadata| metadata.is_dir() && !metadata.file_type().is_symlink())
            {
                let kept = recorded_paths(job)
                    .into_iter()
                    .filter_map(|raw| resolve_data_path(data_root, raw).ok())
                    .filter(|path| {
                        path.starts_with(&raw_dir) && !has_symlink_component(&job_root, path)
                    })
                    .collect::<Vec<_>>();
                prune_dir_except(&job_root, &raw_dir, &kept, &mut pruned);
            }
        }
    }
    prune_obsolete_bundle_copy_and_previous_pdf(data_root, &job_root, job, &mut pruned);
    pruned
}

fn prune_obsolete_bundle_copy_and_previous_pdf(
    data_root: &Path,
    job_root: &Path,
    job: &mut JobSnapshot,
    pruned: &mut IntermediatesPruned,
) {
    let output_pdf = resolve_output_pdf(job, data_root).filter(|path| {
        path.starts_with(job_root) && is_regular_file_without_symlink(job_root, path)
    });
    let Some(output_pdf) = output_pdf else {
        // A previous PDF remains the recovery copy if there is no delivered final PDF.
        return;
    };
    if let Some(bundle_copy) = output_pdf
        .parent()
        .map(|parent| parent.join(format!("{}.zip", job.job_id)))
        .filter(|path| path.starts_with(job_root) && !has_symlink_component(job_root, path))
    {
        remove_file(&bundle_copy, pruned);
    }

    let previous = job
        .artifacts
        .as_ref()
        .and_then(|artifacts| artifacts.previous_output_pdf.as_deref())
        .and_then(|raw| resolve_data_path(data_root, raw).ok());
    let Some(previous) = previous.filter(|path| {
        path != &output_pdf
            && path.starts_with(job_root)
            && path
                .file_name()
                .and_then(|name| name.to_str())
                .is_some_and(|name| name.ends_with(".previous.pdf"))
            && is_regular_file_without_symlink(job_root, path)
    }) else {
        return;
    };
    if remove_file(&previous, pruned) {
        if let Some(artifacts) = job.artifacts.as_mut() {
            artifacts.previous_output_pdf = None;
            pruned.record_changed = true;
        }
    }
}

/// Job directories referenced by this job's own identity, source, or artifacts.
pub(crate) fn job_dirs_referenced_by(data_root: &Path, job: &JobSnapshot) -> BTreeSet<String> {
    let mut referenced = BTreeSet::from([job.job_id.clone()]);
    let source_job_id = job.request_payload.source.artifact_job_id.trim();
    if !source_job_id.is_empty() {
        referenced.insert(source_job_id.to_string());
    }
    if let Some(ocr_job_id) = job
        .artifacts
        .as_ref()
        .and_then(|artifacts| artifacts.ocr_job_id.as_deref())
        .filter(|value| !value.trim().is_empty())
    {
        referenced.insert(ocr_job_id.to_string());
    }

    let jobs_root = data_root.join("jobs");
    let jobs_root = std::fs::canonicalize(&jobs_root).unwrap_or(jobs_root);
    for raw in recorded_paths(job) {
        let Some(path) = resolve_data_path(data_root, raw).ok() else {
            continue;
        };
        let path = std::fs::canonicalize(&path).unwrap_or(path);
        let Ok(relative) = path.strip_prefix(&jobs_root) else {
            continue;
        };
        if let Some(Component::Normal(name)) = relative.components().next() {
            referenced.insert(name.to_string_lossy().into_owned());
        }
    }
    referenced
}

fn own_job_root(data_root: &Path, job_id: &str) -> Option<PathBuf> {
    if job_id.trim().is_empty() || job_id.starts_with('.') || job_id.contains(['/', '\\']) {
        return None;
    }
    let jobs_root = data_root.join("jobs");
    let jobs_meta = jobs_root.symlink_metadata().ok()?;
    if !jobs_meta.is_dir() || jobs_meta.file_type().is_symlink() {
        return None;
    }
    let job_root = jobs_root.join(job_id);
    let job_meta = job_root.symlink_metadata().ok()?;
    if !job_meta.is_dir() || job_meta.file_type().is_symlink() {
        return None;
    }
    let canonical_jobs = jobs_root.canonicalize().ok()?;
    let canonical_job = job_root.canonicalize().ok()?;
    let relative = canonical_job.strip_prefix(&canonical_jobs).ok()?;
    if relative.components().count() != 1 {
        return None;
    }
    Some(job_root)
}

fn is_regular_file_without_symlink(root: &Path, path: &Path) -> bool {
    if has_symlink_component(root, path) {
        return false;
    }
    path.symlink_metadata()
        .is_ok_and(|metadata| metadata.is_file() && !metadata.file_type().is_symlink())
}

fn has_symlink_component(root: &Path, path: &Path) -> bool {
    let Ok(relative) = path.strip_prefix(root) else {
        return true;
    };
    let mut current = root.to_path_buf();
    for component in relative.components() {
        if let Component::Normal(name) = component {
            current.push(name);
            if current
                .symlink_metadata()
                .is_ok_and(|metadata| metadata.file_type().is_symlink())
            {
                return true;
            }
        }
    }
    false
}

fn recorded_paths(job: &JobSnapshot) -> Vec<&str> {
    let Some(artifacts) = job.artifacts.as_ref() else {
        return Vec::new();
    };
    let mut paths = vec![
        artifacts.job_root.as_deref(),
        artifacts.source_pdf.as_deref(),
        artifacts.layout_json.as_deref(),
        artifacts.normalized_document_json.as_deref(),
        artifacts.normalization_report_json.as_deref(),
        artifacts.provider_raw_dir.as_deref(),
        artifacts.provider_zip.as_deref(),
        artifacts.provider_summary_json.as_deref(),
        artifacts.translations_dir.as_deref(),
        artifacts.output_pdf.as_deref(),
        artifacts.previous_output_pdf.as_deref(),
        artifacts.cover_image_path.as_deref(),
        artifacts.thumbnail_image_path.as_deref(),
        artifacts.summary.as_deref(),
        artifacts.render_config_json.as_deref(),
        artifacts.events_jsonl.as_deref(),
    ];
    if let Some(diagnostics) = artifacts.ocr_provider_diagnostics.as_ref() {
        paths.extend([
            diagnostics.artifacts.layout_json.as_deref(),
            diagnostics.artifacts.provider_result_json.as_deref(),
            diagnostics.artifacts.provider_bundle_zip.as_deref(),
            diagnostics.artifacts.normalized_document_json.as_deref(),
            diagnostics.artifacts.normalization_report_json.as_deref(),
        ]);
    }
    paths
        .into_iter()
        .flatten()
        .filter(|raw| !raw.trim().is_empty())
        .collect()
}

fn prune_dir_except(
    job_root: &Path,
    dir: &Path,
    kept: &[PathBuf],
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
        if file_type.is_symlink() {
            continue;
        }
        if file_type.is_dir() {
            if has_symlink_component(job_root, &path) {
                continue;
            }
            if kept.iter().any(|keep| keep.starts_with(&path)) {
                prune_dir_except(job_root, &path, kept, pruned);
            } else {
                prune_tree_files(job_root, &path, pruned);
                match std::fs::remove_dir_all(&path) {
                    Ok(()) => {}
                    Err(error) if error.kind() == std::io::ErrorKind::NotFound => {}
                    Err(_) => pruned.failed += 1,
                }
            }
        } else if file_type.is_file() && !kept.iter().any(|keep| keep == &path) {
            remove_file(&path, pruned);
        }
    }
}

fn prune_tree_files(job_root: &Path, dir: &Path, pruned: &mut IntermediatesPruned) {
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
            prune_tree_files(job_root, &path, pruned);
        } else if file_type.is_file() {
            remove_file(&path, pruned);
        }
    }
}

fn remove_file(path: &Path, pruned: &mut IntermediatesPruned) -> bool {
    let Ok(metadata) = path.symlink_metadata() else {
        return false;
    };
    if !metadata.is_file() || metadata.file_type().is_symlink() {
        return false;
    }
    match std::fs::remove_file(path) {
        Ok(()) => {
            pruned.files += 1;
            pruned.bytes += metadata.len();
            true
        }
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => false,
        Err(_) => {
            pruned.failed += 1;
            false
        }
    }
}

#[cfg(test)]
mod tests {
    use std::collections::BTreeSet;
    use std::fs;
    use std::path::Path;

    use super::{job_dirs_referenced_by, prune_succeeded_job_intermediates};
    use crate::models::domain::{JobSnapshot, JobStatusKind};
    use crate::models::request::CreateJobInput;

    struct TestFs {
        root: std::path::PathBuf,
        data_root: std::path::PathBuf,
        job_root: std::path::PathBuf,
    }

    impl TestFs {
        fn new(name: &str) -> Self {
            let root = std::env::temp_dir().join(format!(
                "rust-api-intermediates-{name}-{}",
                fastrand::u64(..)
            ));
            let data_root = root.join("data");
            let job_root = data_root.join("jobs/job-1");
            fs::create_dir_all(&job_root).expect("create job root");
            Self {
                root,
                data_root,
                job_root,
            }
        }

        fn job(&self, status: JobStatusKind) -> JobSnapshot {
            let mut input = CreateJobInput::default();
            input.ocr.provider = "mineru".to_string();
            let mut job = JobSnapshot::new("job-1".to_string(), input, vec!["noop".to_string()]);
            job.status = status;
            job.artifacts.as_mut().expect("artifacts").provider_raw_dir =
                Some("jobs/job-1/ocr/unpacked".to_string());
            job.artifacts.as_mut().expect("artifacts").layout_json =
                Some("jobs/job-1/ocr/unpacked/layout.json".to_string());
            job
        }
    }

    impl Drop for TestFs {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.root);
        }
    }

    fn prepare_duplicates(fs: &TestFs) -> (std::path::PathBuf, std::path::PathBuf) {
        let raw = fs.job_root.join("ocr/unpacked");
        fs::create_dir_all(raw.join("images")).expect("create unpacked dir");
        fs::create_dir_all(fs.job_root.join("md/images")).expect("create published md dir");
        fs::write(raw.join("layout.json"), b"layout").expect("write layout");
        fs::write(raw.join("full.md"), b"duplicate markdown").expect("write raw markdown");
        fs::write(raw.join("images/p1.png"), b"duplicate image").expect("write raw image");
        fs::write(fs.job_root.join("md/full.md"), b"published markdown")
            .expect("write published markdown");
        fs::write(fs.job_root.join("md/images/p1.png"), b"published image")
            .expect("write published image");
        (raw.join("layout.json"), raw.join("full.md"))
    }

    #[test]
    fn succeeded_job_removes_only_duplicate_unpack_files() {
        let fs = TestFs::new("succeeded");
        let (layout, duplicate_markdown) = prepare_duplicates(&fs);
        let mut job = fs.job(JobStatusKind::Succeeded);
        let provider_zip = fs.job_root.join("ocr/mineru_bundle.zip");
        fs::write(&provider_zip, b"provider download").expect("write provider zip");
        job.artifacts.as_mut().expect("artifacts").provider_zip =
            Some("jobs/job-1/ocr/mineru_bundle.zip".to_string());

        let pruned = prune_succeeded_job_intermediates(
            &fs.data_root,
            &mut job,
            &BTreeSet::from(["job-1".to_string()]),
        );
        assert_eq!(pruned.files, 0, "busy directories are protected");

        let pruned = prune_succeeded_job_intermediates(&fs.data_root, &mut job, &BTreeSet::new());
        assert_eq!(pruned.files, 2);
        assert!(layout.exists(), "registered layout remains");
        assert!(provider_zip.exists(), "direct provider download remains");
        assert!(!duplicate_markdown.exists());
        assert!(fs.job_root.join("md/full.md").exists());
        assert!(fs.job_root.join("md/images/p1.png").exists());
    }

    #[test]
    fn succeeded_job_removes_stale_bundle_copy_and_previous_only_with_final_pdf() {
        let fs = TestFs::new("previous-and-bundle");
        let rendered = fs.job_root.join("rendered");
        fs::create_dir_all(&rendered).expect("rendered dir");
        let final_pdf = rendered.join("book.pdf");
        let previous_pdf = rendered.join("book.previous.pdf");
        let bundle_copy = rendered.join("job-1.zip");
        fs::write(&final_pdf, b"final PDF").expect("final pdf");
        fs::write(&previous_pdf, b"previous PDF").expect("previous pdf");
        fs::write(&bundle_copy, b"obsolete bundle copy").expect("bundle copy");
        let mut job = fs.job(JobStatusKind::Succeeded);
        let artifacts = job.artifacts.as_mut().expect("artifacts");
        artifacts.output_pdf = Some("jobs/job-1/rendered/book.pdf".to_string());
        artifacts.previous_output_pdf = Some("jobs/job-1/rendered/book.previous.pdf".to_string());

        let pruned = prune_succeeded_job_intermediates(&fs.data_root, &mut job, &BTreeSet::new());

        assert_eq!(pruned.files, 2);
        assert!(pruned.record_changed);
        assert!(final_pdf.exists(), "final delivered PDF is preserved");
        assert!(!previous_pdf.exists());
        assert!(!bundle_copy.exists());
        assert!(job
            .artifacts
            .as_ref()
            .is_some_and(|artifacts| artifacts.previous_output_pdf.is_none()));
    }

    #[test]
    fn previous_pdf_is_preserved_when_final_output_is_missing() {
        let fs = TestFs::new("previous-needed");
        let rendered = fs.job_root.join("rendered");
        fs::create_dir_all(&rendered).expect("rendered dir");
        let previous_pdf = rendered.join("book.previous.pdf");
        fs::write(&previous_pdf, b"recovery PDF").expect("previous pdf");
        let mut job = fs.job(JobStatusKind::Succeeded);
        job.artifacts
            .as_mut()
            .expect("artifacts")
            .previous_output_pdf = Some("jobs/job-1/rendered/book.previous.pdf".to_string());

        let pruned = prune_succeeded_job_intermediates(&fs.data_root, &mut job, &BTreeSet::new());

        assert_eq!(pruned.files, 0);
        assert!(previous_pdf.exists());
        assert!(job
            .artifacts
            .as_ref()
            .is_some_and(|artifacts| artifacts.previous_output_pdf.is_some()));
    }

    #[test]
    fn failed_queued_and_running_job_directories_are_untouched() {
        for status in [
            JobStatusKind::Failed,
            JobStatusKind::Queued,
            JobStatusKind::Running,
            JobStatusKind::Canceled,
        ] {
            let fs = TestFs::new(&format!("{status:?}").to_lowercase());
            let (_, duplicate_markdown) = prepare_duplicates(&fs);
            let mut job = fs.job(status);
            let pruned =
                prune_succeeded_job_intermediates(&fs.data_root, &mut job, &BTreeSet::new());
            assert_eq!(pruned.files, 0);
            assert!(duplicate_markdown.exists());
        }
    }

    #[test]
    fn symlink_targets_and_paths_outside_job_root_are_never_touched() {
        let fs = TestFs::new("symlink");
        let raw = fs.job_root.join("ocr/unpacked");
        fs::create_dir_all(&raw).expect("raw");
        fs::create_dir_all(fs.job_root.join("md")).expect("md");
        fs::write(fs.job_root.join("md/full.md"), b"published").expect("markdown");
        let outside = fs.root.join("outside.txt");
        fs::write(&outside, b"outside").expect("outside");
        #[cfg(unix)]
        std::os::unix::fs::symlink(&outside, raw.join("outside-link.txt")).expect("symlink");
        #[cfg(windows)]
        if std::os::windows::fs::symlink_file(&outside, raw.join("outside-link.txt")).is_err() {
            return;
        }
        let mut job = fs.job(JobStatusKind::Succeeded);

        let _ = prune_succeeded_job_intermediates(&fs.data_root, &mut job, &BTreeSet::new());

        assert_eq!(fs::read(&outside).expect("outside survives"), b"outside");
        assert!(Path::new(&raw.join("outside-link.txt")).exists());
    }

    #[test]
    fn active_job_references_protect_source_job_directory() {
        let fs = TestFs::new("references");
        let mut active = fs.job(JobStatusKind::Running);
        active.job_id = "active-job".to_string();
        active.request_payload.source.artifact_job_id = "source-job".to_string();
        let refs = job_dirs_referenced_by(&fs.data_root, &active);
        assert!(refs.contains("active-job"));
        assert!(refs.contains("source-job"));
    }

    #[test]
    fn cleanup_and_rerun_protection_are_atomically_mutually_exclusive_per_job() {
        use std::sync::atomic::{AtomicBool, Ordering};
        use std::sync::Arc;
        use std::time::Duration;

        let job_id = format!("job-mutex-{}", fastrand::u64(..));
        let other_job_id = format!("job-mutex-other-{}", fastrand::u64(..));

        // While cleanup holds exclusive lock on `job_id`, another job is unaffected,
        // a second cleanup on `job_id` returns None, and `protect_job_from_cleanup`
        // blocks until cleanup finishes.
        let cleanup_guard =
            super::try_lock_job_for_cleanup(&job_id).expect("acquire cleanup lock");
        assert!(super::try_lock_job_for_cleanup(&job_id).is_none());
        let other_cleanup =
            super::try_lock_job_for_cleanup(&other_job_id).expect("other job unaffected");
        drop(other_cleanup);

        let acquired_protection = Arc::new(AtomicBool::new(false));
        let flag = acquired_protection.clone();
        let jid = job_id.clone();
        let waiter = std::thread::spawn(move || {
            let _prot = super::protect_job_from_cleanup(&jid);
            flag.store(true, Ordering::SeqCst);
            assert!(super::is_job_protected_from_cleanup(&jid));
            assert!(super::try_lock_job_for_cleanup(&jid).is_none());
        });

        std::thread::sleep(Duration::from_millis(60));
        assert!(
            !acquired_protection.load(Ordering::SeqCst),
            "rerun/derivation protection must wait while cleanup is actively pruning this job"
        );
        drop(cleanup_guard);
        waiter.join().expect("waiter thread completes");
        assert!(acquired_protection.load(Ordering::SeqCst));
        assert!(!super::is_job_protected_from_cleanup(&job_id));
        assert!(super::try_lock_job_for_cleanup(&job_id).is_some());
    }
}
