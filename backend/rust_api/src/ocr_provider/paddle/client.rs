use std::collections::BTreeMap;
use std::future::Future;
use std::path::Path;
use std::result::Result as StdResult;
use std::time::Duration;

use anyhow::{anyhow, Context, Result};
use reqwest::header::{AUTHORIZATION, CONTENT_TYPE};
use reqwest::{multipart, Client, Response};
use serde_json::{json, Value};

use crate::config::PaddleRuntimeConfig;
use crate::models::domain::WorkflowKind;
use crate::ocr_provider::paddle::errors::PaddleProviderError;
use crate::ocr_provider::paddle::models::{
    PaddleJsonlLine, PaddlePollData, PaddlePollEnvelope, PaddleSubmitEnvelope,
};
use crate::ocr_provider::types::OcrProviderCapabilities;

pub const OFFICIAL_PADDLE_API_URL: &str = "https://paddleocr.aistudio-app.com";
pub const PADDLE_CHUNK_POLICY_OPTION_KEY: &str = "paddle_chunk_policy";
pub const PADDLE_CHUNK_POLICY_BOUNDED_LOCAL: &str = "bounded_local_chunks";
pub const PADDLE_CHUNK_POLICY_SINGLE_UPLOAD: &str = "single_upload";
pub const PADDLE_NO_CACHE_SUFFIX_BYTES: u64 =
    "\n% retain-pdf no-cache bust 0000000000-00000000000000000000000000000000\n".len() as u64;

pub fn paddle_upload_bytes(pdf_bytes: u64, no_cache: bool) -> u64 {
    if no_cache {
        pdf_bytes.saturating_add(PADDLE_NO_CACHE_SUFFIX_BYTES)
    } else {
        pdf_bytes
    }
}

