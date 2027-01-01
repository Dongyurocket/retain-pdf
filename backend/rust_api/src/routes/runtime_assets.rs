use axum::body::Bytes;
use axum::extract::State;
use axum::Json;
use serde::Deserialize;

use crate::error::AppError;
use crate::models::api::ApiResponse;
use crate::routes::common::build_runtime_assets_route_deps;
use crate::runtime_assets::{self, DownloadRequestError, RuntimeAssetsView};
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
    body: Bytes,
) -> Result<Json<ApiResponse<RuntimeAssetsView>>, AppError> {
    #[derive(Deserialize)]
    struct DownloadRequest {
        asset_ids: Option<Vec<String>>,
    }
    let request = if body.is_empty() {
        DownloadRequest { asset_ids: None }
    } else {
        serde_json::from_slice::<DownloadRequest>(&body)
            .map_err(|error| AppError::bad_request(format!("invalid download request: {error}")))?
    };
    let deps = build_runtime_assets_route_deps(&state);
    runtime_assets::trigger_runtime_assets_download(
        deps.data_root.to_path_buf(),
        Some(deps.project_root.to_path_buf()),
        request.asset_ids.as_deref(),
    )
    .map_err(|error| match error {
        DownloadRequestError::UnknownAsset(_) => AppError::bad_request(error.to_string()),
        DownloadRequestError::Disabled(_) | DownloadRequestError::AlreadyDownloading(_) => {
            AppError::conflict(error.to_string())
        }
        DownloadRequestError::Storage(_) => AppError::internal(error.to_string()),
    })?;
    Ok(Json(ApiResponse::ok(
        runtime_assets::runtime_assets_status(deps.data_root, Some(deps.project_root)),
    )))
}
