use super::{
    failure_regression_tests::test_deps, paddle_cache::*, paddle_chunks::run_local_paddle_chunks,
    paddle_splitter::SplitManifest,
};
use super::failure_regression_tests;
use crate::job_runner::ProcessRuntimeDeps;
use crate::models::{
    domain::{JobArtifacts, JobRuntimeState, JobSnapshot, JobStatusKind},
    request::CreateJobInput,
};
use crate::ocr_provider::paddle::PaddleClient;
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
    collections::{BTreeMap, HashMap},
    path::{Path, PathBuf},
    sync::Arc,
    sync::Mutex,
    time::Duration,
};

#[derive(Default)]
struct Mock {
    base: String,
    submits: BTreeMap<u32, usize>,
    tasks: HashMap<String, (u32, u32)>,
    polls: HashMap<String, usize>,
    downloads: HashMap<String, usize>,
    images: BTreeMap<u32, usize>,
    quota_start: Option<u32>,
    queue_once: Option<u16>,
    queue_seen: bool,
    poll_errors: usize,
    download_errors: usize,
    image_pages: Vec<u32>,
    expire_earlier_on_submit: bool,
    images_expired: bool,
    slow_first: bool,
    blocked_stage: Option<&'static str>,
    result_seen_early: bool,
    final_root: Option<PathBuf>,
}
fn check_no_final(mock: &mut Mock) {
    if let Some(root) = &mock.final_root {
        mock.result_seen_early |=
            root.join("ocr/result.json").exists() || root.join("md/full.md").exists();
    }
}
async fn submit(State(state): State<Arc<Mutex<Mock>>>, request: Request) -> Response {
    let body = to_bytes(request.into_body(), 8 * 1024 * 1024)
        .await
        .unwrap();
    let start = body.windows(5).position(|b| b == b"%PDF-").unwrap();
    let end = body.windows(5).rposition(|b| b == b"%%EOF").unwrap() + 5;
    let pdf = lopdf::Document::load_mem(&body[start..end]).unwrap();
    let pages = pdf.get_pages();
    let first = pdf
        .get_dictionary(*pages.first_key_value().unwrap().1)
        .unwrap();
    let height = first.get(b"MediaBox").unwrap().as_array().unwrap()[3]
        .as_i64()
        .unwrap();
    let first_page = (height - 2000) as u32;
    let n = pages.len() as u32;
    let blocked;
    let response = {
        let mut m = state.lock().unwrap();
        check_no_final(&mut m);
        *m.submits.entry(first_page).or_default() += 1;
        if m.quota_start == Some(first_page) {
            return (
                StatusCode::FORBIDDEN,
                Json(json!({"code":12001,"msg":"daily quota exhausted"})),
            )
                .into_response();
        }
        if let Some(status) = m.queue_once {
            if !m.queue_seen {
                m.queue_seen = true;
                return (
                    StatusCode::from_u16(status).unwrap(),
                    [("Retry-After", "1")],
                    Json(json!({"code":10010,"msg":"HTTP 400 queue full"})),
                )
                    .into_response();
            }
        }
        let id = format!("{first_page}-{n}-{}", m.submits[&first_page]);
        m.tasks.insert(id.clone(), (first_page, n));
        blocked = m.blocked_stage == Some("submit");
        Json(json!({"data":{"jobId":id}})).into_response()
    };
    if blocked {
        tokio::time::sleep(Duration::from_secs(60)).await;
    }
    response
}
async fn poll(
    State(state): State<Arc<Mutex<Mock>>>,
    axum::extract::Path(id): axum::extract::Path<String>,
) -> Response {
    let (response, delay) = {
        let mut m = state.lock().unwrap();
        check_no_final(&mut m);
        let count = m.polls.entry(id.clone()).or_default();
        *count += 1;
        let poll_count = *count;
        if m.poll_errors > 0 {
            m.poll_errors -= 1;
            return (StatusCode::BAD_GATEWAY, "transient poll").into_response();
        }
        let (start, n) = m.tasks[&id];
        let delay = if m.blocked_stage == Some("poll") {
            60000
        } else if m.slow_first && start == 0 {
            100
        } else {
            0
        };
        let response = if poll_count == 1 {
            Json(json!({"data":{"state":"running","extractProgress":{"extractedPages":n/2,"totalPages":n}}})).into_response()
        } else {
            Json(json!({"data":{"state":"done","resultUrl":{"jsonUrl":format!("{}/result/{id}",m.base)}}})).into_response()
        };
        (response, delay)
    };
    if delay > 0 {
        tokio::time::sleep(Duration::from_millis(delay)).await;
    }
    response
}
async fn result(
    State(state): State<Arc<Mutex<Mock>>>,
    axum::extract::Path(id): axum::extract::Path<String>,
) -> Response {
    let mut m = state.lock().unwrap();
    check_no_final(&mut m);
    *m.downloads.entry(id.clone()).or_default() += 1;
    if m.download_errors > 0 {
        m.download_errors -= 1;
        return (StatusCode::SERVICE_UNAVAILABLE, "transient download").into_response();
    }
    let (start, n) = m.tasks[&id];
    json!({"result":{"layoutParsingResults":(0..n).map(|i|{
        let global=start+i;
        let mut page=json!({"pageIndex":i,"prunedResult":{"parsing_res_list":[{"global_block_id":0,"global_group_id":0,"block_content":format!("marker-page-{}",global+1)}]},"markdown":{"text":format!("marker-page-{}",global+1)}});
        if m.image_pages.contains(&global){page["markdown"]=json!({"text":format!("marker-page-{} ![image](imgs/0.png)",global+1),"images":{"imgs/0.png":format!("{}/image/{global}",m.base)}});}
        page
    }).collect::<Vec<_>>(),"dataInfo":{"pages":(0..n).map(|_|json!({"width":200,"height":280})).collect::<Vec<_>>()}}}).to_string().into_response()
}
async fn image(
    State(state): State<Arc<Mutex<Mock>>>,
    axum::extract::Path(page): axum::extract::Path<u32>,
) -> Response {
    let (expired, blocked) = {
        let mut m = state.lock().unwrap();
        check_no_final(&mut m);
        *m.images.entry(page).or_default() += 1;
        (
            m.images_expired
                || (m.expire_earlier_on_submit && m.submits.keys().any(|start| *start > page)),
            m.blocked_stage == Some("image"),
        )
    };
    if blocked {
        tokio::time::sleep(Duration::from_secs(60)).await;
    }
    if expired {
        (StatusCode::FORBIDDEN, "expired").into_response()
    } else {
        format!("image-{page}").into_response()
    }
}
async fn server(mut m: Mock) -> (Arc<Mutex<Mock>>, PaddleClient, tokio::task::JoinHandle<()>) {
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    m.base = format!("http://{}", listener.local_addr().unwrap());
    let client = PaddleClient::new(&m.base, "test");
    let state = Arc::new(Mutex::new(m));
    let app = Router::new()
        .route("/api/v2/ocr/jobs", post(submit))
        .route("/api/v2/ocr/jobs/:id", get(poll))
        .route("/result/:id", get(result))
        .route("/image/:page", get(image))
        .with_state(state.clone());
    let handle = tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
    (state, client, handle)
}
fn deps(name: &str, pages: u32, workers: usize) -> ProcessRuntimeDeps {
    let mut deps = test_deps(name);
    let c = Arc::get_mut(&mut deps.config).unwrap();
    c.python_bin = if cfg!(windows) { "python" } else { "python3" }.into();
    c.scripts_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .unwrap()
        .join("scripts");
    c.provider_runtime.paddle.chunk_pages = pages;
    c.provider_runtime.paddle.chunk_workers = workers;
    c.provider_runtime.paddle.over_999_chunking_enabled = true;
    deps
}
fn job(deps: &ProcessRuntimeDeps, id: &str) -> JobRuntimeState {
    let mut request = CreateJobInput::default();
    request.ocr.provider = "paddle".into();
    request.ocr.poll_interval = 1;
    request.ocr.poll_timeout = 120;
    let mut job = JobSnapshot::new(id.into(), request, vec![]).into_runtime();
    job.status = JobStatusKind::Running;
    deps.db.save_job(&job.snapshot()).unwrap();
    job
}
fn pdf(path: &Path, pages: u32) {
    use lopdf::{dictionary, Document, Object};
    let mut d = Document::with_version("1.5");
    let parent = d.new_object_id();
    let kids=(0..pages).map(|i|Object::Reference(d.add_object(dictionary!{"Type"=>"Page","Parent"=>parent,"MediaBox"=>vec![0.into(),0.into(),200.into(),(2000+i as i64).into()]}))).collect::<Vec<_>>();
    d.objects.insert(
        parent,
        Object::Dictionary(dictionary! {"Type"=>"Pages","Kids"=>kids,"Count"=>pages as i64}),
    );
    let catalog = d.add_object(dictionary! {"Type"=>"Catalog","Pages"=>parent});
    d.trailer.set("Root", catalog);
    std::fs::create_dir_all(path.parent().unwrap()).unwrap();
    d.save(path).unwrap();
}
async fn run(
    deps: &ProcessRuntimeDeps,
    job: &mut JobRuntimeState,
    client: &PaddleClient,
    source: &Path,
) -> anyhow::Result<()> {
    let root = deps.persist.output_root.join(&job.job_id);
    std::fs::create_dir_all(&root)?;
    run_local_paddle_chunks(
        deps,
        job,
        client,
        source,
        &job.request_payload.ocr.paddle_model.clone(),
        &root.join("ocr/result.json"),
        &root,
        None,
    )
    .await
}
fn entries(root: &Path) -> Vec<PathBuf> {
    walkdir::WalkDir::new(root.join("cache/paddle_ocr_chunks"))
        .into_iter()
        .flatten()
        .filter(|e| e.file_name() == "manifest.json")
        .map(|e| e.path().parent().unwrap().to_owned())
        .collect()
}
fn merged(deps: &ProcessRuntimeDeps, job: &JobRuntimeState) -> Value {
    serde_json::from_slice(
        &std::fs::read(
            deps.persist
                .output_root
                .join(&job.job_id)
                .join("ocr/result.json"),
        )
        .unwrap(),
    )
    .unwrap()
}

