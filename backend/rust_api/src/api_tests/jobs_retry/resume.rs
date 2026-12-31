use axum::body::Body;
use axum::http::{Request, StatusCode};
use serde_json::json;
use tower::util::ServiceExt;

use crate::api_tests::jobs_common::{read_json, test_state};
use crate::app::build_app;
use crate::models::{JobArtifacts, JobStatusKind};

use super::common::{
    seed_ocr_checkpoint_files, seed_render_checkpoint_files, source_job_with_artifacts,
};

#[tokio::test]
async fn resume_plan_route_reports_render_checkpoint() {
    let state = test_state("resume-plan-render");
    let mut source_job = source_job_with_artifacts(
        "job-resume-plan-render",
        JobArtifacts {
            source_pdf: Some("jobs/source/source/input.pdf".to_string()),
            normalized_document_json: Some("jobs/source/ocr/document.v1.json".to_string()),
            translations_dir: Some("jobs/source/translated".to_string()),
            ..JobArtifacts::default()
        },
    );
    source_job.status = JobStatusKind::Failed;
    seed_render_checkpoint_files(&state, &source_job);
    state.db.save_job(&source_job).expect("save source job");

    let response = build_app(state)
        .oneshot(
            Request::builder()
                .method("GET")
                .uri("/api/v1/jobs/job-resume-plan-render/resume-plan")
                .header("X-API-Key", "test-key")
                .body(Body::empty())
                .expect("resume plan request"),
        )
        .await
        .expect("resume plan response");

    assert_eq!(response.status(), StatusCode::OK);
    let payload = read_json(response).await;
    assert_eq!(payload["data"]["can_resume"], true);
    assert_eq!(payload["data"]["from_stage"], "render");
    assert_eq!(payload["data"]["resume_workflow"], "render");
    assert_eq!(payload["data"]["reruns_stages"], json!(["rendering"]));
}

#[tokio::test]
async fn resume_route_reuses_rerun_submission_contract() {
    let state = test_state("resume-render");
    let mut source_job = source_job_with_artifacts(
        "job-resume-render-source",
        JobArtifacts {
            source_pdf: Some("jobs/source/source/input.pdf".to_string()),
            normalized_document_json: Some("jobs/source/ocr/document.v1.json".to_string()),
            translations_dir: Some("jobs/source/translated".to_string()),
            ..JobArtifacts::default()
        },
    );
    source_job.status = JobStatusKind::Succeeded;
    seed_render_checkpoint_files(&state, &source_job);
    state.db.save_job(&source_job).expect("save source job");

    let response = build_app(state.clone())
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/v1/jobs/job-resume-render-source/resume")
                .header("X-API-Key", "test-key")
                .body(Body::empty())
                .expect("resume request"),
        )
        .await
        .expect("resume response");

    assert_eq!(response.status(), StatusCode::OK);
    let payload = read_json(response).await;
    assert_eq!(payload["data"]["job_id"], "job-resume-render-source");
    assert_eq!(payload["data"]["workflow"], "render");
    let resumed_job = state.db.get_job("job-resume-render-source").expect("job");
    assert_eq!(resumed_job.workflow, crate::models::WorkflowKind::Render);
    assert_eq!(resumed_job.status, JobStatusKind::Queued);
}

#[tokio::test]
async fn resume_plan_and_resume_post_agree_on_running_and_missing_manifest_jobs() {
    let state = test_state("resume-unified-checks");
    // 1. Running job must not be resumable in either resume-plan or POST /resume.
    let mut running_job = source_job_with_artifacts(
        "job-resume-running",
        JobArtifacts {
            source_pdf: Some("jobs/running/source/input.pdf".to_string()),
            normalized_document_json: Some("jobs/running/ocr/document.v1.json".to_string()),
            translations_dir: Some("jobs/running/translated".to_string()),
            ..JobArtifacts::default()
        },
    );
    running_job.status = JobStatusKind::Running;
    seed_render_checkpoint_files(&state, &running_job);
    state.db.save_job(&running_job).expect("save running");

    let plan_resp = build_app(state.clone())
        .oneshot(
            Request::builder()
                .method("GET")
                .uri("/api/v1/jobs/job-resume-running/resume-plan")
                .header("X-API-Key", "test-key")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(plan_resp.status(), StatusCode::OK);
    assert_eq!(read_json(plan_resp).await["data"]["can_resume"], false);

    let post_resp = build_app(state.clone())
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/v1/jobs/job-resume-running/resume")
                .header("X-API-Key", "test-key")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(post_resp.status(), StatusCode::CONFLICT);

    // 2. translations_dir present WITHOUT translation-manifest.json falls back to translate
    // (when OCR checkpoint exists) instead of falsely advertising render.
    let mut missing_manifest = source_job_with_artifacts(
        "job-resume-missing-manifest",
        JobArtifacts {
            source_pdf: Some("jobs/mm/source/input.pdf".to_string()),
            normalized_document_json: Some("jobs/mm/ocr/document.v1.json".to_string()),
            translations_dir: Some("jobs/mm/translated".to_string()),
            ..JobArtifacts::default()
        },
    );
    missing_manifest.status = JobStatusKind::Failed;
    seed_ocr_checkpoint_files(&state, &missing_manifest);
    std::fs::create_dir_all(state.config.data_root.join("jobs/mm/translated")).unwrap();
    state.db.save_job(&missing_manifest).expect("save missing manifest");

    let plan_resp = build_app(state.clone())
        .oneshot(
            Request::builder()
                .method("GET")
                .uri("/api/v1/jobs/job-resume-missing-manifest/resume-plan")
                .header("X-API-Key", "test-key")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(plan_resp.status(), StatusCode::OK);
    let plan_body = read_json(plan_resp).await;
    assert_eq!(plan_body["data"]["can_resume"], true);
    assert_eq!(plan_body["data"]["from_stage"], "translate");
    assert_eq!(plan_body["data"]["resume_workflow"], "book");
}
