use std::path::{Path, PathBuf};

use anyhow::{anyhow, Result};
use serde_json::json;

use crate::models::domain::{now_iso, JobRuntimeState};
use crate::ocr_provider::paddle::{
    is_paddle_local_chunking_eligible, map_task_status as map_paddle_task_status,
    normalize_model_name, PaddleClient, PaddleProviderError,
};
use crate::ocr_provider::OcrTaskHandle;

use super::artifacts::download_source_pdf;
use super::artifacts::persist_provider_result;
use super::paddle_errors::attach_paddle_runtime_error;
use super::paddle_markdown::{
    materialize_paddle_markdown_artifacts, merge_paddle_chunk_payloads,
    validate_paddle_payload_page_count,
};
use super::paddle_payload::build_paddle_optional_payload;
use super::paddle_retry::{schedule_paddle_retry, should_retry_paddle_error};
use super::page_subset::write_page_subset;
use super::polling::{near_done_poll_interval, should_stop_polling, wait_next_poll_or_timeout_for};
use super::status::{record_provider_trace, update_ocr_job_from_status};
use crate::job_runner::{ocr_provider_diagnostics_mut, ProcessRuntimeDeps};

use super::save_ocr_job;

const PADDLE_CHUNK_PAGES: u32 = 10;
const PADDLE_MAX_CHUNK_BYTES: u64 = 50 * 1024 * 1024;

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
    if should_chunk_local_paddle_pdf(deps, job, upload_path)? {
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
    let expected_pages = lopdf::Document::load(upload_path)
        .ok()
        .map(|doc| doc.get_pages().len());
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
    if !is_paddle_local_chunking_eligible(
        &job.request_payload.workflow,
        &job.request_payload.source.source_url,
        &job.request_payload.ocr.page_ranges,
        &job.request_payload.ocr.paddle_api_url,
        &job.request_payload.ocr.options,
        true,
    ) {
        return Ok(false);
    }
    let upload_id = job.request_payload.source.upload_id.trim();
    let Some(upload_id) = (!upload_id.is_empty()).then_some(upload_id) else {
        return Ok(false);
    };
    let uploaded = deps.db.get_upload(upload_id)?;
    let pages = lopdf::Document::load(source_pdf)
        .map_err(|error| anyhow!("cannot inspect Paddle source PDF: {error}"))?
        .get_pages()
        .len();
    // A selected-page PDF is already a subset. Keep it on the existing path.
    if pages != uploaded.page_count as usize {
        return Ok(false);
    }
    Ok(pages > PADDLE_CHUNK_PAGES as usize
        || std::fs::metadata(source_pdf)?.len() > PADDLE_MAX_CHUNK_BYTES)
}

fn write_bounded_paddle_chunks(
    source_pdf: &Path,
    chunk_dir: &Path,
    start: u32,
    end: u32,
    next_index: &mut usize,
    output: &mut Vec<(u32, u32, PathBuf)>,
) -> Result<()> {
    let index = *next_index;
    *next_index += 1;
    let path = chunk_dir.join(format!("chunk-{index:04}.pdf"));
    let pages = (start + 1..=end).collect::<Vec<_>>();
    write_page_subset(source_pdf, &pages, &path)?;
    let bytes = std::fs::metadata(&path)?.len();
    if bytes > PADDLE_MAX_CHUNK_BYTES {
        let _ = std::fs::remove_file(&path);
        if end - start <= 1 {
            return Err(anyhow!(
                "Paddle page {} exceeds the 50 MB per-chunk upload limit",
                start + 1
            ));
        }
        let middle = start + (end - start) / 2;
        write_bounded_paddle_chunks(source_pdf, chunk_dir, start, middle, next_index, output)?;
        write_bounded_paddle_chunks(source_pdf, chunk_dir, middle, end, next_index, output)?;
        return Ok(());
    }
    output.push((start, end, path));
    Ok(())
}