#[tokio::test]
async fn document_1169_pages_59_chunks_monotonic_progress_single_publish_and_downloads() {
    let deps = deps("1169-e2e", 20, 2);
    let mut j = job(&deps, "large");
    let source = deps.persist.data_root.join("input.pdf");
    pdf(&source, 1169);
    let root = deps.persist.output_root.join(&j.job_id);
    let boundary = vec![
        0, 8, 9, 10, 19, 20, 98, 99, 100, 997, 998, 999, 1000, 1049, 1167, 1168,
    ];
    let (mock, client, server) = server(Mock {
        final_root: Some(root.clone()),
        image_pages: boundary.clone(),
        slow_first: true,
        ..Default::default()
    })
    .await;
    run(&deps, &mut j, &client, &source).await.unwrap();
    let m = mock.lock().unwrap();
    assert_eq!(m.submits.len(), 59);
    assert!(m.submits.values().all(|n| *n == 1));
    assert!(!m.result_seen_early);
    assert!(boundary.iter().all(|i| m.images[i] == 1));
    drop(m);
    let payload = merged(&deps, &j);
    let pages = payload["layoutParsingResults"].as_array().unwrap();
    assert_eq!(pages.len(), 1169);
    for (i, p) in pages.iter().enumerate() {
        assert_eq!(p["pageIndex"], i);
        assert_eq!(
            p["prunedResult"]["parsing_res_list"][0]["block_content"],
            format!("marker-page-{}", i + 1)
        );
    }
    let md = std::fs::read_to_string(root.join("md/full.md")).unwrap();
    assert!(md.contains("page-999/imgs/0.png"));
    assert!(md.contains("page-1000/imgs/0.png"));
    assert_eq!(j.progress_current, Some(1169));
    assert_eq!(j.progress_total, Some(1169));
    let events = std::fs::read_to_string(root.join("logs/events.jsonl")).unwrap();
    let mut previous = 0;
    let mut samples = 0;
    for line in events.lines() {
        let e: Value = serde_json::from_str(line).unwrap();
        if let Some(p) = e["payload"]["progress_current"].as_i64() {
            assert!((previous..=1169).contains(&p), "{e}");
            assert_eq!(e["payload"]["progress_total"], 1169);
            previous = p;
            samples += 1;
        }
    }
    assert!(samples > 0, "progress events missing");
    assert!(!root.join("paddle_chunks/tmp").exists());
    assert!(root.join("paddle_chunks/plan.json").exists());
    server.abort();
}

