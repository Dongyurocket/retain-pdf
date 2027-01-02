use std::path::{Path, PathBuf};

use anyhow::{anyhow, Result};
use serde_json::json;

use crate::models::domain::{now_iso, JobRuntimeState};
use crate::ocr_provider::paddle::{
    map_task_status as map_paddle_task_status, normalize_model_name,
    resolve_paddle_submission_policy_for_base_url, PaddleClient, PaddleProviderError,
    PaddleSubmissionPolicy,
};
use crate::ocr_provider::OcrTaskHandle;

use super::artifacts::download_source_pdf;
use super::artifacts::persist_provider_result;
pub(super) use super::paddle_chunks::run_local_paddle_chunks;
use super::paddle_errors::attach_paddle_runtime_error;
use super::paddle_markdown::{
    materialize_paddle_markdown_artifacts_with_options, validate_paddle_payload_page_count,
};
use super::paddle_payload::build_paddle_optional_payload;
use super::paddle_retry::{
    max_retries_for_paddle_error, schedule_paddle_retry, should_retry_paddle_error,
};
use super::polling::{near_done_poll_interval, should_stop_polling, wait_next_poll_or_timeout_for};
use super::status::{record_provider_trace, update_ocr_job_from_status};
use crate::job_runner::{ocr_provider_diagnostics_mut, ProcessRuntimeDeps};

use super::save_ocr_job;

pub(super) async fn run_local_ocr_transport_paddle(
    deps: &ProcessRuntimeDeps,
    job: &mut JobRuntimeState,
    client: &PaddleClient,
    upload_path: &Path,
    provider_result_json_path: &Path,
    job_root: &Path,
    parent_job_id: Option<&str>,
) -> Result<()> {
    if should_stop_polling(deps, &job.job_id, parent_job_id).await {
        return Ok(());
    }
    log_paddle_unsupported_options(job);
    let model_name = normalize_model_name(&job.request_payload.ocr.paddle_model);
    job.request_payload.ocr.paddle_model = model_name.clone();
    let inspect_deps = deps.clone();
    let inspect_job = job.snapshot().into_runtime();
    let inspect_path = upload_path.to_owned();
    if tokio::task::spawn_blocking(move || {
        should_chunk_local_paddle_pdf(&inspect_deps, &inspect_job, &inspect_path)
    })
    .await??
    {
        return run_local_paddle_chunks(
            deps,
            job,
            client,
            upload_path,
            &model_name,
            provider_result_json_path,
            job_root,
            parent_job_id,
        )
        .await;
    }
    let path = upload_path.to_owned();
    let expected_pages = tokio::task::spawn_blocking(move || {
        lopdf::Document::load(path)
            .ok()
            .map(|doc| doc.get_pages().len())
    })
    .await?;
    run_paddle_execution_with_retry(
        deps,
        job,
        client,
        Some(upload_path),
        &model_name,
        provider_result_json_path,
        job_root,
        parent_job_id,
        expected_pages,
    )
    .await
}

fn should_chunk_local_paddle_pdf(
    deps: &ProcessRuntimeDeps,
    job: &JobRuntimeState,
    source_pdf: &Path,
) -> Result<bool> {
    let request = &job.request_payload;
    if resolve_paddle_submission_policy_for_base_url(
        &request.workflow,
        &request.source.source_url,
        &request.ocr.paddle_api_url,
        &deps.paddle_runtime().default_base_url,
        &request.ocr.options,
    ) == PaddleSubmissionPolicy::SingleUpload
    {
        return Ok(false);
    }
    let pages = lopdf::Document::load(source_pdf)
        .map_err(|error| anyhow!("cannot inspect Paddle source PDF: {error}"))?
        .get_pages()
        .len();
    let runtime = deps.paddle_runtime();
    let limits = &deps.config.provider_limits;
    if !runtime.over_999_chunking_enabled
        && limits.paddle_max_pages > 0
        && pages > limits.paddle_max_pages as usize
    {
        return Err(anyhow!(
            "PaddleOCR API 限制：PDF 页数必须不超过 {} 页；当前文件为 {pages} 页",
            limits.paddle_max_pages
        ));
    }
    let bytes = paddle_upload_bytes(
        std::fs::metadata(source_pdf)?.len(),
        super::paddle_chunks::bypass_cache(job),
    );
    Ok(pages > runtime.effective_chunk_pages(limits) as usize
        || bytes > runtime.effective_chunk_max_bytes(limits))
}

