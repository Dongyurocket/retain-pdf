use std::fs;

use axum::body::to_bytes;
use axum::body::Body;
use axum::http::{Method, Request, StatusCode};
use tower::util::ServiceExt;

use super::jobs_common::{minimal_pdf_bytes, test_state};
use crate::app::build_app;
use crate::db::documents::sha256_hex;
use crate::models::domain::{now_iso, UploadRecord};

fn seed_document(state: &crate::AppState, content: &[u8]) -> String {
    let hash = sha256_hex(content);
    let upload_id = format!("up-{hash:.8}");
    let relative = format!("uploads/{upload_id}/paper.pdf");
    let absolute = state.config.data_root.join(&relative);
    if let Some(parent) = absolute.parent() {
        fs::create_dir_all(parent).expect("upload dir");
    }
    let file_bytes = if content.starts_with(b"%PDF") {
        content.to_vec()
    } else {
        minimal_pdf_bytes(200, 280)
    };
    fs::write(&absolute, &file_bytes).expect("write source pdf");
    let upload = UploadRecord {
        upload_id,
        filename: "光谱综述.pdf".to_string(),
        stored_path: absolute.to_string_lossy().to_string(),
        bytes: file_bytes.len() as u64,
        page_count: 12,
        uploaded_at: now_iso(),
        developer_mode: false,
        content_hash: hash.clone(),
    };
    state.db.save_upload(&upload).expect("save upload");
    state
        .db
        .upsert_document_from_upload(&upload)
        .expect("upsert document");
    hash
}

async fn json_response(response: axum::response::Response) -> serde_json::Value {
    let bytes = to_bytes(response.into_body(), usize::MAX)
        .await
        .expect("read body");
    serde_json::from_slice(&bytes).expect("parse json")
}

async fn assert_retired(
    app: axum::Router,
    method: Method,
    uri: &str,
    expected_feature: &str,
) {
    let response = app
        .oneshot(
            Request::builder()
                .method(method)
                .uri(uri)
                .header("X-API-Key", "test-key")
                .header("content-type", "application/json")
                .body(Body::from("{}"))
                .expect("request"),
        )
        .await
        .expect("retired response");
    assert_eq!(
        response.status(),
        StatusCode::GONE,
        "expected 410 Gone for {uri}"
    );
    let payload = json_response(response).await;
    assert_eq!(payload["code"], "feature_retired");
    assert_eq!(payload["data"]["feature"], expected_feature);
    assert_eq!(payload["data"]["replacement"], "PaperQuay");
    assert!(
        payload["message"]
            .as_str()
            .is_some_and(|text| !text.trim().is_empty()),
        "retired response must include human-readable message for {uri}"
    );
}

#[tokio::test]
async fn documents_list_and_patch_roundtrip() {
    let state = test_state("library-documents");
    let app = build_app(state.clone());
    let document_id = seed_document(&state, b"doc one");

    let response = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/api/v1/documents")
                .header("X-API-Key", "test-key")
                .body(Body::empty())
                .expect("request"),
        )
        .await
        .expect("list response");
    assert_eq!(response.status(), StatusCode::OK);
    let payload = json_response(response).await;
    assert_eq!(payload["data"]["documents"][0]["document_id"], document_id);
    assert_eq!(payload["data"]["total"], 1);
    assert_eq!(
        payload["data"]["documents"][0]["source_pdf_url"],
        format!("http://127.0.0.1:41000/api/v1/documents/{document_id}/source.pdf")
    );
    assert_eq!(
        payload["data"]["documents"][0]["cover_url"],
        format!("http://127.0.0.1:41000/api/v1/documents/{document_id}/cover")
    );
    assert_eq!(
        payload["data"]["documents"][0]["thumbnail_url"],
        format!("http://127.0.0.1:41000/api/v1/documents/{document_id}/thumbnail")
    );

    let response = app
        .clone()
        .oneshot(
            Request::builder()
                .method("PATCH")
                .uri(format!("/api/v1/documents/{document_id}"))
                .header("X-API-Key", "test-key")
                .header("content-type", "application/json")
                .body(Body::from(
                    serde_json::json!({
                        "reading_status": "reading",
                        "tags": ["化学", "光谱"]
                    })
                    .to_string(),
                ))
                .expect("request"),
        )
        .await
        .expect("patch response");
    assert_eq!(response.status(), StatusCode::OK);
    let payload = json_response(response).await;
    assert_eq!(payload["data"]["reading_status"], "reading");

    let response = app
        .clone()
        .oneshot(
            Request::builder()
                .method("PATCH")
                .uri(format!("/api/v1/documents/{document_id}"))
                .header("X-API-Key", "test-key")
                .header("content-type", "application/json")
                .body(Body::from(
                    serde_json::json!({"reading_status": "nonsense"}).to_string(),
                ))
                .expect("request"),
        )
        .await
        .expect("bad patch response");
    assert_eq!(response.status(), StatusCode::BAD_REQUEST);
}

