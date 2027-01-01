use axum::body::Body;
use axum::http::{Request, StatusCode};
use serde_json::json;
use tower::util::ServiceExt;

use crate::api_tests::jobs_common::{read_json, test_state, ScopedEnvVars};
use crate::app::build_app;
use crate::models::{JobArtifacts, JobStatusKind};

use super::common::{seed_ocr_checkpoint_files, source_job_with_artifacts};

#[tokio::test]
async fn retry_stage_route_creates_translation_recovery_job_with_overrides() {
    let _env = ScopedEnvVars::set_many(&[("RETAIN_TRANSLATION_API_KEY", "sk-rerun-test")]);
    let state = test_state("retry-stage-translation");
    let mut source_job = source_job_with_artifacts(
        "job-retry-stage-translation-source",
        JobArtifacts {
            source_pdf: Some("jobs/source/source/input.pdf".to_string()),
            normalized_document_json: Some("jobs/source/ocr/document.v1.json".to_string()),
            ..JobArtifacts::default()
        },
    );
    source_job.status = JobStatusKind::Succeeded;
    seed_ocr_checkpoint_files(&state, &source_job);
    state.db.save_job(&source_job).expect("save source job");

    let response = build_app(state.clone())
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/v1/jobs/job-retry-stage-translation-source/retry-stage")
                .header("X-API-Key", "test-key")
                .header("Content-Type", "application/json")
                .body(Body::from(
                    json!({
                        "stage": "translation",
                        "overrides": {
                            "translation": {
                                "model": "deepseek-v4-flash",
                                "workers": 50
                            },
                            "render": {
                                "compile_workers": 8,
                                "toc_mode": "replace",
                                "symbol_replace": false,
                                "rpr_font_weight": 400,
                                "body_font_size_factor": 0.9,
                                "body_leading_factor": 1.2
                            }
                        }
                    })
                    .to_string(),
                ))
                .expect("retry stage request"),
        )
        .await
        .expect("retry stage response");

    assert_eq!(response.status(), StatusCode::OK);
    let payload = read_json(response).await;
    assert_eq!(
        payload["data"]["source_job_id"],
        "job-retry-stage-translation-source"
    );
    assert_eq!(payload["data"]["workflow"], "book");
    assert_eq!(payload["data"]["rerun_from_stage"], "translation");
    assert_eq!(
        payload["data"]["reused_artifacts"],
        json!(["source_pdf", "ocr_result"])
    );
    let retry_job_id = payload["data"]["job_id"].as_str().expect("job id");
    let retry_job = state.db.get_job(retry_job_id).expect("retry job");
    assert_eq!(retry_job.workflow, crate::models::WorkflowKind::Book);
    assert_eq!(
        retry_job.request_payload.source.artifact_job_id,
        "job-retry-stage-translation-source"
    );
    assert_eq!(retry_job.request_payload.translation.workers, 50);
    assert_eq!(retry_job.request_payload.render.compile_workers, 8);
    assert_eq!(
        retry_job.request_payload.render.toc_mode.as_deref(),
        Some("replace")
    );
    assert_eq!(retry_job.request_payload.render.symbol_replace, Some(false));
    assert_eq!(retry_job.request_payload.render.rpr_font_weight, Some(400));
    assert_eq!(retry_job.request_payload.render.body_font_size_factor, 0.9);
    assert_eq!(retry_job.request_payload.render.body_leading_factor, 1.2);
}

