use axum::extract::{Extension, Path as AxumPath, State};
use axum::http::HeaderMap;
use axum::Json;

use crate::app::IdempotencyLink;
use crate::error::AppError;
use crate::models::api::{
    ApiResponse, JobSubmissionView, RetryStageRequest, RetryStageSubmissionView, StageActionsView,
};
use crate::AppState;

use super::super::json_response::{
    rerun_job_response, resume_job_response, retry_stage_response, stage_actions_response,
};
use crate::routes::common::build_jobs_route_deps;

pub async fn get_stage_actions(
    State(state): State<AppState>,
    AxumPath(job_id): AxumPath<String>,
    headers: HeaderMap,
) -> Result<Json<ApiResponse<StageActionsView>>, AppError> {
    stage_actions_response(build_jobs_route_deps(&state), &headers, &job_id)
}

pub async fn resume_job(
    State(state): State<AppState>,
    AxumPath(job_id): AxumPath<String>,
    headers: HeaderMap,
    idempotency: Option<Extension<IdempotencyLink>>,
) -> Result<Json<ApiResponse<JobSubmissionView>>, AppError> {
    let response = resume_job_response(build_jobs_route_deps(&state), &headers, &job_id)?;
    if let Some(Extension(link)) = idempotency {
        link.record_job_id(&response.0.data.job_id);
    }
    Ok(response)
}

pub async fn rerun_job(
    State(state): State<AppState>,
    AxumPath(job_id): AxumPath<String>,
    headers: HeaderMap,
    idempotency: Option<Extension<IdempotencyLink>>,
) -> Result<Json<ApiResponse<JobSubmissionView>>, AppError> {
    let response = rerun_job_response(build_jobs_route_deps(&state), &headers, &job_id)?;
    if let Some(Extension(link)) = idempotency {
        link.record_job_id(&response.0.data.job_id);
    }
    Ok(response)
}

pub async fn retry_stage(
    State(state): State<AppState>,
    AxumPath(job_id): AxumPath<String>,
    headers: HeaderMap,
    idempotency: Option<Extension<IdempotencyLink>>,
    Json(request): Json<RetryStageRequest>,
) -> Result<Json<ApiResponse<RetryStageSubmissionView>>, AppError> {
    let response = retry_stage_response(build_jobs_route_deps(&state), &headers, &job_id, request)?;
    if let Some(Extension(link)) = idempotency {
        link.record_job_id(&response.0.data.job_id);
    }
    Ok(response)
}
