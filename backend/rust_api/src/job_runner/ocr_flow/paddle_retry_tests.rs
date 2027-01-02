use super::{failure_regression_tests::test_deps, paddle::*, paddle_retry::*};
use crate::models::{
    domain::{JobRuntimeState, JobSnapshot, JobStatusKind},
    request::CreateJobInput,
};
use crate::ocr_provider::paddle::{PaddleClient, PaddleProviderError};
use axum::{
    body::to_bytes,
    extract::{Request, State},
    http::StatusCode,
    response::{IntoResponse, Response},
    routing::{get, post},
    Json, Router,
};
use serde_json::{json, Value};
use std::{
    collections::HashMap,
    path::Path,
    sync::{Arc, Mutex},
};

#[derive(Default)]
struct Mock {
    base: String,
    submits: HashMap<String, usize>,
    polls: usize,
    downloads: usize,
    chunk_failure: bool,
    persistent_failure: bool,
    task_error: Option<String>,
    submit_status: Option<u16>,
    poll_errors: usize,
    download_errors: usize,
}

async fn submit(State(state): State<Arc<Mutex<Mock>>>, request: Request) -> Response {
    let body = to_bytes(request.into_body(), 2 * 1024 * 1024)
        .await
        .unwrap();
    let text = String::from_utf8_lossy(&body);
    let key = if text.contains("chunk-0000.pdf") {
        "first"
    } else if text.contains("chunk-0001.pdf") {
        "second"
    } else {
        "single"
    };
    let mut mock = state.lock().unwrap();
    let n = mock.submits.entry(key.into()).or_default();
    *n += 1;
    let attempt = *n;
    if let Some(status) = mock.submit_status {
        if attempt == 1 || (status < 500 && status != 429) {
            return (StatusCode::from_u16(status).unwrap(), "upstream failure").into_response();
        }
    }
    Json(json!({"data":{"jobId":format!("{key}-{attempt}")}})).into_response()
}

async fn poll(
    State(state): State<Arc<Mutex<Mock>>>,
    axum::extract::Path(id): axum::extract::Path<String>,
) -> Response {
    let mut mock = state.lock().unwrap();
    mock.polls += 1;
    if mock.poll_errors > 0 {
        mock.poll_errors -= 1;
        return (StatusCode::BAD_GATEWAY, "temporary failure").into_response();
    }
    if mock.task_error.is_some()
        || mock.persistent_failure
        || (mock.chunk_failure && id == "second-1")
    {
        return Json(json!({"logId":"trace-prod-500", "data": {
            "state":"failed", "errorMsg":mock.task_error.as_deref().unwrap_or("OCR服务请求失败，状态码 500")
        }})).into_response();
    }
    Json(json!({"data":{"state":"done", "resultUrl": {
        "jsonUrl":format!("{}/result/{id}", mock.base)
    }}}))
    .into_response()
}

async fn download(
    State(state): State<Arc<Mutex<Mock>>>,
    axum::extract::Path(id): axum::extract::Path<String>,
) -> Response {
    let mut mock = state.lock().unwrap();
    mock.downloads += 1;
    if mock.download_errors > 0 {
        mock.download_errors -= 1;
        return (StatusCode::SERVICE_UNAVAILABLE, "service unavailable").into_response();
    }
    let pages = if id.starts_with("first") {
        10
    } else if id.starts_with("second") {
        6
    } else {
        1
    };
    json!({"result": {"layoutParsingResults": (0..pages).map(|i| json!({"pageIndex":i})).collect::<Vec<_>>()}})
        .to_string().into_response()
}

async fn mock_server(
    mut mock: Mock,
) -> (Arc<Mutex<Mock>>, PaddleClient, tokio::task::JoinHandle<()>) {
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    mock.base = format!("http://{}", listener.local_addr().unwrap());
    let client = PaddleClient::with_runtime(
        &mock.base,
        "test-token",
        crate::config::ProviderRuntimeConfig::default().paddle,
    );
    let state = Arc::new(Mutex::new(mock));
    let app = Router::new()
        .route("/api/v2/ocr/jobs", post(submit))
        .route("/api/v2/ocr/jobs/:id", get(poll))
        .route("/result/:id", get(download))
        .with_state(state.clone());
    let server = tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
    (state, client, server)
}