/// Treats the official AIStudio default domain (ignoring surrounding whitespace,
/// ASCII case, and trailing slashes) identically to an empty `paddle_api_url`,
/// so local chunked upload and the `>100MB` upload exemption stay active even
/// when callers explicitly send the official URL.
pub fn is_default_or_empty_paddle_api_url(raw: &str) -> bool {
    let normalized = raw.trim().trim_end_matches('/');
    normalized.is_empty() || normalized.eq_ignore_ascii_case(OFFICIAL_PADDLE_API_URL)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PaddleSubmissionPolicy {
    BoundedLocalChunks,
    SingleUpload,
}

pub fn resolve_paddle_submission_policy(
    workflow: &WorkflowKind,
    source_url: &str,
    paddle_api_url: &str,
    options: &BTreeMap<String, Value>,
) -> PaddleSubmissionPolicy {
    resolve_paddle_submission_policy_for_base_url(
        workflow,
        source_url,
        paddle_api_url,
        OFFICIAL_PADDLE_API_URL,
        options,
    )
}

pub fn effective_paddle_api_url<'a>(request_url: &'a str, default_base_url: &'a str) -> &'a str {
    let request_url = request_url.trim();
    if request_url.is_empty() {
        default_base_url.trim()
    } else {
        request_url
    }
}

pub fn resolve_paddle_submission_policy_for_base_url(
    workflow: &WorkflowKind,
    source_url: &str,
    paddle_api_url: &str,
    default_base_url: &str,
    options: &BTreeMap<String, Value>,
) -> PaddleSubmissionPolicy {
    let option_is = |key: &str, expected: &str| {
        options
            .get(key)
            .and_then(Value::as_str)
            .is_some_and(|value| value.trim().eq_ignore_ascii_case(expected))
    };
    if source_url.trim().is_empty()
        && is_default_or_empty_paddle_api_url(effective_paddle_api_url(
            paddle_api_url,
            default_base_url,
        ))
        && !option_is("transport", "official_cli")
        && matches!(
            workflow,
            WorkflowKind::Book | WorkflowKind::Translate | WorkflowKind::Ocr
        )
        && !option_is(
            PADDLE_CHUNK_POLICY_OPTION_KEY,
            PADDLE_CHUNK_POLICY_SINGLE_UPLOAD,
        )
    {
        PaddleSubmissionPolicy::BoundedLocalChunks
    } else {
        PaddleSubmissionPolicy::SingleUpload
    }
}

pub fn is_paddle_local_chunking_eligible(
    workflow: &WorkflowKind,
    source_url: &str,
    _page_ranges: &str,
    paddle_api_url: &str,
    options: &BTreeMap<String, Value>,
    _ocr_then_translation: bool,
) -> bool {
    resolve_paddle_submission_policy(workflow, source_url, paddle_api_url, options)
        == PaddleSubmissionPolicy::BoundedLocalChunks
}

#[derive(Debug, Clone)]
pub struct PaddleClient {
    pub base_url: String,
    pub token: String,
    http: Client,
    runtime: PaddleRuntimeConfig,
}

#[derive(Debug, Clone)]
pub struct PaddleTrace<T> {
    pub data: T,
    pub trace_id: Option<String>,
}

#[derive(Debug, Clone)]
pub struct PaddleResultPayload {
    pub payload: Value,
}

impl PaddleClient {
    pub fn new(base_url: impl Into<String>, token: impl Into<String>) -> Self {
        Self::with_runtime(base_url, token, PaddleRuntimeConfig::from_env())
    }

    pub fn with_runtime(
        base_url: impl Into<String>,
        token: impl Into<String>,
        runtime: PaddleRuntimeConfig,
    ) -> Self {
        let base_url = {
            let raw = base_url.into();
            let trimmed = raw.trim();
            if trimmed.is_empty() {
                runtime.default_base_url.trim_end_matches('/').to_string()
            } else {
                trimmed.trim_end_matches('/').to_string()
            }
        };
        let http = build_http_client(&runtime);
        Self {
            base_url,
            token: token.into(),
            http,
            runtime,
        }
    }

    /// Let the job runner own retry accounting, backoff and cancellation.
    pub(crate) fn without_transport_retries(&self) -> Self {
        let mut client = self.clone();
        client.runtime.request_retry_attempts = 1;
        client
    }

    pub async fn submit_local_file(
        &self,
        file_path: &Path,
        model: &str,
        optional_payload: &Value,
    ) -> Result<PaddleTrace<String>> {
        let file_name = file_path
            .file_name()
            .and_then(|item| item.to_str())
            .ok_or_else(|| anyhow!("invalid upload filename"))?
            .to_string();
        let file_bytes = tokio::fs::read(file_path)
            .await
            .with_context(|| format!("failed to read upload file {}", file_path.display()))?;
        let optional_payload_json = serde_json::to_string(optional_payload)?;
        let url = format!("{}/api/v2/ocr/jobs", self.base_url);
        let file_name_for_retry = file_name.clone();
        let file_bytes_for_retry = file_bytes.clone();
        let optional_payload_for_retry = optional_payload_json.clone();
        let model_for_retry = model.to_string();
        let response = self
            .send_with_retry("submit", move || {
                let file_part = multipart::Part::bytes(file_bytes_for_retry.clone())
                    .file_name(file_name_for_retry.clone());
                let form = multipart::Form::new()
                    .text("model", model_for_retry.clone())
                    .text("optionalPayload", optional_payload_for_retry.clone())
                    .part("file", file_part);
                self.http
                    .post(&url)
                    .header(AUTHORIZATION, self.auth_header())
                    .multipart(form)
                    .send()
            })
            .await?;
        let envelope = parse_json_response::<PaddleSubmitEnvelope>("submit", response).await?;
        if envelope.error_code != 0 {
            return Err(anyhow::Error::new(PaddleProviderError::provider_error(
                "submit",
                envelope.error_code,
                &envelope.error_msg,
                normalize_trace_id(&envelope.log_id).as_deref(),
            )));
        }
        let data = envelope.data.ok_or_else(|| {
            anyhow::Error::new(PaddleProviderError::invalid_response(
                "submit",
                "Paddle submit missing data",
                normalize_trace_id(&envelope.log_id).as_deref(),
            ))
        })?;
        if data.job_id.trim().is_empty() {
            return Err(anyhow::Error::new(PaddleProviderError::invalid_response(
                "submit",
                "Paddle submit returned empty jobId",
                normalize_trace_id(&envelope.log_id).as_deref(),
            )));
        }
        Ok(PaddleTrace {
            data: data.job_id,
            trace_id: normalize_trace_id(&envelope.log_id),
        })
    }

    pub async fn submit_remote_url(
        &self,
        source_url: &str,
        model: &str,
        optional_payload: &Value,
    ) -> Result<PaddleTrace<String>> {
        let payload = json!({
            "fileUrl": source_url,
            "model": model,
            "optionalPayload": optional_payload,
        });
        let url = format!("{}/api/v2/ocr/jobs", self.base_url);
        let response = self
            .send_with_retry("submit", || {
                self.http
                    .post(&url)
                    .header(AUTHORIZATION, self.auth_header())
                    .header(CONTENT_TYPE, "application/json")
                    .json(&payload)
                    .send()
            })
            .await?;
        let envelope = parse_json_response::<PaddleSubmitEnvelope>("submit", response).await?;
        if envelope.error_code != 0 {
            return Err(anyhow::Error::new(PaddleProviderError::provider_error(
                "submit",
                envelope.error_code,
                &envelope.error_msg,
                normalize_trace_id(&envelope.log_id).as_deref(),
            )));
        }
        let data = envelope.data.ok_or_else(|| {
            anyhow::Error::new(PaddleProviderError::invalid_response(
                "submit",
                "Paddle submit missing data",
                normalize_trace_id(&envelope.log_id).as_deref(),
            ))
        })?;
        if data.job_id.trim().is_empty() {
            return Err(anyhow::Error::new(PaddleProviderError::invalid_response(
                "submit",
                "Paddle submit returned empty jobId",
                normalize_trace_id(&envelope.log_id).as_deref(),
            )));
        }
        Ok(PaddleTrace {
            data: data.job_id,
            trace_id: normalize_trace_id(&envelope.log_id),
        })
    }

    pub async fn query_job(&self, job_id: &str) -> Result<PaddleTrace<PaddlePollData>> {
        let url = format!("{}/api/v2/ocr/jobs/{}", self.base_url, job_id);
        let response = self
            .send_with_retry("poll", || {
                self.http
                    .get(&url)
                    .header(AUTHORIZATION, self.auth_header())
                    .send()
            })
            .await?;
        let envelope = parse_json_response::<PaddlePollEnvelope>("poll", response).await?;
        if envelope.error_code != 0 {
            return Err(anyhow::Error::new(PaddleProviderError::provider_error(
                "poll",
                envelope.error_code,
                &envelope.error_msg,
                normalize_trace_id(&envelope.log_id).as_deref(),
            )));
        }
        Ok(PaddleTrace {
            data: envelope.data.unwrap_or_default(),
            trace_id: normalize_trace_id(&envelope.log_id),
        })
    }

    pub async fn probe_token(&self) -> Result<PaddleTrace<()>> {
        let probe_job_id = format!("retain-pdf-token-probe-{}", fastrand::u64(..));
        let url = format!("{}/api/v2/ocr/jobs/{}", self.base_url, probe_job_id);
        let response = self
            .send_with_retry("probe", || {
                self.http
                    .get(&url)
                    .header(AUTHORIZATION, self.auth_header())
                    .send()
            })
            .await?;
        let retry_after = retry_after_secs(&response);
        let status = response.status();
        let bytes = response.bytes().await.map_err(|err| {
            anyhow::Error::new(PaddleProviderError::request_failed("probe", &err, None))
        })?;
        let body_text = String::from_utf8_lossy(&bytes).to_string();
        let envelope = serde_json::from_slice::<PaddlePollEnvelope>(&bytes).ok();
        let trace_id = envelope
            .as_ref()
            .and_then(|parsed| normalize_trace_id(&parsed.log_id));

        if status == reqwest::StatusCode::NOT_FOUND {
            return Ok(PaddleTrace { data: (), trace_id });
        }

        if !status.is_success() {
            return Err(anyhow::Error::new(
                PaddleProviderError::http_status(
                    "probe",
                    status,
                    &body_text,
                    trace_id.as_deref(),
                    None,
                )
                .with_retry_after_secs(retry_after),
            ));
        }

        if let Some(parsed) = envelope {
            if parsed.error_code == 0 || parsed.error_code == 404 || parsed.error_code == 11001 {
                return Ok(PaddleTrace {
                    data: (),
                    trace_id: normalize_trace_id(&parsed.log_id),
                });
            }
            return Err(anyhow::Error::new(
                PaddleProviderError::provider_error(
                    "probe",
                    parsed.error_code,
                    &parsed.error_msg,
                    normalize_trace_id(&parsed.log_id).as_deref(),
                )
                .with_retry_after_secs(retry_after),
            ));
        }

        Err(anyhow::Error::new(PaddleProviderError::invalid_response(
            "probe",
            format!("failed to parse Paddle probe JSON: {body_text}"),
            None,
        )))
    }

    pub async fn download_jsonl_result(&self, jsonl_url: &str) -> Result<PaddleResultPayload> {
        let response = self
            .send_with_retry("download", || {
                self.http
                    .get(jsonl_url)
                    .timeout(Duration::from_secs(self.runtime.download_timeout_secs))
                    .send()
            })
            .await?;
        let retry_after = retry_after_secs(&response);
        let status = response.status();
        let text = response.text().await.map_err(|err| {
            anyhow::Error::new(PaddleProviderError::request_failed("download", &err, None))
        })?;
        if !status.is_success() {
            return Err(anyhow::Error::new(
                PaddleProviderError::http_status(
                    "download",
                    status,
                    &text,
                    None,
                    Some("Paddle download jsonl returned error status"),
                )
                .with_retry_after_secs(retry_after),
            ));
        }
        let payload = combine_jsonl_payload(&text)?;
        Ok(PaddleResultPayload { payload })
    }

    fn auth_header(&self) -> String {
        format!("bearer {}", self.token.trim())
    }

    async fn send_with_retry<F, Fut>(&self, stage: &'static str, mut action: F) -> Result<Response>
    where
        F: FnMut() -> Fut,
        Fut: Future<Output = StdResult<Response, reqwest::Error>>,
    {
        let mut last_error: Option<reqwest::Error> = None;
        for attempt in 1..=self.runtime.request_retry_attempts {
            match action().await {
                Ok(response) => return Ok(response),
                Err(err) => {
                    let retryable = is_retryable_transport_error(&err);
                    last_error = Some(err);
                    if !retryable || attempt >= self.runtime.request_retry_attempts {
                        break;
                    }
                    let delay = Duration::from_millis(
                        self.runtime.request_retry_base_delay_millis * attempt as u64,
                    );
                    tokio::time::sleep(delay).await;
                }
            }
        }
        let err = last_error.expect("Paddle request retry loop should capture last error");
        Err(anyhow::Error::new(PaddleProviderError::request_failed(
            stage, &err, None,
        )))
    }
}

fn build_http_client(runtime: &PaddleRuntimeConfig) -> Client {
    Client::builder()
        .connect_timeout(Duration::from_secs(runtime.request_timeout_secs))
        .timeout(Duration::from_secs(runtime.request_timeout_secs))
        .no_proxy()
        .build()
        .expect("reqwest client")
}

fn is_retryable_transport_error(err: &reqwest::Error) -> bool {
    err.is_connect() || err.is_timeout() || err.is_body()
}

pub fn normalize_model_name(model: &str) -> String {
    crate::ocr_provider::normalize_paddle_model_name(model)
}

pub fn capabilities() -> OcrProviderCapabilities {
    OcrProviderCapabilities {
        supports_remote_url_submit: true,
        supports_local_file_upload: true,
        supports_polling: true,
        supports_download_bundle: false,
        supports_extra_formats: false,
        supports_formula_toggle: false,
        supports_table_toggle: false,
    }
}

fn normalize_trace_id(raw: &str) -> Option<String> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        None
    } else {
        Some(trimmed.to_string())
    }
}

