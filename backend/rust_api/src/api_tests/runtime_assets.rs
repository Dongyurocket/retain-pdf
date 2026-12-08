use axum::body::Body;
use axum::http::{Request, StatusCode};
use tower::ServiceExt;

use crate::api_tests::jobs_common::{read_json, test_state};
use crate::app::build_app;

#[tokio::test]
async fn runtime_assets_status_and_trigger_routes_stay_offline_in_tests() {
    let state = test_state("runtime-assets-status");
    let data_root = state.config.data_root.clone();
    let app = build_app(state);

    let response = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/api/v1/runtime-assets")
                .header("X-API-Key", "test-key")
                .body(Body::empty())
                .expect("build status request"),
        )
        .await
        .expect("status response");
    assert_eq!(response.status(), StatusCode::OK);
    let payload = read_json(response).await;
    assert_eq!(payload["data"]["downloads_enabled"], false);
    let assets = payload["data"]["assets"].as_array().expect("asset list");
    let fonts = assets
        .iter()
        .find(|asset| asset["id"] == "fonts")
        .expect("font status");
    assert_eq!(fonts["version"], "2.003R");
    assert!(["bundled", "missing"].contains(&fonts["state"].as_str().unwrap()));
    assert!(fonts["bytes_total"].as_u64().unwrap() > 40_000_000);

    let response = app
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/v1/runtime-assets/download")
                .header("X-API-Key", "test-key")
                .body(Body::empty())
                .expect("build trigger request"),
        )
        .await
        .expect("trigger response");
    assert_eq!(response.status(), StatusCode::OK);
    let payload = read_json(response).await;
    assert_eq!(payload["data"]["downloads_enabled"], false);
    assert!(!data_root.join("runtime-assets/.download.lock").exists());
}

#[tokio::test]
async fn runtime_assets_routes_require_the_api_key() {
    let response = build_app(test_state("runtime-assets-auth"))
        .oneshot(
            Request::builder()
                .uri("/api/v1/runtime-assets")
                .body(Body::empty())
                .expect("build unauthenticated request"),
        )
        .await
        .expect("route response");
    assert_eq!(response.status(), StatusCode::UNAUTHORIZED);
}