#[tokio::test]
async fn quota_stop_117_chunks_book_retry_reuses_79_and_corrupt_21_only_rebills_one() {
    let mut deps = deps("quota-117", 10, 1);
    let source = deps.persist.data_root.join("input.pdf");
    pdf(&source, 1170);
    let (mock, client, server) = server(Mock {
        quota_start: Some(790),
        ..Default::default()
    })
    .await;
    let mut child = job(&deps, "original-book-ocr");
    assert!(run(&deps, &mut child, &client, &source).await.is_err());
    assert!(child
        .stage_detail
        .as_deref()
        .unwrap()
        .contains("已保存 790/1170 页"));
    let cached = entries(&deps.persist.data_root);
    assert_eq!(cached.len(), 79);
    assert!(cached.iter().all(|p| p.join("complete").is_file()));
    let old_plan = deps
        .persist
        .output_root
        .join(&child.job_id)
        .join("paddle_chunks/plan.json");
    let mut plan: SplitManifest =
        serde_json::from_slice(&std::fs::read(&old_plan).unwrap()).unwrap();
    // The stored ten-page boundaries must survive a changed twenty-page default.
    plan.pages_per_chunk = 20;
    atomic_write(&old_plan, &serde_json::to_vec(&plan).unwrap()).unwrap();
    let mut parent = JobSnapshot::new("failed-book".into(), CreateJobInput::default(), vec![]);
    parent.status = JobStatusKind::Failed;
    parent.artifacts = Some(JobArtifacts {
        ocr_job_id: Some(child.job_id.clone()),
        ..Default::default()
    });
    deps.db.save_job(&parent).unwrap();
    let mut retry_parent = JobSnapshot::new("retry-book".into(), CreateJobInput::default(), vec![]);
    retry_parent.status = JobStatusKind::Running;
    deps.db
        .save_derived_job(&retry_parent, "failed-book")
        .unwrap();
    Arc::get_mut(&mut deps.config)
        .unwrap()
        .provider_runtime
        .paddle
        .chunk_pages = 20;
    mock.lock().unwrap().quota_start = None;
    mock.lock().unwrap().submits.clear();
    let mut retry = job(&deps, "retry-book-ocr");
    let root = deps.persist.output_root.join(&retry.job_id);
    std::fs::create_dir_all(&root).unwrap();
    run_local_paddle_chunks(
        &deps,
        &mut retry,
        &client,
        &source,
        "PaddleOCR-VL-1.6",
        &root.join("ocr/result.json"),
        &root,
        Some("retry-book"),
    )
    .await
    .unwrap();
    {
        let m = mock.lock().unwrap();
        assert_eq!(m.submits.len(), 38);
        assert!(m.submits.keys().all(|k| *k >= 790));
    }
    let entries = entries(&deps.persist.data_root);
    assert_eq!(entries.len(), 117);
    let corrupt = entries
        .iter()
        .find(|p| {
            let v: Value =
                serde_json::from_slice(&std::fs::read(p.join("result.json")).unwrap()).unwrap();
            v["layoutParsingResults"][0]["prunedResult"]["parsing_res_list"][0]["block_content"]
                == "marker-page-201"
        })
        .unwrap();
    std::fs::write(corrupt.join("result.json"), b"corrupt").unwrap();
    Arc::get_mut(&mut deps.config)
        .unwrap()
        .provider_runtime
        .paddle
        .chunk_pages = 10;
    mock.lock().unwrap().submits.clear();
    let mut repair = job(&deps, "repair-ocr");
    run(&deps, &mut repair, &client, &source).await.unwrap();
    assert_eq!(mock.lock().unwrap().submits, BTreeMap::from([(200, 1)]));
    server.abort();
}

