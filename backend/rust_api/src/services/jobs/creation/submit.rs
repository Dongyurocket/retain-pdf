use crate::error::AppError;
use crate::models::domain::JobSnapshot;
use crate::models::request::CreateJobInput;
use crate::services::job_launcher::{start_derived_job_execution, start_job_execution};

use super::context::JobSubmitDeps;
use super::job_builders::{build_ocr_job_snapshot, build_translation_job_snapshot};
use super::upload::{store_pdf_upload, UploadedPdfInput};

pub(crate) fn create_translation_job(
    deps: &JobSubmitDeps<'_>,
    input: &CreateJobInput,
) -> Result<JobSnapshot, AppError> {
    let job = build_translation_job_snapshot(&deps.snapshot, input)?;
    start_job_execution(&deps.launcher, job)
}

pub(crate) fn create_derived_translation_job(
    deps: &JobSubmitDeps<'_>,
    input: &CreateJobInput,
    source_job_id: &str,
) -> Result<JobSnapshot, AppError> {
    if let Some(active_job_id) = deps.launcher.db.active_derived_job(source_job_id)? {
        return Err(AppError::conflict_because_with(
            "derived_job_active",
            "this source job already has an active derived job",
            serde_json::json!({ "active_job_id": active_job_id }),
        ));
    }
    let job = build_translation_job_snapshot(&deps.snapshot, input)?;
    start_derived_job_execution(&deps.launcher, job, source_job_id)
}

pub(crate) async fn create_ocr_job_from_upload(
    deps: &JobSubmitDeps<'_>,
    input: &CreateJobInput,
    upload: Option<UploadedPdfInput>,
) -> Result<JobSnapshot, AppError> {
    let stored = match upload {
        Some(upload) => Some(
            store_pdf_upload(
                deps.uploads.db,
                deps.uploads.uploads_dir,
                deps.uploads.upload_max_bytes,
                deps.uploads.upload_max_pages,
                deps.uploads.python_bin,
                upload,
            )
            .await?,
        ),
        None => None,
    };
    let job = build_ocr_job_snapshot(&deps.snapshot, input, stored.as_ref())?;
    start_job_execution(&deps.launcher, job)
}
