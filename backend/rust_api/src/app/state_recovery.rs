use anyhow::Result;
use tracing::warn;

use crate::config::AppConfig;
use crate::db::Db;
use crate::job_events::{persist_job_with_resources, repair_trailing_jsonl};
use crate::job_runner::{
    restore_worker_creation_time, terminate_job_process_tree_blocking, worker_process_exists,
};
use crate::models::domain::{now_iso, JobFailureInfo, JobStatusKind};

/// Why a `Running`-status job found at startup is being reconciled.
///
/// The pid recorded for a `Running` job is only ever written by us right
/// before spawning that job's worker (and cleared once it finishes), and the
/// worker is placed in its own process group via `setpgid` at spawn time
/// (see `configure_child_process`), so terminating `-pid` only reaches the
/// process(es) that job itself spawned. There's still a theoretical
/// PID-reuse race (the recorded pid could have exited and been recycled by
/// an unrelated process before we get here), but the process-group scoping
/// keeps the blast radius of a false-positive kill limited to that reused
/// pid's own group rather than anything else on the system, and this only
/// runs once at startup against jobs the DB itself says were left running.
enum StaleReason {
    /// Job was left waiting in `Queued` when the server stopped.
    Queued,
    /// No pid was ever recorded for this job.
    NoPid,
    /// The recorded pid is no longer alive.
    Dead(u32),
    /// The recorded pid is still alive: the worker was orphaned by an
    /// unclean shutdown/restart and is left running detached, with nothing
    /// left to consume its stdout or ever mark the job finished.
    Orphaned(u32),
}