pub(super) async fn run_remote_ocr_transport_paddle(
    deps: &ProcessRuntimeDeps,
    job: &mut JobRuntimeState,
    client: &PaddleClient,
    provider_result_json_path: &Path,
    source_dir: &Path,
    job_root: &Path,
    parent_job_id: Option<&str>,
) -> Result<()> {
    if should_stop_polling(deps, &job.job_id, parent_job_id).await {
        return Ok(());
    }
    log_paddle_unsupported_options(job);
    let model_name = normalize_model_name(&job.request_payload.ocr.paddle_model);
    job.request_payload.ocr.paddle_model = model_name.clone();
    let source_pdf = if job.request_payload.ocr.no_cache {
        Some(
            download_source_pdf(&job.request_payload.source.source_url, source_dir)
                .await
                .map_err(|err| attach_paddle_runtime_error(job, err, "download"))?,
        )
    } else {
        None
    };
    run_paddle_execution_with_retry(
        deps,
        job,
        client,
        source_pdf.as_deref(),
        &model_name,
        provider_result_json_path,
        job_root,
        parent_job_id,
        None,
    )
    .await
}

/// Single-upload execution owns its retry accounting and cancellation boundary.
async fn run_paddle_execution_with_retry(
    deps: &ProcessRuntimeDeps,
    job: &mut JobRuntimeState,
    client: &PaddleClient,
    local_path: Option<&Path>,
    model_name: &str,
    result_path: &Path,
    job_root: &Path,
    parent_job_id: Option<&str>,
    expected_pages: Option<usize>,
) -> Result<()> {
    let job_id = job.job_id.clone();
    tokio::select! {
        result=run_paddle_execution_with_retry_inner(deps,job,client,local_path,model_name,result_path,job_root,parent_job_id,expected_pages)=>result,
        _=async {loop{if should_stop_polling(deps,&job_id,parent_job_id).await{break;}tokio::time::sleep(std::time::Duration::from_millis(50)).await;}}=>Ok(()),
    }
}