async fn parse_json_response<T: serde::de::DeserializeOwned>(
    stage: &'static str,
    response: reqwest::Response,
) -> Result<T> {
    let retry_after = retry_after_secs(&response);
    let status = response.status();
    let bytes = response.bytes().await.map_err(|err| {
        anyhow::Error::new(PaddleProviderError::request_failed(stage, &err, None))
    })?;
    if !status.is_success() {
        return Err(anyhow::Error::new(
            PaddleProviderError::http_status(
                stage,
                status,
                &String::from_utf8_lossy(&bytes),
                None,
                None,
            )
            .with_retry_after_secs(retry_after),
        ));
    }
    if let Ok(value) = serde_json::from_slice::<Value>(&bytes) {
        if let Some(code) = value
            .get("errorCode")
            .or_else(|| value.get("code"))
            .and_then(Value::as_i64)
            .filter(|c| *c != 0)
        {
            let message = value
                .get("errorMsg")
                .or_else(|| value.get("msg"))
                .or_else(|| value.get("message"))
                .and_then(Value::as_str)
                .unwrap_or("");
            let trace = value
                .get("logId")
                .or_else(|| value.get("traceId"))
                .and_then(Value::as_str);
            return Err(
                PaddleProviderError::provider_error(stage, code, message, trace)
                    .with_retry_after_secs(retry_after)
                    .into(),
            );
        }
    }
    let envelope = serde_json::from_slice::<T>(&bytes).with_context(|| {
        format!(
            "failed to parse Paddle JSON: {}",
            String::from_utf8_lossy(&bytes)
        )
    })?;
    Ok(envelope)
}