#[tokio::test]
async fn cache_recovery_survives_fresh_db_and_process_runtime_deps() {
    let first_deps = deps("cross-restart", 10, 1);
    let source = first_deps.persist.data_root.join("input.pdf");
    pdf(&source, 1170);
    let (mock, client, server) = server(Mock {
        quota_start: Some(790),
        ..Default::default()
    })
    .await;
    let mut first = job(&first_deps, "restart-book-ocr");
    assert!(run(&first_deps, &mut first, &client, &source).await.is_err());
    assert_eq!(entries(&first_deps.persist.data_root).len(), 79);

    let mut parent = JobSnapshot::new("restart-parent".into(), CreateJobInput::default(), vec![]);
    parent.status = JobStatusKind::Failed;
    parent.artifacts = Some(JobArtifacts {
        ocr_job_id: Some(first.job_id.clone()),
        ..Default::default()
    });
    first_deps.db.save_job(&parent).unwrap();
    let mut retry_parent = JobSnapshot::new("restart-retry".into(), CreateJobInput::default(), vec![]);
    retry_parent.status = JobStatusKind::Running;
    first_deps
        .db
        .save_derived_job(&retry_parent, "restart-parent")
        .unwrap();
    let config = first_deps.config.clone();
    let output_root = config.output_root.clone();
    drop(first_deps);

    mock.lock().unwrap().quota_start = None;
    mock.lock().unwrap().submits.clear();
    let fresh = failure_regression_tests::reopen_test_deps(config);
    let mut retry = job(&fresh, "restart-retry-ocr");
    run(&fresh, &mut retry, &client, &source).await.unwrap();
    let submits = mock.lock().unwrap().submits.clone();
    assert_eq!(submits.values().sum::<usize>(), 38);
    assert!(submits.keys().all(|page| *page >= 790));
    let merged = std::fs::read(
        output_root
            .join(&retry.job_id)
            .join("ocr/result.json"),
    )
    .unwrap();
    let payload: Value = serde_json::from_slice(&merged).unwrap();
    assert_eq!(payload["layoutParsingResults"].as_array().unwrap().len(), 1170);
    server.abort();
}