async fn run_paddle_execution_with_retry_inner(
    deps: &ProcessRuntimeDeps,
    job: &mut JobRuntimeState,
    client: &PaddleClient,
    local_path: Option<&Path>,
    model_name: &str,
    result_path: &Path,
    job_root: &Path,
    parent_job_id: Option<&str>,
    expected_pages: Option<usize>,
) -> Result<()> {
    let _permit = super::paddle_chunks::global_paddle_inflight_semaphore(
        deps.paddle_runtime().global_max_inflight,
    )
    .acquire_owned()
    .await?;
    // Transport retries are disabled here. Submit retries end once a task id is
    // acquired, so poll/download failures can never create a second billable task.
    let client = client.without_transport_retries();
    let optional_payload = build_paddle_optional_payload(
        model_name,
        deps.paddle_runtime().max_input_images,
        &job.request_payload.ocr.options,
    );
    let mut submit_attempt = 1usize;
    let created = loop {
        if should_stop_polling(deps, &job.job_id, parent_job_id).await {
            return Ok(());
        }
        let result = if let Some(path) = local_path {
            let (submit_path, guard) = prepare_paddle_submit_path(job, path)
                .map_err(|err| attach_paddle_runtime_error(job, err, "prepare"))?;
            let guard = UploadCopyGuard(guard);
            let max_bytes = deps.config.provider_limits.paddle_max_bytes;
            if max_bytes > 0 && std::fs::metadata(&submit_path)?.len() > max_bytes {
                drop(guard);
                return Err(attach_paddle_runtime_error(
                    job,
                    anyhow!(
                        "PaddleOCR API 限制：PDF 文件大小必须不超过 {:.0}MB；当前提交文件为 {:.2}MB",
                        max_bytes as f64 / 1024.0 / 1024.0,
                        std::fs::metadata(&submit_path)?.len() as f64 / 1024.0 / 1024.0
                    ),
                    "submit",
                ));
            }
            let submitted = client
                .submit_local_file(&submit_path, model_name, &optional_payload)
                .await;
            drop(guard);
            submitted
        } else {
            client
                .submit_remote_url(
                    &job.request_payload.source.source_url,
                    model_name,
                    &optional_payload,
                )
                .await
        }
        .map_err(|err| attach_paddle_runtime_error(job, err, "submit"));
        match result {
            Ok(created) => break created,
            Err(err) => {
                let max_retries = max_retries_for_paddle_error(&err, 2);
                if submit_attempt > max_retries || !should_retry_paddle_error(&err) {
                    return Err(err);
                }
                let resource = local_path
                    .map(|p| p.display().to_string())
                    .unwrap_or_else(|| "remote URL".to_string());
                if !schedule_paddle_retry(
                    deps,
                    job,
                    parent_job_id,
                    "submit",
                    &resource,
                    submit_attempt,
                    max_retries,
                    &err,
                )
                .await?
                {
                    return Ok(());
                }
                submit_attempt += 1;
            }
        }
    };
    run_paddle_poll_loop(
        deps,
        job,
        &client,
        created.data,
        created.trace_id,
        result_path,
        job_root,
        parent_job_id,
        expected_pages,
        PaddlePublishMode::FinalSingleShot,
    )
    .await
}

#[derive(Clone, Copy, PartialEq, Eq)]
pub(super) enum PaddlePublishMode {
    FinalSingleShot,
    ChunkPrivateOnly,
}