#[tokio::test]
async fn retired_kb_and_qa_routes_return_honest_410_gone() {
    let state = test_state("retired-kb-qa-routes");
    let app = build_app(state);

    let cases = [
        (Method::POST, "/api/v1/ai/ask", "ai_ask"),
        (
            Method::POST,
            "/api/v1/jobs/job-1/reader/ai/chat",
            "reader_ai_chat",
        ),
        (Method::GET, "/api/v1/search?q=test", "library_search"),
        (Method::GET, "/api/v1/favorites", "favorites"),
        (Method::POST, "/api/v1/favorites", "favorites"),
        (Method::PATCH, "/api/v1/favorites/fav-1", "favorites"),
        (Method::DELETE, "/api/v1/favorites/fav-1", "favorites"),
        (Method::GET, "/api/v1/collections", "collections"),
        (Method::POST, "/api/v1/collections", "collections"),
        (Method::PATCH, "/api/v1/collections/col-1", "collections"),
        (Method::DELETE, "/api/v1/collections/col-1", "collections"),
        (
            Method::POST,
            "/api/v1/collections/col-1/documents",
            "collections",
        ),
        (
            Method::DELETE,
            "/api/v1/collections/col-1/documents/doc-1",
            "collections",
        ),
        (Method::GET, "/api/v1/ai/conversations", "ai_conversations"),
        (Method::POST, "/api/v1/ai/conversations", "ai_conversations"),
        (
            Method::GET,
            "/api/v1/ai/conversations/conv-1",
            "ai_conversations",
        ),
        (
            Method::PATCH,
            "/api/v1/ai/conversations/conv-1",
            "ai_conversations",
        ),
        (
            Method::DELETE,
            "/api/v1/ai/conversations/conv-1",
            "ai_conversations",
        ),
        (
            Method::POST,
            "/api/v1/ai/conversations/conv-1/messages",
            "ai_conversations",
        ),
        (Method::POST, "/api/v1/assets", "assets"),
        (Method::GET, "/api/v1/assets/deadbeef", "assets"),
        (Method::GET, "/api/v1/library/books", "library_books"),
        (Method::POST, "/api/v1/library/books/delete", "library_books"),
        (Method::GET, "/api/v1/library/books/job-1", "library_books"),
        (
            Method::DELETE,
            "/api/v1/library/books/job-1",
            "library_books",
        ),
        (
            Method::GET,
            "/api/v1/library/books/job-1/cover",
            "library_books",
        ),
        (
            Method::GET,
            "/api/v1/library/books/job-1/thumbnail",
            "library_books",
        ),
    ];

    for (method, uri, feature) in cases {
        assert_retired(app.clone(), method, uri, feature).await;
    }
}

#[tokio::test]
async fn document_lookup_by_historical_job_id() {
    let state = test_state("library-job-lookup");
    let app = build_app(state.clone());
    let document_id = seed_document(&state, b"doc job lookup");
    state
        .db
        .set_document_active_job(&document_id, "job-new", None)
        .expect("set active");
    {
        let conn = rusqlite::Connection::open(state.config.jobs_db_path.clone()).expect("open db");
        conn.execute(
            "INSERT INTO jobs (job_id, workflow, status_json, created_at, updated_at, command_json, request_json, log_tail_json, document_id)
             VALUES ('job-old', '\"book\"', '\"succeeded\"', '2026-01-01', '2026-01-01', '[]', '{}', '[]', ?1)",
            rusqlite::params![document_id],
        )
        .expect("insert historical job");
    }

    let response = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/api/v1/documents?job_id=job-old")
                .header("X-API-Key", "test-key")
                .body(Body::empty())
                .expect("request"),
        )
        .await
        .expect("lookup response");
    assert_eq!(response.status(), StatusCode::OK);
    let payload = json_response(response).await;
    assert_eq!(payload["data"]["documents"][0]["document_id"], document_id);
}

