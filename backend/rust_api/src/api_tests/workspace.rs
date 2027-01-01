use super::jobs_common::{minimal_pdf_bytes, read_json, test_state};
use crate::models::domain::{now_iso, UploadRecord};
use crate::{
    app::build_app,
    models::{CreateJobInput, JobArtifacts, JobSnapshot, JobStatusKind},
};
use axum::{
    body::{to_bytes, Body},
    http::{Request, StatusCode},
    Router,
};
use serde_json::{json, Value};
use tower::util::ServiceExt;

fn document(state: &crate::AppState, id: &str, title: &str) {
    let source = state.config.uploads_dir.join(id).join("source.pdf");
    std::fs::create_dir_all(source.parent().unwrap()).unwrap();
    std::fs::write(&source, minimal_pdf_bytes(200, 300)).unwrap();
    let upload = UploadRecord {
        upload_id: id.to_string(),
        filename: format!("{title}.pdf"),
        stored_path: source.to_string_lossy().to_string(),
        bytes: 100,
        page_count: 1,
        uploaded_at: now_iso(),
        developer_mode: false,
        content_hash: id.to_string(),
    };
    state.db.save_upload(&upload).unwrap();
    state.db.upsert_document_from_upload(&upload).unwrap();
}
async fn request(app: &Router, method: &str, path: &str, body: Value, status: StatusCode) -> Value {
    let response = app
        .clone()
        .oneshot(
            Request::builder()
                .method(method)
                .uri(path)
                .header("X-API-Key", "test-key")
                .header("content-type", "application/json")
                .body(Body::from(body.to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(response.status(), status, "{method} {path}");
    read_json(response).await
}
async fn ok(app: &Router, method: &str, path: &str, body: Value) -> Value {
    request(app, method, path, body, StatusCode::OK).await["data"].clone()
}
async fn category(app: &Router, name: &str) -> String {
    ok(app, "POST", "/api/v1/categories", json!({"name":name})).await["category_id"]
        .as_str()
        .unwrap()
        .to_string()
}
async fn list(app: &Router, query: &str, total: i64) -> Value {
    let value = ok(
        app,
        "GET",
        &format!("/api/v1/documents?{query}"),
        json!(null),
    )
    .await;
    assert_eq!(value["total"], total, "query {query}");
    value
}

#[tokio::test]
async fn category_crud_validation_and_delete_preserves_documents() {
    let state = test_state("workspace-category-crud");
    document(&state, "one", "Alpha");
    let app = build_app(state.clone());
    let first = ok(
        &app,
        "POST",
        "/api/v1/categories",
        json!({"name":"  Science  "}),
    )
    .await;
    assert_eq!(first["name"], "Science");
    assert_eq!(first["color"], "slate");
    assert_eq!(first["document_count"], 0);
    let id = first["category_id"].as_str().unwrap();
    request(
        &app,
        "POST",
        "/api/v1/categories",
        json!({"name":"sCIENCE"}),
        StatusCode::CONFLICT,
    )
    .await;
    for input in [
        json!({"name":"  "}),
        json!({"name":"x".repeat(41)}),
        json!({"name":"bad","color":"red"}),
    ] {
        request(
            &app,
            "POST",
            "/api/v1/categories",
            input,
            StatusCode::BAD_REQUEST,
        )
        .await;
    }
    let other = category(&app, "Other").await;
    request(
        &app,
        "PATCH",
        &format!("/api/v1/categories/{other}"),
        json!({"name":"SCIENCE"}),
        StatusCode::CONFLICT,
    )
    .await;
    request(
        &app,
        "PATCH",
        &format!("/api/v1/categories/{id}"),
        json!({"color":"invalid"}),
        StatusCode::BAD_REQUEST,
    )
    .await;
    let updated = ok(
        &app,
        "PATCH",
        &format!("/api/v1/categories/{id}"),
        json!({"name":" Research ","color":"blue","sort_order":-3}),
    )
    .await;
    assert_eq!(updated["name"], "Research");
    assert_eq!(updated["color"], "blue");
    assert_eq!(updated["sort_order"], -3);
    ok(
        &app,
        "POST",
        &format!("/api/v1/documents/one/categories/{id}"),
        json!(null),
    )
    .await;
    let categories = ok(&app, "GET", "/api/v1/categories", json!(null)).await;
    assert_eq!(categories["categories"][0]["document_count"], 1);
    assert_eq!(categories["total_count"], 1);
    assert_eq!(categories["uncategorized_count"], 0);
    let result = ok(
        &app,
        "DELETE",
        &format!("/api/v1/categories/{id}"),
        json!(null),
    )
    .await;
    assert_eq!(result["deleted"], true);
    assert_eq!(result["category_id"], id);
    assert_eq!(result["affected_documents"], 1);
    assert!(state
        .db
        .get_document("one")
        .unwrap()
        .category_ids
        .is_empty());
    list(&app, "category_id=__uncategorized__", 1).await;
    for method in ["PATCH", "DELETE"] {
        request(
            &app,
            method,
            "/api/v1/categories/missing",
            json!({}),
            StatusCode::NOT_FOUND,
        )
        .await;
    }
}

#[tokio::test]
async fn multi_category_assignment_batch_atomicity_and_deletion_cascade() {
    let state = test_state("workspace-batch");
    document(&state, "one", "Alpha");
    document(&state, "two", "Beta");
    let app = build_app(state.clone());
    let a = category(&app, "A").await;
    let b = category(&app, "B").await;
    let record = ok(
        &app,
        "PUT",
        "/api/v1/documents/one/categories",
        json!({"category_ids":[a,a,b]}),
    )
    .await;
    assert_eq!(record["category_ids"].as_array().unwrap().len(), 2);
    for _ in 0..2 {
        ok(
            &app,
            "POST",
            &format!("/api/v1/documents/one/categories/{a}"),
            json!(null),
        )
        .await;
    }
    for _ in 0..2 {
        ok(
            &app,
            "DELETE",
            &format!("/api/v1/documents/one/categories/{a}"),
            json!(null),
        )
        .await;
    }
    assert_eq!(
        state.db.get_document("one").unwrap().category_ids,
        vec![b.clone()]
    );
    request(
        &app,
        "PUT",
        "/api/v1/documents/one/categories",
        json!({"category_ids":[a,"missing"]}),
        StatusCode::NOT_FOUND,
    )
    .await;
    assert_eq!(
        state.db.get_document("one").unwrap().category_ids,
        vec![b.clone()]
    );
    for action in [
        "favorite",
        "unfavorite",
        "add_categories",
        "remove_categories",
        "set_categories",
    ] {
        let before = serde_json::to_value(state.db.get_document("one").unwrap()).unwrap();
        request(
            &app,
            "POST",
            "/api/v1/documents/batch",
            json!({"action":action,"document_ids":["one","missing"],"category_ids":[a]}),
            StatusCode::NOT_FOUND,
        )
        .await;
        assert_eq!(
            serde_json::to_value(state.db.get_document("one").unwrap()).unwrap(),
            before,
            "rollback {action}"
        );
    }
    for action in ["add_categories", "set_categories"] {
        request(
            &app,
            "POST",
            "/api/v1/documents/batch",
            json!({"action":action,"document_ids":["one","two"],"category_ids":[a,"missing"]}),
            StatusCode::NOT_FOUND,
        )
        .await;
        assert!(state
            .db
            .get_document("two")
            .unwrap()
            .category_ids
            .is_empty());
    }
    for action in [
        "favorite",
        "unfavorite",
        "set_categories",
        "remove_categories",
        "add_categories",
    ] {
        let result = ok(
            &app,
            "POST",
            "/api/v1/documents/batch",
            json!({"action":action,"document_ids":["one","two","one"],"category_ids":[a]}),
        )
        .await;
        assert_eq!(result["updated_count"], 2);
        assert_eq!(result["document_ids"], json!(["one", "two"]));
        let one = state.db.get_document("one").unwrap();
        if action == "favorite" {
            assert!(one.is_favorite);
            assert!(one.favorited_at.is_some());
        }
        if action == "unfavorite" {
            assert!(!one.is_favorite);
            assert!(one.favorited_at.is_none());
        }
        if action == "remove_categories" {
            assert!(one.category_ids.is_empty());
        }
        if action == "add_categories" || action == "set_categories" {
            assert_eq!(one.category_ids, vec![a.clone()]);
        }
    }
    request(
        &app,
        "POST",
        "/api/v1/documents/batch",
        json!({"action":"unknown","document_ids":["one"]}),
        StatusCode::BAD_REQUEST,
    )
    .await;
    request(
        &app,
        "POST",
        "/api/v1/documents/batch",
        json!({"action":"favorite","document_ids":[]}),
        StatusCode::BAD_REQUEST,
    )
    .await;
    for method in ["POST", "DELETE"] {
        request(
            &app,
            method,
            &format!("/api/v1/documents/missing/categories/{a}"),
            json!(null),
            StatusCode::NOT_FOUND,
        )
        .await;
    }
    request(
        &app,
        "POST",
        "/api/v1/documents/one/categories/missing",
        json!(null),
        StatusCode::NOT_FOUND,
    )
    .await;
    ok(
        &app,
        "DELETE",
        "/api/v1/documents/one/categories/missing",
        json!(null),
    )
    .await;
    ok(&app, "DELETE", "/api/v1/documents/one", json!(null)).await;
    let connection = rusqlite::Connection::open(&state.config.jobs_db_path).unwrap();
    let remaining: i64 = connection
        .query_row(
            "SELECT COUNT(*) FROM document_categories WHERE document_id='one'",
            [],
            |r| r.get(0),
        )
        .unwrap();
    assert_eq!(remaining, 0);
    // Foreign-key cascade also protects direct SQL document deletion.
    connection
        .execute_batch("PRAGMA foreign_keys=ON; DELETE FROM documents WHERE document_id='two';")
        .unwrap();
    let remaining: i64 = connection
        .query_row("SELECT COUNT(*) FROM document_categories", [], |r| r.get(0))
        .unwrap();
    assert_eq!(remaining, 0);
}

#[tokio::test]
async fn documents_filters_sorts_favorites_and_workspace_counts() {
    let state = test_state("workspace-filters");
    for (id, title) in [
        ("one", "Alpha"),
        ("two", "Beta"),
        ("three", "Gamma"),
        ("four", "Delta"),
    ] {
        document(&state, id, title);
    }
    for (id, status) in [
        ("one", JobStatusKind::Running),
        ("two", JobStatusKind::Succeeded),
        ("three", JobStatusKind::Failed),
    ] {
        let mut job = JobSnapshot::new(format!("job-{id}"), CreateJobInput::default(), vec![]);
        job.upload_id = Some(id.to_string());
        job.status = status;
        state.db.save_job(&job).unwrap();
    }
    let app = build_app(state.clone());
    let a = category(&app, "A").await;
    let b = category(&app, "B").await;
    ok(
        &app,
        "PUT",
        "/api/v1/documents/one/categories",
        json!({"category_ids":[a,b]}),
    )
    .await;
    ok(
        &app,
        "PUT",
        "/api/v1/documents/two/categories",
        json!({"category_ids":[a]}),
    )
    .await;
    let favored = ok(
        &app,
        "PATCH",
        "/api/v1/documents/two/favorite",
        json!({"is_favorite":true}),
    )
    .await;
    assert_eq!(favored["is_favorite"], true);
    assert!(favored["favorited_at"].is_string());
    assert_eq!(favored["category_ids"], json!([a]));
    list(&app, "favorite=true", 1).await;
    list(&app, "favorite=false", 3).await;
    list(&app, "category_id=__uncategorized__", 2).await;
    list(&app, &format!("category_id={a}"), 2).await;
    list(&app, &format!("category_ids={a},{b}&category_match=any"), 2).await;
    list(
        &app,
        &format!("category_ids={a},{b},{a}&category_match=all"),
        1,
    )
    .await;
    list(
        &app,
        &format!("category_ids={a},{b}&category_match=all&favorite=true"),
        0,
    )
    .await;
    list(&app, "q=alp", 1).await;
    list(&app, "q=.pdf", 4).await;
    list(&app, "q=%25", 0).await;
    for status in ["active", "done", "untranslated", "failed"] {
        list(&app, &format!("status={status}"), 1).await;
    }
    let values = list(&app, "include_counts=true&limit=1&offset=1&sort=title", 4).await;
    assert_eq!(values["documents"].as_array().unwrap().len(), 1);
    assert_eq!(values["documents"][0]["document_id"], "two");
    assert_eq!(
        values["counts"],
        json!({"total_count":4,"favorite_count":1,"uncategorized_count":2,"status_counts":{"active":1,"done":1,"untranslated":1,"failed":1}})
    );
    assert!(list(&app, "", 4).await.get("counts").is_none());
    assert_eq!(
        list(&app, "sort=favorited", 4).await["documents"][0]["document_id"],
        "two"
    );
    let conn = rusqlite::Connection::open(&state.config.jobs_db_path).unwrap();
    conn.execute(
        "UPDATE documents SET added_at='2000',updated_at='2000',last_opened_at='2000'",
        [],
    )
    .unwrap();
    conn.execute("UPDATE documents SET added_at='2030',updated_at='2030',last_opened_at='2030' WHERE document_id='three'",[]).unwrap();
    for sort in ["created", "updated", "opened"] {
        assert_eq!(
            list(&app, &format!("sort={sort}"), 4).await["documents"][0]["document_id"],
            "three"
        );
    }
    for query in ["sort=bad", "status=bad", "category_match=bad"] {
        request(
            &app,
            "GET",
            &format!("/api/v1/documents?{query}"),
            json!(null),
            StatusCode::BAD_REQUEST,
        )
        .await;
    }
    let unfavored = ok(
        &app,
        "PATCH",
        "/api/v1/documents/two/favorite",
        json!({"is_favorite":false}),
    )
    .await;
    assert_eq!(unfavored["is_favorite"], false);
    assert!(unfavored["favorited_at"].is_null());
    request(
        &app,
        "PATCH",
        "/api/v1/documents/missing/favorite",
        json!({"is_favorite":true}),
        StatusCode::NOT_FOUND,
    )
    .await;
}

#[tokio::test]
async fn v4_artifact_paths_migrate_and_manifest_cover_pdf_remain_readable() {
    let mut state = test_state("workspace-artifact-migration");
    let id = "old-job";
    let root = state.config.data_root.join("jobs").join(id);
    std::fs::create_dir_all(root.join("rendered")).unwrap();
    std::fs::write(root.join("rendered/out.pdf"), minimal_pdf_bytes(200, 300)).unwrap();
    std::fs::create_dir_all(root.join("artifacts")).unwrap();
    std::fs::write(root.join("artifacts/cover.jpg"), b"stored-cover").unwrap();
    let mut job = JobSnapshot::new(id.to_string(), CreateJobInput::default(), vec![]);
    job.status = JobStatusKind::Succeeded;
    job.artifacts = Some(JobArtifacts {
        job_root: Some(format!("jobs/{id}")),
        output_pdf: Some(format!("jobs/{id}/rendered/out.pdf")),
        source_pdf: Some(format!("jobs/{id}/rendered/out.pdf")),
        cover_image_path: Some(format!("jobs/{id}/artifacts/cover.jpg")),
        ..Default::default()
    });
    state.db.save_job(&job).unwrap();
    let variants = vec![
        format!(
            r"\\?\{}\jobs\{id}\logs/pipeline_events.jsonl",
            state.config.data_root.display()
        ),
        format!(r"\\?\C:\OldMachine\data\jobs\{id}\logs\pipeline_events.jsonl"),
        format!("/old/machine/data/jobs/{id}/logs/pipeline_events.jsonl"),
        "/unrecoverable/old/events.jsonl".to_string(),
    ];
    for old in variants {
        let mut artifacts = job.artifacts.clone().unwrap();
        artifacts.events_jsonl = Some(old.clone());
        artifacts.previous_output_pdf = Some(format!("/old/data/jobs/{id}/rendered/previous.pdf"));
        artifacts.render_config_json = Some(format!("/old/data/jobs/{id}/config/render.json"));
        let conn = rusqlite::Connection::open(&state.config.jobs_db_path).unwrap();
        conn.execute(
            "UPDATE artifacts SET artifacts_json=?1 WHERE job_id=?2",
            rusqlite::params![serde_json::to_string(&artifacts).unwrap(), id],
        )
        .unwrap();
        conn.pragma_update(None, "user_version", 4).unwrap();
        drop(conn);
        state.db = crate::db::Db::new(
            state.config.jobs_db_path.clone(),
            state.config.data_root.clone(),
        )
        .into();
        state.db.init().unwrap();
        let normalized = state.db.get_job(id).unwrap().artifacts.unwrap();
        assert_eq!(
            normalized.events_jsonl,
            if old.contains("jobs") {
                Some(format!("jobs/{id}/logs/pipeline_events.jsonl"))
            } else {
                None
            }
        );
        assert_eq!(
            normalized.previous_output_pdf.as_deref(),
            Some("jobs/old-job/rendered/previous.pdf")
        );
        assert_eq!(
            normalized.render_config_json.as_deref(),
            Some("jobs/old-job/config/render.json")
        );
        let app = build_app(state.clone());
        for endpoint in ["artifacts-manifest", "cover", "pdf"] {
            let response = app
                .clone()
                .oneshot(
                    Request::builder()
                        .uri(format!("/api/v1/jobs/{id}/{endpoint}"))
                        .header("X-API-Key", "test-key")
                        .body(Body::empty())
                        .unwrap(),
                )
                .await
                .unwrap();
            assert_eq!(response.status(), StatusCode::OK, "{endpoint} with {old}");
            assert!(!to_bytes(response.into_body(), usize::MAX)
                .await
                .unwrap()
                .is_empty());
        }
        // Read-side repair works for rows inserted after startup as well.
        let conn = rusqlite::Connection::open(&state.config.jobs_db_path).unwrap();
        conn.execute(
            "UPDATE artifacts SET artifacts_json=?1 WHERE job_id=?2",
            rusqlite::params![serde_json::to_string(&artifacts).unwrap(), id],
        )
        .unwrap();
        request(
            &app,
            "GET",
            &format!("/api/v1/jobs/{id}/artifacts-manifest"),
            json!(null),
            StatusCode::OK,
        )
        .await;
    }
}

#[test]
fn actual_v4_schema_migrates_to_v5_idempotently_without_losing_documents() {
    let state = test_state("workspace-schema-migration");
    document(&state, "one", "Preserved");
    let conn = rusqlite::Connection::open(&state.config.jobs_db_path).unwrap();
    conn.execute_batch("DROP TABLE document_categories; DROP TABLE categories; DROP INDEX idx_documents_favorite_added; ALTER TABLE documents DROP COLUMN is_favorite; ALTER TABLE documents DROP COLUMN favorited_at; PRAGMA user_version=4;").unwrap();
    drop(conn);
    for _ in 0..2 {
        let db = crate::db::Db::new(
            state.config.jobs_db_path.clone(),
            state.config.data_root.clone(),
        );
        db.init().unwrap();
        let record = db.get_document("one").unwrap();
        assert_eq!(record.title, "Preserved");
        assert!(!record.is_favorite);
        assert!(record.favorited_at.is_none());
        assert!(record.category_ids.is_empty());
        let conn = rusqlite::Connection::open(&state.config.jobs_db_path).unwrap();
        let version: i64 = conn
            .query_row("PRAGMA user_version", [], |r| r.get(0))
            .unwrap();
        assert_eq!(version, 5);
    }
}

#[tokio::test]
async fn batches_roll_back_when_sql_fails_after_first_document_update() {
    let state = test_state("workspace-transaction-rollback");
    document(&state, "one", "Alpha");
    document(&state, "two", "Beta");
    let a = state.db.create_category("A", None).unwrap().category_id;
    let b = state.db.create_category("B", None).unwrap().category_id;
    let conn = rusqlite::Connection::open(&state.config.jobs_db_path).unwrap();
    let app = build_app(state.clone());
    for action in [
        "favorite",
        "unfavorite",
        "add_categories",
        "remove_categories",
        "set_categories",
    ] {
        state
            .db
            .set_document_categories("one", &[a.clone()])
            .unwrap();
        state
            .db
            .set_document_categories("two", &[a.clone()])
            .unwrap();
        state
            .db
            .set_document_favorite("one", action == "unfavorite")
            .unwrap();
        state
            .db
            .set_document_favorite("two", action == "unfavorite")
            .unwrap();
        let before = serde_json::to_value(state.db.get_document("one").unwrap()).unwrap();
        conn.execute_batch("CREATE TRIGGER reject_second_update BEFORE UPDATE ON documents WHEN NEW.document_id='two' BEGIN SELECT RAISE(ABORT, 'test late failure'); END;").unwrap();
        request(
            &app,
            "POST",
            "/api/v1/documents/batch",
            json!({"action":action,"document_ids":["one","two"],"category_ids":[a,b]}),
            StatusCode::INTERNAL_SERVER_ERROR,
        )
        .await;
        assert_eq!(
            serde_json::to_value(state.db.get_document("one").unwrap()).unwrap(),
            before,
            "atomicity {action}"
        );
        conn.execute_batch("DROP TRIGGER reject_second_update;")
            .unwrap();
    }
}

#[tokio::test]
async fn genuine_legacy_layout_and_outside_core_paths_still_conflict() {
    let state = test_state("workspace-legacy-guard");
    let id = "unsafe-job";
    let mut job = JobSnapshot::new(id.to_string(), CreateJobInput::default(), vec![]);
    job.artifacts = Some(JobArtifacts {
        job_root: Some(format!("jobs/{id}")),
        ..Default::default()
    });
    state.db.save_job(&job).unwrap();
    let app = build_app(state.clone());
    let conn = rusqlite::Connection::open(&state.config.jobs_db_path).unwrap();
    let artifacts = JobArtifacts {
        output_pdf: Some(
            state
                .config
                .project_root
                .join("outside.pdf")
                .to_string_lossy()
                .to_string(),
        ),
        ..job.artifacts.clone().unwrap()
    };
    conn.execute(
        "UPDATE artifacts SET artifacts_json=?1 WHERE job_id=?2",
        rusqlite::params![serde_json::to_string(&artifacts).unwrap(), id],
    )
    .unwrap();
    request(
        &app,
        "GET",
        &format!("/api/v1/jobs/{id}/artifacts-manifest"),
        json!(null),
        StatusCode::CONFLICT,
    )
    .await;
    conn.execute(
        "UPDATE artifacts SET artifacts_json=?1 WHERE job_id=?2",
        rusqlite::params![serde_json::to_string(&job.artifacts.unwrap()).unwrap(), id],
    )
    .unwrap();
    for legacy in ["originPDF", "jsonPDF", "transPDF", "typstPDF"] {
        let directory = state.config.data_root.join(format!("jobs/{id}/{legacy}"));
        std::fs::create_dir_all(&directory).unwrap();
        request(
            &app,
            "GET",
            &format!("/api/v1/jobs/{id}/artifacts-manifest"),
            json!(null),
            StatusCode::CONFLICT,
        )
        .await;
        std::fs::remove_dir(&directory).unwrap();
    }
}