async fn run_paddle_poll_loop(
    deps: &ProcessRuntimeDeps,
    job: &mut JobRuntimeState,
    client: &PaddleClient,
    job_id: String,
    trace_id: Option<String>,
    provider_result_json_path: &Path,
    job_root: &Path,
    parent_job_id: Option<&str>,
    expected_pages: Option<usize>,
    publish_mode: PaddlePublishMode,
) -> Result<()> {
    record_provider_trace(job, trace_id);
    ocr_provider_diagnostics_mut(job).handle.task_id = Some(job_id.clone());
    job.append_log(&format!("task_id: {}", job_id));
    job.stage = Some("ocr_processing".to_string());
    job.stage_detail = Some("Paddle 任务已提交，等待解析".to_string());
    job.updated_at = now_iso();
    save_ocr_job(deps, job, parent_job_id).await?;

    let poll_interval = std::cmp::max(job.request_payload.ocr.poll_interval, 1) as u64;
    let timeout_secs = std::cmp::max(job.request_payload.ocr.poll_timeout, 1) as u64;

    let started = std::time::Instant::now();
    loop {
        if should_stop_polling(deps, &job.job_id, parent_job_id).await {
            return Ok(());
        }
        let mut poll_retries = 0;
        let task = loop {
            if should_stop_polling(deps, &job.job_id, parent_job_id).await {
                return Ok(());
            }
            match client.query_job(&job_id).await {
                Ok(task) => break task,
                Err(err) => {
                    let err = attach_paddle_runtime_error(job, err, "poll");
                    if poll_retries >= max_retries_for_paddle_error(&err, 3)
                        || !should_retry_paddle_error(&err)
                    {
                        return Err(err);
                    }
                    poll_retries += 1;
                    if !schedule_paddle_retry(
                        deps,
                        job,
                        parent_job_id,
                        "poll",
                        &job_id,
                        poll_retries,
                        3,
                        &err,
                    )
                    .await?
                    {
                        return Ok(());
                    }
                    if started.elapsed().as_secs() >= timeout_secs {
                        return Err(attach_paddle_runtime_error(
                            job,
                            PaddleProviderError::poll_timeout(&job_id).into(),
                            "poll",
                        ));
                    }
                }
            }
        };
        ocr_provider_diagnostics_mut(job).last_error = None;
        record_provider_trace(job, task.trace_id.clone());
        let item = task.data;
        job.append_log(&format!("paddle task {}: state={}", job_id, item.state));
        update_ocr_job_from_status(
            deps,
            job,
            map_paddle_task_status(
                &item.state,
                OcrTaskHandle {
                    batch_id: None,
                    task_id: Some(job_id.clone()),
                    file_name: None,
                },
                Some(item.error_msg.clone()),
                task.trace_id.clone(),
            ),
            item.extract_progress
                .as_ref()
                .and_then(|progress| progress.extracted_pages),
            item.extract_progress
                .as_ref()
                .and_then(|progress| progress.total_pages),
            parent_job_id,
        )
        .await?;

        if should_stop_polling(deps, &job.job_id, parent_job_id).await {
            return Ok(());
        }
        if item.state == "done" {
            let jsonl_url = item
                .result_url
                .as_ref()
                .map(|v| v.json_url.trim().to_string())
                .filter(|v| !v.is_empty())
                .ok_or_else(|| {
                    anyhow::Error::new(PaddleProviderError::invalid_response(
                        "poll",
                        "Paddle task finished but resultUrl.jsonUrl is missing",
                        task.trace_id.as_deref(),
                    ))
                })
                .map_err(|err| attach_paddle_runtime_error(job, err, "poll"))?;
            let mut download_retries = 0;
            let result = loop {
                if should_stop_polling(deps, &job.job_id, parent_job_id).await {
                    return Ok(());
                }
                match client.download_jsonl_result(&jsonl_url).await {
                    Ok(result) => break result,
                    Err(err) => {
                        let err = attach_paddle_runtime_error(job, err, "download");
                        let max = max_retries_for_paddle_error(&err, 3);
                        if download_retries >= max || !should_retry_paddle_error(&err) {
                            return Err(err);
                        }
                        download_retries += 1;
                        if !schedule_paddle_retry(
                            deps,
                            job,
                            parent_job_id,
                            "download",
                            &jsonl_url,
                            download_retries,
                            max,
                            &err,
                        )
                        .await?
                        {
                            return Ok(());
                        }
                    }
                }
            };
            ocr_provider_diagnostics_mut(job).artifacts.full_zip_url = Some(jsonl_url.clone());
            let mut payload = result.payload;
            if let Some(expected) = expected_pages {
                validate_paddle_payload_page_count(&payload, expected, task.trace_id.as_deref())
                    .map_err(|err| attach_paddle_runtime_error(job, err, "download"))?;
            }
            if let Some(meta) = payload.get_mut("_meta").and_then(|v| v.as_object_mut()) {
                meta.insert("provider".to_string(), json!("paddle"));
                meta.insert("taskId".to_string(), json!(job_id));
                meta.insert("jsonlUrl".to_string(), json!(jsonl_url));
                meta.insert(
                    "traceId".to_string(),
                    json!(task.trace_id.clone().unwrap_or_default()),
                );
            }
            if publish_mode == PaddlePublishMode::FinalSingleShot {
                persist_provider_result(job, provider_result_json_path, &payload).await?;
                if let Some(markdown_path) = materialize_paddle_markdown_artifacts_with_options(
                    &payload,
                    job_root,
                    deps.paddle_runtime().allow_private_urls,
                )
                .await?
                {
                    job.append_log(&format!("published markdown: {}", markdown_path.display()));
                }
            } else {
                super::paddle_cache::atomic_write(
                    provider_result_json_path,
                    &serde_json::to_vec(&payload)?,
                )?;
            }
            return Ok(());
        }
        if item.state == "failed" {
            let err = anyhow::Error::new(PaddleProviderError::provider_failed(
                item.error_msg.trim(),
                task.trace_id.as_deref(),
            ));
            return Err(attach_paddle_runtime_error(job, err, "poll"));
        }
        let extracted_pages = item
            .extract_progress
            .as_ref()
            .and_then(|progress| progress.extracted_pages);
        let total_pages = item
            .extract_progress
            .as_ref()
            .and_then(|progress| progress.total_pages);
        let interval = near_done_poll_interval(poll_interval, extracted_pages, total_pages);
        wait_next_poll_or_timeout_for(started, timeout_secs, interval, || {
            format!("Timed out waiting for Paddle task {}", job_id)
        })
        .await
        .map_err(|_err| {
            let err = anyhow::Error::new(PaddleProviderError::poll_timeout(&job_id));
            attach_paddle_runtime_error(job, err, "poll")
        })?;
    }
}

