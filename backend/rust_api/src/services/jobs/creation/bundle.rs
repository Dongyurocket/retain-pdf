use crate::error::AppError;
use crate::models::domain::JobSnapshot;
use crate::models::request::CreateJobInput;
use crate::services::job_launcher::start_new_job_execution;

use super::super::validate_provider_submission_limits_with_default_base_url;
use super::context::BundleBuildDeps;
use super::job_builders::build_translation_job_snapshot_in_memory;
use super::upload::{
    store_pdf_upload, store_spooled_pdf_upload, SpooledUploadedPdfInput, UploadedPdfInput,
};

#[allow(dead_code)]
pub(crate) async fn create_translation_bundle_job(
    deps: &BundleBuildDeps<'_>,
    mut request: CreateJobInput,
    upload: UploadedPdfInput,
) -> Result<JobSnapshot, AppError> {
    let stored = store_pdf_upload(
        deps.submit.uploads.db,
        deps.submit.uploads.uploads_dir,
        deps.submit.uploads.upload_max_bytes,
        deps.submit.uploads.upload_max_pages,
        deps.submit.uploads.python_bin,
        upload,
    )
    .await?;
    finish_bundle_job(deps, &mut request, stored)
}

pub(crate) async fn create_translation_bundle_job_from_spooled(
    deps: &BundleBuildDeps<'_>,
    mut request: CreateJobInput,
    upload: SpooledUploadedPdfInput,
) -> Result<JobSnapshot, AppError> {
    let stored = store_spooled_pdf_upload(
        deps.submit.uploads.db,
        deps.submit.uploads.uploads_dir,
        deps.submit.uploads.upload_max_bytes,
        deps.submit.uploads.upload_max_pages,
        deps.submit.uploads.python_bin,
        upload,
    )
    .await?;
    finish_bundle_job(deps, &mut request, stored)
}

fn finish_bundle_job(
    ctx: &BundleBuildDeps<'_>,
    request: &mut CreateJobInput,
    stored: crate::models::domain::UploadRecord,
) -> Result<JobSnapshot, AppError> {
    request.source.upload_id = stored.upload_id.clone();
    validate_provider_submission_limits_with_default_base_url(
        request,
        &stored,
        ctx.submit.snapshot.config.provider_limits,
        ctx.submit
            .snapshot
            .config
            .paddle_runtime
            .over_999_chunking_enabled,
        &ctx.submit.snapshot.config.paddle_runtime.default_base_url,
    )?;
    let (job, job_paths) = build_translation_job_snapshot_in_memory(&ctx.submit.snapshot, request)?;
    start_new_job_execution(&ctx.submit.launcher, job, &job_paths)
}