fn combine_jsonl_payload(text: &str) -> Result<Value> {
    let mut layout_results = Vec::new();
    let mut line_records: Vec<(usize, Option<serde_json::Map<String, Value>>)> = Vec::new();
    let mut line_count = 0usize;
    for line in text.lines() {
        let trimmed = line.trim();
        if trimmed.is_empty() {
            continue;
        }
        line_count += 1;
        let parsed: PaddleJsonlLine = serde_json::from_str(trimmed).map_err(|err| {
            anyhow::Error::new(PaddleProviderError::result_unpack_failed(
                format!("failed to parse Paddle JSONL line: {trimmed}; {err}"),
                None,
            ))
        })?;
        let Some(result) = parsed.result else {
            continue;
        };
        let line_layout_count = match result
            .get("layoutParsingResults")
            .and_then(|v| v.as_array())
        {
            Some(items) => {
                layout_results.extend(items.iter().cloned());
                items.len()
            }
            None => 0,
        };
        let line_data_info = result
            .get("dataInfo")
            .and_then(Value::as_object)
            .filter(|map| !map.is_empty())
            .cloned();
        line_records.push((line_layout_count, line_data_info));
    }
    let data_info = merge_jsonl_data_info(&line_records, layout_results.len());
    Ok(json!({
        "layoutParsingResults": layout_results,
        "dataInfo": data_info,
        "_meta": {
            "source": "paddle_jsonl",
            "lineCount": line_count,
        }
    }))
}