pub(super) async fn run_local_paddle_chunks(
    deps: &ProcessRuntimeDeps,
    job: &mut JobRuntimeState,
    client: &PaddleClient,
    source_pdf: &Path,
    model_name: &str,
    provider_result_json_path: &Path,
    job_root: &Path,
    parent_job_id: Option<&str>,
) -> Result<()> {
    let chunk_dir = job_root.join("paddle_chunks");
    std::fs::create_dir_all(&chunk_dir)?;
    let result = async {
        let total_pages = lopdf::Document::load(source_pdf)
            .map_err(|error| anyhow!("cannot inspect Paddle source PDF: {error}"))?
            .get_pages()
            .len() as u32;
        let mut chunks = Vec::new();
        let mut next_index = 0;
        let mut start = 0;
        while start < total_pages {
            let end = (start + PADDLE_CHUNK_PAGES).min(total_pages);
            write_bounded_paddle_chunks(
                source_pdf,
                &chunk_dir,
                start,
                end,
                &mut next_index,
                &mut chunks,
            )?;
            start = end;
        }
        job.append_log(&format!(
            "paddle chunked upload: {} pages, {} bounded chunks",
            total_pages,
            chunks.len()
        ));
        let mut results = Vec::with_capacity(chunks.len());
        for (start_page, end_page, chunk_path) in chunks {
            if should_stop_polling(deps, &job.job_id, parent_job_id).await {
                return Ok(());
            }
            let result_path =
                chunk_dir.join(format!("chunk-{}-{}.result.json", start_page + 1, end_page));
            run_paddle_execution_with_retry(
                deps,
                job,
                client,
                Some(&chunk_path),
                model_name,
                &result_path,
                job_root,
                parent_job_id,
                Some((end_page - start_page) as usize),
            )
            .await?;
            if should_stop_polling(deps, &job.job_id, parent_job_id).await || !result_path.exists()
            {
                return Ok(());
            }
            let payload: serde_json::Value = serde_json::from_slice(&std::fs::read(&result_path)?)?;
            results.push((start_page, end_page, payload));
        }
        if results.is_empty() {
            return Ok(());
        }
        let merged = merge_paddle_chunk_payloads(results)
            .map_err(|err| attach_paddle_runtime_error(job, err, "download"))?;
        persist_provider_result(job, provider_result_json_path, &merged).await?;
        if let Some(markdown_path) =
            materialize_paddle_markdown_artifacts(&merged, job_root).await?
        {
            job.append_log(&format!("published markdown: {}", markdown_path.display()));
        }
        Ok(())
    }
    .await;
    let _ = std::fs::remove_dir_all(&chunk_dir);
    result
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

/// Each invocation owns exactly one source file or chunk. Completed chunks stay
/// in the caller's results vector while only this invocation is retried.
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
    // Job-level retries account for every request and provide cancellable waits.
    let client = client.without_transport_retries();
    let optional_payload = build_paddle_optional_payload(
        model_name,
        deps.paddle_runtime().max_input_images,
        &job.request_payload.ocr.options,
    );
    for attempt in 1..=3 {
        if should_stop_polling(deps, &job.job_id, parent_job_id).await {
            return Ok(());
        }
        let result = async {
            let created = if let Some(path) = local_path {
                let (submit_path, guard) = prepare_paddle_submit_path(job, path)
                    .map_err(|err| attach_paddle_runtime_error(job, err, "prepare"))?;
                let submitted = client
                    .submit_local_file(&submit_path, model_name, &optional_payload)
                    .await;
                if let Some(path) = guard {
                    let _ = std::fs::remove_file(path);
                }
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
            .map_err(|err| attach_paddle_runtime_error(job, err, "submit"))?;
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
            )
            .await
        }
        .await;
        match result {
            Ok(()) => {
                ocr_provider_diagnostics_mut(job).last_error = None;
                return Ok(());
            }
            Err(err) => {
                if attempt == 3 || !should_retry_paddle_error(&err) {
                    return Err(err);
                }
                let resource = local_path
                    .map(|p| p.display().to_string())
                    .unwrap_or_else(|| "remote URL".to_string());
                if !schedule_paddle_retry(
                    deps,
                    job,
                    parent_job_id,
                    "execution",
                    &resource,
                    attempt,
                    2,
                    &err,
                )
                .await?
                {
                    return Ok(());
                }
            }
        }
    }
    unreachable!("bounded Paddle execution loop returns on its final attempt")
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
                    if poll_retries >= 3 || !should_retry_paddle_error(&err) {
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
            let result = client
                .download_jsonl_result(&jsonl_url)
                .await
                .map_err(|err| attach_paddle_runtime_error(job, err, "download"))?;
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
            persist_provider_result(job, provider_result_json_path, &payload).await?;
            if let Some(markdown_path) =
                materialize_paddle_markdown_artifacts(&payload, job_root).await?
            {
                job.append_log(&format!("published markdown: {}", markdown_path.display()));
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
    if !job.request_payload.ocr.no_cache {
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

fn build_cache_busted_upload_copy(upload_path: &Path) -> Result<PathBuf> {
    let mut bytes = std::fs::read(upload_path)?;
    let unique = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|value| value.as_nanos())
        .unwrap_or_default();
    bytes.extend_from_slice(
        format!(
            "\n% retain-pdf no-cache bust {}-{}\n",
            std::process::id(),
            unique
        )
        .as_bytes(),
    );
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
        assert!(copied.len() > original.len());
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
    fn child_ocr_job_with_propagated_bounded_chunk_policy_chunks_eleven_page_pdf() {
        use crate::models::domain::WorkflowKind;
        use crate::ocr_provider::paddle::{
            is_paddle_local_chunking_eligible, PADDLE_CHUNK_POLICY_BOUNDED_LOCAL,
            PADDLE_CHUNK_POLICY_OPTION_KEY, PADDLE_CHUNK_POLICY_SINGLE_UPLOAD,
        };
        use std::collections::BTreeMap;

        let mut opts = BTreeMap::new();
        assert!(!is_paddle_local_chunking_eligible(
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
        // Custom endpoint, page_ranges, official_cli, or explicit single_upload still disable chunking.
        assert!(!is_paddle_local_chunking_eligible(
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
        opts.insert("transport".to_string(), serde_json::json!("official_cli"));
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
}
