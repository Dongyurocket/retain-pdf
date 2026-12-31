use crate::app::IdempotencyLink;
use crate::error::AppError;
use crate::models::api::{ApiResponse, JobSubmissionView};
use crate::models::request::CreateJobInput;
use crate::routes::job_requests::{parse_ocr_job_request, parse_translate_bundle_request};
use crate::AppState;
use axum::extract::{Extension, Multipart, State};
use axum::http::HeaderMap;
use axum::Json;
use serde_json::Value;

use crate::routes::common::{
    build_jobs_route_deps, full_api_base_url, jobs_facade, ok_json, request_base_url,
};

pub async fn create_job(
    State(state): State<AppState>,
    headers: HeaderMap,
    idempotency: Option<Extension<IdempotencyLink>>,
    Json(payload): Json<Value>,
) -> Result<Json<ApiResponse<JobSubmissionView>>, AppError> {
    let request = CreateJobInput::from_api_value(payload)
        .map_err(|e| AppError::bad_request(format!("invalid job payload: {e}")))?;
    let deps = build_jobs_route_deps(&state);
    let base_url = request_base_url(&headers, deps.default_port);
    let view = jobs_facade(deps).create_submission(&base_url, &request)?;
    if let Some(Extension(link)) = idempotency {
        link.record_job_id(&view.job_id);
    }
    Ok(ok_json(view))
}

pub async fn create_ocr_job(
    State(state): State<AppState>,
    headers: HeaderMap,
    mut multipart: Multipart,
) -> Result<Json<ApiResponse<JobSubmissionView>>, AppError> {
    let deps = build_jobs_route_deps(&state);
    let spool_dir = deps.uploads_dir.join(".incoming");
    let parsed = parse_ocr_job_request(&mut multipart, &spool_dir, deps.upload_max_bytes).await?;
    let upload = parsed.file.map(|file| {
        let (filename, temp_path, bytes, content_hash) = file.into_parts();
        (filename, temp_path, bytes, content_hash, parsed.developer_mode)
    });
    let base_url = request_base_url(&headers, deps.default_port);
    let view = jobs_facade(deps)
        .create_ocr_submission_from_spooled(&base_url, &parsed.request, upload)
        .await?;
    Ok(ok_json(view))
}

pub async fn translate_bundle(
    State(state): State<AppState>,
    headers: HeaderMap,
    mut multipart: Multipart,
) -> Result<Json<ApiResponse<JobSubmissionView>>, AppError> {
    let deps = build_jobs_route_deps(&state);
    let spool_dir = deps.uploads_dir.join(".incoming");
    let parsed =
        parse_translate_bundle_request(&mut multipart, &spool_dir, deps.upload_max_bytes).await?;
    let (filename, temp_path, bytes, content_hash) = parsed.file.into_parts();
    let base_url = full_api_base_url(&headers, deps.default_port, deps.simple_port);
    let view = jobs_facade(deps)
        .create_translation_bundle_submission_from_spooled(
            &base_url,
            parsed.request,
            filename,
            temp_path,
            bytes,
            content_hash,
            parsed.developer_mode,
        )
        .await?;
    Ok(ok_json(view))
}
