use std::fs;

use axum::body::Body;
use axum::http::{Request, StatusCode};
use tower::util::ServiceExt;

use crate::api_tests::jobs_common::{minimal_pdf_bytes, read_json, test_state, ScopedEnvVars};
use crate::app::build_app;
use crate::models::{CreateJobInput, JobArtifacts, JobSnapshot, JobStatusKind};

fn rerun_request(job_id: &str, key: &str, body: &'static str) -> Request<Body> {
    Request::builder()
        .method("POST")
        .uri(format!("/api/v1/jobs/{job_id}/rerun"))
        .header("X-API-Key", "test-key")
        .header("Idempotency-Key", key)
        .body(Body::from(body))
        .expect("rerun request")
}

fn source_job_with_artifacts(job_id: &str, artifacts: JobArtifacts) -> JobSnapshot {
    let mut input = CreateJobInput::default();
    input.runtime.job_id = job_id.to_string();
    input.translation.api_key = "sk-idempotency-test".to_string();
    input.translation.model = "deepseek-v4-flash".to_string();
    input.translation.base_url = "https://api.deepseek.com/v1".to_string();
    let mut job = JobSnapshot::new(job_id.to_string(), input, vec!["python".to_string()]);
    job.artifacts = Some(artifacts);
    job
}

fn seed_ocr_checkpoint_files(state: &crate::AppState, job: &JobSnapshot) {
    let artifacts = job.artifacts.as_ref().expect("job artifacts");
    if let Some(path) = artifacts.source_pdf.as_deref() {
        let path = state.config.data_root.join(path);
        fs::create_dir_all(path.parent().expect("source PDF parent")).expect("source PDF dir");
        fs::write(path, minimal_pdf_bytes(595, 842)).expect("source PDF file");
    }
    if let Some(path) = artifacts.normalized_document_json.as_deref() {
        let path = state.config.data_root.join(path);
        fs::create_dir_all(path.parent().expect("normalized parent")).expect("normalized dir");
        fs::write(path, br#"{"pages":[]}"#).expect("normalized file");
    }
}

#[tokio::test]
async fn rerun_replays_same_key_rejects_reuse_and_reports_active_derived_job() {
    let _env = ScopedEnvVars::set_many(&[("RETAIN_TRANSLATION_API_KEY", "sk-idempotency-test")]);
    let state = test_state("idempotency-rerun-contract");
    let mut source = source_job_with_artifacts(
        "job-idempotency-source",
        JobArtifacts {
            source_pdf: Some("jobs/source/source/input.pdf".to_string()),
            normalized_document_json: Some(
                "jobs/source/ocr/normalized/document.v1.json".to_string(),
            ),
            translations_dir: Some("jobs/source/translated".to_string()),
            ..JobArtifacts::default()
        },
    );
    source.status = JobStatusKind::Failed;
    seed_ocr_checkpoint_files(&state, &source);
    std::fs::create_dir_all(state.config.data_root.join("jobs/source/translated"))
        .expect("seed translations directory");
    state.db.save_job(&source).expect("save source");

    let response = build_app(state.clone())
        .oneshot(rerun_request(
            "job-idempotency-source",
            "same-request-key",
            r#"{"first":true}"#,
        ))
        .await
        .expect("first rerun response");
    assert_eq!(response.status(), StatusCode::OK);
    let first = read_json(response).await;
    let derived_job_id = first["data"]["job_id"].as_str().expect("derived job id");

    let replay = build_app(state.clone())
        .oneshot(rerun_request(
            "job-idempotency-source",
            "same-request-key",
            r#"{"first":true}"#,
        ))
        .await
        .expect("replay response");
    assert_eq!(replay.status(), StatusCode::OK);
    assert_eq!(
        replay
            .headers()
            .get("idempotent-replayed")
            .and_then(|value| value.to_str().ok()),
        Some("true")
    );
    assert_eq!(read_json(replay).await, first);

    let mismatch = build_app(state.clone())
        .oneshot(rerun_request(
            "job-idempotency-source",
            "same-request-key",
            r#"{"first":false}"#,
        ))
        .await
        .expect("mismatch response");
    assert_eq!(mismatch.status(), StatusCode::CONFLICT);
    let mismatch = read_json(mismatch).await;
    assert_eq!(
        mismatch["error"]["details"]["reason"],
        "idempotency_key_reused"
    );

    let mut active_source = source_job_with_artifacts(
        "job-derived-active-source",
        JobArtifacts {
            source_pdf: Some("jobs/active-source/source/input.pdf".to_string()),
            normalized_document_json: Some(
                "jobs/active-source/ocr/normalized/document.v1.json".to_string(),
            ),
            ..JobArtifacts::default()
        },
    );
    active_source.status = JobStatusKind::Failed;
    seed_ocr_checkpoint_files(&state, &active_source);
    state
        .db
        .save_job(&active_source)
        .expect("save active source");
    let mut seeded_active = source_job_with_artifacts("zz-active-derived", JobArtifacts::default());
    seeded_active.status = JobStatusKind::Queued;
    assert_eq!(
        state
            .db
            .save_derived_job(&seeded_active, "job-derived-active-source")
            .expect("seed active derived job"),
        crate::db::DerivedRunWrite::Started
    );
    let active_job_id = state
        .db
        .active_derived_job("job-derived-active-source")
        .expect("find active derived job")
        .expect("active derived job id");
    let active = build_app(state.clone())
        .oneshot(rerun_request(
            "job-derived-active-source",
            "second-logical-action",
            "{}",
        ))
        .await
        .expect("active derived response");
    assert_eq!(active.status(), StatusCode::CONFLICT);
    let active = read_json(active).await;
    assert_eq!(active["error"]["code"], "derived_job_active");
    assert_eq!(active["error"]["details"]["reason"], "derived_job_active");
    assert_eq!(active["error"]["details"]["active_job_id"], active_job_id);

    let mut terminal = state
        .db
        .get_job(&active_job_id)
        .expect("load seeded derived job");
    terminal.status = JobStatusKind::Failed;
    state
        .db
        .save_job(&terminal)
        .expect("finish seeded derived job");

    let retried = build_app(state.clone())
        .oneshot(rerun_request(
            "job-derived-active-source",
            "after-terminal",
            "{}",
        ))
        .await
        .expect("rerun after terminal response");
    assert_eq!(retried.status(), StatusCode::OK);

    for job_id in [derived_job_id, "zz-active-derived"] {
        if let Ok(mut terminal) = state.db.get_job(job_id) {
            terminal.status = JobStatusKind::Failed;
            state.db.save_job(&terminal).expect("finish derived job");
        }
    }
}