fn log_paddle_unsupported_options(job: &mut JobRuntimeState) {
    if job.request_payload.ocr.disable_formula {
        job.append_log("paddle provider note: disable_formula is not supported by rust_api transport and will be ignored");
    }
    if job.request_payload.ocr.disable_table {
        job.append_log("paddle provider note: disable_table is not supported by rust_api transport and will be ignored");
    }
    if !job.request_payload.ocr.extra_formats.trim().is_empty() {
        job.append_log("paddle provider note: extra_formats is not supported and will be ignored");
    }
}

/// Paddle 服务端按文件内容指纹复用解析结果（同一文件重复提交会在几秒内返回
/// 相同结果），且其异步接口没有缓存开关。彻底重跑（no_cache）时给上传字节
/// 追加惰性 PDF 尾注释，使服务端视为新文件重新解析；返回临时副本路径，
/// 提交完成后由调用方删除。
fn prepare_paddle_submit_path(
    job: &mut JobRuntimeState,
    upload_path: &Path,
) -> Result<(PathBuf, Option<PathBuf>)> {
    if !super::paddle_chunks::bypass_cache(job) {
        return Ok((upload_path.to_path_buf(), None));
    }
    match build_cache_busted_upload_copy(upload_path) {
        Ok(temp_path) => {
            job.append_log(
                "paddle provider note: no_cache enabled, submitting a cache-busted upload copy to bypass provider-side result reuse",
            );
            Ok((temp_path.clone(), Some(temp_path)))
        }
        Err(err) => Err(anyhow!(
            "failed to build cache-busted upload copy for Paddle no_cache: {err}"
        )),
    }
}

// Fixed width keeps the size check exact even when the retry nonce changes.
fn cache_bust_comment(unique: u128) -> String {
    format!(
        "\n% retain-pdf no-cache bust {:010x}-{unique:032x}\n",
        std::process::id()
    )
}

pub(super) fn paddle_upload_bytes(pdf_bytes: u64, no_cache: bool) -> u64 {
    crate::ocr_provider::paddle::paddle_upload_bytes(pdf_bytes, no_cache)
}

pub(super) fn build_cache_busted_upload_copy(upload_path: &Path) -> Result<PathBuf> {
    let mut bytes = std::fs::read(upload_path)?;
    let unique = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|value| value.as_nanos())
        .unwrap_or_default();
    bytes.extend_from_slice(cache_bust_comment(unique).as_bytes());
    let temp_path = std::env::temp_dir().join(format!(
        "retainpdf-paddle-nocache-{}-{}.pdf",
        std::process::id(),
        unique
    ));
    std::fs::write(&temp_path, bytes)?;
    Ok(temp_path)
}

#[cfg(test)]
mod tests {
    use super::build_cache_busted_upload_copy;

