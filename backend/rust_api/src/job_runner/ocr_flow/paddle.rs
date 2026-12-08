use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

use anyhow::{anyhow, Result};
use serde_json::json;

use crate::models::domain::{now_iso, JobRuntimeState, WorkflowKind};
use crate::ocr_provider::paddle::{
    map_task_status as map_paddle_task_status, normalize_model_name, PaddleClient,
    PaddleProviderError,
};
use crate::ocr_provider::OcrTaskHandle;

use super::artifacts::download_source_pdf;
use super::artifacts::persist_provider_result;
use super::paddle_errors::attach_paddle_runtime_error;
use super::paddle_markdown::materialize_paddle_markdown_artifacts;
use super::paddle_payload::build_paddle_optional_payload;
use super::page_subset::write_page_subset;
use super::polling::{near_done_poll_interval, should_stop_polling, wait_next_poll_or_timeout_for};
use super::status::{record_provider_trace, update_ocr_job_from_status};
use crate::job_runner::{ocr_provider_diagnostics_mut, ProcessRuntimeDeps};

use super::save_ocr_job;

const PADDLE_CHUNK_PAGES: u32 = 10;
const PADDLE_MAX_CHUNK_BYTES: u64 = 50 * 1024 * 1024;
const PADDLE_BLOCK_ID_STRIDE_PER_PAGE: i64 = 1000;

pub(super) async fn run_local_ocr_transport_paddle(
    deps: &ProcessRuntimeDeps,
    job: &mut JobRuntimeState,
    client: &PaddleClient,
    upload_path: &Path,
    provider_result_json_path: &Path,
    job_root: &Path,
    parent_job_id: Option<&str>,
) -> Result<()> {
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
    let (submit_path, cache_bust_guard) = prepare_paddle_submit_path(job, upload_path)
        .map_err(|err| attach_paddle_runtime_error(job, err, "prepare"))?;
    if should_stop_polling(deps, &job.job_id, parent_job_id).await {
        return Ok(());
    }
    let created = client
        .submit_local_file(
            &submit_path,
            &model_name,
            &build_paddle_optional_payload(
                &model_name,
                deps.paddle_runtime().max_input_images,
                &job.request_payload.ocr.options,
            ),
        )
        .await
        .map_err(|err| attach_paddle_runtime_error(job, err, "submit"));
    if let Some(temp_path) = cache_bust_guard {
        let _ = std::fs::remove_file(&temp_path);
    }
    let created = created?;
    run_paddle_poll_loop(
        deps,
        job,
        client,
        created.data,
        created.trace_id,
        provider_result_json_path,
        job_root,
        parent_job_id,
    )
    .await
}

