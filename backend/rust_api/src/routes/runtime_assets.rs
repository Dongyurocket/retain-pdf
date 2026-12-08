use axum::extract::State;
use axum::Json;

use crate::models::api::ApiResponse;
use crate::runtime_assets::{self, RuntimeAssetsView};
use crate::AppState;

pub async fn get_runtime_assets(
    State(state): State<AppState>,
) -> Json<ApiResponse<RuntimeAssetsView>> {
    Json(ApiResponse::ok(runtime_assets::runtime_assets_status(
        &state.config.data_root,
        Some(&state.config.project_root),
    )))
}

pub async fn download_runtime_assets(
    State(state): State<AppState>,
) -> Json<ApiResponse<RuntimeAssetsView>> {
    runtime_assets::trigger_runtime_assets_download(
        state.config.data_root.clone(),
        Some(state.config.project_root.clone()),
    );
    Json(ApiResponse::ok(runtime_assets::runtime_assets_status(
        &state.config.data_root,
        Some(&state.config.project_root),
    )))
}