#[tokio::test]
async fn no_cache_quota_failure_does_not_claim_resume_from_temporary_pages() {
    let deps = deps("no-cache-quota", 10, 1);
    let source = deps.persist.data_root.join("input.pdf");
    pdf(&source, 20);
    let (_mock, client, server) = server(Mock {
        quota_start: Some(10),
        ..Default::default()
    })
    .await;
    let mut child = job(&deps, "no-cache-quota-job");
    child.request_payload.ocr.no_cache = true;
    assert!(run(&deps, &mut child, &client, &source).await.is_err());
    let detail = child.stage_detail.as_deref().unwrap_or_default();
    assert!(detail.contains("忽略缓存强制重跑模式"));
    assert!(detail.contains("不会用于后续恢复"));
    server.abort();
}

#[tokio::test]
async fn fatal_quota_stop_prevents_waiting_workers_from_submitting_more_chunks() {
    let deps = deps("fatal-stop-workers", 10, 3);
    let source = deps.persist.data_root.join("input.pdf");
    pdf(&source, 40);
    let (mock, client, server) = server(Mock {
        quota_start: Some(0),
        ..Default::default()
    })
    .await;
    let mut child = job(&deps, "fatal-stop");
    let root = deps.persist.output_root.join(&child.job_id);
    std::fs::create_dir_all(&root).unwrap();
    // Deterministic 1-permit semaphore proves waiting workers see fatal_stop before acquiring/submitting.
    let sem = std::sync::Arc::new(tokio::sync::Semaphore::new(1));
    let model = child.request_payload.ocr.paddle_model.clone();
    assert!(
        super::paddle_chunks::run_local_paddle_chunks_with_semaphore(
            &deps,
            &mut child,
            &client,
            &source,
            &model,
            &root.join("ocr/result.json"),
            &root,
            None,
            sem,
        )
        .await
        .is_err()
    );
    let submits = mock.lock().unwrap().submits.clone();
    assert_eq!(submits.len(), 1, "waiting workers must not submit after fatal quota stop: {submits:?}");
    assert_eq!(submits.get(&0), Some(&1));
    server.abort();
}

#[tokio::test]
async fn multi_api_key_private_cache_uses_honest_message_and_skips_tail_busting() {
    let mut deps = deps("multi-key-private", 10, 1);
    let config = std::sync::Arc::get_mut(&mut deps.config).unwrap();
    config.api_keys.insert("key-a".into());
    config.api_keys.insert("key-b".into());
    let source = deps.persist.data_root.join("input.pdf");
    pdf(&source, 20);
    let (_mock, client, server) = server(Mock {
        quota_start: Some(10),
        ..Default::default()
    })
    .await;
    let mut child = job(&deps, "multi-key-job");
    assert!(run(&deps, &mut child, &client, &source).await.is_err());
    let detail = child.stage_detail.as_deref().unwrap_or_default();
    assert!(detail.contains("多 API Key"), "unexpected detail: {detail}");
    assert!(detail.contains("不会用于后续恢复"), "unexpected detail: {detail}");
    assert!(!detail.contains("强制重跑模式"), "must not falsely blame forced rerun: {detail}");
    assert!(entries(&deps.persist.data_root).is_empty(), "shared cache must remain untouched");
    server.abort();
}

#[tokio::test]
async fn crash_recovery_keeps_paid_json_and_emits_partial_warning_with_expired_images() {
    let deps = deps("crash-assets", 10, 1);
    let source = deps.persist.data_root.join("input.pdf");
    pdf(&source, 10);
    let (mock, client, server) = server(Mock {
        image_pages: vec![0],
        ..Default::default()
    })
    .await;
    let mut first = job(&deps, "first");
    run(&deps, &mut first, &client, &source).await.unwrap();
    let entry = entries(&deps.persist.data_root).pop().unwrap();
    let mut manifest: ChunkCacheManifest =
        serde_json::from_slice(&std::fs::read(entry.join("manifest.json")).unwrap()).unwrap();
    manifest.state = "ocr_ready".into();
    manifest.image_manifest.clear();
    atomic_write(
        &entry.join("manifest.json"),
        &serde_json::to_vec(&manifest).unwrap(),
    )
    .unwrap();
    std::fs::remove_file(entry.join("complete")).unwrap();
    std::fs::remove_dir_all(entry.join("assets")).unwrap();
    mock.lock().unwrap().images_expired = true;
    let mut retry = job(&deps, "recovered");
    run(&deps, &mut retry, &client, &source).await.unwrap();
    assert_eq!(mock.lock().unwrap().submits[&0], 1);
    assert_eq!(
        merged(&deps, &retry)["_meta"]["markdownAssetsPartial"],
        true
    );
    let events = std::fs::read_to_string(
        deps.persist
            .output_root
            .join(&retry.job_id)
            .join("logs/events.jsonl"),
    )
    .unwrap();
    assert!(events.contains("markdown_assets_partial"));
    assert!(entry.join("result.json").exists());
    server.abort();
}