fn should_chunk_local_paddle_pdf(
    deps: &ProcessRuntimeDeps,
    job: &JobRuntimeState,
    source_pdf: &Path,
) -> Result<bool> {
    if !matches!(
        &job.request_payload.workflow,
        WorkflowKind::Book | WorkflowKind::Translate
    ) || !job.request_payload.source.source_url.trim().is_empty()
        || !job.request_payload.ocr.page_ranges.trim().is_empty()
        || !job.request_payload.ocr.paddle_api_url.trim().is_empty()
        || job
            .request_payload
            .ocr
            .options
            .get("transport")
            .and_then(serde_json::Value::as_str)
            .is_some_and(|value| value.trim().eq_ignore_ascii_case("official_cli"))
    {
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

async fn run_local_paddle_chunks(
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
        let optional_payload = build_paddle_optional_payload(
            model_name,
            deps.paddle_runtime().max_input_images,
            &job.request_payload.ocr.options,
        );
        let mut results = Vec::with_capacity(chunks.len());
        for (start_page, end_page, chunk_path) in chunks {
            if should_stop_polling(deps, &job.job_id, parent_job_id).await {
                return Ok(());
            }
            let (submit_path, cache_bust_guard) = prepare_paddle_submit_path(job, &chunk_path)
                .map_err(|err| attach_paddle_runtime_error(job, err, "prepare"))?;
            let created = client
                .submit_local_file(&submit_path, model_name, &optional_payload)
                .await
                .map_err(|err| attach_paddle_runtime_error(job, err, "submit"));
            if let Some(temp_path) = cache_bust_guard {
                let _ = std::fs::remove_file(temp_path);
            }
            let created = created?;
            let result_path =
                chunk_dir.join(format!("chunk-{}-{}.result.json", start_page + 1, end_page));
            run_paddle_poll_loop(
                deps,
                job,
                client,
                created.data,
                created.trace_id,
                &result_path,
                job_root,
                parent_job_id,
            )
            .await?;
            if should_stop_polling(deps, &job.job_id, parent_job_id).await || !result_path.exists()
            {
                return Ok(());
            }
            let payload: serde_json::Value = serde_json::from_slice(&std::fs::read(&result_path)?)?;
            results.push((start_page, payload));
        }
        if results.is_empty() {
            return Ok(());
        }
        let merged = merge_paddle_chunk_payloads(results);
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

fn merge_paddle_chunk_payloads(chunks: Vec<(u32, serde_json::Value)>) -> serde_json::Value {
    let mut layout = Vec::new();
    let mut page_metadata = Vec::new();
    let mut chunk_metadata = Vec::new();
    let mut data_info = serde_json::Map::new();
    for (start_page, mut payload) in chunks {
        if data_info.is_empty() {
            data_info = payload
                .get("dataInfo")
                .and_then(serde_json::Value::as_object)
                .cloned()
                .unwrap_or_default();
        }
        let chunk_pages = payload
            .get_mut("layoutParsingResults")
            .and_then(serde_json::Value::as_array_mut)
            .map(std::mem::take)
            .unwrap_or_default();
        for (local_index, mut page) in chunk_pages.into_iter().enumerate() {
            let global_index = start_page as usize + local_index;
            if let Some(object) = page.as_object_mut() {
                for key in ["pageIndex", "page_index", "page_idx"] {
                    if object.contains_key(key) {
                        object.insert(key.to_string(), serde_json::json!(global_index));
                    }
                }
                for key in ["pageNo", "page_no", "pageNumber"] {
                    if object.contains_key(key) {
                        object.insert(key.to_string(), serde_json::json!(global_index + 1));
                    }
                }
                if let Some(blocks) = object
                    .get_mut("prunedResult")
                    .and_then(serde_json::Value::as_object_mut)
                    .and_then(|result| result.get_mut("parsing_res_list"))
                    .and_then(serde_json::Value::as_array_mut)
                {
                    let offset = i64::from(start_page) * PADDLE_BLOCK_ID_STRIDE_PER_PAGE;
                    for block in blocks {
                        if let Some(block) = block.as_object_mut() {
                            for key in ["global_block_id", "global_group_id"] {
                                if let Some(id) = block.get(key).and_then(serde_json::Value::as_i64)
                                {
                                    block.insert(key.to_string(), serde_json::json!(id + offset));
                                }
                            }
                        }
                    }
                }
            }
            layout.push(page);
        }
        if let Some(pages) = payload
            .get("dataInfo")
            .and_then(|info| info.get("pages"))
            .and_then(serde_json::Value::as_array)
        {
            page_metadata.extend(pages.iter().cloned());
        }
        if let Some(meta) = payload.get("_meta").and_then(serde_json::Value::as_object) {
            chunk_metadata.push(serde_json::Value::Object(meta.clone()));
        }
    }
    data_info.remove("pages");
    data_info.insert("numPages".to_string(), serde_json::json!(layout.len()));
    data_info.insert("pages".to_string(), serde_json::Value::Array(page_metadata));
    let mut meta = BTreeMap::new();
    meta.insert("source".to_string(), serde_json::json!("paddle_jsonl"));
    meta.insert(
        "transport".to_string(),
        serde_json::json!("chunked_local_upload"),
    );
    meta.insert(
        "chunks".to_string(),
        serde_json::Value::Array(chunk_metadata),
    );
    meta.insert(
        "dataInfoComplete".to_string(),
        serde_json::json!(data_info
            .get("pages")
            .and_then(serde_json::Value::as_array)
            .is_some_and(|pages| pages.len() == layout.len())),
    );
    serde_json::json!({
        "layoutParsingResults": layout,
        "dataInfo": serde_json::Value::Object(data_info),
        "_meta": meta,
    })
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
    log_paddle_unsupported_options(job);
    let model_name = normalize_model_name(&job.request_payload.ocr.paddle_model);
    job.request_payload.ocr.paddle_model = model_name.clone();
    let optional_payload = build_paddle_optional_payload(
        &model_name,
        deps.paddle_runtime().max_input_images,
        &job.request_payload.ocr.options,
    );
    let created = if job.request_payload.ocr.no_cache {
        let source_pdf = download_source_pdf(&job.request_payload.source.source_url, source_dir)
            .await
            .map_err(|err| attach_paddle_runtime_error(job, err, "download"))?;
        let (submit_path, cache_bust_guard) = prepare_paddle_submit_path(job, &source_pdf)
            .map_err(|err| attach_paddle_runtime_error(job, err, "prepare"))?;
        if should_stop_polling(deps, &job.job_id, parent_job_id).await {
            return Ok(());
        }
        let result = client
            .submit_local_file(&submit_path, &model_name, &optional_payload)
            .await
            .map_err(|err| attach_paddle_runtime_error(job, err, "submit"));
        if let Some(temp_path) = cache_bust_guard {
            let _ = std::fs::remove_file(temp_path);
        }
        result?
    } else {
        if should_stop_polling(deps, &job.job_id, parent_job_id).await {
            return Ok(());
        }
        client
            .submit_remote_url(
                &job.request_payload.source.source_url,
                &model_name,
                &optional_payload,
            )
            .await
            .map_err(|err| attach_paddle_runtime_error(job, err, "submit"))?
    };
    run_paddle_poll_loop(
        deps,
        job,
        client,
        created.data,
        created.trace_id,
        provider_result_json_path,
        job_root,
        parent_job_id,
    )
    .await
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
        let task = client
            .query_job(&job_id)
            .await
            .map_err(|err| attach_paddle_runtime_error(job, err, "poll"))?;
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
}
