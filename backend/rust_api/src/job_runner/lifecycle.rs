use anyhow::Result;
use tracing::error;

use crate::job_events::{
    persist_job_with_resources_guarded, persist_runtime_job_with_resources_guarded,
};
use crate::models::domain::{now_iso, JobRuntimeState, JobSnapshot, JobStatusKind, WorkflowKind};

use super::{
    append_error_chain_log,
    cancel_registry::{clear_cancel_request_with_registry, is_cancel_requested_with_registry},
    execution_queue::wait_for_execution_slot,
    format_error_chain,
    ocr_flow::execute_ocr_job,
    render_flow::run_render_job_from_artifacts,
    translation_flow::run_translate_only_job_with_ocr,
    translation_flow::run_translation_job_with_ocr,
    ProcessRuntimeDeps,
};

pub(crate) fn spawn_job(deps: ProcessRuntimeDeps, job_id: String) {
    tokio::spawn(async move {
        let started_generation = deps
            .db
            .get_job(&job_id)
            .ok()
            .map(|job| job.execution_generation);
        if let Err(err) = run_job(deps.clone(), job_id.clone(), started_generation).await {
            error!("job {} failed to run: {}", job_id, err);
            if let Ok(mut job) = deps.db.get_job(&job_id) {
                let same_generation = started_generation
                    .map(|expected| job.execution_generation == expected)
                    .unwrap_or(true);
                if same_generation && !matches!(job.status, JobStatusKind::Canceled) {
                    if let Some(expected) = started_generation {
                        job.execution_generation = expected;
                    }
                    let _ = persist_failed_job(&deps, job, &err);
                }
            }
            if started_generation.is_none_or(|expected| {
                deps.db
                    .get_job(&job_id)
                    .ok()
                    .is_some_and(|job| job.execution_generation == expected)
            }) {
                clear_job_cancel_request(&deps, &job_id).await;
            }
        }
    });
}

async fn clear_job_cancel_request(deps: &ProcessRuntimeDeps, job_id: &str) {
    clear_cancel_request_with_registry(deps.canceled_jobs.as_ref(), job_id).await;
}

async fn should_skip_job_execution(
    deps: &ProcessRuntimeDeps,
    job_id: &str,
    expected_generation: Option<i64>,
) -> Result<bool> {
    let job = deps.db.get_job(job_id)?;
    if let Some(expected) = expected_generation {
        if job.execution_generation != expected {
            return Ok(true);
        }
    }
    if is_cancel_requested_with_registry(deps.canceled_jobs.as_ref(), job_id).await
        || matches!(job.status, JobStatusKind::Canceled)
    {
        clear_job_cancel_request(deps, job_id).await;
        return Ok(true);
    }
    Ok(false)
}

fn persist_queued_job(deps: &ProcessRuntimeDeps, job: &mut JobSnapshot) -> Result<bool> {
    job.status = JobStatusKind::Queued;
    job.stage = Some("queued".to_string());
    job.stage_detail = Some("任务排队中，等待可用执行槽位".to_string());
    job.updated_at = now_iso();
    job.sync_runtime_state();
    job.replace_failure_info(None);
    persist_job_with_resources_guarded(
        deps.db.as_ref(),
        &deps.persist.data_root,
        &deps.persist.output_root,
        job,
    )
}

async fn dispatch_workflow(
    deps: ProcessRuntimeDeps,
    job: JobRuntimeState,
) -> Result<JobRuntimeState> {
    match job.workflow {
        WorkflowKind::Ocr => execute_ocr_job(deps, job, None, None).await,
        WorkflowKind::Book => run_translation_job_with_ocr(deps, job).await,
        WorkflowKind::Translate => run_translate_only_job_with_ocr(deps, job).await,
        WorkflowKind::Render => run_render_job_from_artifacts(deps, job).await,
    }
}

fn persist_failed_job(
    deps: &ProcessRuntimeDeps,
    mut job: JobSnapshot,
    err: &anyhow::Error,
) -> Result<()> {
    let detail = format_error_chain(err);
    append_error_chain_log(&mut job, err);
    job.status = JobStatusKind::Failed;
    job.stage = Some("failed".to_string());
    job.stage_detail = Some(detail.clone());
    job.error = Some(detail);
    job.updated_at = now_iso();
    job.finished_at = Some(now_iso());
    job.sync_runtime_state();
    job.replace_failure_info(crate::job_failure::classify_job_failure(&job));
    let _ = persist_job_with_resources_guarded(
        deps.db.as_ref(),
        &deps.persist.data_root,
        &deps.persist.output_root,
        &job,
    )?;
    Ok(())
}

async fn run_job(
    deps: ProcessRuntimeDeps,
    job_id: String,
    expected_generation: Option<i64>,
) -> Result<()> {
    if should_skip_job_execution(&deps, &job_id, expected_generation).await? {
        return Ok(());
    }
    let mut job = deps.db.get_job(&job_id)?;
    let run_generation = expected_generation.unwrap_or(job.execution_generation);
    if job.execution_generation != run_generation {
        return Ok(());
    }
    if !persist_queued_job(&deps, &mut job)? {
        return Ok(());
    }

    let permit = match wait_for_execution_slot(
        deps.db.as_ref(),
        deps.canceled_jobs.as_ref(),
        &deps.job_slots,
        &job_id,
    )
    .await?
    {
        Some(permit) => permit,
        None => return Ok(()),
    };

    if should_skip_job_execution(&deps, &job_id, Some(run_generation)).await? {
        return Ok(());
    }
    let runtime_job = deps.db.get_job(&job_id)?;
    if runtime_job.execution_generation != run_generation {
        return Ok(());
    }
    let mut finished_job = dispatch_workflow(deps.clone(), runtime_job.into_runtime()).await?;
    finished_job.execution_generation = run_generation;
    let applied = persist_runtime_job_with_resources_guarded(
        deps.db.as_ref(),
        &deps.persist.data_root,
        &deps.persist.output_root,
        &finished_job,
    )?;
    if !applied {
        return Ok(());
    }
    update_document_after_job(&deps, &finished_job);
    clear_job_cancel_request(&deps, &job_id).await;
    // Release the execution slot BEFORE running best-effort AI failure diagnosis
    // so queued jobs are never stalled by diagnostic LLM latency.
    drop(permit);
    let _ = super::process_runner::spawn_async_ai_failure_diagnosis(deps, finished_job);
    Ok(())
}

/// 任务终态后的源文档维护：job 归属 document、置 active_job_id。
/// RetainPDF Lite 已退役内置知识库全文检索，不再写入/重建 `blocks_fts`。
fn update_document_after_job(deps: &ProcessRuntimeDeps, job: &JobRuntimeState) {
    let Some(upload_id) = job.upload_id.as_deref().filter(|id| !id.is_empty()) else {
        return;
    };
    let document_id = match deps.db.link_job_to_document(&job.job_id, upload_id) {
        Ok(Some(document_id)) => document_id,
        Ok(None) => return,
        Err(error) => {
            error!("library: link job {} to document failed: {error}", job.job_id);
            return;
        }
    };
    if job.status != JobStatusKind::Succeeded {
        return;
    }
    if matches!(job.workflow, WorkflowKind::Ocr) {
        return;
    }
    if let Err(error) = deps.db.set_document_active_job(&document_id, &job.job_id, None) {
        error!("library: set active job for {document_id} failed: {error}");
    }
}