#[tokio::test]
async fn retry_stage_route_rehydrates_redacted_paddle_token_from_credential_ref() {
    const ENV_NAME: &str = "RETAIN_PADDLE_API_TOKEN";
    let token = format!("paddle-db-retry-{}", fastrand::u64(..));
    let _env = ScopedEnvVars::set_many(&[
        (ENV_NAME, &token),
        ("RETAIN_TRANSLATION_API_KEY", "sk-rerun-test"),
    ]);
    let state = test_state("retry-stage-ocr-credential");
    let mut source_job = source_job_with_artifacts(
        "job-retry-stage-ocr-credential-source",
        JobArtifacts {
            source_pdf: Some("jobs/source/source/input.pdf".to_string()),
            normalized_document_json: Some("jobs/source/ocr/document.v1.json".to_string()),
            ..JobArtifacts::default()
        },
    );
    source_job.request_payload.ocr.provider = "paddle".to_string();
    source_job.request_payload.ocr.credential_ref = "env:RETAIN_PADDLE_API_TOKEN".into();
    source_job.request_payload.translation.credential_ref = "env:RETAIN_TRANSLATION_API_KEY".into();
    source_job.request_payload.ocr.paddle_token = token.clone();
    source_job.status = JobStatusKind::Succeeded;
    seed_ocr_checkpoint_files(&state, &source_job);
    state.db.save_job(&source_job).expect("save source job");

    let stored = stored_request_json(&state, "job-retry-stage-ocr-credential-source");
    assert_eq!(stored["ocr"]["paddle_token"], "");
    assert_eq!(stored["ocr"]["credential_ref"], format!("env:{ENV_NAME}"));
    assert_eq!(stored["translation"]["api_key"], "");
    assert_eq!(
        stored["translation"]["credential_ref"],
        "env:RETAIN_TRANSLATION_API_KEY"
    );
    assert!(!stored.to_string().contains(&token));
    assert!(!stored.to_string().contains("sk-rerun-test"));

    let loaded = state
        .db
        .get_job("job-retry-stage-ocr-credential-source")
        .expect("load source job");
    assert_eq!(loaded.request_payload.ocr.paddle_token, token);
    assert_eq!(loaded.request_payload.translation.api_key, "sk-rerun-test");

    let response = build_app(state.clone())
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/v1/jobs/job-retry-stage-ocr-credential-source/retry-stage")
                .header("X-API-Key", "test-key")
                .header("Content-Type", "application/json")
                .body(Body::from(json!({ "stage": "translation" }).to_string()))
                .expect("retry stage request"),
        )
        .await
        .expect("retry stage response");

    assert_eq!(response.status(), StatusCode::OK);
    let payload = read_json(response).await;
    let retry_job_id = payload["data"]["job_id"]
        .as_str()
        .expect("retry job id")
        .to_string();
    let retry_job = state.db.get_job(&retry_job_id).expect("retry job");
    assert_eq!(retry_job.request_payload.ocr.provider, "paddle");
    assert_eq!(retry_job.request_payload.ocr.paddle_token, token);
    assert_eq!(
        retry_job.request_payload.translation.api_key,
        "sk-rerun-test"
    );
    assert_eq!(
        retry_job.request_payload.ocr.credential_ref,
        format!("env:{ENV_NAME}")
    );

    // The derived job is redacted again on write; retries must never persist
    // the resolved plaintext credentials.
    let retry_stored = stored_request_json(&state, &retry_job_id);
    assert_eq!(retry_stored["ocr"]["paddle_token"], "");
    assert_eq!(retry_stored["translation"]["api_key"], "");
    assert!(!retry_stored.to_string().contains(&token));
    assert!(!retry_stored.to_string().contains("sk-rerun-test"));
}

fn stored_request_json(state: &crate::AppState, job_id: &str) -> serde_json::Value {
    let connection =
        rusqlite::Connection::open(&state.config.jobs_db_path).expect("open jobs database");
    let raw: String = connection
        .query_row(
            "SELECT request_json FROM jobs WHERE job_id = ?1",
            [job_id],
            |row| row.get(0),
        )
        .expect("stored request_json");
    serde_json::from_str(&raw).expect("valid request_json")
}

#[tokio::test]
async fn retry_stage_route_creates_render_job_by_default() {
    let state = test_state("retry-stage-render");
    let mut source_job = source_job_with_artifacts(
        "job-retry-stage-render-source",
        JobArtifacts {
            source_pdf: Some("jobs/source/source/input.pdf".to_string()),
            normalized_document_json: Some("jobs/source/ocr/document.v1.json".to_string()),
            translations_dir: Some("jobs/source/translated".to_string()),
            ..JobArtifacts::default()
        },
    );
    source_job.status = JobStatusKind::Succeeded;
    state.db.save_job(&source_job).expect("save source job");

    let response = build_app(state.clone())
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/v1/jobs/job-retry-stage-render-source/retry-stage")
                .header("X-API-Key", "test-key")
                .header("Content-Type", "application/json")
                .body(Body::from(json!({ "stage": "render" }).to_string()))
                .expect("retry render request"),
        )
        .await
        .expect("retry render response");

    assert_eq!(response.status(), StatusCode::OK);
    let payload = read_json(response).await;
    assert_eq!(payload["data"]["workflow"], "render");
    assert_eq!(payload["data"]["rerun_stages"], json!(["render"]));
    let retry_job_id = payload["data"]["job_id"].as_str().expect("job id");
    assert_ne!(retry_job_id, "job-retry-stage-render-source");
    let retry_job = state.db.get_job(retry_job_id).expect("retry job");
    assert_eq!(retry_job.workflow, crate::models::WorkflowKind::Render);
    assert_eq!(
        retry_job.request_payload.source.artifact_job_id,
        "job-retry-stage-render-source"
    );
}

