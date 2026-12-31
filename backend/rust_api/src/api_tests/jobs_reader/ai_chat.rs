use axum::body::Body;
use axum::http::{Request, StatusCode};
use tower::util::ServiceExt;

use crate::api_tests::jobs_common::{read_json, test_state};
use crate::app::build_app;

#[tokio::test]
async fn reader_ai_chat_route_returns_410_feature_retired() {
    let state = test_state("reader-ai-chat-retired");

    let response = build_app(state)
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/v1/jobs/any-job/reader/ai/chat")
                .header("X-API-Key", "test-key")
                .header("content-type", "application/json")
                .body(Body::from(r#"{"message":"summary"}"#))
                .expect("request"),
        )
        .await
        .expect("response");

    assert_eq!(response.status(), StatusCode::GONE);
    let payload = read_json(response).await;
    assert_eq!(payload["code"], "feature_retired");
    assert_eq!(payload["data"]["feature"], "reader_ai_chat");
    assert_eq!(payload["data"]["replacement"], "PaperQuay");
}
