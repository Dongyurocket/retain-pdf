use axum::extract::State;
use axum::Json;

use crate::models::api::ApiResponse;
use crate::routes::common::build_runtime_assets_route_deps;
use crate::runtime_assets::{self, RuntimeAssetsView};
use crate::AppState;

pub async fn get_runtime_assets(
    State(state): State<AppState>,
) -> Json<ApiResponse<RuntimeAssetsView>> {
    let deps = build_runtime_assets_route_deps(&state);
    Json(ApiResponse::ok(runtime_assets::runtime_assets_status(
        deps.data_root,
        Some(deps.project_root),
    )))
}

pub async fn download_runtime_assets(
    State(state): State<AppState>,
) -> Json<ApiResponse<RuntimeAssetsView>> {
    let deps = build_runtime_assets_route_deps(&state);
    runtime_assets::trigger_runtime_assets_download(
        deps.data_root.to_path_buf(),
        Some(deps.project_root.to_path_buf()),
    );
    Json(ApiResponse::ok(runtime_assets::runtime_assets_status(
        deps.data_root,
        Some(deps.project_root),
    )))
}