pub(super) fn reconcile_stale_running_jobs(config: &AppConfig, db: &Db) -> Result<usize> {
    match db.recover_stale_processing_idempotency_keys() {
        Ok((deleted, marked)) if deleted > 0 || marked > 0 => {
            warn!(
                "startup reconciliation recovered idempotency keys: deleted={deleted} unlinked, marked={marked} job-linked"
            );
        }
        Ok(_) => {}
        Err(error) => {
            warn!("startup failed to reconcile stale idempotency keys: {error:#}");
        }
    }
    let running_jobs = db.list_job_process_records_with_status(&JobStatusKind::Running)?;
    let queued_jobs = db.list_job_process_records_with_status(&JobStatusKind::Queued)?;
    let stale_jobs: Vec<_> = running_jobs
        .into_iter()
        .map(|record| (record, false))
        .chain(queued_jobs.into_iter().map(|record| (record, true)))
        .collect();
    let (reconciled, failed) = reconcile_each(stale_jobs, |(job_record, was_queued)| {
        if let (Some(pid), Some(created_at)) = (job_record.pid, job_record.pid_created_at) {
            restore_worker_creation_time(pid, created_at);
        }
        let reason = if *was_queued {
            StaleReason::Queued
        } else {
            match job_record.pid {
                Some(pid) if worker_process_exists(pid) => StaleReason::Orphaned(pid),
                Some(pid) => StaleReason::Dead(pid),
                None => StaleReason::NoPid,
            }
        };

        let mut terminated_orphaned = false;
        let mut termination_error: Option<String> = None;
        if let StaleReason::Orphaned(pid) = reason {
            warn!(
                "startup found live orphaned worker process pid={pid} for job {} still running; attempting verified termination before recovering job state",
                job_record.job_id
            );
            match terminate_job_process_tree_blocking(
                pid,
                config.job_runner.worker_terminate_grace_secs,
                config.job_runner.worker_terminate_poll_ms,
            ) {
                Ok(()) => {
                    terminated_orphaned = true;
                }
                Err(error) => {
                    warn!(
                        "failed to terminate orphaned worker process pid={pid} for job {}: {error:#}",
                        job_record.job_id
                    );
                    termination_error = Some(format!("{error:#}"));
                }
            }
        }

        let (detail, failure_category, failure_code, stage_detail, summary) = match reason {
            StaleReason::Queued => (
                "后端启动时发现遗留 queued 任务，原排队执行器已不在运行".to_string(),
                "worker_process_missing",
                "worker_process_missing",
                "startup stale queued job recovered",
                "后端启动时回收了遗留 queued 任务",
            ),
            StaleReason::Orphaned(pid) if terminated_orphaned => (
                format!(
                    "后端启动时发现遗留 running 任务，worker 进程 {pid} 仍在运行（孤儿进程），已终止该进程"
                ),
                "worker_orphaned_after_restart",
                "worker_orphaned_after_restart",
                "startup stale running job recovered",
                "后端启动时回收了遗留 running 任务",
            ),
            StaleReason::Orphaned(pid) => (
                format!(
                    "后端启动时发现遗留 running 任务，进程 {pid} 仍在运行，但无法确认归属或终止失败（未自动终止）：{}",
                    termination_error.as_deref().unwrap_or("unknown error")
                ),
                "worker_orphaned_unterminated",
                "worker_orphaned_unterminated",
                "startup stale running job recovered (worker not terminated)",
                "后端启动时回收了遗留 running 任务（未自动终止进程）",
            ),
            StaleReason::Dead(pid) => (
                format!("后端启动时发现遗留 running 任务，但 worker 进程 {pid} 已不存在"),
                "worker_process_missing",
                "worker_process_missing",
                "startup stale running job recovered",
                "后端启动时回收了遗留 running 任务",
            ),
            StaleReason::NoPid => (
                "后端启动时发现遗留 running 任务，但未记录 worker pid".to_string(),
                "worker_process_missing",
                "worker_process_missing",
                "startup stale running job recovered",
                "后端启动时回收了遗留 running 任务",
            ),
        };
        let keep_verified_pid =
            matches!(reason, StaleReason::Orphaned(_)) && !terminated_orphaned && job_record.pid_created_at.is_some();
        let timestamp = now_iso();
        match db.get_job(&job_record.job_id) {
            Ok(mut job) => {
                job.append_log(&format!("ERROR: {detail}"));
                job.status = JobStatusKind::Failed;
                job.stage = Some("failed".to_string());
                job.stage_detail = Some(stage_detail.to_string());
                job.error = Some(detail.clone());
                job.updated_at = timestamp.clone();
                job.finished_at = Some(timestamp.clone());
                if !keep_verified_pid {
                    job.pid = None;
                    job.pid_created_at = None;
                }
                job.sync_runtime_state();
                job.replace_failure_info(Some(JobFailureInfo {
                    stage: "startup_recovery".to_string(),
                    category: failure_category.to_string(),
                    code: None,
                    failed_stage: Some("startup_recovery".to_string()),
                    failure_code: Some(failure_code.to_string()),
                    failure_category: Some("internal".to_string()),
                    provider_stage: None,
                    provider_code: None,
                    summary: summary.to_string(),
                    root_cause: Some(detail.clone()),
                    retryable: true,
                    upstream_host: None,
                    provider: None,
                    suggestion: Some(
                        "该任务对应的 worker 已不在运行；请重新提交或手动重试".to_string(),
                    ),
                    last_log_line: Some(detail.clone()),
                    raw_excerpt: Some(detail.clone()),
                    raw_error_excerpt: Some(detail.clone()),
                    raw_diagnostic: None,
                    ai_diagnostic: None,
                }));
                let events_jsonl_path = config
                    .output_root
                    .join(&job.job_id)
                    .join("logs")
                    .join("events.jsonl");
                if let Err(error) = repair_trailing_jsonl(&events_jsonl_path) {
                    warn!(
                        job_id = %job.job_id,
                        path = %events_jsonl_path.display(),
                        error = %error,
                        "startup failed to repair trailing events.jsonl for stale job"
                    );
                }
                persist_job_with_resources(db, &config.data_root, &config.output_root, &job)?;
            }
            Err(error) => {
                warn!(
                    "startup reconciliation fell back to raw DB recovery for {}: {}",
                    job_record.job_id, error
                );
                db.recover_stale_running_job(&job_record.job_id, &detail, &timestamp)?;
            }
        }
        warn!(
            "recovered stale running job during startup: {}",
            job_record.job_id
        );
        Ok(())
    });
    if reconciled > 0 {
        warn!("startup reconciliation recovered {reconciled} stale running job(s)");
    }
    if failed > 0 {
        warn!("startup reconciliation failed for {failed} stale running job(s)");
    }
    Ok(reconciled)
}

fn reconcile_each<T>(
    records: impl IntoIterator<Item = T>,
    mut reconcile: impl FnMut(&T) -> Result<()>,
) -> (usize, usize)
where
    T: std::fmt::Debug,
{
    let (mut succeeded, mut failed) = (0, 0);
    for record in records {
        match reconcile(&record) {
            Ok(()) => succeeded += 1,
            Err(error) => {
                failed += 1;
                warn!(record = ?record, error = %error, "startup failed to reconcile stale job, continuing with remaining jobs");
            }
        }
    }
    (succeeded, failed)
}

#[cfg(test)]
mod tests {
    #[test]
    fn per_job_reconciliation_errors_do_not_stop_later_jobs() {
        let jobs = ["broken", "healthy"];
        let mut attempted = Vec::new();
        let (recovered, failed) = super::reconcile_each(jobs, |job| {
            attempted.push(*job);
            if *job == "broken" {
                Err(anyhow::anyhow!("bad record"))
            } else {
                Ok(())
            }
        });
        assert_eq!(attempted, ["broken", "healthy"]);
        assert_eq!((recovered, failed), (1, 1));
    }
}
