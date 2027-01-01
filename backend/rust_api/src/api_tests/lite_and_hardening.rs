use std::collections::HashSet;
use std::fs;
use std::sync::Arc;

use axum::body::Body;
use axum::http::{Request, StatusCode};
use serde_json::json;
use tower::util::ServiceExt;

use crate::api_tests::jobs_common::{minimal_pdf_bytes, read_json, test_state};
use crate::app::{build_app, build_simple_app, build_state};
use crate::db::{IdempotencyClaim, IdempotencyScope};
use crate::models::{
    CreateJobInput, JobArtifacts, JobSnapshot, JobStatusKind, OcrProviderDiagnostics,
    OcrProviderKind, UploadRecord, WorkflowKind,
};
use crate::services::artifacts::build_markdown_bundle_for_job;

#[tokio::test]
async fn explicit_job_id_collision_returns_409_without_clobbering_existing_config() {
    let state = test_state("explicit-job-id-conflict");
    let app = build_app(state.clone());

    let upload_path = state.config.uploads_dir.join("up-1/source.pdf");
    fs::create_dir_all(upload_path.parent().unwrap()).unwrap();
    let pdf = minimal_pdf_bytes(595, 842);
    fs::write(&upload_path, &pdf).unwrap();
    let upload = UploadRecord {
        upload_id: "up-1".to_string(),
        filename: "source.pdf".to_string(),
        stored_path: upload_path.to_string_lossy().to_string(),
        bytes: pdf.len() as u64,
        page_count: 1,
        uploaded_at: crate::models::now_iso(),
        developer_mode: false,
        content_hash: crate::db::documents::sha256_hex(&pdf),
    };
    state.db.save_upload(&upload).unwrap();

    let payload = |render_mode: &str| {
        json!({
            "workflow": "book",
            "source": { "upload_id": "up-1" },
            "ocr": {
                "provider": "paddle",
                "paddle_token": "paddle-secret",
                "paddle_api_url": "https://paddle.example.com"
            },
            "translation": {
                "api_key": "sk-secret",
                "model": "deepseek-flash",
                "base_url": "https://api.deepseek.com/v1"
            },
            "render": { "render_mode": render_mode },
            "runtime": { "job_id": "explicit-fixed-id" }
        })
        .to_string()
    };

    let first = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/v1/jobs")
                .header("X-API-Key", "test-key")
                .header("content-type", "application/json")
                .body(Body::from(payload("overlay")))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(first.status(), StatusCode::OK);
    let render_config_path = state
        .config
        .output_root
        .join("explicit-fixed-id/artifacts/render_config.json");
    let first_config = fs::read_to_string(&render_config_path).unwrap();
    assert!(first_config.contains("\"overlay\""));

    let second = app
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/v1/jobs")
                .header("X-API-Key", "test-key")
                .header("content-type", "application/json")
                .body(Body::from(payload("typst")))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(second.status(), StatusCode::CONFLICT);
    let body = read_json(second).await;
    assert_eq!(body["error"]["code"], "job_id_conflict");
    // Existing job's render_config.json MUST NOT have been overwritten!
    assert_eq!(
        fs::read_to_string(&render_config_path).unwrap(),
        first_config
    );
}

