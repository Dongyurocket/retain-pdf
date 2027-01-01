use std::time::{Duration, Instant};

use crate::db::Db;
use crate::error::AppError;
use crate::job_events::finalize_canceled_job_with_resources;
use crate::models::domain::{now_iso, JobSnapshot, JobStatusKind, WorkflowKind};
use crate::services::runtime_gateway::{
    is_runtime_process_alive, restore_runtime_process_creation_time, terminate_runtime_process,
};

use super::creation::context::ControlDeps;
use super::query::load_job_or_404;

pub async fn wait_for_terminal_job(
    db: &Db,
    job_id: &str,
    timeout_seconds: i64,
    wait_interval_ms: u64,
) -> Result<JobSnapshot, AppError> {
    let timeout_seconds = if timeout_seconds > 0 {
        timeout_seconds as u64
    } else {
        1800
    };
    let started = Instant::now();
    loop {
        let job = load_job_or_404(db, job_id)?;
        match job.status {
            JobStatusKind::Succeeded => return Ok(job),
            JobStatusKind::Failed => {
                let detail = job
                    .error
                    .clone()
                    .or(job.stage_detail.clone())
                    .unwrap_or_else(|| "job failed".to_string());
                return Err(AppError::internal(format!("job failed: {detail}")));
            }
            JobStatusKind::Canceled => {
                let detail = job
                    .stage_detail
                    .clone()
                    .unwrap_or_else(|| "job was canceled".to_string());
                return Err(AppError::conflict(detail));
            }
            JobStatusKind::Queued | JobStatusKind::Running => {}
        }
        if started.elapsed() >= Duration::from_secs(timeout_seconds) {
            return Err(AppError::conflict(format!(
                "job did not finish within timeout: {}s (job_id={job_id})",
                timeout_seconds
            )));
        }
        tokio::time::sleep(Duration::from_millis(wait_interval_ms)).await;
    }
}

pub(crate) async fn cancel_job(
    deps: &ControlDeps<'_>,
    job_id: &str,
    ocr_only: bool,
) -> Result<JobSnapshot, AppError> {
    let mut job = load_job_or_404(deps.db, job_id)?;
    if ocr_only && !matches!(job.workflow, WorkflowKind::Ocr) {
        return Err(AppError::not_found(format!("ocr job not found: {job_id}")));
    }
    if !matches!(job.status, JobStatusKind::Queued | JobStatusKind::Running) {
        return Err(AppError::conflict(format!(
            "job is not cancelable in status {:?}",
            job.status
        )));
    }
    deps.runtime.request_cancel(job_id).await;

    // The job may have raced to a terminal state between the status check
    // above and the cancel-registry insert (e.g. its runner already finished
    // and exited on its own). No runner will ever consume the cancel flag we
    // just inserted in that case, so clear it immediately instead of leaving
    // an orphaned entry in the in-memory registry.
    job = load_job_or_404(deps.db, job_id)?;
    if !matches!(job.status, JobStatusKind::Queued | JobStatusKind::Running) {
        deps.runtime.clear_cancel(job_id).await;
        return Ok(job);
    }

    let in_normalizing = matches!(job.stage.as_deref(), Some("normalizing"));
    let mut terminated_pid = None;
    if !in_normalizing {
        if let Some(pid) = job.pid {
            if let Some(created_at) = job.pid_created_at {
                restore_runtime_process_creation_time(pid, created_at);
            }
            terminate_runtime_process(pid, deps.job_runner).await?;
            if !is_runtime_process_alive(pid) {
                terminated_pid = Some(pid);
            }
        }
    }
    let pre_cancel_snapshot = job.clone();
    if ocr_only {
        if matches!(job.stage.as_deref(), Some("queued")) {
            job.stage = Some("canceled".to_string());
            job.stage_detail = Some("OCR 任务已取消".to_string());
            job.updated_at = now_iso();
            job.finished_at = Some(now_iso());
            if job.pid.is_none() || job.pid == terminated_pid {
                job.pid = None;
                job.pid_created_at = None;
            }
            job.replace_failure_info(None);
            job.sync_runtime_state();
            if let Some(existing_terminal) = deps.db.cancel_job_atomically(&mut job)? {
                deps.runtime.clear_cancel(job_id).await;
                return Ok(existing_terminal);
            }
            finalize_canceled_job_with_resources(
                deps.db,
                deps.data_root,
                deps.output_root,
                &pre_cancel_snapshot,
                &mut job,
            )?;
        }
        return Ok(job);
    }

    let child_ocr_ids = collect_child_ocr_job_ids(deps.db, &job, job_id);

    if in_normalizing {
        // Keep normalizing stage protection consistent with `ocr_only` and
        // `execution.rs`: cancel flag is set and any child OCR jobs are
        // canceled, while the normalizing worker is allowed controlled
        // completion instead of being killed mid-normalization.
        for child_id in child_ocr_ids {
            cancel_child_ocr_job_best_effort(deps, &child_id).await;
        }
        return Ok(job);
    }

    job.stage = Some("canceled".to_string());
    job.stage_detail = Some("任务已取消".to_string());
    job.updated_at = now_iso();
    job.finished_at = Some(now_iso());
    if job.pid.is_none() || job.pid == terminated_pid {
        job.pid = None;
        job.pid_created_at = None;
    }
    job.replace_failure_info(None);
    job.sync_runtime_state();
    if let Some(existing_terminal) = deps.db.cancel_job_atomically(&mut job)? {
        deps.runtime.clear_cancel(job_id).await;
        return Ok(existing_terminal);
    }
    finalize_canceled_job_with_resources(
        deps.db,
        deps.data_root,
        deps.output_root,
        &pre_cancel_snapshot,
        &mut job,
    )?;

    for child_id in child_ocr_ids {
        cancel_child_ocr_job_best_effort(deps, &child_id).await;
    }
    Ok(job)
}