#[tokio::test]
async fn retry_stage_route_allows_in_place_render_when_requested() {
    let state = test_state("retry-stage-render-in-place");
    let mut source_job = source_job_with_artifacts(
        "job-retry-stage-render-in-place",
        JobArtifacts {
            source_pdf: Some("jobs/source/source/input.pdf".to_string()),
            normalized_document_json: Some("jobs/source/ocr/document.v1.json".to_string()),
            translations_dir: Some("jobs/source/translated".to_string()),
            output_pdf: Some("jobs/source/output/old.pdf".to_string()),
            ..JobArtifacts::default()
        },
    );
    source_job.status = JobStatusKind::Succeeded;
    state.db.save_job(&source_job).expect("save source job");

    let response = build_app(state.clone())
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/v1/jobs/job-retry-stage-render-in-place/retry-stage")
                .header("X-API-Key", "test-key")
                .header("Content-Type", "application/json")
                .body(Body::from(
                    json!({
                        "stage": "render",
                        "create_new_job": false
                    })
                    .to_string(),
                ))
                .expect("retry render in place request"),
        )
        .await
        .expect("retry render in place response");

    assert_eq!(response.status(), StatusCode::OK);
    let payload = read_json(response).await;
    assert_eq!(payload["data"]["job_id"], "job-retry-stage-render-in-place");
    assert_eq!(payload["data"]["workflow"], "render");
    let retry_job = state
        .db
        .get_job("job-retry-stage-render-in-place")
        .expect("retry job");
    assert_eq!(retry_job.workflow, crate::models::WorkflowKind::Render);
    assert_eq!(retry_job.status, JobStatusKind::Queued);
    assert!(retry_job
        .artifacts
        .as_ref()
        .expect("artifacts")
        .output_pdf
        .is_none());
}

#[tokio::test]
async fn retry_stage_route_applies_overrides_for_in_place_render() {
    let state = test_state("retry-stage-render-in-place-overrides");
    let mut source_job = source_job_with_artifacts(
        "job-retry-stage-render-in-place-overrides",
        JobArtifacts {
            source_pdf: Some("jobs/source/source/input.pdf".to_string()),
            normalized_document_json: Some("jobs/source/ocr/document.v1.json".to_string()),
            translations_dir: Some("jobs/source/translated".to_string()),
            output_pdf: Some("jobs/source/output/old.pdf".to_string()),
            ..JobArtifacts::default()
        },
    );
    source_job.status = JobStatusKind::Succeeded;
    source_job.request_payload.render.compile_workers = 1;
    source_job.request_payload.render.render_mode = "overlay".to_string();
    source_job.request_payload.runtime.timeout_seconds = 10;
    state.db.save_job(&source_job).expect("save source job");

    let response = build_app(state.clone())
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/v1/jobs/job-retry-stage-render-in-place-overrides/retry-stage")
                .header("X-API-Key", "test-key")
                .header("Content-Type", "application/json")
                .body(Body::from(
                    json!({
                        "stage": "render",
                        "create_new_job": false,
                        "overrides": {
                            "render": {
                                "render_mode": "typst",
                                "compile_workers": 8,
                                "toc_mode": "replace",
                                "symbol_replace": false,
                                "rpr_font_weight": 400,
                                "body_font_size_factor": 0.9,
                                "body_leading_factor": 1.2
                            },
                            "runtime": {
                                "timeout_seconds": 120
                            }
                        }
                    })
                    .to_string(),
                ))
                .expect("retry render in place request"),
        )
        .await
        .expect("retry render in place response");

    assert_eq!(response.status(), StatusCode::OK);
    let payload = read_json(response).await;
    assert_eq!(
        payload["data"]["job_id"],
        "job-retry-stage-render-in-place-overrides"
    );
    let retry_job = state
        .db
        .get_job("job-retry-stage-render-in-place-overrides")
        .expect("retry job");
    assert_eq!(retry_job.request_payload.render.render_mode, "typst");
    assert_eq!(retry_job.request_payload.render.compile_workers, 8);
    assert_eq!(
        retry_job.request_payload.render.toc_mode.as_deref(),
        Some("replace")
    );
    assert_eq!(retry_job.request_payload.render.symbol_replace, Some(false));
    assert_eq!(retry_job.request_payload.render.rpr_font_weight, Some(400));
    assert_eq!(retry_job.request_payload.render.body_font_size_factor, 0.9);
    assert_eq!(retry_job.request_payload.render.body_leading_factor, 1.2);
    assert_eq!(retry_job.request_payload.runtime.timeout_seconds, 120);
    assert_eq!(
        retry_job.request_payload.runtime.job_id,
        "job-retry-stage-render-in-place-overrides"
    );
}