#[tokio::test]
async fn idempotency_crash_recovery_avoids_24h_lockout_and_replays_linked_job() {
    let state = test_state("idempotency-crash-recovery");
    let now = chrono::Utc::now();

    // 1. Unlinked stale processing key (crash before job creation) is deleted on startup.
    let unlinked_scope = IdempotencyScope {
        owner_user_id: "local",
        route: "POST /api/v1/jobs",
        key: "crashed-before-job",
        request_scope_sha256: "scope-a",
    };
    assert_eq!(
        state
            .db
            .claim_idempotency_key(
                unlinked_scope.clone(),
                "payload-a",
                now,
                chrono::Duration::hours(24)
            )
            .unwrap(),
        IdempotencyClaim::Claimed
    );

    // 2. Job-linked stale processing key (crash after job creation, before response persist).
    let linked_scope = IdempotencyScope {
        owner_user_id: "local",
        route: "POST /api/v1/jobs",
        key: "crashed-after-job",
        request_scope_sha256: "scope-b",
    };
    assert_eq!(
        state
            .db
            .claim_idempotency_key(
                linked_scope.clone(),
                "payload-b",
                now,
                chrono::Duration::hours(24)
            )
            .unwrap(),
        IdempotencyClaim::Claimed
    );
    state
        .db
        .link_idempotency_job(linked_scope.clone(), "job-linked-1")
        .unwrap();

    // Simulate server restart via build_state.
    let restarted = build_state(Arc::clone(&state.config)).expect("restart state");

    // Unlinked key is immediately reclaimable (no 24h lockout!).
    assert_eq!(
        restarted
            .db
            .claim_idempotency_key(
                unlinked_scope,
                "payload-a",
                now,
                chrono::Duration::hours(24)
            )
            .unwrap(),
        IdempotencyClaim::Claimed
    );
    // Job-linked key recovers the existing job_id instead of spawning a duplicate.
    assert_eq!(
        restarted
            .db
            .claim_idempotency_key(
                linked_scope,
                "payload-b",
                now,
                chrono::Duration::hours(24)
            )
            .unwrap(),
        IdempotencyClaim::RecoveredJob("job-linked-1".to_string())
    );
}

#[tokio::test]
async fn execution_generation_prevents_stale_worker_from_overwriting_canceled_job() {
    let state = test_state("execution-generation-guard");
    let mut job = JobSnapshot::new(
        "job-gen-guard".to_string(),
        CreateJobInput::default(),
        vec!["python".to_string()],
    );
    job.status = JobStatusKind::Running;
    state.db.save_job(&job).unwrap();
    let stale_worker_snapshot = state.db.get_job("job-gen-guard").unwrap();
    assert_eq!(stale_worker_snapshot.execution_generation, 1);

    // Cancel bumps execution_generation to 2 and persists Canceled.
    let response = build_app(state.clone())
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/v1/jobs/job-gen-guard/cancel")
                .header("X-API-Key", "test-key")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(response.status(), StatusCode::OK);
    let canceled = state.db.get_job("job-gen-guard").unwrap();
    assert_eq!(canceled.status, JobStatusKind::Canceled);
    assert_eq!(canceled.execution_generation, 2);

    // Late worker from generation 1 tries to persist Succeeded -> MUST BE REJECTED!
    let mut late_success = stale_worker_snapshot;
    late_success.status = JobStatusKind::Succeeded;
    late_success.stage = Some("done".to_string());
    let applied = state
        .db
        .save_job_guarded(&late_success, true)
        .expect("guarded save");
    assert!(!applied, "stale generation write must be rejected");
    let after = state.db.get_job("job-gen-guard").unwrap();
    assert_eq!(after.status, JobStatusKind::Canceled);
    assert_eq!(after.execution_generation, 2);
}