fn make_job(deps: &crate::job_runner::ProcessRuntimeDeps) -> JobRuntimeState {
    let mut job =
        JobSnapshot::new("paddle-retry".into(), CreateJobInput::default(), vec![]).into_runtime();
    job.status = JobStatusKind::Running;
    job.request_payload.ocr.provider = "paddle".into();
    job.request_payload.ocr.poll_timeout = 30;
    deps.db.save_job(&job.snapshot()).unwrap();
    job
}

fn write_pdf(path: &Path, pages: usize) {
    use lopdf::{dictionary, Document, Object};
    let mut doc = Document::with_version("1.5");
    let pages_id = doc.new_object_id();
    let kids = (0..pages)
        .map(|_| {
            Object::Reference(doc.add_object(dictionary! {
                "Type" => "Page", "Parent" => pages_id,
                "MediaBox" => vec![0.into(), 0.into(), 200.into(), 280.into()],
            }))
        })
        .collect::<Vec<_>>();
    doc.objects.insert(
        pages_id,
        Object::Dictionary(dictionary! {
            "Type" => "Pages", "Kids" => kids, "Count" => pages as i64,
        }),
    );
    let catalog = doc.add_object(dictionary! {"Type" => "Catalog", "Pages" => pages_id});
    doc.trailer.set("Root", catalog);
    doc.save(path).unwrap();
}

fn retries(job: &JobRuntimeState) -> u32 {
    job.runtime.as_ref().map(|r| r.retry_count).unwrap_or(0)
}

#[test]
fn classifies_transient_provider_failures() {
    for message in [
        "OCR服务请求失败，状态码 500",
        "状态码 502",
        "状态码 503",
        "状态码 504",
        "状态码 429",
        "HTTP status 5xx",
        "network timeout",
        "connection reset by peer",
        "connection refused",
        "service unavailable",
        "gateway timeout",
        "internal server error",
        "temporarily unavailable",
        "too many requests",
    ] {
        assert!(is_transient_paddle_task_failure(message), "{message}");
        assert!(
            should_retry_paddle_error(
                &PaddleProviderError::provider_failed(message, Some("trace-401")).into()
            ),
            "{message}"
        );
    }
}

#[test]
fn rejects_permanent_provider_failures() {
    for message in [
        "状态码 401",
        "HTTP 403",
        "HTTP 400",
        "HTTP 404",
        "HTTP 413",
        "HTTP 422",
        "invalid token",
        "unauthorized",
        "bad request",
        "unsupported file",
        "invalid parameter",
        "Paddle page 1 exceeds the 50 MB per-chunk upload limit",
        "canceled",
        "cancelled",
        "HTTP 401 service unavailable",
        "provider code 15001",
    ] {
        assert!(
            !should_retry_paddle_error(&anyhow::anyhow!("{message}")),
            "{message}"
        );
        assert!(
            !should_retry_paddle_error(&PaddleProviderError::provider_failed(message, None).into()),
            "{message}"
        );
    }
    assert!(!should_retry_paddle_error(
        &PaddleProviderError::poll_timeout("task-500").into()
    ));
}

#[test]
fn classifies_structured_http_and_provider_codes() {
    for code in [400, 401, 403, 404, 413, 422, 429, 500, 502, 503, 504] {
        let expected = code == 429 || code >= 500;
        assert_eq!(
            should_retry_paddle_error(
                &PaddleProviderError::http_status(
                    "submit",
                    StatusCode::from_u16(code).unwrap(),
                    "",
                    None,
                    None
                )
                .into()
            ),
            expected
        );
        assert_eq!(
            should_retry_paddle_error(
                &PaddleProviderError::provider_error("poll", code.into(), "", None).into()
            ),
            expected
        );
    }
    let err = anyhow::anyhow!("connection reset by peer").context("Paddle submit failed");
    assert!(should_retry_paddle_error(&err));
}

