use std::path::Path;

use crate::db::Db;
use crate::error::AppError;
use crate::models::api::ListJobsQuery;
use crate::models::domain::{JobSnapshot, WorkflowKind};
use crate::storage_paths::{
    job_uses_legacy_output_layout, repair_job_artifacts, LEGACY_JOB_UNSUPPORTED_MESSAGE,
};

pub(super) fn load_job_or_404(db: &Db, job_id: &str) -> Result<JobSnapshot, AppError> {
    db.get_job(job_id)
        .map_err(|_| AppError::not_found(format!("job not found: {job_id}")))
}

fn ensure_supported_job_layout(data_root: &Path, job: &mut JobSnapshot) -> Result<(), AppError> {
    let job_id = job.job_id.clone();
    if let Some(artifacts) = job.artifacts.as_mut() {
        repair_job_artifacts(data_root, &job_id, artifacts)
            .map_err(|_| AppError::conflict(LEGACY_JOB_UNSUPPORTED_MESSAGE))?;
    }
    if job_uses_legacy_output_layout(job, data_root) {
        return Err(AppError::conflict(LEGACY_JOB_UNSUPPORTED_MESSAGE));
    }
    Ok(())
}

pub(super) fn load_supported_job(
    db: &Db,
    data_root: &Path,
    job_id: &str,
) -> Result<JobSnapshot, AppError> {
    let mut job = load_job_or_404(db, job_id)?;
    ensure_supported_job_layout(data_root, &mut job)?;
    Ok(job)
}

pub(super) fn load_ocr_job_or_404(db: &Db, job_id: &str) -> Result<JobSnapshot, AppError> {
    let job = load_job_or_404(db, job_id)?;
    if !matches!(job.workflow, WorkflowKind::Ocr) {
        return Err(AppError::not_found(format!("ocr job not found: {job_id}")));
    }
    Ok(job)
}

pub(super) fn load_ocr_job_with_supported_layout(
    db: &Db,
    data_root: &Path,
    job_id: &str,
) -> Result<JobSnapshot, AppError> {
    let mut job = load_ocr_job_or_404(db, job_id)?;
    ensure_supported_job_layout(data_root, &mut job)?;
    Ok(job)
}

pub(super) fn list_jobs_filtered(
    db: &Db,
    query: &ListJobsQuery,
) -> Result<Vec<JobSnapshot>, AppError> {
    let job_ids: Vec<String> = query
        .job_ids
        .as_deref()
        .map(|raw| {
            raw.split(',')
                .map(str::trim)
                .filter(|item| !item.is_empty())
                .map(str::to_string)
                .collect()
        })
        .unwrap_or_default();
    Ok(db.list_jobs_with_filters(
        query.limit,
        query.offset,
        query.status.as_ref(),
        query.workflow.as_ref(),
        query.provider.as_deref(),
        query.q.as_deref(),
        &job_ids,
    )?)
}
