use axum::body::Body;
use axum::http::{Request, StatusCode};
use tower::ServiceExt;

use crate::api_tests::jobs_common::{read_json, test_state};
use crate::app::build_app;

#[tokio::test]
async fn capabilities_route_is_authenticated_read_only_and_reports_unavailable_runtime() {
    let mut state = test_state("capabilities-status");
    std::sync::Arc::make_mut(&mut state.config).python_bin = "retainpdf-missing-python".into();
    let data_root = state.config.data_root.clone();
    let app = build_app(state);
    for (key, status) in [(false, StatusCode::UNAUTHORIZED), (true, StatusCode::OK)] {
        let mut request = Request::builder().uri("/api/v1/capabilities");
        if key {
            request = request.header("X-API-Key", "test-key");
        }
        let response = app
            .clone()
            .oneshot(request.body(Body::empty()).unwrap())
            .await
            .unwrap();
        assert_eq!(response.status(), status);
        if key {
            let payload = read_json(response).await;
            assert_eq!(
                payload["data"]["render_engines"]["rpr_fit"]["available"],
                false
            );
            assert!(payload["data"]["render_engines"]["rpr_fit"]["reason"].is_string());
            assert!(payload["data"]["ocr"]["providers"]["paddle"]["max_bytes"].is_number());
            assert!(payload["data"]["runtime_assets"]["assets"].is_array());
            assert_eq!(payload["data"]["supports_desktop_credential_ref"], true);
            let credentials = &payload["data"]["desktop_credentials"];
            assert!(credentials["has_paddle_token"].is_boolean());
            assert!(credentials["has_mineru_token"].is_boolean());
            assert!(credentials["has_translation_api_key"].is_boolean());
            assert_eq!(
                credentials["ocr_env_refs"]["paddle"],
                "env:RETAIN_PADDLE_API_TOKEN"
            );
            assert_eq!(
                credentials["ocr_env_refs"]["mineru"],
                "env:RETAIN_MINERU_API_TOKEN"
            );
            assert_eq!(
                credentials["translation_env_ref"],
                "env:RETAIN_TRANSLATION_API_KEY"
            );
            let defaults = &payload["data"]["defaults"];
            assert!(defaults["ocr_provider"].is_string());
            assert!(defaults["translation_model"].is_string());
            assert!(defaults["translation_base_url"].is_string());
            assert!(defaults["render_engine"].is_string());
            let ai_service = &payload["data"]["ai_service"];
            assert!(ai_service["configured"].is_boolean());
            assert!(ai_service["has_llm_api_key"].is_boolean());
        }
    }
    let response = app
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/v1/capabilities")
                .header("X-API-Key", "test-key")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(response.status(), StatusCode::METHOD_NOT_ALLOWED);
    assert!(!data_root.join("runtime-assets/.download.lock").exists());
}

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
    for asset in assets {
        assert!(asset["title"].is_string());
        assert!(asset["version"].is_string());
        assert!(asset["optional"].is_boolean());
        assert_eq!(asset["downloadable"], false);
        assert!(asset["source"].is_string());
        assert!(asset["error"].is_string());
        assert!(asset["bytes_done"].is_u64());
        assert!(asset["bytes_total"].is_u64());
        assert!(["bundled", "ready", "missing", "downloading", "failed"]
            .contains(&asset["state"].as_str().expect("state")));
    }
    let fonts = assets
        .iter()
        .find(|asset| asset["id"] == "fonts")
        .expect("font status");
    assert_eq!(fonts["version"], "2.003R");
    assert!(["bundled", "missing"].contains(&fonts["state"].as_str().unwrap()));
    assert!(fonts["bytes_total"].as_u64().unwrap() > 40_000_000);
    let rpr = assets
        .iter()
        .find(|asset| asset["id"] == "rpr_fit")
        .unwrap();
    assert_eq!(rpr["optional"], true);
    assert_eq!(rpr["bytes_total"], 7176553);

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
async fn runtime_assets_download_accepts_legacy_body_and_validates_explicit_selection() {
    let state = test_state("runtime-assets-body");
    let root = state.config.data_root.clone();
    let app = build_app(state);
    for (body, expected) in [
        ("", StatusCode::OK),
        ("{}", StatusCode::OK),
        (r#"{"asset_ids":[]}"#, StatusCode::OK),
        (r#"{"asset_ids":["unknown"]}"#, StatusCode::BAD_REQUEST),
        (r#"{"asset_ids":["rpr_fit"]}"#, StatusCode::CONFLICT),
        (r#"{"asset_ids":["fonts"]}"#, StatusCode::CONFLICT),
        (
            r#"{"asset_ids":["fonts","unknown"]}"#,
            StatusCode::BAD_REQUEST,
        ),
        (r#"{"asset_ids":"rpr_fit"}"#, StatusCode::BAD_REQUEST),
        ("{", StatusCode::BAD_REQUEST),
    ] {
        // Deliberately no Content-Type: the old frontend sends an empty body
        // and callers may send JSON without setting that header.
        let response = app
            .clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/v1/runtime-assets/download")
                    .header("X-API-Key", "test-key")
                    .body(Body::from(body))
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(response.status(), expected, "body: {body}");
        let payload = read_json(response).await;
        assert!(payload["code"].is_number());
    }
    assert!(!root.join("runtime-assets/.download.lock").exists());
}

#[tokio::test]
async fn runtime_assets_routes_require_the_api_key() {
    let app = build_app(test_state("runtime-assets-auth"));
    let response = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/api/v1/runtime-assets")
                .body(Body::empty())
                .expect("build unauthenticated request"),
        )
        .await
        .expect("route response");
    assert_eq!(response.status(), StatusCode::UNAUTHORIZED);
    let response = app
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/v1/runtime-assets/download")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(response.status(), StatusCode::UNAUTHORIZED);
}