fn non_empty_trimmed(value: Option<&str>) -> Option<&str> {
    value.map(str::trim).filter(|item| !item.is_empty())
}

fn is_owned_ocr_child(
    db: &Db,
    parent: &JobSnapshot,
    parent_doc_id: Option<&str>,
    candidate: &JobSnapshot,
    explicit_link: bool,
) -> bool {
    if !matches!(candidate.workflow, WorkflowKind::Ocr) {
        return false;
    }
    let parent_doc_id = non_empty_trimmed(parent_doc_id);
    let candidate_doc_id = db
        .get_document_id_for_job(&candidate.job_id)
        .ok()
        .flatten()
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty());
    if let (Some(p_doc), Some(c_doc)) = (parent_doc_id, candidate_doc_id.as_deref()) {
        if p_doc != c_doc {
            return false;
        }
    }
    if explicit_link {
        return true;
    }
    // Conventional `{parent_id}-ocr` fallback applies ONLY to workflows that
    // actually spawn OCR child jobs (never standalone OCR or Render jobs) and
    // requires a valid, non-empty shared document_id or upload_id.
    if !matches!(parent.workflow, WorkflowKind::Book | WorkflowKind::Translate) {
        return false;
    }
    let parent_upload_id = non_empty_trimmed(parent.upload_id.as_deref());
    let candidate_upload_id = non_empty_trimmed(candidate.upload_id.as_deref());
    match (parent_doc_id, candidate_doc_id.as_deref()) {
        (Some(p_doc), Some(c_doc)) => p_doc == c_doc,
        (Some(_), None) | (None, None) => {
            parent_upload_id.is_some() && parent_upload_id == candidate_upload_id
        }
        (None, Some(_)) => false,
    }
}

