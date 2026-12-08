use axum::body::to_bytes;
use axum::body::Body;
use axum::http::{header, Request, StatusCode};
use std::io::Write;
use tower::util::ServiceExt;

use super::jobs_common::test_state;
use crate::app::build_app;
use crate::models::GlossaryUpsertInput;

#[tokio::test]
async fn export_glossary_csv_route_returns_csv() {
    let state = test_state("glossary-export");
    let app = build_app(state.clone());
    let create = crate::services::glossaries::create_glossary(
        state.db.as_ref(),
        &GlossaryUpsertInput {
            glossary_id: String::new(),
            name: "physics".to_string(),
            description: Some("physics glossary".to_string()),
            source_lang: Some("en".to_string()),
            target_lang: Some("zh-CN".to_string()),
            enabled: Some(true),
            entries: vec![crate::models::GlossaryEntryUpsertInput {
                source: "band gap".to_string(),
                target: Some("带隙".to_string()),
                note: Some(String::new()),
                level: Some(String::new()),
                match_mode: Some(String::new()),
                context: Some(String::new()),
            }],
            expected_updated_at: None,
        },
    )
    .expect("create glossary");

    let request = Request::builder()
        .uri(format!(
            "/api/v1/glossaries/{}/export.csv",
            create.glossary_id
        ))
        .header("X-API-Key", "test-key")
        .body(Body::empty())
        .expect("request");

    let response = app.oneshot(request).await.expect("response");
    assert_eq!(response.status(), StatusCode::OK);
    assert_eq!(
        response
            .headers()
            .get(header::CONTENT_TYPE)
            .and_then(|v| v.to_str().ok()),
        Some("text/csv; charset=utf-8")
    );
    let body = to_bytes(response.into_body(), usize::MAX)
        .await
        .expect("body");
    let text = std::str::from_utf8(&body).expect("csv text");
    assert!(text.contains("band gap"));
}

#[tokio::test]
async fn import_glossary_route_creates_glossary() {
    let state = test_state("glossary-import");
    let app = build_app(state.clone());
    let request = Request::builder()
        .method("POST")
        .uri("/api/v1/glossaries/import")
        .header("X-API-Key", "test-key")
        .header(header::CONTENT_TYPE, "application/json")
        .body(Body::from(
            r#"{
                "name": "imported",
                "description": "imported glossary",
                "source_lang": "en",
                "target_lang": "zh-CN",
                "enabled": true,
                "entries": [
                    {"source": "SCF", "target": "自洽场", "level": "preferred"}
                ]
            }"#,
        ))
        .expect("request");

    let response = app.oneshot(request).await.expect("response");
    assert_eq!(response.status(), StatusCode::OK);
    let body = to_bytes(response.into_body(), usize::MAX)
        .await
        .expect("body");
    let payload: serde_json::Value = serde_json::from_slice(&body).expect("json");
    assert_eq!(payload["data"]["name"], "imported");
    assert_eq!(payload["data"]["entry_count"], 1);
    assert!(!payload["data"]["glossary_id"]
        .as_str()
        .unwrap_or("")
        .is_empty());
}

#[tokio::test]
async fn parse_glossary_xlsx_route_accepts_shared_string_workbooks() {
    use base64::Engine as _;
    use zip::write::FileOptions;

    let mut writer = zip::ZipWriter::new(std::io::Cursor::new(Vec::new()));
    writer
        .start_file("xl/sharedStrings.xml", FileOptions::default())
        .expect("shared strings entry");
    writer
        .write_all(
            "<sst><si><t>source</t></si><si><t>target</t></si><si><t>bond</t></si><si><t>键</t></si></sst>"
                .as_bytes(),
        )
        .expect("shared strings");
    writer
        .start_file("xl/worksheets/sheet1.xml", FileOptions::default())
        .expect("worksheet entry");
    writer
        .write_all(b"<worksheet><sheetData><row r=\"1\"><c r=\"A1\" t=\"s\"><v>0</v></c><c r=\"B1\" t=\"s\"><v>1</v></c></row><row r=\"2\"><c r=\"A2\" t=\"s\"><v>2</v></c><c r=\"B2\" t=\"s\"><v>3</v></c></row></sheetData></worksheet>")
        .expect("worksheet");
    let bytes = writer.finish().expect("finish archive").into_inner();
    let payload = serde_json::json!({
        "file_name": "terms.xlsx",
        "content_base64": base64::engine::general_purpose::STANDARD.encode(bytes),
    });
    let response = build_app(test_state("glossary-xlsx"))
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/v1/glossaries/parse-xlsx")
                .header("X-API-Key", "test-key")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(payload.to_string()))
                .expect("request"),
        )
        .await
        .expect("response");
    assert_eq!(response.status(), StatusCode::OK);
    let body = to_bytes(response.into_body(), usize::MAX)
        .await
        .expect("body");
    let result: serde_json::Value = serde_json::from_slice(&body).expect("JSON response");
    assert_eq!(result["data"]["entry_count"], 1);
    assert_eq!(result["data"]["entries"][0]["source"], "bond");
    assert_eq!(result["data"]["entries"][0]["target"], "键");
}