#[tokio::test]
async fn document_source_pdf_and_media_urls_work_without_job() {
    let state = test_state("library-document-source");
    let app = build_app(state.clone());
    let document_id = seed_document(&state, b"%PDF-seed-doc-source");

    let response = app
        .clone()
        .oneshot(
            Request::builder()
                .uri(format!("/api/v1/documents/{document_id}/source.pdf"))
                .header("X-API-Key", "test-key")
                .body(Body::empty())
                .expect("request"),
        )
        .await
        .expect("source response");
    assert_eq!(response.status(), StatusCode::OK);
    assert_eq!(
        response.headers().get("content-type").unwrap(),
        "application/pdf"
    );
    let bytes = to_bytes(response.into_body(), usize::MAX)
        .await
        .expect("read body");
    assert!(bytes.starts_with(b"%PDF"));

    let document_id = seed_document(&state, b"cover-doc-bytes");
    let response = app
        .clone()
        .oneshot(
            Request::builder()
                .uri(format!("/api/v1/documents/{document_id}/cover"))
                .header("X-API-Key", "test-key")
                .body(Body::empty())
                .expect("request"),
        )
        .await
        .expect("cover response");
    if response.status() == StatusCode::OK {
        assert_eq!(
            response.headers().get("content-type").unwrap(),
            "image/jpeg"
        );
        let cached = state
            .config
            .data_root
            .join("documents")
            .join(&document_id)
            .join("cover.jpg");
        assert!(cached.exists(), "cover should be cached under documents/");
    } else {
        assert_eq!(response.status(), StatusCode::INTERNAL_SERVER_ERROR);
    }
}

#[tokio::test]
async fn document_translate_reuses_upload_id() {
    let state = test_state("library-document-translate");
    let app = build_app(state.clone());
    let document_id = seed_document(&state, b"translate-from-library");
    let upload = state
        .db
        .find_upload_for_document(&document_id)
        .expect("lookup")
        .expect("upload exists");

    let response = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/v1/documents/{document_id}/translate"))
                .header("X-API-Key", "test-key")
                .header("content-type", "application/json")
                .header("host", "127.0.0.1:41000")
                .body(Body::from(
                    serde_json::json!({
                        "workflow": "book",
                        "ocr": {
                            "provider": "paddle",
                            "paddle_token": "paddle-test-token",
                            "paddle_api_url": "https://paddle.example.com"
                        },
                        "translation": {
                            "api_key": "sk-test",
                            "model": "deepseek-v4-flash",
                            "base_url": "https://api.deepseek.com/v1"
                        }
                    })
                    .to_string(),
                ))
                .expect("request"),
        )
        .await
        .expect("translate response");
    assert_eq!(response.status(), StatusCode::OK, "translate should queue");
    let payload = json_response(response).await;
    let job_id = payload["data"]["job_id"].as_str().expect("job_id");
    assert!(!job_id.is_empty());
    let job = state.db.get_job(job_id).expect("job saved");
    assert_eq!(job.upload_id.as_deref(), Some(upload.upload_id.as_str()));
}

#[tokio::test]
async fn document_translate_rejects_ocr_only_workflow() {
    let state = test_state("library-document-translate-reject");
    let app = build_app(state.clone());
    let document_id = seed_document(&state, b"reject-ocr-workflow");
    let response = app
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/api/v1/documents/{document_id}/translate"))
                .header("X-API-Key", "test-key")
                .header("content-type", "application/json")
                .body(Body::from(
                    serde_json::json!({
                        "workflow": "ocr",
                        "ocr": { "provider": "paddle", "paddle_token": "t" },
                        "translation": {
                            "api_key": "sk",
                            "model": "m",
                            "base_url": "https://api.example.com"
                        }
                    })
                    .to_string(),
                ))
                .expect("request"),
        )
        .await
        .expect("response");
    assert_eq!(response.status(), StatusCode::BAD_REQUEST);
}

