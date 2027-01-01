use std::collections::{HashMap, HashSet};
use std::sync::{Arc, Mutex, OnceLock, Weak};

use tokio::sync::{Notify, RwLock};

use crate::db::Db;
use crate::models::domain::{
    job_stage_detail, job_stage_str, now_iso, JobRuntimeState, JobStage, JobStatusKind,
};

use super::{clear_canceled_runtime_artifacts, clear_job_failure, sync_runtime_state};

fn cancel_notifiers() -> &'static Mutex<HashMap<String, Weak<Notify>>> {
    static NOTIFIERS: OnceLock<Mutex<HashMap<String, Weak<Notify>>>> = OnceLock::new();
    NOTIFIERS.get_or_init(|| Mutex::new(HashMap::new()))
}

pub(super) fn register_cancel_notifier(job_id: &str) -> Arc<Notify> {
    let mut map = cancel_notifiers()
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner());
    if map.len() >= 128 {
        map.retain(|_, weak| weak.strong_count() > 0);
    }
    if let Some(existing) = map.get(job_id).and_then(Weak::upgrade) {
        return existing;
    }
    let notify = Arc::new(Notify::new());
    map.insert(job_id.to_string(), Arc::downgrade(&notify));
    notify
}

fn notify_cancel_waiters(job_id: &str) {
    let notify = {
        let mut map = cancel_notifiers()
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        let found = map.get(job_id).and_then(Weak::upgrade);
        if found.is_none() {
            map.remove(job_id);
        }
        found
    };
    if let Some(notify) = notify {
        notify.notify_waiters();
    }
}

pub(crate) async fn request_cancel_with_registry(
    canceled_jobs: &RwLock<HashSet<String>>,
    job_id: &str,
) {
    {
        let mut canceled_jobs = canceled_jobs.write().await;
        canceled_jobs.insert(job_id.to_string());
    }
    notify_cancel_waiters(job_id);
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
/// for `job_id` and any related parent/extra job IDs. Treats a disappeared DB row as
/// canceled so workers cannot continue after a force-delete cleared the cancel registry.
pub(super) async fn is_job_canceled(
    db: &Db,
    canceled_jobs: &RwLock<HashSet<String>>,
    job_id: &str,
    extra_cancel_job_ids: &[String],
) -> bool {
    if is_cancel_requested_any(canceled_jobs, job_id, extra_cancel_job_ids).await {
        return true;
    }
    match db.get_job_optional(job_id) {
        Ok(None) => return true,
        Ok(Some(saved)) if saved.status == JobStatusKind::Canceled => return true,
        _ => {}
    }
    extra_cancel_job_ids.iter().any(|id| match db.get_job_optional(id) {
        Ok(None) => true,
        Ok(Some(saved)) => saved.status == JobStatusKind::Canceled,
        Err(_) => false,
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
    job.pid_created_at = None;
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