fn collect_child_ocr_job_ids(db: &Db, parent: &JobSnapshot, job_id: &str) -> Vec<String> {
    let mut ids = Vec::new();
    let parent_doc_id = db.get_document_id_for_job(job_id).ok().flatten();
    if let Some(ocr_job_id) = parent
        .artifacts
        .as_ref()
        .and_then(|artifacts| artifacts.ocr_job_id.as_deref())
        .map(str::trim)
        .filter(|value| !value.is_empty() && *value != job_id)
    {
        if let Ok(Some(candidate)) = db.get_job_optional(ocr_job_id) {
            if is_owned_ocr_child(db, parent, parent_doc_id.as_deref(), &candidate, true) {
                ids.push(ocr_job_id.to_string());
            }
        }
    }
    let conventional = format!("{job_id}-ocr");
    if conventional != job_id && !ids.iter().any(|existing| existing == &conventional) {
        if let Ok(Some(candidate)) = db.get_job_optional(&conventional) {
            if is_owned_ocr_child(db, parent, parent_doc_id.as_deref(), &candidate, false) {
                ids.push(conventional);
            }
        }
    }
    ids
}

async fn cancel_child_ocr_job_best_effort(deps: &ControlDeps<'_>, child_id: &str) {
    let Ok(initial_child) = deps.db.get_job(child_id) else {
        return;
    };
    if !matches!(
        initial_child.status,
        JobStatusKind::Queued | JobStatusKind::Running
    ) {
        return;
    }
    deps.runtime.request_cancel(child_id).await;
    let Ok(mut child) = deps.db.get_job(child_id) else {
        deps.runtime.clear_cancel(child_id).await;
        return;
    };
    if !matches!(child.status, JobStatusKind::Queued | JobStatusKind::Running) {
        deps.runtime.clear_cancel(child_id).await;
        return;
    }
    let child_pre_cancel = child.clone();
    let mut child_terminated_pid = None;
    if !matches!(child.stage.as_deref(), Some("normalizing")) {
        if let Some(pid) = child.pid {
            if let Some(created_at) = child.pid_created_at {
                restore_runtime_process_creation_time(pid, created_at);
            }
            if terminate_runtime_process(pid, deps.job_runner).await.is_ok()
                && !is_runtime_process_alive(pid)
            {
                child_terminated_pid = Some(pid);
            }
        }
    }
    child.stage = Some("canceled".to_string());
    child.stage_detail = Some("父任务已取消，OCR 子任务已取消".to_string());
    child.updated_at = now_iso();
    child.finished_at = Some(now_iso());
    if child.pid.is_none() || child.pid == child_terminated_pid {
        child.pid = None;
        child.pid_created_at = None;
    }
    child.replace_failure_info(None);
    child.sync_runtime_state();
    match deps.db.cancel_job_atomically(&mut child) {
        Ok(Some(_existing_terminal)) => {
            deps.runtime.clear_cancel(child_id).await;
        }
        Ok(None) => {
            let _ = finalize_canceled_job_with_resources(
                deps.db,
                deps.data_root,
                deps.output_root,
                &child_pre_cancel,
                &mut child,
            );
        }
        Err(_) => {
            deps.runtime.clear_cancel(child_id).await;
        }
    }
}

fn push_pid_target(targets: &mut Vec<(u32, Option<u64>)>, pid: u32, created_at: Option<u64>) {
    if let Some(existing) = targets.iter_mut().find(|(existing_pid, _)| *existing_pid == pid) {
        if existing.1.is_none() && created_at.is_some() {
            existing.1 = created_at;
        }
    } else {
        targets.push((pid, created_at));
    }
}

