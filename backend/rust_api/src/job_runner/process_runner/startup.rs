use anyhow::Result;
use std::collections::HashSet;
use std::sync::Arc;
use tokio::sync::RwLock;
use tracing::info;

use crate::job_events::persist_runtime_job_with_resources_guarded;
use crate::models::domain::{
    job_stage_detail, job_stage_str, now_iso, JobRuntimeState, JobStage, JobStatusKind,
};

use super::super::cancel_registry::{
    is_cancel_requested_any, is_job_canceled, mark_job_canceled,
};
use super::super::{
    sync_runtime_state,
    worker_process::{spawn_worker_process, WorkerChild},
    JobPersistDeps,
};
use crate::config::WorkerProcessRuntimeConfig;

pub(super) enum SpawnOutcome {
    Started(JobRuntimeState, WorkerChild),
    Canceled(JobRuntimeState),
}

fn prepare_job_for_spawn(job: &mut JobRuntimeState) {
    job.status = JobStatusKind::Running;
    if job.started_at.is_none() {
        job.started_at = Some(now_iso());
    }
    if job.stage.is_none() || matches!(job.stage.as_deref(), Some("queued")) {
        job.stage = Some(job_stage_str(JobStage::Running).to_string());
        job.stage_detail = Some(job_stage_detail(JobStage::Running).to_string());
    }
    job.updated_at = now_iso();
    sync_runtime_state(job);
}

pub(super) async fn spawn_started_process(
    persist: &JobPersistDeps,
    canceled_jobs: &Arc<RwLock<HashSet<String>>>,
    worker_runtime: &WorkerProcessRuntimeConfig<'_>,
    mut job: JobRuntimeState,
    extra_cancel_job_ids: &[String],
) -> Result<SpawnOutcome> {
    if matches!(job.status, JobStatusKind::Canceled)
        || is_job_canceled(
            persist.db.as_ref(),
            canceled_jobs.as_ref(),
            &job.job_id,
            extra_cancel_job_ids,
        )
        .await
    {
        mark_job_canceled(&mut job, None, true, None);
        return Ok(SpawnOutcome::Canceled(job));
    }

    prepare_job_for_spawn(&mut job);

    let mut child = spawn_worker_process(worker_runtime, &job)?;
    job.pid = child.id();
    job.pid_created_at = child.pid_created_at();
    let accepted = match persist_runtime_job_with_resources_guarded(
        persist.db.as_ref(),
        &persist.data_root,
        &persist.output_root,
        &job,
    ) {
        Ok(accepted) => accepted,
        Err(error) => {
            super::cleanup_failed_process(&mut child, worker_runtime).await;
            return Err(error);
        }
    };
    if !accepted {
        // The job row was deleted, canceled, or superseded by a newer generation
        // while we were spawning the child. Terminate and reap immediately so no
        // unregistered orphan process can survive.
        info!(
            "job {} pid={:?} registration rejected (deleted/canceled/stale); terminating process immediately",
            job.job_id, job.pid
        );
        super::cleanup_failed_process(&mut child, worker_runtime).await;
        mark_job_canceled(
            &mut job,
            Some("任务已取消或已删除，已终止刚启动的进程"),
            true,
            None,
        );
        return Ok(SpawnOutcome::Canceled(job));
    }
    info!("started job {} pid={:?}", job.job_id, job.pid);

    if is_cancel_requested_any(canceled_jobs, &job.job_id, extra_cancel_job_ids).await
        || is_job_canceled(
            persist.db.as_ref(),
            canceled_jobs.as_ref(),
            &job.job_id,
            extra_cancel_job_ids,
        )
        .await
    {
        super::cleanup_failed_process(&mut child, worker_runtime).await;
        mark_job_canceled(&mut job, None, true, None);
        return Ok(SpawnOutcome::Canceled(job));
    }

    Ok(SpawnOutcome::Started(job, child))
}