#[tokio::test]
async fn list_jobs_filters_q_job_ids_and_provider_in_sql_before_pagination() {
    let state = test_state("list-jobs-sql-filter");
    let same_ts = "2026-12-31T10:00:00.000Z";

    for (idx, (job_id, provider, detail)) in [
        ("job-01-paddle", OcrProviderKind::Paddle, "alpha paddle"),
        ("job-02-paddle", OcrProviderKind::Paddle, "beta paddle"),
        ("job-03-mineru", OcrProviderKind::Mineru, "gamma needle mineru"),
        ("job-04-mineru", OcrProviderKind::Mineru, "delta mineru"),
    ]
    .into_iter()
    .enumerate()
    {
        let mut input = CreateJobInput::default();
        input.ocr.provider = format!("{provider:?}").to_lowercase();
        let mut job = JobSnapshot::new(job_id.to_string(), input, vec!["python".to_string()]);
        job.created_at = same_ts.to_string();
        // Give paddle jobs newer timestamps so they occupy raw page 1.
        job.updated_at = format!("2026-12-31T10:00:0{}.000Z", 9 - idx);
        job.stage_detail = Some(detail.to_string());
        job.artifacts = Some(JobArtifacts {
            ocr_provider_diagnostics: Some(OcrProviderDiagnostics {
                provider,
                ..OcrProviderDiagnostics::default()
            }),
            ..JobArtifacts::default()
        });
        state.db.save_job(&job).unwrap();
    }

    let app = build_app(state);

    // 1. Nonexistent job_ids must return 0 items (never unrelated jobs!).
    let resp = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/api/v1/jobs?job_ids=does-not-exist")
                .header("X-API-Key", "test-key")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(resp.status(), StatusCode::OK);
    let body = read_json(resp).await;
    assert_eq!(body["data"]["items"].as_array().unwrap().len(), 0);

    // 2. Provider filter must apply BEFORE limit=2 pagination even though raw top-2 are paddle!
    let resp = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/api/v1/jobs?provider=mineru&limit=2&offset=0")
                .header("X-API-Key", "test-key")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    let body = read_json(resp).await;
    let ids: Vec<&str> = body["data"]["items"]
        .as_array()
        .unwrap()
        .iter()
        .map(|item| item["job_id"].as_str().unwrap())
        .collect();
    assert_eq!(ids, vec!["job-03-mineru", "job-04-mineru"]);

    // 3. Free-text q filter applies in SQL before pagination.
    let resp = app
        .oneshot(
            Request::builder()
                .uri("/api/v1/jobs?q=needle&limit=1&offset=0")
                .header("X-API-Key", "test-key")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    let body = read_json(resp).await;
    let ids: Vec<&str> = body["data"]["items"]
        .as_array()
        .unwrap()
        .iter()
        .map(|item| item["job_id"].as_str().unwrap())
        .collect();
    assert_eq!(ids, vec!["job-03-mineru"]);
}

#[tokio::test]
async fn combined_events_exceed_10000_rows_and_preserve_stable_paging_across_late_child_event() {
    let state = test_state("events-10001-and-stable-paging");
    let parent_id = "job-many-events";
    let child_id = "job-many-events-ocr";

    let mut parent = JobSnapshot::new(
        parent_id.to_string(),
        CreateJobInput::default(),
        vec!["python".to_string()],
    );
    parent.status = JobStatusKind::Succeeded;
    parent.artifacts = Some(JobArtifacts {
        ocr_job_id: Some(child_id.to_string()),
        ..JobArtifacts::default()
    });
    state.db.save_job(&parent).unwrap();

    let mut child_input = CreateJobInput::default();
    child_input.workflow = WorkflowKind::Ocr;
    let child = JobSnapshot::new(child_id.to_string(), child_input, vec!["python".to_string()]);
    state.db.save_job(&child).unwrap();

    // Bulk-insert 10,001 DB events directly in a single transaction for speed.
    {
        let mut conn = rusqlite::Connection::open(&state.config.jobs_db_path).unwrap();
        let tx = conn.transaction().unwrap();
        let mut stmt = tx
            .prepare(
                "INSERT INTO events (job_id, seq, ts, level, stage, event, event_type, message)
                 VALUES (?1, ?2, ?3, 'info', 'translating', 'stage_progress', 'stage_progress', ?4)",
            )
            .unwrap();
        for seq in 1..=10_000i64 {
            stmt.execute(rusqlite::params![
                parent_id,
                seq,
                format!("2026-12-31T10:00:{:02}.{:03}Z", (seq / 1000) % 60, seq % 1000),
                format!("step {seq}"),
            ])
            .unwrap();
        }
        stmt.execute(rusqlite::params![
            parent_id,
            10_001i64,
            "2026-12-31T10:59:59.000Z",
            "final terminal event 10001",
        ])
        .unwrap();
        drop(stmt);
        tx.commit().unwrap();
    }

    let app = build_app(state.clone());

    // Fetch page 1 (offset=0, limit=50)
    let page1_resp = app
        .clone()
        .oneshot(
            Request::builder()
                .uri(format!("/api/v1/jobs/{parent_id}/events?limit=50&offset=0"))
                .header("X-API-Key", "test-key")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    let page1 = read_json(page1_resp).await;
    let page1_items = page1["data"]["items"].as_array().unwrap();
    assert_eq!(page1_items.len(), 50);
    let page1_ids: HashSet<String> = page1_items
        .iter()
        .map(|item| item["payload"]["event_id"].as_str().unwrap().to_string())
        .collect();
    assert_eq!(page1_ids.len(), 50);

    // Append a late OCR child event with an EARLIER wall-clock timestamp between pages!
    {
        let conn = rusqlite::Connection::open(&state.config.jobs_db_path).unwrap();
        conn.execute(
            "INSERT INTO events (job_id, seq, ts, level, stage, event, event_type, message)
             VALUES (?1, 1, '2026-01-01T00:00:00.000Z', 'info', 'ocr_processing', 'stage_progress', 'stage_progress', 'late child event')",
            rusqlite::params![child_id],
        )
        .unwrap();
    }

    // Fetch page 2 (offset=50, limit=50): MUST NOT duplicate any event from page 1!
    let page2_resp = app
        .clone()
        .oneshot(
            Request::builder()
                .uri(format!("/api/v1/jobs/{parent_id}/events?limit=50&offset=50"))
                .header("X-API-Key", "test-key")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    let page2 = read_json(page2_resp).await;
    let page2_items = page2["data"]["items"].as_array().unwrap();
    assert_eq!(page2_items.len(), 50);
    for item in page2_items {
        let id = item["payload"]["event_id"].as_str().unwrap();
        assert!(
            !page1_ids.contains(id),
            "late child event must not shift page 1 item {id} into page 2"
        );
    }

    // Fetch tail past 10,000: row 10,001 AND the late child event are both visible!
    let tail_resp = app
        .oneshot(
            Request::builder()
                .uri(format!("/api/v1/jobs/{parent_id}/events?limit=50&offset=10000"))
                .header("X-API-Key", "test-key")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    let tail = read_json(tail_resp).await;
    let tail_items = tail["data"]["items"].as_array().unwrap();
    assert_eq!(tail_items.len(), 2);
    assert_eq!(tail_items[0]["message"], "final terminal event 10001");
    assert_eq!(tail_items[1]["message"], "late child event");
}

#[tokio::test]
async fn markdown_bundle_caches_include_job_dir_variants_separately() {
    let state = test_state("md-bundle-separate-cache");
    let job_root = state.config.output_root.join("job-md-zip");
    fs::create_dir_all(job_root.join("md")).unwrap();
    fs::write(job_root.join("md/full.md"), "# Hello\nWorld\n").unwrap();

    let mut job = JobSnapshot::new(
        "job-md-zip".to_string(),
        CreateJobInput::default(),
        Vec::new(),
    );
    job.status = JobStatusKind::Succeeded;
    job.artifacts = Some(JobArtifacts {
        job_root: Some(job_root.to_string_lossy().into_owned()),
        ..JobArtifacts::default()
    });
    state.db.save_job(&job).unwrap();

    let (_, flat_path) =
        build_markdown_bundle_for_job(&state.db, &state.config.data_root, &job, false).unwrap();
    let (_, with_dir_path) =
        build_markdown_bundle_for_job(&state.db, &state.config.data_root, &job, true).unwrap();

    assert_ne!(
        flat_path, with_dir_path,
        "include_job_dir=false and true must use separate cache files"
    );

    let mut flat_zip = zip::ZipArchive::new(fs::File::open(&flat_path).unwrap()).unwrap();
    assert!(flat_zip.by_name("markdown/full.md").is_ok());

    let mut dir_zip = zip::ZipArchive::new(fs::File::open(&with_dir_path).unwrap()).unwrap();
    assert!(dir_zip.by_name("job-md-zip-markdown/full.md").is_ok());
}

#[tokio::test]
async fn simple_api_translate_bundle_rewrites_links_to_full_api_port_and_enforces_upload_limit() {
    let mut state = test_state("simple-api-links");
    let mut cfg = (*state.config).clone();
    cfg.port = 41000;
    cfg.simple_port = 42000;
    cfg.upload_max_bytes = 2048;
    state.config = Arc::new(cfg);

    let simple_app = build_simple_app(state.clone());
    let boundary = "SIMPLEBOUNDARY";

    let build_multipart = |pdf_bytes: &[u8]| {
        let mut body = Vec::new();
        for (name, val) in [
            ("provider", "paddle"),
            ("paddle_token", "paddle-secret"),
            ("api_key", "sk-secret"),
            ("model", "deepseek-flash"),
            ("base_url", "https://api.deepseek.com/v1"),
        ] {
            body.extend_from_slice(
                format!(
                    "--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{val}\r\n"
                )
                .as_bytes(),
            );
        }
        body.extend_from_slice(
            format!(
                "--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"paper.pdf\"\r\nContent-Type: application/pdf\r\n\r\n"
            )
            .as_bytes(),
        );
        body.extend_from_slice(pdf_bytes);
        body.extend_from_slice(format!("\r\n--{boundary}--\r\n").as_bytes());
        body
    };

    // 1. Oversized file (> 2048 bytes) is rejected during bounded streaming without leaking temp files.
    let oversized = vec![b'x'; 4096];
    let resp = simple_app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/v1/translate/bundle")
                .header("X-API-Key", "test-key")
                .header("host", "127.0.0.1:42000")
                .header(
                    "content-type",
                    format!("multipart/form-data; boundary={boundary}"),
                )
                .body(Body::from(build_multipart(&oversized)))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(resp.status(), StatusCode::BAD_REQUEST);
    let incoming_dir = state.config.uploads_dir.join(".incoming");
    if incoming_dir.exists() {
        assert_eq!(
            fs::read_dir(&incoming_dir).unwrap().count(),
            0,
            "spooled temp file must be cleaned up on oversized upload rejection"
        );
    }

    // 2. Valid small PDF submitted to simple_port (42000) returns links pointing to full API port (41000).
    let valid_pdf = minimal_pdf_bytes(595, 842);
    let resp = simple_app
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/v1/translate/bundle")
                .header("X-API-Key", "test-key")
                .header("host", "127.0.0.1:42000")
                .header(
                    "content-type",
                    format!("multipart/form-data; boundary={boundary}"),
                )
                .body(Body::from(build_multipart(&valid_pdf)))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(resp.status(), StatusCode::OK);
    let body = read_json(resp).await;
    let self_url = body["data"]["links"]["self_url"].as_str().unwrap();
    let events_url = body["data"]["links"]["events_url"].as_str().unwrap();
    let cancel_url = body["data"]["links"]["cancel_url"].as_str().unwrap();
    assert!(
        self_url.starts_with("http://127.0.0.1:41000/api/v1/jobs/"),
        "self_url must target full API port 41000, got {self_url}"
    );
    assert!(events_url.starts_with("http://127.0.0.1:41000/api/v1/jobs/"));
    assert!(cancel_url.starts_with("http://127.0.0.1:41000/api/v1/jobs/"));
}

#[tokio::test]
async fn capabilities_route_reports_lite_edition_and_retired_ai_service() {
    let state = test_state("capabilities-lite");
    let response = build_app(state)
        .oneshot(
            Request::builder()
                .uri("/api/v1/capabilities")
                .header("X-API-Key", "test-key")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(response.status(), StatusCode::OK);
    let body = read_json(response).await;
    assert_eq!(body["data"]["edition"], "lite");
    assert_eq!(body["data"]["supports_desktop_credential_ref"], true);
    assert_eq!(body["data"]["ai_service"]["configured"], false);
    assert_eq!(body["data"]["ai_service"]["has_llm_api_key"], false);
    assert_eq!(body["data"]["ai_service"]["retired"], true);
    assert!(body["data"]["desktop_credentials"].is_object());
    assert!(body["data"]["defaults"].is_object());
    assert!(body["data"]["render_engines"].is_object());
    assert!(body["data"]["ocr"].is_object());
    assert!(body["data"]["runtime_assets"].is_object());
}

#[tokio::test]
async fn health_endpoint_is_unauthenticated_and_exposes_lite_identity_fingerprint() {
    let state = test_state("health-identity-http");
    let (expected_instance_id, expected_data_root_id) =
        crate::app::instance_lock::compute_instance_id(&state.config.data_root);

    let response = build_app(state)
        .oneshot(
            Request::builder()
                .uri("/health")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(response.status(), StatusCode::OK);
    let body = read_json(response).await;
    assert_eq!(body["code"], 0);
    assert_eq!(body["data"]["status"], "up");
    assert_eq!(body["data"]["db"], "ok");
    assert_eq!(body["data"]["queue_depth"], 0);
    assert_eq!(body["data"]["running_jobs"], 0);
    assert!(body["data"]["provider_backends"].is_array());
    assert!(body["data"]["time"].is_string());
    assert_eq!(body["data"]["edition"], "lite");
    assert_eq!(body["data"]["instance_id"], expected_instance_id);
    assert_eq!(body["data"]["data_root_id"], expected_data_root_id);
}