#[tokio::test]
async fn delete_document_removes_everything_including_legacy_favorites_in_lite() {
    use crate::models::api::FavoriteRecord;
    use crate::models::{CreateJobInput, JobSnapshot, JobStatusKind};

    let state = test_state("library-delete-document");
    let app = build_app(state.clone());
    let document_id = seed_document(&state, b"doc delete");
    let mut job = JobSnapshot::new(
        "job-x".to_string(),
        CreateJobInput::default(),
        vec!["python".to_string()],
    );
    job.status = JobStatusKind::Succeeded;
    job.sync_runtime_state();
    state.db.save_job(&job).expect("save job");
    {
        let conn = rusqlite::Connection::open(state.config.jobs_db_path.clone()).expect("open db");
        conn.execute(
            "UPDATE jobs SET document_id = ?1 WHERE job_id = 'job-x'",
            rusqlite::params![document_id],
        )
        .expect("link job");
    }
    state
        .db
        .set_document_active_job(&document_id, "job-x", None)
        .expect("set active");

    // Seed a legacy favorite row directly in DB: in RetainPDF Lite, favorites are
    // retired so document deletion must succeed and clean up residual rows.
    let now = now_iso();
    state
        .db
        .save_favorite(&FavoriteRecord {
            favorite_id: "fav-legacy-1".to_string(),
            document_id: document_id.clone(),
            job_id: "job-x".to_string(),
            page_idx: 1,
            block_id: "p002-b0001".to_string(),
            char_start: None,
            char_end: None,
            kind: "sentence".to_string(),
            quote_text: "q".to_string(),
            translated_quote_text: String::new(),
            note: String::new(),
            asset_id: String::new(),
            rect_json: String::new(),
            created_at: now.clone(),
            updated_at: now,
        })
        .expect("seed legacy favorite");

    let response = app
        .clone()
        .oneshot(
            Request::builder()
                .method("DELETE")
                .uri(format!("/api/v1/documents/{document_id}"))
                .header("X-API-Key", "test-key")
                .body(Body::empty())
                .expect("request"),
        )
        .await
        .expect("delete document");
    assert_eq!(response.status(), StatusCode::OK);
    let payload = json_response(response).await;
    assert_eq!(payload["data"]["deleted"], true);
    assert!(payload["data"]["removed_jobs"]
        .as_array()
        .unwrap()
        .iter()
        .any(|v| v == "job-x"));

    assert!(state.db.get_document(&document_id).is_err());
    assert!(state.db.get_job("job-x").is_err());
    assert_eq!(
        state
            .db
            .favorites_count_for_document(&document_id)
            .expect("favorites count"),
        0,
        "residual favorites rows must be deleted with the document"
    );
    assert!(state
        .db
        .uploads_for_document(&document_id)
        .expect("uploads query")
        .is_empty());

    let response = app
        .oneshot(
            Request::builder()
                .method("DELETE")
                .uri("/api/v1/documents/nonexistent")
                .header("X-API-Key", "test-key")
                .body(Body::empty())
                .expect("request"),
        )
        .await
        .expect("delete missing");
    assert_eq!(response.status(), StatusCode::NOT_FOUND);
}

#[tokio::test]
async fn force_delete_document_cancels_running_worker_and_blocks_zombie_resurrection() {
    use crate::models::{CreateJobInput, JobSnapshot, JobStatusKind};

    let state = test_state("library-force-delete-running");
    let app = build_app(state.clone());
    let document_id = seed_document(&state, b"doc running force delete");

    #[cfg(windows)]
    let mut child = std::process::Command::new("powershell")
        .args(["-NoProfile", "-Command", "Start-Sleep -Seconds 30"])
        .spawn()
        .expect("spawn sleeping child");
    #[cfg(unix)]
    let mut child = {
        use std::os::unix::process::CommandExt;
        let mut cmd = std::process::Command::new("sleep");
        cmd.arg("30");
        unsafe {
            cmd.pre_exec(|| {
                if libc::setpgid(0, 0) != 0 {
                    return Err(std::io::Error::last_os_error());
                }
                Ok(())
            });
        }
        cmd.spawn().expect("spawn sleeping child")
    };
    let pid = child.id();

    let mut job = JobSnapshot::new(
        "job-running-force".to_string(),
        CreateJobInput::default(),
        vec!["python".to_string()],
    );
    job.status = JobStatusKind::Running;
    job.pid = Some(pid);
    #[cfg(windows)]
    {
        job.pid_created_at = crate::job_runner::query_process_creation_time(pid);
    }
    job.sync_runtime_state();
    state.db.save_job(&job).expect("save running job");
    {
        let conn = rusqlite::Connection::open(state.config.jobs_db_path.clone()).expect("open db");
        conn.execute(
            "UPDATE jobs SET document_id = ?1 WHERE job_id = 'job-running-force'",
            rusqlite::params![document_id],
        )
        .expect("link running job");
    }
    state
        .db
        .set_document_active_job(&document_id, "job-running-force", None)
        .expect("set active");

    // Without force=true, deleting a document with a running job must return 409.
    let blocked = app
        .clone()
        .oneshot(
            Request::builder()
                .method("DELETE")
                .uri(format!("/api/v1/documents/{document_id}"))
                .header("X-API-Key", "test-key")
                .body(Body::empty())
                .expect("request"),
        )
        .await
        .expect("blocked response");
    assert_eq!(blocked.status(), StatusCode::CONFLICT);

    // With force=true, the worker process is terminated and the document + job are removed.
    let forced = app
        .oneshot(
            Request::builder()
                .method("DELETE")
                .uri(format!("/api/v1/documents/{document_id}?force=true"))
                .header("X-API-Key", "test-key")
                .body(Body::empty())
                .expect("request"),
        )
        .await
        .expect("force delete response");
    assert_eq!(forced.status(), StatusCode::OK);
    let _ = child.wait();
    assert!(!crate::services::runtime_gateway::is_runtime_process_alive(
        pid
    ));
    assert!(state.db.get_job("job-running-force").is_err());

    // A late runtime progress persist from the killed worker must NOT resurrect the deleted job!
    let mut late = job.clone();
    late.status = JobStatusKind::Succeeded;
    let applied = crate::job_events::persist_job_with_resources_guarded(
        state.db.as_ref(),
        &state.config.data_root,
        &state.config.output_root,
        &late,
    )
    .expect("guarded persist");
    assert!(!applied, "late worker write must not resurrect deleted job");
    assert!(state.db.get_job("job-running-force").is_err());
}

