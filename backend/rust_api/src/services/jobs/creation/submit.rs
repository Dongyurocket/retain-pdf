use crate::error::AppError;
use crate::models::domain::JobSnapshot;
use crate::models::request::CreateJobInput;
use crate::services::job_launcher::{start_derived_job_execution, start_new_job_execution};

use super::context::JobSubmitDeps;
use super::job_builders::{
    build_ocr_job_snapshot_in_memory, build_translation_job_snapshot,
    build_translation_job_snapshot_in_memory,
};
use super::upload::{
    store_pdf_upload, store_spooled_pdf_upload, SpooledUploadedPdfInput, UploadedPdfInput,
};

pub(crate) fn create_translation_job(
    deps: &JobSubmitDeps<'_>,
    input: &CreateJobInput,
) -> Result<JobSnapshot, AppError> {
    let (job, job_paths) = build_translation_job_snapshot_in_memory(&deps.snapshot, input)?;
    start_new_job_execution(&deps.launcher, job, &job_paths)
}

pub(crate) fn create_derived_translation_job(
    deps: &JobSubmitDeps<'_>,
    input: &CreateJobInput,
    source_job_id: &str,
) -> Result<JobSnapshot, AppError> {
    let _cleanup_guard =
        crate::services::derived_artifacts::intermediates::protect_job_from_cleanup(source_job_id);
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

#[allow(dead_code)]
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
    let (job, job_paths) = build_ocr_job_snapshot_in_memory(&deps.snapshot, input, stored.as_ref())?;
    start_new_job_execution(&deps.launcher, job, &job_paths)
}

pub(crate) async fn create_ocr_job_from_spooled_upload(
    deps: &JobSubmitDeps<'_>,
    input: &CreateJobInput,
    upload: Option<SpooledUploadedPdfInput>,
) -> Result<JobSnapshot, AppError> {
    let stored = match upload {
        Some(upload) => Some(
            store_spooled_pdf_upload(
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
    let (job, job_paths) = build_ocr_job_snapshot_in_memory(&deps.snapshot, input, stored.as_ref())?;
    start_new_job_execution(&deps.launcher, job, &job_paths)
}
