use axum::body::Body;
use axum::http::{Request, StatusCode};
use serde_json::json;
use tower::util::ServiceExt;

use crate::api_tests::jobs_common::{read_json, test_state};
use crate::app::build_app;

#[tokio::test]
async fn json_success_routes_use_api_response_envelope() {
    let response = build_app(test_state("http-contract-success"))
        .oneshot(
            Request::builder()
                .uri("/api/v1/jobs")
                .header("X-API-Key", "test-key")
                .body(Body::empty())
                .expect("list jobs request"),
        )
        .await
        .expect("list jobs response");

    assert_eq!(response.status(), StatusCode::OK);
    let body = read_json(response).await;
    assert_eq!(body["code"], 0);
    assert_eq!(body["message"], "ok");
    assert!(body.get("data").is_some());
}

#[tokio::test]
async fn missing_api_key_uses_json_error_envelope() {
    let response = build_app(test_state("http-contract-unauthorized"))
        .oneshot(
            Request::builder()
                .uri("/api/v1/jobs")
                .body(Body::empty())
                .expect("list jobs request"),
        )
        .await
        .expect("list jobs response");

    assert_eq!(response.status(), StatusCode::UNAUTHORIZED);
    let body = read_json(response).await;
    assert_eq!(body["code"], 40100);
    assert_eq!(body["message"], "missing or invalid X-API-Key");
    assert!(body.get("data").is_none());
}

#[tokio::test]
async fn missing_job_uses_json_not_found_envelope() {
    let response = build_app(test_state("http-contract-not-found"))
        .oneshot(
            Request::builder()
                .uri("/api/v1/jobs/missing-job")
                .header("X-API-Key", "test-key")
                .body(Body::empty())
                .expect("job detail request"),
        )
        .await
        .expect("job detail response");

    assert_eq!(response.status(), StatusCode::NOT_FOUND);
    let body = read_json(response).await;
    assert_eq!(body["code"], 40400);
    assert!(body["message"]
        .as_str()
        .expect("message")
        .contains("missing-job"));
    assert!(body.get("data").is_none());
}

#[tokio::test]
async fn invalid_job_payload_uses_json_bad_request_envelope() {
    let response = build_app(test_state("http-contract-bad-request"))
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/v1/jobs")
                .header("X-API-Key", "test-key")
                .header("content-type", "application/json")
                .body(Body::from(json!({"source": 3}).to_string()))
                .expect("create job request"),
        )
        .await
        .expect("create job response");

    assert_eq!(response.status(), StatusCode::BAD_REQUEST);
    let body = read_json(response).await;
    assert_eq!(body["code"], 40000);
    assert!(body["message"]
        .as_str()
        .expect("message")
        .contains("invalid job payload"));
    assert!(body.get("data").is_none());
}

#[tokio::test]
async fn client_server_only_ocr_options_return_http_400() {
    for key in ["command", "raw_provider"] {
        let response = build_app(test_state(&format!("http-ocr-server-option-{key}")))
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/v1/jobs")
                    .header("X-API-Key", "test-key")
                    .header("content-type", "application/json")
                    .body(Body::from(
                        json!({"workflow":"book","ocr":{"options":{key:"untrusted"}}}).to_string(),
                    ))
                    .expect("create job request"),
            )
            .await
            .expect("create job response");
        assert_eq!(response.status(), StatusCode::BAD_REQUEST);
        let body = read_json(response).await;
        assert!(body["message"]
            .as_str()
            .unwrap()
            .contains(&format!("ocr.options.{key}")));
    }
}

#[tokio::test]
async fn encrypted_credentials_return_structured_bad_request() {
    for field in [
        "paddle_token",
        "mineru_token",
        "translation",
        "credential",
        "token",
        "api_key",
    ] {
        let mut payload = json!({"workflow":"book", "ocr":{"options":{}}});
        match field {
            "paddle_token" | "mineru_token" => payload["ocr"][field] = json!("safe:v1:cipher"),
            "translation" => payload["translation"] = json!({"api_key":"safe:v1:cipher"}),
            _ => payload["ocr"]["options"][field] = json!("safe:v1:cipher"),
        }
        let response = build_app(test_state(&format!("encrypted-{field}")))
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/v1/jobs")
                    .header("X-API-Key", "test-key")
                    .header("content-type", "application/json")
                    .body(Body::from(payload.to_string()))
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(response.status(), StatusCode::BAD_REQUEST);
        let body = read_json(response).await;
        assert_eq!(body["code"], 40000);
        assert_eq!(body["error"]["code"], "encrypted_credential_rejected");
        assert_eq!(
            body["error"]["details"]["reason"],
            "encrypted_credential_rejected"
        );
        assert!(!body.to_string().contains("safe:v1:cipher"));
    }
}

#[tokio::test]
async fn job_creation_rejects_disallowed_credential_references() {
    for payload in [
        json!({"workflow":"book", "ocr":{"provider":"paddle", "credential_ref":"env:PATH"}}),
        json!({"workflow":"translate", "translation":{"credential_ref":"env:PATH"}}),
    ] {
        let response = build_app(test_state("invalid-ref"))
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/v1/jobs")
                    .header("X-API-Key", "test-key")
                    .header("content-type", "application/json")
                    .body(Body::from(payload.to_string()))
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(response.status(), StatusCode::BAD_REQUEST);
        assert!(read_json(response).await["message"]
            .as_str()
            .unwrap()
            .contains("credential_ref"));
    }
}

#[tokio::test]
async fn cancel_endpoint_returns_actual_succeeded_status_on_terminal_race() {
    let state = test_state("cancel-terminal-race");
    let job_id = "job-cancel-terminal-race";
    let mut input = crate::models::request::CreateJobInput::default();
    input.workflow = crate::models::domain::WorkflowKind::Book;
    input.runtime.job_id = job_id.to_string();
    let mut job = crate::models::domain::JobSnapshot::new(
        job_id.to_string(),
        input,
        vec!["noop".to_string()],
    );
    job.status = crate::models::domain::JobStatusKind::Running;
    state.db.save_job(&job).expect("seed running job");

    // Hold canceled_jobs write lock so POST /cancel suspends after its initial
    // status check, allowing the runner to finish as Succeeded in the race window.
    let guard = state.canceled_jobs.write().await;
    let app = build_app(state.clone());
    let cancel_fut = app.oneshot(
        Request::builder()
            .method("POST")
            .uri(format!("/api/v1/jobs/{job_id}/cancel"))
            .header("X-API-Key", "test-key")
            .body(Body::empty())
            .unwrap(),
    );
    let racer_fut = async {
        let mut finished = state.db.get_job(job_id).expect("load job");
        finished.status = crate::models::domain::JobStatusKind::Succeeded;
        finished.stage = Some("finished".to_string());
        finished.finished_at = Some(crate::models::domain::now_iso());
        state.db.save_job(&finished).expect("persist succeeded job");
        drop(guard);
    };
    let (response, _) = tokio::join!(cancel_fut, racer_fut);
    let response = response.expect("cancel response");
    assert_eq!(response.status(), StatusCode::OK);
    let body = read_json(response).await;
    assert_eq!(
        body["data"]["status"], "succeeded",
        "cancel endpoint must report real persisted Succeeded status instead of forging Canceled: {body}"
    );
}