#[tokio::test]
async fn delete_document_does_not_delete_cross_document_ocr_job_with_colliding_suffix() {
    use crate::models::{CreateJobInput, JobSnapshot, JobStatusKind, ResolvedJobSpec, WorkflowKind};

    // All external workflows (including standalone OCR) must reject explicit `-ocr` suffix upfront.
    assert!(ResolvedJobSpec::validate_explicit_job_id_for_workflow(
        "doc-a-ocr",
        &WorkflowKind::Book
    )
    .is_err());
    assert!(ResolvedJobSpec::validate_explicit_job_id_for_workflow(
        "doc-a-ocr",
        &WorkflowKind::Translate
    )
    .is_err());
    assert!(ResolvedJobSpec::validate_explicit_job_id_for_workflow(
        "doc-a-ocr",
        &WorkflowKind::Ocr
    )
    .is_err());
    assert!(ResolvedJobSpec::validate_explicit_job_id_for_workflow(
        "doc-a-OCR",
        &WorkflowKind::Ocr
    )
    .is_err());
    assert!(ResolvedJobSpec::validate_explicit_job_id_for_workflow(
        "doc-a-ocr",
        &WorkflowKind::Render
    )
    .is_err());

    let state = test_state("library-cross-doc-ocr-collision");
    let app = build_app(state.clone());
    let doc_a = seed_document(&state, b"document A content");
    let doc_b = seed_document(&state, b"document B content");

    let mut job_a = JobSnapshot::new(
        "shared-id".to_string(),
        CreateJobInput::default(),
        vec!["python".to_string()],
    );
    job_a.status = JobStatusKind::Succeeded;
    state.db.save_job(&job_a).expect("save doc A job");

    let mut ocr_input_b = CreateJobInput::default();
    ocr_input_b.workflow = WorkflowKind::Ocr;
    let mut job_b_ocr = JobSnapshot::new(
        "shared-id-ocr".to_string(),
        ocr_input_b,
        vec!["python".to_string()],
    );
    job_b_ocr.status = JobStatusKind::Succeeded;
    state.db.save_job(&job_b_ocr).expect("save doc B OCR job");

    {
        let conn = rusqlite::Connection::open(state.config.jobs_db_path.clone()).expect("open db");
        conn.execute(
            "UPDATE jobs SET document_id = ?1 WHERE job_id = 'shared-id'",
            rusqlite::params![doc_a],
        )
        .expect("link job_a to doc_a");
        conn.execute(
            "UPDATE jobs SET document_id = ?1 WHERE job_id = 'shared-id-ocr'",
            rusqlite::params![doc_b],
        )
        .expect("link job_b_ocr to doc_b");
    }

    let resp = app
        .oneshot(
            Request::builder()
                .method("DELETE")
                .uri(format!("/api/v1/documents/{doc_a}"))
                .header("X-API-Key", "test-key")
                .body(Body::empty())
                .expect("delete doc_a"),
        )
        .await
        .expect("delete response");
    assert_eq!(resp.status(), StatusCode::OK);
    assert!(state.db.get_job("shared-id").is_err(), "doc A job deleted");
    assert!(
        state.db.get_job("shared-id-ocr").is_ok(),
        "doc B's unrelated '-ocr' job must NOT be deleted when deleting doc A"
    );
}