    #[test]
    fn cache_busted_copy_appends_inert_comment_and_keeps_original() {
        let dir = std::env::temp_dir().join(format!(
            "retainpdf-paddle-nocache-test-{}",
            std::process::id()
        ));
        std::fs::create_dir_all(&dir).unwrap();
        let source = dir.join("source.pdf");
        let original = b"%PDF-1.7 fake-body\n%%EOF".to_vec();
        std::fs::write(&source, &original).unwrap();

        let copy = build_cache_busted_upload_copy(&source).unwrap();
        let copied = std::fs::read(&copy).unwrap();
        assert!(copied.starts_with(&original));
        assert_eq!(
            copied.len() as u64,
            super::paddle_upload_bytes(original.len() as u64, true)
        );
        assert!(String::from_utf8_lossy(&copied).contains("retain-pdf no-cache bust"));
        assert_eq!(std::fs::read(&source).unwrap(), original);

        std::fs::remove_file(&copy).unwrap();
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn cache_busted_copies_have_unique_bytes() {
        let dir = std::env::temp_dir().join(format!(
            "retainpdf-paddle-nocache-test-uniq-{}",
            std::process::id()
        ));
        std::fs::create_dir_all(&dir).unwrap();
        let source = dir.join("source.pdf");
        std::fs::write(&source, b"%PDF-1.7\n%%EOF").unwrap();

        let first = build_cache_busted_upload_copy(&source).unwrap();
        let second = build_cache_busted_upload_copy(&source).unwrap();
        let first_bytes = std::fs::read(&first).unwrap();
        let second_bytes = std::fs::read(&second).unwrap();
        assert_ne!(first_bytes, second_bytes);

        std::fs::remove_file(&first).unwrap();
        std::fs::remove_file(&second).unwrap();
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn official_default_paddle_api_url_is_normalized_to_empty() {
        use crate::ocr_provider::paddle::is_default_or_empty_paddle_api_url;

        for url in [
            "",
            "  ",
            "https://paddleocr.aistudio-app.com",
            "https://paddleocr.aistudio-app.com/",
            "  HTTPS://PADDLEOCR.AISTUDIO-APP.COM/// ",
        ] {
            assert!(
                is_default_or_empty_paddle_api_url(url),
                "expected default/empty for {url:?}"
            );
        }
        for custom in [
            "http://127.0.0.1:8080",
            "https://paddleocr.aistudio-app.com/v2",
            "https://paddleocr.aistudio-app.com.evil.example",
        ] {
            assert!(
                !is_default_or_empty_paddle_api_url(custom),
                "expected custom endpoint for {custom:?}"
            );
        }
    }

    #[test]
    fn local_ocr_and_page_ranges_follow_bounded_policy_without_overriding_transport() {
        use crate::models::domain::WorkflowKind;
        use crate::ocr_provider::paddle::{
            is_paddle_local_chunking_eligible, PADDLE_CHUNK_POLICY_BOUNDED_LOCAL,
            PADDLE_CHUNK_POLICY_OPTION_KEY, PADDLE_CHUNK_POLICY_SINGLE_UPLOAD,
        };
        use std::collections::BTreeMap;

        let mut opts = BTreeMap::new();
        assert!(is_paddle_local_chunking_eligible(
            &WorkflowKind::Ocr,
            "",
            "",
            "",
            &opts,
            true,
        ));
        opts.insert(
            PADDLE_CHUNK_POLICY_OPTION_KEY.to_string(),
            serde_json::json!(PADDLE_CHUNK_POLICY_BOUNDED_LOCAL),
        );
        assert!(is_paddle_local_chunking_eligible(
            &WorkflowKind::Ocr,
            "",
            "",
            "",
            &opts,
            true,
        ));
        assert!(!is_paddle_local_chunking_eligible(
            &WorkflowKind::Render,
            "",
            "",
            "",
            &opts,
            true,
        ));
        assert!(!is_paddle_local_chunking_eligible(
            &WorkflowKind::Ocr,
            "https://example.org/file.pdf",
            "",
            "",
            &opts,
            true,
        ));
        assert!(is_paddle_local_chunking_eligible(
            &WorkflowKind::Ocr,
            "",
            "1-5",
            "",
            &opts,
            true,
        ));
        assert!(!is_paddle_local_chunking_eligible(
            &WorkflowKind::Ocr,
            "",
            "",
            "http://127.0.0.1:9999",
            &opts,
            true,
        ));
        opts.insert("transport".to_string(), serde_json::json!(" OFFICIAL_cli "));
        assert!(!is_paddle_local_chunking_eligible(
            &WorkflowKind::Ocr,
            "",
            "",
            "",
            &opts,
            true,
        ));
        opts.remove("transport");
        opts.insert(
            PADDLE_CHUNK_POLICY_OPTION_KEY.to_string(),
            serde_json::json!(PADDLE_CHUNK_POLICY_SINGLE_UPLOAD),
        );
        assert!(!is_paddle_local_chunking_eligible(
            &WorkflowKind::Book,
            "",
            "",
            "",
            &opts,
            true,
        ));
    }

    #[test]
    fn chunk_dispatch_uses_runtime_bounds_feature_flag_and_physical_subset() {
        use super::super::failure_regression_tests::test_deps;
        use super::super::page_subset::tests::build_test_pdf;
        use super::*;
        use crate::models::domain::JobSnapshot;
        use crate::models::request::CreateJobInput;

        let mut deps = test_deps("chunk-dispatch-bounds");
        let config = std::sync::Arc::get_mut(&mut deps.config).unwrap();
        config.provider_runtime.paddle.chunk_pages = 20;
        config.provider_runtime.paddle.max_input_images = 999;
        config.provider_runtime.paddle.chunk_max_bytes = u64::MAX;
        config.provider_limits.paddle_max_pages = 999;
        config.provider_limits.paddle_max_bytes = 0;
        config.provider_runtime.paddle.over_999_chunking_enabled = false;
        let mut request = CreateJobInput::default();
        request.workflow = crate::models::domain::WorkflowKind::Ocr;
        request.source.upload_id = "original-1169-pages".into();
        request.ocr.page_ranges = "501-521".into();
        let mut job = JobSnapshot::new("subset".into(), request, vec![]).into_runtime();
        let path = deps.persist.data_root.join("selected.pdf");
        build_test_pdf(&path, 21);
        assert!(should_chunk_local_paddle_pdf(&deps, &job, &path).unwrap());
        std::sync::Arc::get_mut(&mut deps.config)
            .unwrap()
            .provider_limits
            .paddle_max_pages = 8;
        assert!(should_chunk_local_paddle_pdf(&deps, &job, &path).is_err());
        std::sync::Arc::get_mut(&mut deps.config)
            .unwrap()
            .provider_runtime
            .paddle
            .over_999_chunking_enabled = true;
        assert!(should_chunk_local_paddle_pdf(&deps, &job, &path).unwrap());
        job.request_payload.ocr.options.insert(
            "paddle_chunk_policy".into(),
            serde_json::json!("single_upload"),
        );
        assert!(!should_chunk_local_paddle_pdf(&deps, &job, &path).unwrap());
        job.request_payload.ocr.options.clear();
        build_test_pdf(&path, 1);
        assert!(!should_chunk_local_paddle_pdf(&deps, &job, &path).unwrap());
        std::sync::Arc::get_mut(&mut deps.config)
            .unwrap()
            .provider_runtime
            .paddle
            .chunk_max_bytes = std::fs::metadata(&path).unwrap().len();
        assert!(!should_chunk_local_paddle_pdf(&deps, &job, &path).unwrap());
        job.request_payload.ocr.no_cache = true;
        assert!(should_chunk_local_paddle_pdf(&deps, &job, &path).unwrap());
    }
}

struct UploadCopyGuard(Option<PathBuf>);
impl Drop for UploadCopyGuard {
    fn drop(&mut self) {
        if let Some(path) = self.0.take() {
            let _ = std::fs::remove_file(path);
        }
    }
}