#[tokio::test]
async fn retries_only_failed_chunk_and_merges_sixteen_pages() {
    let mut deps = test_deps("paddle-chunks");
    let config=Arc::get_mut(&mut deps.config).unwrap();
    config.python_bin=if cfg!(windows){"python"}else{"python3"}.into();
    config.scripts_dir=std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR")).parent().unwrap().join("scripts");
    // The mock returns ten pages for the first upload and six for the retry.
    Arc::get_mut(&mut deps.config)
        .unwrap()
        .provider_runtime
        .paddle
        .chunk_pages = 10;
    let mut job = make_job(&deps);
    let root = deps.persist.output_root.join(&job.job_id);
    std::fs::create_dir_all(&root).unwrap();
    let pdf = root.join("source.pdf");
    write_pdf(&pdf, 16);
    let result = root.join("merged.json");
    let (state, client, server) = mock_server(Mock {
        chunk_failure: true,
        ..Default::default()
    })
    .await;
    run_local_paddle_chunks(
        &deps,
        &mut job,
        &client,
        &pdf,
        "PaddleOCR-VL-1.8",
        &result,
        &root,
        None,
    )
    .await
    .unwrap();
    let merged: Value = serde_json::from_slice(&std::fs::read(result).unwrap()).unwrap();
    assert_eq!(merged["layoutParsingResults"].as_array().unwrap().len(), 16);
    assert_eq!(merged["layoutParsingResults"][10]["pageIndex"], 10);
    let mock = state.lock().unwrap();
    assert_eq!(mock.submits["first"], 1);
    assert_eq!(mock.submits["second"], 2);
    assert_eq!(retries(&job), 1);
    assert_eq!(
        retries(&deps.db.get_job(&job.job_id).unwrap().into_runtime()),
        1
    );
    assert!(job
        .artifacts
        .as_ref()
        .unwrap()
        .ocr_provider_diagnostics
        .as_ref()
        .unwrap()
        .last_error
        .is_none());
    assert!(!root.join("paddle_chunks/tmp").exists());
    assert!(root.join("paddle_chunks/plan.json").exists());
    let events = std::fs::read_to_string(root.join("logs/events.jsonl")).unwrap();
    assert!(events.lines().any(|line| {
        let event: Value = serde_json::from_str(line).unwrap();
        event["event"] == "retry_scheduled"
            && event["stage"] == "ocr_processing"
            && event.to_string().contains("paddle_execution")
            && event.to_string().contains("状态码 500")
    }));
    server.abort();
}

async fn run_remote_case(
    name: &str,
    mock: Mock,
    success: bool,
    submits: usize,
    retries_expected: u32,
) {
    let deps = test_deps(name);
    let mut job = make_job(&deps);
    job.request_payload.source.source_url = "https://example.com/source.pdf".into();
    let root = deps.persist.output_root.join(&job.job_id);
    std::fs::create_dir_all(&root).unwrap();
    let result = root.join("result.json");
    let (state, client, server) = mock_server(mock).await;
    let outcome =
        run_remote_ocr_transport_paddle(&deps, &mut job, &client, &result, &root, &root, None)
            .await;
    assert_eq!(outcome.is_ok(), success, "{outcome:?}");
    assert_eq!(result.exists(), success);
    assert_eq!(state.lock().unwrap().submits["single"], submits);
    assert_eq!(retries(&job), retries_expected);
    server.abort();
}

#[tokio::test]
async fn auth_and_bad_request_fail_without_retry() {
    for code in [401, 400] {
        run_remote_case(
            &format!("paddle-permanent-{code}"),
            Mock {
                submit_status: Some(code),
                ..Default::default()
            },
            false,
            1,
            0,
        )
        .await;
    }
}

#[tokio::test]
async fn remote_submit_transient_http_recovers() {
    run_remote_case(
        "paddle-submit",
        Mock {
            submit_status: Some(503),
            ..Default::default()
        },
        true,
        2,
        1,
    )
    .await;
}

#[tokio::test]
async fn poll_hiccups_reuse_the_existing_task() {
    run_remote_case(
        "paddle-poll",
        Mock {
            poll_errors: 3,
            ..Default::default()
        },
        true,
        1,
        3,
    )
    .await;
}

