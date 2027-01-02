use std::collections::HashSet;
use std::future::Future;
use std::io::BufReader;
use std::path::Path;
use std::process::ExitStatus;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Instant, SystemTime};

use anyhow::{Context, Result};
use tokio::sync::{Notify, RwLock};
use tokio::time::{timeout, Duration};

use crate::config::WorkerProcessRuntimeConfig;
use crate::models::domain::{JobRuntimeState, JobSnapshot, PageSelection, WorkflowKind};
use crate::storage_paths::{
    resolve_normalized_document, resolve_source_pdf, resolve_translation_manifest,
};

use super::super::cancel_registry::{is_cancel_requested_any, register_cancel_notifier};
use super::super::process_contract::WorkerContract;
use super::super::{terminate_job_process_tree, JobPersistDeps};
use super::io_support::{read_stdout, read_stream, should_continue_after_cancel};
use super::timeout_support::{
    effective_worker_timeout_secs, persist_timeout_failure, WorkerTimeoutStage,
};

pub(super) struct CompletedProcess {
    pub(super) status: ExitStatus,
    pub(super) started: Instant,
    pub(super) started_wall_time: SystemTime,
    pub(super) stdout_text: String,
    pub(super) stderr_text: String,
    pub(super) latest_job: JobRuntimeState,
}

pub(super) enum ProcessExecution {
    Completed(CompletedProcess),
    TimedOut(JobRuntimeState),
}

async fn wait_for_cancel_signal(
    canceled_jobs: &Arc<RwLock<HashSet<String>>>,
    job_id: &str,
    extra_cancel_job_ids: &[String],
    notifiers: &[Arc<Notify>],
) {
    loop {
        // Register `notified()` futures BEFORE checking the registry so no
        // cancel wakeup occurring in the gap can be lost.
        let mut futures = notifiers
            .iter()
            .map(|notify| Box::pin(notify.notified()))
            .collect::<Vec<_>>();
        if is_cancel_requested_any(canceled_jobs, job_id, extra_cancel_job_ids).await {
            return;
        }
        if futures.is_empty() {
            tokio::time::sleep(Duration::from_millis(200)).await;
            continue;
        }
        std::future::poll_fn(|cx| {
            for fut in &mut futures {
                if fut.as_mut().poll(cx).is_ready() {
                    return std::task::Poll::Ready(());
                }
            }
            std::task::Poll::Pending
        })
        .await;
    }
}

fn worker_timeout_stage(job: &JobRuntimeState) -> WorkerTimeoutStage {
    match WorkerContract::from_command(&job.command) {
        WorkerContract::Normalize => WorkerTimeoutStage::NormalizeOcr,
        WorkerContract::Provider => WorkerTimeoutStage::LocalCommandOcr,
        WorkerContract::Render => WorkerTimeoutStage::Render,
        WorkerContract::Translate => WorkerTimeoutStage::BookOrTranslate,
        WorkerContract::Unknown => match job.workflow {
            WorkflowKind::Ocr if job.stage.as_deref() == Some("normalizing") => {
                WorkerTimeoutStage::NormalizeOcr
            }
            WorkflowKind::Ocr => WorkerTimeoutStage::LocalCommandOcr,
            WorkflowKind::Render => WorkerTimeoutStage::Render,
            WorkflowKind::Book | WorkflowKind::Translate => WorkerTimeoutStage::BookOrTranslate,
        },
    }
}

// Skip page contents so large normalized documents never become a second JSON tree.
#[derive(serde::Deserialize)]
struct ArtifactPages {
    pages: Option<Vec<serde::de::IgnoredAny>>,
    page_count: Option<u32>,
}

fn read_page_metadata<T: serde::de::DeserializeOwned>(path: &Path) -> Option<T> {
    let file = std::fs::File::open(path).ok()?;
    serde_json::from_reader(BufReader::new(file)).ok()
}

fn nonempty_page_count(pages: Vec<serde::de::IgnoredAny>) -> Option<u32> {
    u32::try_from(pages.len()).ok().filter(|&count| count > 0)
}

fn source_page_count(job: &JobSnapshot, root: &Path) -> Option<u32> {
    let pdf = resolve_source_pdf(job, root)?;
    [
        pdf.with_extension("source-pages.json"),
        pdf.with_file_name("source-pages.json"),
    ]
    .into_iter()
    .find_map(|path| read_page_metadata(&path).and_then(nonempty_page_count))
}