fn extract_line_data_info_pages(info: &serde_json::Map<String, Value>) -> Vec<Value> {
    if let Some(pages) = info.get("pages").and_then(Value::as_array) {
        return pages.clone();
    }
    if info.contains_key("width") || info.contains_key("height") {
        let mut page = serde_json::Map::new();
        for key in ["width", "height"] {
            if let Some(value) = info.get(key) {
                page.insert(key.to_string(), value.clone());
            }
        }
        return vec![Value::Object(page)];
    }
    Vec::new()
}

fn merge_jsonl_data_info(
    line_records: &[(usize, Option<serde_json::Map<String, Value>>)],
    total_layout_pages: usize,
) -> Value {
    let infos: Vec<(usize, &serde_json::Map<String, Value>)> = line_records
        .iter()
        .filter_map(|(layout_count, info)| info.as_ref().map(|map| (*layout_count, map)))
        .collect();
    if infos.is_empty() {
        return Value::Object(Default::default());
    }

    // Case 1: Single full dataInfo (typically on the first line) or repeated identical
    // full document dataInfo covering all layout pages.
    let first_pages = extract_line_data_info_pages(infos[0].1);
    let first_covers_whole_doc = total_layout_pages > 0
        && first_pages.len() == total_layout_pages
        && (infos.len() == 1
            || infos
                .iter()
                .all(|(_, map)| extract_line_data_info_pages(map) == first_pages));
    if first_covers_whole_doc || (infos.len() == 1 && first_pages.len() > infos[0].0) {
        let mut merged = infos[0].1.clone();
        if !first_pages.is_empty() {
            merged.insert("pages".to_string(), Value::Array(first_pages));
        }
        return Value::Object(merged);
    }

    // Case 2: Per-line dataInfo. Align page metadata strictly to each line's
    // layoutParsingResults slot count so missing metadata on an earlier line
    // never shifts dimensions of later pages.
    let mut merged = infos[0].1.clone();
    let mut merged_pages = Vec::with_capacity(total_layout_pages);
    for (line_layout_count, info_opt) in line_records {
        let line_pages = info_opt
            .as_ref()
            .map(extract_line_data_info_pages)
            .unwrap_or_default();
        if *line_layout_count == 0 {
            if total_layout_pages == 0 {
                merged_pages.extend(line_pages);
            }
            continue;
        }
        for idx in 0..*line_layout_count {
            if let Some(page) = line_pages.get(idx) {
                merged_pages.push(page.clone());
            } else {
                merged_pages.push(Value::Object(Default::default()));
            }
        }
    }
    if !merged_pages.is_empty() {
        merged.insert("numPages".to_string(), json!(merged_pages.len()));
        merged.insert("pages".to_string(), Value::Array(merged_pages));
    }
    Value::Object(merged)
}

