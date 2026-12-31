use axum::extract::{Path as AxumPath, State};
use axum::response::Response;
use axum::Json;

use crate::error::AppError;
use crate::models::api::{ApiResponse, ReaderMetadataView, ReaderRegionsView};
use crate::AppState;

use super::super::json_response::{reader_metadata_response, reader_regions_response};
use crate::routes::common::{build_jobs_route_deps, feature_retired_response};

pub async fn get_reader_regions(
    State(state): State<AppState>,
    AxumPath(job_id): AxumPath<String>,
) -> Result<Json<ApiResponse<ReaderRegionsView>>, AppError> {
    reader_regions_response(build_jobs_route_deps(&state), &job_id)
}

pub async fn get_reader_metadata(
    State(state): State<AppState>,
    AxumPath(job_id): AxumPath<String>,
) -> Result<Json<ApiResponse<ReaderMetadataView>>, AppError> {
    reader_metadata_response(build_jobs_route_deps(&state), &job_id)
}

pub async fn reader_ai_chat() -> Response {
    feature_retired_response(
        "reader_ai_chat",
        "Reader AI chat (/api/v1/jobs/:job_id/reader/ai/chat) has been retired in RetainPDF Lite. Use PaperQuay for paper Q&A.",
    )
}