#[tokio::test]
async fn deleting_documents_guard_blocks_new_derived_ocr_child_and_in_place_rerun() {
    use crate::db::documents::BeginDocumentDelete;
    use crate::db::{DerivedRunWrite, ReserveJobOutcome};
    use crate::models::{CreateJobInput, JobSnapshot, JobStatusKind, WorkflowKind};

    let state = test_state("deleting-documents-guard");
    let doc_id = seed_document(&state, b"doc under deletion");
    let upload = state
        .db
        .find_upload_for_document(&doc_id)
        .expect("find upload")
        .expect("upload exists");

    let mut existing = JobSnapshot::new(
        "job-existing-doc".to_string(),
        CreateJobInput::default(),
        vec!["python".to_string()],
    );
    existing.status = JobStatusKind::Succeeded;
    existing.upload_id = Some(upload.upload_id.clone());
    assert!(state.db.reserve_new_job(&existing).unwrap());

    let mut running_parent = JobSnapshot::new(
        "job-parent-del".to_string(),
        CreateJobInput::default(),
        vec!["python".to_string()],
    );
    running_parent.status = JobStatusKind::Running;
    running_parent.upload_id = Some(upload.upload_id.clone());
    assert!(state.db.reserve_new_job(&running_parent).unwrap());

    // Acquire short-transaction deletion eligibility guard.
    let guard = match state.db.begin_document_delete(&doc_id).unwrap() {
        BeginDocumentDelete::Acquired(g, _) => g,
        _ => panic!("expected BeginDocumentDelete::Acquired"),
    };
    assert!(state.db.verify_document_delete_guard(&guard).unwrap());

    // 1. Concurrent delete for same document is rejected.
    assert!(matches!(
        state.db.begin_document_delete(&doc_id).unwrap(),
        BeginDocumentDelete::AlreadyDeleting
    ));

    // 2. New main job for same document is blocked.
    let mut new_job = JobSnapshot::new(
        "job-blocked-new".to_string(),
        CreateJobInput::default(),
        vec!["python".to_string()],
    );
    new_job.upload_id = Some(upload.upload_id.clone());
    assert_eq!(
        state.db.reserve_new_job_checked(&new_job).unwrap(),
        ReserveJobOutcome::DocumentDeleting {
            document_id: doc_id.clone()
        }
    );

    // 3. Derived job for same document is blocked.
    let derived = JobSnapshot::new(
        "job-blocked-derived".to_string(),
        CreateJobInput::default(),
        vec!["python".to_string()],
    );
    assert_eq!(
        state.db.save_derived_job(&derived, "job-existing-doc").unwrap(),
        DerivedRunWrite::DocumentDeleting {
            document_id: doc_id.clone()
        }
    );

    // 4. OCR child creation for same document is blocked.
    let mut child_input = CreateJobInput::default();
    child_input.workflow = WorkflowKind::Ocr;
    let child = JobSnapshot::new(
        "job-parent-del-ocr".to_string(),
        child_input,
        vec!["ocr".to_string()],
    );
    assert!(
        !state
            .db
            .create_ocr_child_job(
                &running_parent.job_id,
                running_parent.execution_generation,
                &child
            )
            .unwrap(),
        "OCR child must be blocked while document is deleting"
    );

    // 5. In-place rerun reactivation (Succeeded -> Queued) is blocked.
    let mut reactivate = existing.clone();
    reactivate.execution_generation += 1;
    reactivate.status = JobStatusKind::Queued;
    assert!(
        !state.db.save_job_guarded(&reactivate, false).unwrap(),
        "in-place rerun reactivation must be blocked while document is deleting"
    );

    // Once guard drops, new jobs for the document are allowed again.
    drop(guard);
    assert_eq!(
        state.db.reserve_new_job_checked(&new_job).unwrap(),
        ReserveJobOutcome::Reserved
    );
}