#[tokio::test]
async fn intact_assets_ignore_expired_urls_and_no_cache_uses_only_private_storage() {
    let deps = deps("intact-assets", 10, 2);
    let source = deps.persist.data_root.join("input.pdf");
    pdf(&source, 20);
    let (mock, client, server) = server(Mock {
        image_pages: vec![0, 1, 10],
        ..Default::default()
    })
    .await;
    let mut first = job(&deps, "first");
    run(&deps, &mut first, &client, &source).await.unwrap();
    mock.lock().unwrap().images_expired = true;
    let mut retry = job(&deps, "cached");
    run(&deps, &mut retry, &client, &source).await.unwrap();
    assert_eq!(mock.lock().unwrap().submits.values().sum::<usize>(), 2);
    assert!(mock.lock().unwrap().images.values().all(|n| *n == 1));
    let count = entries(&deps.persist.data_root).len();
    mock.lock().unwrap().images_expired = false;
    let mut bypass = job(&deps, "bypass");
    bypass.request_payload.ocr.no_cache = true;
    run(&deps, &mut bypass, &client, &source).await.unwrap();
    assert_eq!(entries(&deps.persist.data_root).len(), count);
    assert_eq!(mock.lock().unwrap().submits.values().sum::<usize>(), 4);
    assert!(deps
        .persist
        .output_root
        .join("bypass/md/images/page-1/imgs/0.png")
        .exists());
    let mut forced = job(&deps, "forced");
    forced
        .request_payload
        .ocr
        .options
        .insert("force_full_reprocess".into(), json!(true));
    run(&deps, &mut forced, &client, &source).await.unwrap();
    assert_eq!(entries(&deps.persist.data_root).len(), count);
    assert_eq!(mock.lock().unwrap().submits.values().sum::<usize>(), 6);
    server.abort();
}

#[tokio::test]
async fn simultaneous_identical_jobs_singleflight_and_step_retries_share_tasks_and_urls() {
    let deps = deps("simultaneous", 10, 2);
    let source = deps.persist.data_root.join("input.pdf");
    pdf(&source, 20);
    let (mock, client, server) = server(Mock {
        poll_errors: 1,
        download_errors: 1,
        slow_first: true,
        ..Default::default()
    })
    .await;
    let mut first = job(&deps, "one");
    let mut second = job(&deps, "two");
    let (a, b) = tokio::join!(
        run(&deps, &mut first, &client, &source),
        run(&deps, &mut second, &client, &source)
    );
    a.unwrap();
    b.unwrap();
    assert_eq!(mock.lock().unwrap().submits.values().sum::<usize>(), 2);
    assert_eq!(mock.lock().unwrap().downloads.len(), 2);
    assert_eq!(mock.lock().unwrap().downloads.values().sum::<usize>(), 3);
    server.abort();
}

#[tokio::test]
async fn queue_full_400_and_429_retry_with_retry_after_and_throttle() {
    for status in [400, 429] {
        let deps = deps(&format!("queue-{status}"), 10, 2);
        let source = deps.persist.data_root.join("input.pdf");
        pdf(&source, 30);
        let (mock, client, server) = server(Mock {
            queue_once: Some(status),
            ..Default::default()
        })
        .await;
        let mut j = job(&deps, "queue");
        run(&deps, &mut j, &client, &source).await.unwrap();
        assert_eq!(mock.lock().unwrap().submits.values().sum::<usize>(), 4);
        let events = std::fs::read_to_string(
            deps.persist
                .output_root
                .join(&j.job_id)
                .join("logs/events.jsonl"),
        )
        .unwrap();
        assert!(events.contains("queue_full"));
        server.abort();
    }
}