#[tokio::test]
async fn in_place_render_rejects_unsafe_overrides_and_restores_previous_pdf() {
    for (index, overrides) in [
        json!({"render": {"translated_pdf_name": "../escape.pdf"}}),
        json!({"render": {"source_cleanup_strategy": "unknown"}}),
        json!({"ocr": {"options": {"command": "forbidden"}}}),
        json!({"runtime": {"timeout_seconds": 0}}),
        json!({"render": {"toc_mode": "invalid"}}),
        json!({"render": {"rpr_font_weight": 350}}),
    ]
    .into_iter()
    .enumerate()
    {
        let state = test_state(&format!("phase0-inplace-invalid-{index}"));
        let output = "jobs/source/rendered/old.pdf";
        let source_job = source_job_with_artifacts(
            "phase0-render",
            JobArtifacts {
                source_pdf: Some("jobs/source/source/input.pdf".into()),
                normalized_document_json: Some("jobs/source/ocr/document.v1.json".into()),
                translations_dir: Some("jobs/source/translated".into()),
                output_pdf: Some(output.into()),
                ..Default::default()
            },
        );
        let mut source_job = source_job;
        source_job.status = JobStatusKind::Succeeded;
        seed_ocr_checkpoint_files(&state, &source_job);
        let path = state.config.data_root.join(output);
        std::fs::create_dir_all(path.parent().unwrap()).unwrap();
        std::fs::write(&path, b"original pdf").unwrap();
        state.db.save_job(&source_job).unwrap();
        let response = build_app(state.clone())
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/v1/jobs/phase0-render/retry-stage")
                    .header("X-API-Key", "test-key")
                    .header("Content-Type", "application/json")
                    .body(Body::from(
                        json!({"stage": "render", "create_new_job": false, "overrides": overrides})
                            .to_string(),
                    ))
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(
            response.status(),
            StatusCode::BAD_REQUEST,
            "overrides={overrides}"
        );
        assert_eq!(std::fs::read(path).unwrap(), b"original pdf");
        assert_eq!(
            state.db.get_job("phase0-render").unwrap().status,
            JobStatusKind::Succeeded
        );
    }
}

#[tokio::test]
async fn translation_stage_retry_forwards_bypass_cache_without_force_full_reprocess() {
    let _env = ScopedEnvVars::set_many(&[("RETAIN_TRANSLATION_API_KEY", "sk-rerun-test")]);
    let state = test_state("retry-stage-translation-bypass-cache");
    let mut source_job = source_job_with_artifacts(
        "job-retry-bypass-source",
        JobArtifacts {
            source_pdf: Some("jobs/job-retry-bypass-source/source/input.pdf".into()),
            normalized_document_json: Some("jobs/job-retry-bypass-source/ocr/document.v1.json".into()),
            ..Default::default()
        },
    );
    source_job.status = JobStatusKind::Succeeded;
    source_job
        .request_payload
        .translation
        .options
        .insert("repair_profile".to_string(), json!("fast"));
    seed_ocr_checkpoint_files(&state, &source_job);
    state.db.save_job(&source_job).expect("save source job");

    // 1. Top-level bypass_cache: true (with force_full_reprocess omitted/false)
    let response = build_app(state.clone())
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/v1/jobs/job-retry-bypass-source/retry-stage")
                .header("X-API-Key", "test-key")
                .header("Content-Type", "application/json")
                .body(Body::from(
                    json!({
                        "stage": "translation",
                        "bypass_cache": true,
                        "overrides": {
                            "translation": {
                                "options": {
                                    "custom_flag": "keep"
                                }
                            }
                        }
                    })
                    .to_string(),
                ))
                .expect("retry translation request"),
        )
        .await
        .expect("retry translation response");

    assert_eq!(response.status(), StatusCode::OK);
    let payload = read_json(response).await;
    let retry_job_id = payload["data"]["job_id"]
        .as_str()
        .expect("retry job id")
        .to_string();
    let retry_job = state.db.get_job(&retry_job_id).expect("load retry job");
    assert!(!retry_job.request_payload.ocr.no_cache);
    assert_eq!(
        retry_job
            .request_payload
            .translation
            .options
            .get("bypass_cache"),
        Some(&json!(true))
    );
    // Existing options are preserved when merging overrides.translation.options.
    assert_eq!(
        retry_job
            .request_payload
            .translation
            .options
            .get("repair_profile"),
        Some(&json!("fast"))
    );
    assert_eq!(
        retry_job
            .request_payload
            .translation
            .options
            .get("custom_flag"),
        Some(&json!("keep"))
    );
}