#[tokio::test]
async fn ingest_only_document_survives_and_orphans_are_hidden() {
    let state = test_state("library-orphan");
    let app = build_app(state.clone());

    let ingest_only = seed_document(&state, b"ingest only doc");
    {
        let conn = rusqlite::Connection::open(state.config.jobs_db_path.clone()).expect("open db");
        conn.execute(
            "INSERT INTO documents (document_id, title, source_filename, page_count, bytes, added_at, updated_at)
             VALUES ('orphandoc0000', 'Zombie', 'zombie.pdf', 10, 1, '2026-01-01', '2026-01-01')",
            [],
        )
        .expect("insert orphan");
    }

    let response = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/api/v1/documents")
                .header("X-API-Key", "test-key")
                .body(Body::empty())
                .expect("request"),
        )
        .await
        .expect("list response");
    let payload = json_response(response).await;
    let ids: Vec<&str> = payload["data"]["documents"]
        .as_array()
        .unwrap()
        .iter()
        .map(|d| d["document_id"].as_str().unwrap())
        .collect();
    assert!(ids.contains(&ingest_only.as_str()), "ingest-only doc must stay");
    assert!(!ids.contains(&"orphandoc0000"), "orphan doc must be hidden");
}

#[tokio::test]
async fn retention_preserves_document_backed_uploads() {
    use crate::models::domain::UploadRecord;

    let state = test_state("library-retention-guard");
    let hash = crate::db::documents::sha256_hex(b"retained ingest doc");
    let upload = UploadRecord {
        upload_id: "up-old-ingest".to_string(),
        filename: "keep.pdf".to_string(),
        stored_path: "uploads/up-old-ingest/keep.pdf".to_string(),
        bytes: 3,
        page_count: 1,
        uploaded_at: "2020-01-01T00:00:00Z".to_string(),
        developer_mode: false,
        content_hash: hash.clone(),
    };
    state.db.save_upload(&upload).expect("save upload");
    state.db.upsert_document_from_upload(&upload).expect("upsert doc");

    let junk = UploadRecord {
        upload_id: "up-old-junk".to_string(),
        filename: "junk.pdf".to_string(),
        stored_path: "uploads/up-old-junk/junk.pdf".to_string(),
        bytes: 3,
        page_count: 1,
        uploaded_at: "2020-01-01T00:00:00Z".to_string(),
        developer_mode: false,
        content_hash: String::new(),
    };
    state.db.save_upload(&junk).expect("save junk");

    let removed = state
        .db
        .cleanup_orphaned_uploads(48)
        .expect("cleanup orphaned uploads");
    let removed_ids: Vec<&str> = removed.iter().map(|u| u.upload_id.as_str()).collect();
    assert!(removed_ids.contains(&"up-old-junk"));
    assert!(!removed_ids.contains(&"up-old-ingest"));
    assert!(state.db.get_upload("up-old-ingest").is_ok());
}

#[tokio::test]
async fn db_init_does_not_backfill_blocks_fts_in_lite() {
    let state = test_state("lite-no-fts-backfill");
    let document_id = seed_document(&state, b"no fts backfill");
    let job_dir = state.config.data_root.join("jobs/job-fts-skip/translated");
    fs::create_dir_all(&job_dir).unwrap();
    fs::write(
        job_dir.join("translation-manifest.json"),
        r#"{"pages":[{"page_index":0,"path":"page_001.json"}]}"#,
    )
    .unwrap();
    fs::write(
        job_dir.join("page_001.json"),
        r#"[{"block_id":"p1-b1","source_text":"hello","translated_text":"你好"}]"#,
    )
    .unwrap();
    state
        .db
        .set_document_active_job(&document_id, "job-fts-skip", None)
        .unwrap();

    // Re-running Db::init must NOT backfill blocks_fts in RetainPDF Lite.
    state.db.init().expect("re-init db");
    let conn = rusqlite::Connection::open(&state.config.jobs_db_path).expect("open db");
    let fts_count: i64 = conn
        .query_row("SELECT COUNT(*) FROM blocks_fts", [], |row| row.get(0))
        .expect("count blocks_fts");
    assert_eq!(fts_count, 0, "Db::init must not backfill blocks_fts in Lite");
}