#[tokio::test]
async fn cancellation_during_submit_poll_and_image_download_stops_promptly() {
    for stage in ["submit", "poll", "image"] {
        let deps = deps(&format!("cancel-{stage}"), 10, 1);
        let source = deps.persist.data_root.join("input.pdf");
        pdf(&source, 10);
        let (mock, client, server) = server(Mock {
            blocked_stage: Some(stage),
            image_pages: vec![0],
            ..Default::default()
        })
        .await;
        let mut j = job(&deps, "canceled");
        let registry = deps.canceled_jobs.clone();
        let id = j.job_id.clone();
        let cancel = tokio::spawn(async move {
            loop {
                let ready = {
                    let m = mock.lock().unwrap();
                    match stage {
                        "submit" => !m.submits.is_empty(),
                        "poll" => !m.polls.is_empty(),
                        _ => !m.images.is_empty(),
                    }
                };
                if ready {
                    break;
                }
                tokio::time::sleep(Duration::from_millis(10)).await;
            }
            registry.write().await.insert(id);
        });
        tokio::time::timeout(
            Duration::from_secs(10),
            run(&deps, &mut j, &client, &source),
        )
        .await
        .unwrap()
        .unwrap();
        cancel.await.unwrap();
        assert!(!deps
            .persist
            .output_root
            .join(&j.job_id)
            .join("paddle_chunks/tmp")
            .exists());
        server.abort();
    }
}

#[tokio::test]
async fn no_cache_downloads_first_chunk_before_later_chunk_expires_its_url() {
    let deps = deps("no-cache-expiring", 10, 1);
    let source = deps.persist.data_root.join("input.pdf");
    pdf(&source, 30);
    let (mock, client, server) = server(Mock {
        image_pages: vec![0, 10, 20],
        expire_earlier_on_submit: true,
        ..Default::default()
    })
    .await;
    let mut j = job(&deps, "no-cache");
    j.request_payload.ocr.no_cache = true;
    run(&deps, &mut j, &client, &source).await.unwrap();
    assert!(!deps
        .persist
        .data_root
        .join("cache/paddle_ocr_chunks")
        .exists());
    assert_eq!(mock.lock().unwrap().images.values().sum::<usize>(), 3);
    assert!(deps
        .persist
        .output_root
        .join(&j.job_id)
        .join("md/images/page-1/imgs/0.png")
        .is_file());
    server.abort();
}

