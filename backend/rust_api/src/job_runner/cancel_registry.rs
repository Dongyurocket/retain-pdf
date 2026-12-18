use std::collections::HashSet;

use tokio::sync::RwLock;

use crate::db::Db;
use crate::models::domain::{
    job_stage_detail, job_stage_str, now_iso, JobRuntimeState, JobStage, JobStatusKind,
};

use super::{clear_canceled_runtime_artifacts, clear_job_failure, sync_runtime_state};

pub(crate) async fn request_cancel_with_registry(
    canceled_jobs: &RwLock<HashSet<String>>,
    job_id: &str,
) {
    let mut canceled_jobs = canceled_jobs.write().await;
    canceled_jobs.insert(job_id.to_string());
}

pub(crate) async fn clear_cancel_request_with_registry(
    canceled_jobs: &RwLock<HashSet<String>>,
    job_id: &str,
) {
    let mut canceled_jobs = canceled_jobs.write().await;
    canceled_jobs.remove(job_id);
}

pub(super) async fn is_cancel_requested_with_registry(
    canceled_jobs: &RwLock<HashSet<String>>,
    job_id: &str,
) -> bool {
    let canceled_jobs = canceled_jobs.read().await;
    canceled_jobs.contains(job_id)
}

pub(super) async fn is_cancel_requested_any(
    canceled_jobs: &RwLock<HashSet<String>>,
    job_id: &str,
    extra_cancel_job_ids: &[String],
) -> bool {
    if is_cancel_requested_with_registry(canceled_jobs, job_id).await {
        return true;
    }
    let canceled_jobs = canceled_jobs.read().await;
    extra_cancel_job_ids
        .iter()
        .any(|value| canceled_jobs.contains(value))
}

/// Unified cancel check across both the in-memory cancel registry and persisted DB status
/// for `job_id` and any related parent/extra job IDs.
pub(super) async fn is_job_canceled(
    db: &Db,
    canceled_jobs: &RwLock<HashSet<String>>,
    job_id: &str,
    extra_cancel_job_ids: &[String],
) -> bool {
    if is_cancel_requested_any(canceled_jobs, job_id, extra_cancel_job_ids).await {
        return true;
    }
    if db
        .get_job(job_id)
        .ok()
        .is_some_and(|saved| saved.status == JobStatusKind::Canceled)
    {
        return true;
    }
    extra_cancel_job_ids.iter().any(|id| {
        db.get_job(id)
            .ok()
            .is_some_and(|saved| saved.status == JobStatusKind::Canceled)
    })
}

/// Unified terminal `Canceled` transition for runner flows: sets terminal fields,
/// clears `pid` and failure metadata, optionally clears canceled runtime artifacts,
/// and syncs runtime state.
pub(super) fn mark_job_canceled(
    job: &mut JobRuntimeState,
    stage_detail: Option<&str>,
    clear_artifacts: bool,
    timestamp: Option<String>,
) {
    let now = timestamp.unwrap_or_else(now_iso);
    job.status = JobStatusKind::Canceled;
    job.stage = Some(job_stage_str(JobStage::Canceled).to_string());
    job.stage_detail =
        Some(stage_detail.unwrap_or_else(|| job_stage_detail(JobStage::Canceled)).to_string());
    job.pid = None;
    job.updated_at = now.clone();
    if job.finished_at.is_none() {
        job.finished_at = Some(now);
    }
    if clear_artifacts {
        clear_canceled_runtime_artifacts(job);
    }
    clear_job_failure(job);
    sync_runtime_state(job);
}