fn artifact_page_count(job: &JobSnapshot, root: &Path) -> Option<u32> {
    resolve_normalized_document(job, root)
        .and_then(|path| read_page_metadata::<ArtifactPages>(&path))
        .and_then(|doc| {
            doc.pages
                .and_then(nonempty_page_count)
                .or(doc.page_count.filter(|&n| n > 0))
        })
        .or_else(|| {
            let path = resolve_translation_manifest(job, root)?;
            read_page_metadata::<ArtifactPages>(&path)?
                .pages
                .and_then(nonempty_page_count)
        })
}

fn effective_page_count(persist: &JobPersistDeps, job: &JobSnapshot) -> Option<u32> {
    let request = &job.request_payload;
    let root = &persist.data_root;
    if let Some(pages) = source_page_count(job, root) {
        return Some(pages);
    }
    let artifact_id = request.source.artifact_job_id.trim();
    let source = (!artifact_id.is_empty())
        .then(|| persist.db.get_job(artifact_id).ok())
        .flatten();
    if let Some(pages) = source
        .as_ref()
        .and_then(|source| source_page_count(source, root))
    {
        return Some(pages);
    }
    let upload_id = job
        .upload_id
        .as_deref()
        .filter(|id| !id.trim().is_empty())
        .unwrap_or(&request.source.upload_id)
        .trim();
    let upload_pages = (!upload_id.is_empty())
        .then(|| {
            persist
                .db
                .get_upload(upload_id)
                .ok()
                .map(|upload| upload.page_count)
        })
        .flatten();
    if let Some(total) = upload_pages {
        for spec in [&request.original_page_ranges, &request.ocr.page_ranges] {
            if !spec.trim().is_empty() {
                if let Ok(selection) = PageSelection::parse(spec, total) {
                    return Some(selection.effective_page_count());
                }
            }
        }
    }
    artifact_page_count(job, root)
        .or_else(|| {
            source
                .as_ref()
                .and_then(|source| artifact_page_count(source, root))
        })
        .or(upload_pages)
}