#[tokio::test]
async fn force_delete_timeout_preserves_pid_and_blocks_repeated_force_and_normal_delete() {
    use crate::models::{CreateJobInput, JobSnapshot, JobStatusKind};

    let mut base_state = test_state("library-force-delete-timeout-repeat");
    let mut cfg = (*base_state.config).clone();
    cfg.job_runner.worker_terminate_grace_secs = 1;
    cfg.job_runner.worker_terminate_poll_ms = 50;
    base_state.config = std::sync::Arc::new(cfg);
    let state = base_state;
    let app = build_app(state.clone());
    let document_id = seed_document(&state, b"doc running timeout repeat");

    #[cfg(windows)]
    let mut child = std::process::Command::new("cmd")
        .args(["/C", "ping -n 30 127.0.0.1 >nul"])
        .spawn()
        .expect("spawn sleeping child");
    #[cfg(unix)]
    let mut child = {
        use std::os::unix::process::CommandExt;
        let mut cmd = std::process::Command::new("sleep");
        cmd.arg("30");
        unsafe {
            cmd.pre_exec(|| {
                if libc::setpgid(0, 0) != 0 {
                    return Err(std::io::Error::last_os_error());
                }
                Ok(())
            });
        }
        cmd.spawn().expect("spawn sleeping child")
    };
    let pid = child.id();
    #[cfg(windows)]
    let pid_created_at = crate::job_runner::query_process_creation_time(pid);
    #[cfg(not(windows))]
    let pid_created_at: Option<u64> = None;

    let mut job = JobSnapshot::new(
        "job-timeout-repeat".to_string(),
        CreateJobInput::default(),
        vec!["python".to_string()],
    );
    job.status = JobStatusKind::Running;
    job.pid = Some(pid);
    job.pid_created_at = pid_created_at;
    job.sync_runtime_state();
    state.db.save_job(&job).expect("save running job");
    {
        let conn = rusqlite::Connection::open(state.config.jobs_db_path.clone()).expect("open db");
        conn.execute(
            "UPDATE jobs SET document_id = ?1 WHERE job_id = 'job-timeout-repeat'",
            rusqlite::params![document_id],
        )
        .expect("link running job");
    }
    state
        .db
        .set_document_active_job(&document_id, "job-timeout-repeat", None)
        .expect("set active");

    // Simulate worker resisting termination (termination returns without killing the process).
    let timeout_guard =
        crate::services::runtime_gateway::SimulateTerminationTimeoutGuard::for_pid(pid);

    // 1st force delete must time out with 409 Conflict AND preserve pid + pid_created_at in DB.
    let first_force = app
        .clone()
        .oneshot(
            Request::builder()
                .method("DELETE")
                .uri(format!("/api/v1/documents/{document_id}?force=true"))
                .header("X-API-Key", "test-key")
                .body(Body::empty())
                .expect("1st force delete"),
        )
        .await
        .expect("1st force response");
    assert_eq!(first_force.status(), StatusCode::CONFLICT);
    let after_first = state.db.get_job("job-timeout-repeat").expect("job must remain");
    assert_eq!(after_first.status, JobStatusKind::Canceled);
    assert_eq!(
        after_first.pid,
        Some(pid),
        "timed-out force delete must preserve pending-exit pid in SQLite"
    );
    assert_eq!(after_first.pid_created_at, pid_created_at);
    assert!(child.try_wait().expect("try_wait").is_none());

    // Normal delete (force=false) must also be rejected while process is still alive!
    let normal_after_timeout = app
        .clone()
        .oneshot(
            Request::builder()
                .method("DELETE")
                .uri(format!("/api/v1/documents/{document_id}"))
                .header("X-API-Key", "test-key")
                .body(Body::empty())
                .expect("normal delete"),
        )
        .await
        .expect("normal delete response");
    assert_eq!(normal_after_timeout.status(), StatusCode::CONFLICT);
    assert!(state.db.get_job("job-timeout-repeat").is_ok());

    // 2nd force delete must NOT bypass exit wait: still 409 Conflict while process is alive!
    let second_force = app
        .clone()
        .oneshot(
            Request::builder()
                .method("DELETE")
                .uri(format!("/api/v1/documents/{document_id}?force=true"))
                .header("X-API-Key", "test-key")
                .body(Body::empty())
                .expect("2nd force delete"),
        )
        .await
        .expect("2nd force response");
    assert_eq!(second_force.status(), StatusCode::CONFLICT);
    assert!(state.db.get_document(&document_id).is_ok());
    assert!(state.db.get_job("job-timeout-repeat").is_ok());
    assert!(child.try_wait().expect("try_wait").is_none());

    // Once termination succeeds, 3rd force delete terminates the process and deletes the document.
    drop(timeout_guard);
    let third_force = app
        .oneshot(
            Request::builder()
                .method("DELETE")
                .uri(format!("/api/v1/documents/{document_id}?force=true"))
                .header("X-API-Key", "test-key")
                .body(Body::empty())
                .expect("3rd force delete"),
        )
        .await
        .expect("3rd force response");
    assert_eq!(third_force.status(), StatusCode::OK);
    let _ = child.wait();
    assert!(state.db.get_job("job-timeout-repeat").is_err());
    assert!(state.db.get_document(&document_id).is_err());
}