#[tokio::test]
async fn cancel_splitter_kills_process_and_removes_temporary_pdfs() {
    let mut deps = deps("cancel-splitter", 10, 1);
    let source = deps.persist.data_root.join("input.pdf");
    pdf(&source, 10);
    let scripts = deps.persist.data_root.join("切片器");
    std::fs::create_dir_all(scripts.join("entrypoints")).unwrap();
    std::fs::write(scripts.join("entrypoints/run_split_paddle_chunks.py"),r#"import argparse,json,os,pathlib,time
p=argparse.ArgumentParser();p.add_argument('--spec');a=p.parse_args()
s=json.loads(pathlib.Path(a.spec).read_text(encoding='utf-8'));root=pathlib.Path(s['outputs']['output_dir'])
(root/'tmp').mkdir(parents=True,exist_ok=True)
(root/'tmp/chunk.pdf').write_bytes(b'temporary')
(root/'splitter.pid').write_text(str(os.getpid()))
while True:
    (root/'heartbeat').write_text(str(time.time()))
    time.sleep(0.02)
"#).unwrap();
    Arc::get_mut(&mut deps.config).unwrap().scripts_dir = scripts;
    let mut j = job(&deps, "cancel-splitter");
    let root = deps.persist.output_root.join(&j.job_id);
    let registry = deps.canceled_jobs.clone();
    let id = j.job_id.clone();
    let pid = root.join("paddle_chunks/splitter.pid");
    let cancel = tokio::spawn(async move {
        loop {
            if pid.exists() {
                break;
            }
            tokio::time::sleep(Duration::from_millis(10)).await;
        }
        registry.write().await.insert(id);
    });
    let client = PaddleClient::new("http://127.0.0.1:1", "unused");
    tokio::time::timeout(
        Duration::from_secs(10),
        run(&deps, &mut j, &client, &source),
    )
    .await
    .unwrap()
    .unwrap();
    cancel.await.unwrap();
    assert!(!root.join("paddle_chunks/tmp").exists());
    let heartbeat = root.join("paddle_chunks/heartbeat");
    let before = std::fs::read(&heartbeat).unwrap();
    tokio::time::sleep(Duration::from_millis(150)).await;
    assert_eq!(
        before,
        std::fs::read(heartbeat).unwrap(),
        "splitter process still running after cancellation"
    );
}

#[tokio::test]
async fn real_splitter_bisects_byte_boundaries_reserves_no_cache_tail_and_rejects_oversized_single_page(
) {
    let mut deps = deps("byte-bisection", 10, 1);
    let source = deps.persist.data_root.join("input.pdf");
    pdf(&source, 10);
    let (mock, client, server) = server(Mock::default()).await;
    let mut baseline = job(&deps, "baseline");
    run(&deps, &mut baseline, &client, &source).await.unwrap();
    let plan: SplitManifest = serde_json::from_slice(
        &std::fs::read(
            deps.persist
                .output_root
                .join("baseline/paddle_chunks/plan.json"),
        )
        .unwrap(),
    )
    .unwrap();
    let limit = plan.chunks[0].bytes / 2;
    Arc::get_mut(&mut deps.config)
        .unwrap()
        .provider_runtime
        .paddle
        .chunk_max_bytes = limit;
    let mut bounded = job(&deps, "bounded");
    bounded.request_payload.ocr.no_cache = true;
    run(&deps, &mut bounded, &client, &source).await.unwrap();
    let actual: SplitManifest = serde_json::from_slice(
        &std::fs::read(
            deps.persist
                .output_root
                .join("bounded/paddle_chunks/plan.json"),
        )
        .unwrap(),
    )
    .unwrap();
    assert!(actual.chunks.len() > 1);
    assert!(actual
        .chunks
        .iter()
        .all(|c| c.bytes + actual.reserve_tail_bytes <= limit));
    let submits = mock.lock().unwrap().submits.values().sum::<usize>();
    Arc::get_mut(&mut deps.config)
        .unwrap()
        .provider_runtime
        .paddle
        .chunk_max_bytes = 1;
    let mut too_small = job(&deps, "oversized");
    let error = run(&deps, &mut too_small, &client, &source)
        .await
        .unwrap_err();
    assert!(error.to_string().contains("per-chunk limit"));
    assert_eq!(
        mock.lock().unwrap().submits.values().sum::<usize>(),
        submits
    );
    server.abort();
}

#[tokio::test]
async fn prior_plan_reuses_bisected_intervals_only_when_source_and_selection_match() {
    let deps = deps("prior-bisected", 20, 1);
    let source = deps.persist.data_root.join("input.pdf");
    pdf(&source, 20);
    let mut j = job(&deps, "bisected");
    let root = deps.persist.output_root.join(&j.job_id);
    let dir = root.join("paddle_chunks");
    std::fs::create_dir_all(&dir).unwrap();
    let intervals = [(0, 5), (5, 10), (10, 20)];
    let plan = SplitManifest {
        splitter_contract_version: 1,
        source_total_pages: 20,
        source_pdf_sha256: sha256_file(&source).unwrap(),
        pages_per_chunk: 20,
        max_chunk_bytes: 52428800,
        reserve_tail_bytes: 0,
        selected_pages: json!({"page_ranges":""}),
        chunks: intervals
            .iter()
            .enumerate()
            .map(|(i, (s, e))| super::paddle_splitter::SplitChunk {
                chunk_index: i,
                start_page: *s,
                end_page: *e,
                page_count: e - s,
                rel_path: format!("tmp/chunk-{i:04}.pdf"),
                bytes: 0,
                pdf_sha256: String::new(),
            })
            .collect(),
    };
    atomic_write(&dir.join("plan.json"), &serde_json::to_vec(&plan).unwrap()).unwrap();
    assert_eq!(
        super::paddle_splitter::resolve_prior_chunk_plan(
            &deps,
            &j,
            None,
            &plan.source_pdf_sha256,
            &plan.selected_pages
        )
        .unwrap(),
        Some(intervals.to_vec())
    );
    assert!(super::paddle_splitter::resolve_prior_chunk_plan(
        &deps,
        &j,
        None,
        "changed",
        &plan.selected_pages
    )
    .unwrap()
    .is_none());
    assert!(super::paddle_splitter::resolve_prior_chunk_plan(
        &deps,
        &j,
        None,
        &plan.source_pdf_sha256,
        &json!([1, 3])
    )
    .unwrap()
    .is_none());
    let (mock, client, server) = server(Mock::default()).await;
    run(&deps, &mut j, &client, &source).await.unwrap();
    assert_eq!(
        mock.lock()
            .unwrap()
            .submits
            .keys()
            .copied()
            .collect::<Vec<_>>(),
        vec![0, 5, 10]
    );
    server.abort();
}