#[cfg(test)]
mod tests {
    use super::combine_jsonl_payload;
    use super::normalize_model_name;

    #[test]
    fn combine_jsonl_payload_merges_first_line_full_data_info() {
        let payload = r#"
{"result":{"layoutParsingResults":[{"page":1}],"dataInfo":{"numPages":2,"pages":[{"width":100,"height":200},{"width":300,"height":400}]}}}
{"result":{"layoutParsingResults":[{"page":2}]}}
"#;

        let merged = combine_jsonl_payload(payload).expect("merged payload");

        assert_eq!(
            merged["layoutParsingResults"].as_array().map(|v| v.len()),
            Some(2)
        );
        assert_eq!(
            merged["dataInfo"]["pages"].as_array().map(|v| v.len()),
            Some(2)
        );
        assert_eq!(merged["dataInfo"]["pages"][0]["width"], 100);
        assert_eq!(merged["dataInfo"]["pages"][1]["width"], 300);
        assert_eq!(merged["_meta"]["source"], "paddle_jsonl");
        assert_eq!(merged["_meta"]["lineCount"], 2);
    }

    #[test]
    fn combine_jsonl_payload_merges_per_line_data_info_with_mixed_dimensions_and_blank_pages() {
        let payload = r#"
{"result":{"layoutParsingResults":[{"prunedResult":{"parsing_res_list":[{"block_content":"p1"}]}}],"dataInfo":{"numPages":1,"pages":[{"width":595,"height":842}]}}}
{"result":{"layoutParsingResults":[{"prunedResult":{"parsing_res_list":[]}}],"dataInfo":{"numPages":1,"pages":[{"width":842,"height":595}]}}}
{"result":{"layoutParsingResults":[{"prunedResult":{"parsing_res_list":[{"block_content":"p3"}]}}],"dataInfo":{"numPages":1,"pages":[{"width":612,"height":792}]}}}
"#;

        let merged = combine_jsonl_payload(payload).expect("merged payload");
        let layouts = merged["layoutParsingResults"].as_array().expect("layouts");
        let pages = merged["dataInfo"]["pages"].as_array().expect("pages");
        assert_eq!(layouts.len(), 3);
        assert_eq!(pages.len(), 3);
        assert_eq!(merged["dataInfo"]["numPages"], 3);
        assert_eq!(pages[0]["width"], 595);
        assert_eq!(pages[0]["height"], 842);
        assert_eq!(pages[1]["width"], 842);
        assert_eq!(pages[1]["height"], 595);
        assert_eq!(pages[2]["width"], 612);
        assert_eq!(pages[2]["height"], 792);
    }

    #[test]
    fn combine_jsonl_payload_pads_missing_line_data_info_without_shifting_later_pages() {
        let payload = r#"
{"result":{"layoutParsingResults":[{"page":1}]}}
{"result":{"layoutParsingResults":[{"page":2}],"dataInfo":{"pages":[{"width":842,"height":595}]}}}
"#;
        let merged = combine_jsonl_payload(payload).expect("merged payload");
        let pages = merged["dataInfo"]["pages"].as_array().expect("pages");
        assert_eq!(pages.len(), 2);
        assert_eq!(pages[0], serde_json::json!({}));
        assert_eq!(pages[1]["width"], 842);
        assert_eq!(pages[1]["height"], 595);
    }

    #[test]
    fn combine_jsonl_payload_reports_unpack_error_for_bad_line() {
        let err = combine_jsonl_payload("not-json").expect_err("expected error");
        let provider = err
            .downcast_ref::<crate::ocr_provider::paddle::errors::PaddleProviderError>()
            .expect("paddle provider error");

        assert_eq!(
            provider.info().category,
            crate::ocr_provider::types::OcrErrorCategory::ResultUnpackFailed
        );
    }

