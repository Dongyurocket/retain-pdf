use crate::models::api::ApiResponse;
use crate::routes::common::build_capabilities_route_deps;
use crate::services::capabilities::{capabilities, CapabilitiesView};
use crate::AppState;
use axum::{extract::State, Json};

pub async fn get_capabilities(
    State(state): State<AppState>,
) -> Json<ApiResponse<CapabilitiesView>> {
    let deps = build_capabilities_route_deps(&state);
    Json(ApiResponse::ok(
        capabilities(
            deps.python_bin,
            deps.scripts_dir,
            deps.data_root,
            deps.project_root,
            deps.limits,
            deps.paddle_runtime,
            deps.supports_chunk_resume,
        )
        .await,
    ))
}