/// Cancels a `Queued`/`Running` job before force-deleting its owning document
/// and waits for its worker process tree (if any) to exit.
///
/// Important: never holds a SQLite write transaction or global mutex while
/// terminating or waiting on child processes. Preserves the pending-exit `pid`
/// and `pid_created_at` in SQLite across the cancel transaction and only clears
/// them conditionally by `execution_generation` AFTER confirming process exit.
/// On timeout or termination failure, the PID record remains persisted so any
/// subsequent normal or force delete continues to re-verify and block deletion
/// of a still-live worker.
pub(crate) async fn cancel_job_and_wait_for_exit(
    deps: &ControlDeps<'_>,
    job_id: &str,
) -> Result<(), AppError> {
    let Some(mut job) = deps.db.get_job_optional(job_id)? else {
        return Ok(());
    };
    let initial_pid = job.pid;
    let initial_pid_created_at = job.pid_created_at;
    let is_active = matches!(job.status, JobStatusKind::Queued | JobStatusKind::Running);
    if !is_active && initial_pid.is_none() {
        return Ok(());
    }

    deps.runtime.request_cancel(job_id).await;

    let mut pids_to_stop: Vec<(u32, Option<u64>)> = Vec::new();
    if let Some(pid) = initial_pid {
        push_pid_target(&mut pids_to_stop, pid, initial_pid_created_at);
    }

    let mut target_generation = job.execution_generation;
    if is_active {
        job.stage = Some("canceled".to_string());
        job.stage_detail = Some("文档强删已取消任务".to_string());
        job.updated_at = now_iso();
        job.finished_at = Some(now_iso());
        // Keep `job.pid` and `job.pid_created_at` intact during the cancel
        // transaction so a timeout/failure never loses process tracking.
        job.replace_failure_info(None);
        job.sync_runtime_state();
        if let Some((existing_terminal, db_pid, db_pid_created_at)) =
            deps.db.cancel_job_atomically_for_delete(&mut job)?
        {
            target_generation = existing_terminal
                .as_ref()
                .map(|existing| existing.execution_generation)
                .unwrap_or(job.execution_generation);
            if let Some(pid) = db_pid {
                push_pid_target(&mut pids_to_stop, pid, db_pid_created_at);
            }
        }
    }

    let grace_secs = deps.job_runner.worker_terminate_grace_secs.max(1);
    let poll_ms = deps.job_runner.worker_terminate_poll_ms.clamp(20, 500);
    for (pid, created_at) in pids_to_stop {
        if let Some(ts) = created_at {
            restore_runtime_process_creation_time(pid, ts);
        }
        if is_runtime_process_alive(pid) {
            terminate_runtime_process(pid, deps.job_runner).await?;
            let deadline = Instant::now() + Duration::from_secs(grace_secs);
            while Instant::now() < deadline && is_runtime_process_alive(pid) {
                tokio::time::sleep(Duration::from_millis(poll_ms)).await;
            }
            if is_runtime_process_alive(pid) {
                return Err(AppError::conflict_because_with(
                    "worker_termination_timeout",
                    format!(
                        "timed out waiting for worker process pid={pid} of job {job_id} to exit; aborting delete"
                    ),
                    serde_json::json!({ "job_id": job_id, "pid": pid }),
                ));
            }
        }
    }
    deps.db
        .clear_job_pid_for_generation(job_id, target_generation)?;
    Ok(())
}

pub(crate) async fn clear_cancel_request(deps: &ControlDeps<'_>, job_id: &str) {
    deps.runtime.clear_cancel(job_id).await;
}

#[cfg(test)]
mod tests {
    use std::collections::HashSet;

    use tokio::sync::RwLock;

    use crate::models::domain::{CreateJobInput, WorkflowKind};

    use super::*;

    fn test_db(test_name: &str) -> (Db, std::path::PathBuf) {
        let root = std::env::temp_dir().join(format!(
            "rust-api-control-{test_name}-{}",
            fastrand::u64(..)
        ));
        let data_root = root.join("data");
        std::fs::create_dir_all(&data_root).expect("create data root");
        let db = Db::new(data_root.join("db").join("jobs.db"), data_root.clone());
        (db, data_root)
    }

    fn seed_job(db: &Db, job_id: &str, status: JobStatusKind) {
        let mut input = CreateJobInput::default();
        input.workflow = WorkflowKind::Ocr;
        input.runtime.job_id = job_id.to_string();
        let mut job = JobSnapshot::new(job_id.to_string(), input, vec!["noop".to_string()]);
        job.status = status;
        db.save_job(&job).expect("seed job");
    }