    #[test]
    fn normalize_model_name_maps_known_aliases() {
        assert_eq!(normalize_model_name(""), "PaddleOCR-VL-1.6");
        assert_eq!(normalize_model_name("paddle-ocr-vl"), "PaddleOCR-VL-1.6");
        assert_eq!(
            normalize_model_name("paddle-ocr-vl-1.5"),
            "PaddleOCR-VL-1.5"
        );
        assert_eq!(normalize_model_name("paddleocr-vl-1.5"), "PaddleOCR-VL-1.5");
        assert_eq!(
            normalize_model_name("paddle-ocr-vl-1.6"),
            "PaddleOCR-VL-1.6"
        );
    }
}

fn retry_after_secs(response: &Response) -> Option<u64> {
    let value = response
        .headers()
        .get(reqwest::header::RETRY_AFTER)?
        .to_str()
        .ok()?
        .trim();
    parse_retry_after_value(value)
}

fn parse_retry_after_value(value: &str) -> Option<u64> {
    if let Ok(seconds) = value.parse::<u64>() {
        return Some(seconds);
    }
    let date = chrono::DateTime::parse_from_rfc2822(value)
        .ok()?
        .with_timezone(&chrono::Utc);
    let seconds = (date - chrono::Utc::now()).num_seconds();
    u64::try_from(seconds.max(0)).ok()
}

#[cfg(test)]
mod retry_after_tests {
    use super::*;
    use axum::{http::StatusCode, Json, Router};

    #[test]
    fn retry_after_accepts_non_negative_seconds_and_http_date() {
        assert_eq!(parse_retry_after_value("0"), Some(0));
        assert_eq!(parse_retry_after_value("300"), Some(300));
        let date = (chrono::Utc::now() + chrono::Duration::seconds(45)).to_rfc2822();
        let parsed = parse_retry_after_value(&date).expect("HTTP-date Retry-After");
        assert!((40..=45).contains(&parsed), "parsed={parsed}");
    }
    #[tokio::test]
    async fn retry_after_is_preserved_by_submit_probe_and_jsonl_download() {
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let base = format!("http://{}", listener.local_addr().unwrap());
        let app = Router::new().fallback(|| async {
            (
                StatusCode::TOO_MANY_REQUESTS,
                [("Retry-After", "999")],
                Json(json!({"code":10010,"msg":"HTTP 400 queue full"})),
            )
        });
        let handle = tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
        let client = PaddleClient::new(&base, "test").without_transport_retries();
        let errors = [
            client
                .submit_remote_url(
                    "https://example.org/file.pdf",
                    "PaddleOCR-VL-1.6",
                    &json!({}),
                )
                .await
                .unwrap_err(),
            client.probe_token().await.unwrap_err(),
            client
                .download_jsonl_result(&format!("{base}/result"))
                .await
                .unwrap_err(),
        ];
        for error in errors {
            let provider = error.downcast_ref::<PaddleProviderError>().unwrap();
            assert_eq!(provider.info().retry_after_secs, Some(999));
        }
        handle.abort();
    }
    #[tokio::test]
    async fn successful_http_with_business_queue_error_preserves_retry_after() {
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let base = format!("http://{}", listener.local_addr().unwrap());
        let app = Router::new().fallback(|| async {
            (
                [("Retry-After", "7")],
                Json(json!({"code":10010,"msg":"queue full"})),
            )
        });
        let handle = tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
        let client = PaddleClient::new(&base, "test");
        let error = client.query_job("task").await.unwrap_err();
        let info = error.downcast_ref::<PaddleProviderError>().unwrap().info();
        assert_eq!(info.retry_after_secs, Some(7));
        assert_eq!(
            info.category,
            crate::models::domain::OcrErrorCategory::QueueFull
        );
        handle.abort();
    }
}

#[cfg(test)]
mod submission_policy_tests {
    use super::*;
    use crate::models::domain::WorkflowKind;

    #[test]
    fn omitted_request_url_uses_custom_runtime_default_and_disables_official_chunking() {
        let options = BTreeMap::new();
        assert_eq!(
            effective_paddle_api_url("  ", " https://paddle.internal/ "),
            "https://paddle.internal/"
        );
        assert_eq!(
            resolve_paddle_submission_policy_for_base_url(
                &WorkflowKind::Book,
                "",
                "",
                "https://paddle.internal",
                &options,
            ),
            PaddleSubmissionPolicy::SingleUpload
        );
    }
}