#[tokio::test]
async fn persistent_poll_failures_exhaust_poll_retries_without_resubmitting() {
    run_remote_case(
        "paddle-poll-exhausted",
        Mock {
            poll_errors: 100,
            ..Default::default()
        },
        false,
        1,
        3,
    )
    .await;
}

#[tokio::test]
async fn download_transient_http_recovers() {
    run_remote_case(
        "paddle-download",
        Mock {
            download_errors: 1,
            ..Default::default()
        },
        true,
        1,
        1,
    )
    .await;
}

#[tokio::test]
async fn persistent_task_failure_does_not_resubmit_after_task_id() {
    run_remote_case(
        "paddle-exhausted",
        Mock {
            persistent_failure: true,
            ..Default::default()
        },
        false,
        1,
        0,
    )
    .await;
}

#[tokio::test]
async fn persistent_download_failures_retry_same_json_url_without_resubmitting() {
    run_remote_case(
        "paddle-download-exhausted",
        Mock {
            download_errors: 100,
            ..Default::default()
        },
        false,
        1,
        3,
    )
    .await;
}

#[tokio::test]
async fn single_local_file_retries_submit() {
    let deps = test_deps("paddle-local");
    let mut job = make_job(&deps);
    let root = deps.persist.output_root.join(&job.job_id);
    std::fs::create_dir_all(&root).unwrap();
    let pdf = root.join("source.pdf");
    write_pdf(&pdf, 1);
    let (state, client, server) = mock_server(Mock {
        submit_status: Some(502),
        ..Default::default()
    })
    .await;
    run_local_ocr_transport_paddle(
        &deps,
        &mut job,
        &client,
        &pdf,
        &root.join("result.json"),
        &root,
        None,
    )
    .await
    .unwrap();
    assert_eq!(state.lock().unwrap().submits["single"], 2);
    assert_eq!(retries(&job), 1);
    server.abort();
}

#[tokio::test]
async fn backoff_stops_for_child_and_parent_cancellation() {
    use std::time::Duration;
    for cancel_parent in [false, true] {
        let deps = test_deps(if cancel_parent {
            "paddle-cancel-parent"
        } else {
            "paddle-cancel-child"
        });
        let job = make_job(&deps);
        let registry = deps.canceled_jobs.clone();
        let canceled_id = if cancel_parent {
            "parent".to_string()
        } else {
            job.job_id.clone()
        };
        let cancel = tokio::spawn(async move {
            tokio::time::sleep(Duration::from_millis(20)).await;
            registry.write().await.insert(canceled_id);
        });
        let finished = tokio::time::timeout(
            Duration::from_secs(1),
            wait_paddle_backoff(&deps, &job.job_id, Some("parent"), Duration::from_secs(5)),
        )
        .await
        .expect("cancel must interrupt backoff");
        assert!(!finished);
        cancel.await.unwrap();
    }
}

#[tokio::test]
async fn rate_limit_recovers() {
    run_remote_case(
        "paddle-rate-limit",
        Mock {
            submit_status: Some(429),
            ..Default::default()
        },
        true,
        2,
        1,
    )
    .await;
}

#[tokio::test]
async fn permanent_failed_task_does_not_resubmit() {
    for code in [401, 400] {
        run_remote_case(
            &format!("paddle-permanent-task-{code}"),
            Mock {
                task_error: Some(format!("OCR服务请求失败，状态码 {code}")),
                ..Default::default()
            },
            false,
            1,
            0,
        )
        .await;
    }
}

#[tokio::test]
async fn canceled_remote_job_never_submits() {
    let deps = test_deps("paddle-canceled-before-submit");
    let mut job = make_job(&deps);
    deps.canceled_jobs.write().await.insert(job.job_id.clone());
    let root = deps.persist.output_root.join(&job.job_id);
    let (state, client, server) = mock_server(Mock::default()).await;
    run_remote_ocr_transport_paddle(
        &deps,
        &mut job,
        &client,
        &root.join("result.json"),
        &root,
        &root,
        None,
    )
    .await
    .unwrap();
    assert!(state.lock().unwrap().submits.is_empty());
    assert_eq!(retries(&job), 0);
    server.abort();
}