    // Regression test for the cancel-registry leak: if the job races to a
    // terminal state (its runner finishes and exits on its own) between the
    // initial "is this job cancelable" check and the moment the cancel flag
    // is recorded, no runner is left alive to ever consume/clear that flag.
    // cancel_job must detect this and clear the entry itself instead of
    // leaving it to accumulate in the in-memory registry forever.
    #[tokio::test]
    async fn cancel_job_clears_registry_entry_when_job_finishes_during_the_race() {
        let job_id = "race-job";
        let (db, data_root) = test_db("cancel-race");
        seed_job(&db, job_id, JobStatusKind::Running);

        let output_root = data_root.join("jobs");
        let job_runner = crate::config::JobRunnerConfig::default();
        let canceled_jobs: RwLock<HashSet<String>> = RwLock::new(HashSet::new());

        let deps = ControlDeps::new(
            &db,
            &job_runner,
            &data_root,
            &output_root,
            &canceled_jobs,
        );

        // Hold the registry write lock so that cancel_job's
        // `deps.runtime.request_cancel(job_id).await` call is forced to
        // genuinely suspend right where the real race window is: after the
        // initial Queued/Running check has passed but before the cancel flag
        // is actually recorded.
        let guard = canceled_jobs.write().await;

        let cancel_fut = cancel_job(&deps, job_id, false);
        let racer_fut = async {
            // Simulate the job's runner completing and persisting a terminal
            // status while cancel_job is stuck waiting for the lock we hold.
            let mut finished = db.get_job(job_id).expect("load job");
            finished.status = JobStatusKind::Succeeded;
            finished.finished_at = Some(now_iso());
            db.save_job(&finished).expect("persist finished job");
            drop(guard);
        };

        let (result, _) = tokio::join!(cancel_fut, racer_fut);
        let job = result.expect("cancel_job should not error on a raced-to-terminal job");

        assert_eq!(
            job.status,
            JobStatusKind::Succeeded,
            "a job that already finished must not be clobbered back to Canceled"
        );
        assert!(
            !canceled_jobs.read().await.contains(job_id),
            "the cancel-registry entry must not leak once the job is known to be terminal"
        );
    }

    #[tokio::test]
    async fn cancel_job_emits_cancel_events_and_cascades_to_ocr_child_job() {
        let (db, data_root) = test_db("cancel-events-child");
        db.init().expect("init db");

        let mut parent_input = CreateJobInput::default();
        parent_input.workflow = WorkflowKind::Book;
        parent_input.source.upload_id = "up-shared-cancel".to_string();
        parent_input.runtime.job_id = "job-parent".to_string();
        let mut parent = JobSnapshot::new("job-parent".to_string(), parent_input, vec!["noop".to_string()]);
        parent.status = JobStatusKind::Running;
        parent.stage = Some("ocr_processing".to_string());
        db.save_job(&parent).expect("seed parent");

        let mut child_input = CreateJobInput::default();
        child_input.workflow = WorkflowKind::Ocr;
        child_input.source.upload_id = "up-shared-cancel".to_string();
        child_input.runtime.job_id = "job-parent-ocr".to_string();
        let mut child = JobSnapshot::new("job-parent-ocr".to_string(), child_input, vec!["noop".to_string()]);
        child.status = JobStatusKind::Running;
        child.stage = Some("ocr_processing".to_string());
        db.save_job(&child).expect("seed child");

        let output_root = data_root.join("jobs");
        let job_runner = crate::config::JobRunnerConfig::default();
        let canceled_jobs: RwLock<HashSet<String>> = RwLock::new(HashSet::new());
        let deps = ControlDeps::new(
            &db,
            &job_runner,
            &data_root,
            &output_root,
            &canceled_jobs,
        );

        let canceled = cancel_job(&deps, "job-parent", false)
            .await
            .expect("cancel parent job");
        assert_eq!(canceled.status, JobStatusKind::Canceled);

        // Parent cancel must emit status_changed + job_terminal events (not dropped!).
        let parent_events = db.list_job_events("job-parent", 50, 0).expect("parent events");
        assert!(
            parent_events
                .iter()
                .any(|ev| ev.event == "status_changed"
                    && ev.payload.as_ref().and_then(|p| p["to"].as_str()) == Some("canceled")),
            "parent cancel must emit status_changed -> canceled event: {parent_events:?}"
        );
        assert!(
            parent_events
                .iter()
                .any(|ev| ev.event == "job_terminal"
                    && ev.payload.as_ref().and_then(|p| p["status"].as_str()) == Some("canceled")),
            "parent cancel must emit job_terminal(canceled) event: {parent_events:?}"
        );

        // Child `{job_id}-ocr` must also be canceled in DB and emit its cancel events.
        let persisted_child = db.get_job("job-parent-ocr").expect("load child");
        assert_eq!(persisted_child.status, JobStatusKind::Canceled);
        let child_events = db
            .list_job_events("job-parent-ocr", 50, 0)
            .expect("child events");
        assert!(
            child_events
                .iter()
                .any(|ev| ev.event == "job_terminal"
                    && ev.payload.as_ref().and_then(|p| p["status"].as_str()) == Some("canceled")),
            "child cancel must emit job_terminal(canceled) event: {child_events:?}"
        );

        let _ = std::fs::remove_dir_all(data_root.parent().unwrap());
    }