#[tokio::test]
async fn in_place_render_retry_updates_render_config_json_snapshot() {
    let state = test_state("retry-stage-render-config-sync");
    let job_id = "job-render-config-sync";
    let job_root = state.config.output_root.join(job_id);
    let output_rel = format!("jobs/{job_id}/rendered/book.pdf");
    let output_abs = state.config.data_root.join(&output_rel);
    std::fs::create_dir_all(output_abs.parent().unwrap()).unwrap();
    std::fs::write(&output_abs, b"old-pdf").unwrap();

    let render_config_path = job_root.join("artifacts").join("render_config.json");
    std::fs::create_dir_all(render_config_path.parent().unwrap()).unwrap();
    std::fs::write(
        &render_config_path,
        serde_json::to_string_pretty(&json!({
            "schema_version": "render_config.v1",
            "source": "rust_api_resolved_job_spec",
            "job_id": job_id,
            "workflow": "book",
            "render": {
                "render_mode": "overlay",
                "body_font_size_factor": 1.0,
                "body_leading_factor": 1.0
            }
        }))
        .unwrap(),
    )
    .unwrap();

    let mut source_job = source_job_with_artifacts(
        job_id,
        JobArtifacts {
            job_root: Some(format!("jobs/{job_id}")),
            source_pdf: Some(format!("jobs/{job_id}/source/input.pdf")),
            normalized_document_json: Some(format!("jobs/{job_id}/ocr/document.v1.json")),
            translations_dir: Some(format!("jobs/{job_id}/translated")),
            output_pdf: Some(output_rel),
            render_config_json: Some(format!("jobs/{job_id}/artifacts/render_config.json")),
            ..Default::default()
        },
    );
    source_job.status = JobStatusKind::Succeeded;
    seed_ocr_checkpoint_files(&state, &source_job);
    let manifest_abs = state
        .config
        .data_root
        .join(format!("jobs/{job_id}/translated/translation-manifest.json"));
    std::fs::create_dir_all(manifest_abs.parent().unwrap()).unwrap();
    std::fs::write(&manifest_abs, br#"{"pages":[]}"#).unwrap();
    state.db.save_job(&source_job).expect("save source job");

    let response = build_app(state.clone())
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/v1/jobs/{job_id}/retry-stage"))
                .header("X-API-Key", "test-key")
                .header("Content-Type", "application/json")
                .body(Body::from(
                    json!({
                        "stage": "render",
                        "create_new_job": false,
                        "overrides": {
                            "render": {
                                "body_font_size_factor": 1.25,
                                "body_leading_factor": 1.3,
                                "typst_font_family": "Source Han Serif SC"
                            }
                        }
                    })
                    .to_string(),
                ))
                .expect("in-place render retry request"),
        )
        .await
        .expect("in-place render retry response");
    assert_eq!(response.status(), StatusCode::OK);

    let updated_raw = std::fs::read_to_string(&render_config_path).expect("read render_config");
    let updated: serde_json::Value =
        serde_json::from_str(&updated_raw).expect("parse render_config");
    assert_eq!(updated["schema_version"], "render_config.v1");
    assert_eq!(updated["job_id"], job_id);
    assert_eq!(updated["render"]["body_font_size_factor"], 1.25);
    assert_eq!(updated["render"]["body_leading_factor"], 1.3);
    assert_eq!(updated["render"]["typst_font_family"], "Source Han Serif SC");
}