pub(super) async fn collect_process_execution(
    persist: &JobPersistDeps,
    canceled_jobs: &Arc<RwLock<HashSet<String>>>,
    worker_runtime: &WorkerProcessRuntimeConfig<'_>,
    child: &mut tokio::process::Child,
    job: JobRuntimeState,
    extra_cancel_job_ids: &[String],
) -> Result<ProcessExecution> {
    let stdout = child.stdout.take().context("missing stdout pipe")?;
    let stderr = child.stderr.take().context("missing stderr pipe")?;
    let child_pid = job.pid.or_else(|| child.id());
    let job_id = job.job_id.clone();
    let in_normalizing_stage = Arc::new(AtomicBool::new(should_continue_after_cancel(&job)));
    let mut notifiers = Vec::with_capacity(1 + extra_cancel_job_ids.len());
    notifiers.push(register_cancel_notifier(&job_id));
    for extra_id in extra_cancel_job_ids {
        notifiers.push(register_cancel_notifier(extra_id));
    }

    let page_count = {
        let persist = persist.clone();
        let snapshot = job.snapshot();
        tokio::task::spawn_blocking(move || effective_page_count(&persist, &snapshot))
            .await
            .context("failed to resolve worker page count")?
    };
    let timeout_secs = effective_worker_timeout_secs(
        job.request_payload.runtime.timeout_seconds,
        job.request_payload.translation.timeout_seconds,
        worker_timeout_stage(&job),
        page_count,
    );
    let mut stdout_handle = tokio::spawn(read_stdout(
        persist.clone(),
        canceled_jobs.clone(),
        job,
        stdout,
        extra_cancel_job_ids.to_vec(),
        in_normalizing_stage.clone(),
    ));
    let mut stderr_handle = tokio::spawn(read_stream(stderr));
    let started = Instant::now();
    let started_wall_time = SystemTime::now();

    let result = async {
        let deadline = (timeout_secs > 0)
            .then(|| tokio::time::Instant::now() + Duration::from_secs(timeout_secs as u64));
        let mut cancel_watch_active = true;

        let status = loop {
            let sleep_fut = async {
                match deadline {
                    Some(until) => tokio::time::sleep_until(until).await,
                    None => std::future::pending::<()>().await,
                }
            };
            tokio::select! {
                biased;
                wait_result = child.wait() => {
                    break wait_result?;
                }
                () = wait_for_cancel_signal(canceled_jobs, &job_id, extra_cancel_job_ids, &notifiers), if cancel_watch_active => {
                    if in_normalizing_stage.load(Ordering::Acquire) {
                        // Preserve io_support.rs controlled completion semantics
                        // for the `normalizing` stage: do not kill the worker;
                        // let it finish (still bounded by the stage timeout).
                        tracing::info!(
                            "cancel requested for {} during normalizing stage; allowing controlled completion",
                            job_id
                        );
                        cancel_watch_active = false;
                        continue;
                    }
                    if let Some(pid) = child_pid {
                        let _ = terminate_job_process_tree(
                            pid,
                            worker_runtime.worker_terminate_grace_secs,
                            worker_runtime.worker_terminate_poll_ms,
                        )
                        .await;
                    }
                    let _ = child.start_kill();
                    match timeout(Duration::from_secs(5), child.wait()).await {
                        Ok(Ok(exit_status)) => break exit_status,
                        Ok(Err(error)) => return Err(error.into()),
                        Err(_) => {
                            anyhow::bail!("timed out waiting to reap canceled worker process")
                        }
                    }
                }
                () = sleep_fut => {
                    if let Some(pid) = child_pid {
                        let _ = terminate_job_process_tree(
                            pid,
                            worker_runtime.worker_terminate_grace_secs,
                            worker_runtime.worker_terminate_poll_ms,
                        )
                        .await;
                    }
                    let _ = child.start_kill();
                    match timeout(Duration::from_secs(5), child.wait()).await {
                        Ok(Ok(_)) => {}
                        Ok(Err(error)) => {
                            tracing::warn!("failed to reap timed-out worker process: {error:#}")
                        }
                        Err(_) => tracing::warn!(
                            "timed out waiting to reap worker process after termination; it may remain a zombie until the server exits"
                        ),
                    }
                    let (stdout_text, stdout_job) = timeout(Duration::from_secs(5), &mut stdout_handle)
                        .await
                        .context("worker stdout did not close after exit")???;
                    let stderr_text = timeout(Duration::from_secs(5), &mut stderr_handle)
                        .await
                        .context("worker stderr did not close after exit")???;
                    return Ok(ProcessExecution::TimedOut(persist_timeout_failure(
                        persist,
                        worker_runtime.project_root,
                        stdout_job,
                        started,
                        stdout_text,
                        stderr_text,
                        timeout_secs,
                    )?));
                }
            }
        };

        let (stdout_text, latest_job) = timeout(Duration::from_secs(5), &mut stdout_handle)
            .await
            .context("worker stdout did not close after exit")???;
        let stderr_text = timeout(Duration::from_secs(5), &mut stderr_handle)
            .await
            .context("worker stderr did not close after exit")???;
        Ok(ProcessExecution::Completed(CompletedProcess {
            status,
            started,
            started_wall_time,
            stdout_text,
            stderr_text,
            latest_job,
        }))
    }
    .await;
    // No detached reader may overwrite the terminal state after this returns.
    if !stdout_handle.is_finished() {
        stdout_handle.abort();
        let _ = stdout_handle.await;
    }
    if !stderr_handle.is_finished() {
        stderr_handle.abort();
        let _ = stderr_handle.await;
    }
    result
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::db::Db;
    use crate::models::domain::{now_iso, JobArtifacts, UploadRecord};
    use crate::models::request::CreateJobInput;
    use serde_json::json;

    struct Fixture {
        persist: JobPersistDeps,
        job: JobSnapshot,
    }

    impl Fixture {
        fn new() -> Self {
            let root =
                std::env::temp_dir().join(format!("retainpdf-timeout-count-{}", fastrand::u64(..)));
            std::fs::create_dir_all(&root).unwrap();
            let db = Arc::new(Db::new(root.join("jobs.db"), root.clone()));
            db.init().unwrap();
            db.save_upload(&UploadRecord {
                upload_id: "upload".into(),
                filename: "test.pdf".into(),
                stored_path: root.join("upload.pdf").to_string_lossy().into(),
                page_count: 1169,
                bytes: 123,
                uploaded_at: now_iso(),
                developer_mode: false,
                content_hash: String::new(),
            })
            .unwrap();
            let persist = JobPersistDeps::new(db, root.clone(), root.join("jobs"));
            let mut request = CreateJobInput::default();
            request.source.upload_id = "upload".into();
            let mut job = JobSnapshot::new("job".into(), request, vec![]);
            job.artifacts = Some(JobArtifacts {
                source_pdf: Some("source.pdf".into()),
                normalized_document_json: Some("document.v1.json".into()),
                translations_dir: Some("translated".into()),
                ..Default::default()
            });
            Self { persist, job }
        }
        fn write(&self, name: &str, value: serde_json::Value) {
            let path = self.persist.data_root.join(name);
            std::fs::create_dir_all(path.parent().unwrap()).unwrap();
            std::fs::write(path, serde_json::to_vec(&value).unwrap()).unwrap();
        }
        fn count(&self) -> Option<u32> {
            effective_page_count(&self.persist, &self.job)
        }
    }
    impl Drop for Fixture {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.persist.data_root);
        }
    }

    #[test]
    fn command_distinguishes_normalization_from_command_ocr_and_render() {
        use WorkerTimeoutStage::*;
        let f = Fixture::new();
        let mut job = f.job.clone().into_runtime();
        job.workflow = WorkflowKind::Ocr;
        job.stage = Some("normalizing".into());
        for (entry, stage) in [
            ("run_normalize_ocr.py", NormalizeOcr),
            ("retainpdf-run-normalize-ocr", NormalizeOcr),
            ("run_provider_ocr.py", LocalCommandOcr),
            ("retainpdf-run-provider-ocr.exe", LocalCommandOcr),
            ("run_translate_only.py", BookOrTranslate),
            ("run_render_only.py", Render),
        ] {
            job.command = vec![
                "python".into(),
                entry.into(),
                "--spec".into(),
                "ignored".into(),
            ];
            assert_eq!(worker_timeout_stage(&job), stage);
        }
        job.command = vec!["custom-provider".into()];
        job.stage = Some("ocr_running".into());
        assert_eq!(worker_timeout_stage(&job), LocalCommandOcr);
        job.stage = Some("normalizing".into());
        assert_eq!(worker_timeout_stage(&job), NormalizeOcr);
        for (workflow, expected) in [
            (WorkflowKind::Book, BookOrTranslate),
            (WorkflowKind::Translate, BookOrTranslate),
            (WorkflowKind::Render, Render),
        ] {
            job.workflow = workflow;
            assert_eq!(worker_timeout_stage(&job), expected);
        }
    }

    #[test]
    fn page_count_prioritizes_sidecars_and_original_selection_over_artifacts() {
        let mut f = Fixture::new();
        assert_eq!(f.count(), Some(1169));
        f.write("document.v1.json", json!({"pages": [{}, {}, {}]}));
        assert_eq!(f.count(), Some(3));
        f.job.request_payload.original_page_ranges = "501-1000".into();
        f.job.request_payload.ocr.page_ranges = "all".into();
        assert_eq!(f.count(), Some(500));
        f.write("source.source-pages.json", json!([501, 502]));
        assert_eq!(f.count(), Some(2));
        f.write("source.source-pages.json", json!({"invalid": true}));
        f.write("source-pages.json", json!([501]));
        assert_eq!(f.count(), Some(1));
        f.write("source-pages.json", json!([]));
        assert_eq!(f.count(), Some(500));
        f.job.request_payload.original_page_ranges = "invalid".into();
        f.job.request_payload.ocr.page_ranges = "1000-1169".into();
        assert_eq!(f.count(), Some(170));
    }

    #[test]
    fn page_count_reads_normalized_counts_manifest_and_artifact_jobs_without_uploads() {
        let mut f = Fixture::new();
        f.job.upload_id = Some("  ".into());
        assert_eq!(f.count(), Some(1169));
        f.job.request_payload.source.upload_id.clear();
        assert_eq!(f.count(), None);
        f.write(
            "document.v1.json",
            json!({"page_count": 1169, "large_content": {"pages": [1,2]}}),
        );
        assert_eq!(f.count(), Some(1169));
        f.write("document.v1.json", json!({"pages": [], "page_count": 0}));
        f.write(
            "translated/translation-manifest.json",
            json!({"pages": [{}, {}]}),
        );
        assert_eq!(f.count(), Some(2));
        let mut source = f.job.clone();
        source.job_id = "artifact".into();
        f.persist.db.save_job(&source).unwrap();
        f.job.artifacts = None;
        f.job.request_payload.source.artifact_job_id = "artifact".into();
        assert_eq!(f.count(), Some(2));
        f.write("source.source-pages.json", json!([2, 3, 4]));
        assert_eq!(f.count(), Some(3));
    }
}