    #[tokio::test]
    async fn normal_cancel_preserves_normalizing_stage_without_killing_worker() {
        let (db, data_root) = test_db("normal-cancel-normalizing");
        db.init().expect("init db");

        #[cfg(windows)]
        let mut child = std::process::Command::new("cmd")
            .args(["/C", "ping -n 20 127.0.0.1 >nul"])
            .spawn()
            .expect("spawn child");
        #[cfg(unix)]
        let mut child = std::process::Command::new("sleep")
            .arg("20")
            .spawn()
            .expect("spawn child");
        let pid = child.id();

        let mut input = CreateJobInput::default();
        input.workflow = WorkflowKind::Book;
        input.runtime.job_id = "job-norm-protect".to_string();
        let mut job = JobSnapshot::new(
            "job-norm-protect".to_string(),
            input,
            vec!["noop".to_string()],
        );
        job.status = JobStatusKind::Running;
        job.stage = Some("normalizing".to_string());
        job.pid = Some(pid);
        db.save_job(&job).expect("seed normalizing job");

        let output_root = data_root.join("jobs");
        let job_runner = crate::config::JobRunnerConfig::default();
        let canceled_jobs: RwLock<HashSet<String>> = RwLock::new(HashSet::new());
        let deps = ControlDeps::new(
            &db,
            &job_runner,
            &data_root,
            &output_root,
            &canceled_jobs,
        );

        let result = cancel_job(&deps, "job-norm-protect", false)
            .await
            .expect("normal cancel during normalizing");
        assert!(canceled_jobs.read().await.contains("job-norm-protect"));
        assert_eq!(result.status, JobStatusKind::Running);
        assert!(
            child.try_wait().expect("check child").is_none(),
            "normalizing worker must NOT be killed immediately on normal cancel"
        );

        let _ = child.kill();
        let _ = child.wait();
        let _ = std::fs::remove_dir_all(data_root.parent().unwrap());
    }

    #[tokio::test]
    async fn cancel_job_and_wait_for_exit_propagates_db_errors_instead_of_swallowing() {
        let root = std::env::temp_dir().join(format!(
            "rust-api-control-dberr-{}",
            fastrand::u64(..)
        ));
        let data_root = root.join("data");
        let broken_db = data_root.join("db/jobs.db");
        std::fs::create_dir_all(&broken_db).expect("create dir blocking sqlite path");
        let db = Db::new(broken_db, data_root.clone());

        let output_root = data_root.join("jobs");
        let job_runner = crate::config::JobRunnerConfig::default();
        let canceled_jobs: RwLock<HashSet<String>> = RwLock::new(HashSet::new());
        let deps = ControlDeps::new(
            &db,
            &job_runner,
            &data_root,
            &output_root,
            &canceled_jobs,
        );

        let err = cancel_job_and_wait_for_exit(&deps, "any-job")
            .await
            .expect_err("DB query failure must NOT be swallowed as Ok(())");
        assert!(matches!(err, AppError::Internal(_)));
        let _ = std::fs::remove_dir_all(&root);
    }

    #[tokio::test]
    async fn independent_url_ocr_jobs_do_not_cancel_each_other() {
        let (db, data_root) = test_db("independent-url-ocr");
        db.init().expect("init db");

        let mut ocr_a_input = CreateJobInput::default();
        ocr_a_input.workflow = WorkflowKind::Ocr;
        ocr_a_input.source.source_url = "https://example.com/a.pdf".to_string();
        ocr_a_input.runtime.job_id = "independent".to_string();
        let mut ocr_a = JobSnapshot::new(
            "independent".to_string(),
            ocr_a_input,
            vec!["noop".to_string()],
        );
        ocr_a.status = JobStatusKind::Queued;
        ocr_a.stage = Some("queued".to_string());
        db.save_job(&ocr_a).expect("seed independent ocr A");

        let mut ocr_b_input = CreateJobInput::default();
        ocr_b_input.workflow = WorkflowKind::Ocr;
        ocr_b_input.source.source_url = "https://example.com/b.pdf".to_string();
        ocr_b_input.runtime.job_id = "independent-ocr".to_string();
        let mut ocr_b = JobSnapshot::new(
            "independent-ocr".to_string(),
            ocr_b_input,
            vec!["noop".to_string()],
        );
        ocr_b.status = JobStatusKind::Queued;
        ocr_b.stage = Some("queued".to_string());
        db.save_job(&ocr_b).expect("seed independent ocr B");

        let output_root = data_root.join("jobs");
        let job_runner = crate::config::JobRunnerConfig::default();
        let canceled_jobs: RwLock<HashSet<String>> = RwLock::new(HashSet::new());
        let deps = ControlDeps::new(
            &db,
            &job_runner,
            &data_root,
            &output_root,
            &canceled_jobs,
        );

        let canceled = cancel_job(&deps, "independent", false)
            .await
            .expect("cancel independent");
        assert_eq!(canceled.status, JobStatusKind::Canceled);

        let sibling = db
            .get_job("independent-ocr")
            .expect("load independent-ocr");
        assert_eq!(
            sibling.status,
            JobStatusKind::Queued,
            "independent URL OCR job with '-ocr' suffix must NEVER be canceled as a child"
        );

        // Even a Book job with empty upload_id and no document_id must NOT match
        // an unrelated URL OCR job with empty upload_id via conventional naming.
        let mut book_input = CreateJobInput::default();
        book_input.workflow = WorkflowKind::Book;
        book_input.source.source_url = "https://example.com/book.pdf".to_string();
        book_input.runtime.job_id = "independent-book".to_string();
        let mut book = JobSnapshot::new(
            "independent-book".to_string(),
            book_input,
            vec!["noop".to_string()],
        );
        book.status = JobStatusKind::Queued;
        db.save_job(&book).expect("seed url book");

        let mut unlinked_ocr_input = CreateJobInput::default();
        unlinked_ocr_input.workflow = WorkflowKind::Ocr;
        unlinked_ocr_input.source.source_url = "https://example.com/other.pdf".to_string();
        let mut unlinked_ocr = JobSnapshot::new(
            "independent-book-ocr".to_string(),
            unlinked_ocr_input,
            vec!["noop".to_string()],
        );
        unlinked_ocr.status = JobStatusKind::Queued;
        db.save_job(&unlinked_ocr).expect("seed unlinked ocr");

        cancel_job(&deps, "independent-book", false)
            .await
            .expect("cancel url book");
        assert_eq!(
            db.get_job("independent-book-ocr").unwrap().status,
            JobStatusKind::Queued,
            "empty upload_id equality must NEVER link unrelated jobs as parent/child"
        );

        let _ = std::fs::remove_dir_all(data_root.parent().unwrap());
    }
}
