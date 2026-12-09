use std::net::{Ipv4Addr, Ipv6Addr};

use serde::{Deserialize, Serialize};
use serde_json::Value;
use url::Host;

use crate::config::{DeepSeekRuntimeConfig, MineruRuntimeConfig, PaddleRuntimeConfig};
use crate::error::AppError;
use crate::models::domain::now_iso;
use crate::ocr_provider::mineru::{
    extract_provider_error_code, extract_provider_message, extract_provider_trace_id,
    map_provider_error_code, MineruClient,
};
use crate::ocr_provider::paddle::{PaddleClient, PaddleProviderError};
use crate::ocr_provider::OcrErrorCategory;

#[derive(Debug, Deserialize)]
pub struct MineruTokenValidationRequest {
    pub mineru_token: String,
    #[serde(default)]
    pub base_url: String,
    #[serde(default)]
    pub model_version: String,
}

#[derive(Debug, Serialize)]
pub struct MineruTokenValidationView {
    pub ok: bool,
    pub status: &'static str,
    pub summary: String,
    pub retryable: bool,
    pub provider_code: Option<String>,
    pub provider_message: Option<String>,
    pub operator_hint: Option<String>,
    pub trace_id: Option<String>,
    pub base_url: String,
    pub checked_at: String,
}

#[derive(Debug, Deserialize)]
pub struct PaddleTokenValidationRequest {
    pub paddle_token: String,
    #[serde(default)]
    pub base_url: String,
}

#[derive(Debug, Deserialize)]
pub struct DeepSeekTokenValidationRequest {
    pub api_key: String,
    #[serde(default)]
    pub base_url: String,
    #[serde(default)]
    pub model: String,
    #[serde(default = "default_deepseek_probe_protocol")]
    pub api_protocol: String,
}

fn default_deepseek_probe_protocol() -> String {
    "openai".to_string()
}

#[derive(Debug, Serialize)]
pub struct DeepSeekBalanceInfoView {
    pub currency: String,
    pub total_balance: String,
    pub granted_balance: String,
    pub topped_up_balance: String,
}

#[derive(Debug, Serialize)]
pub struct DeepSeekBalanceView {
    pub ok: bool,
    pub status: &'static str,
    pub summary: String,
    pub retryable: bool,
    pub is_available: bool,
    pub balance_infos: Vec<DeepSeekBalanceInfoView>,
    pub provider_code: Option<String>,
    pub provider_message: Option<String>,
    pub trace_id: Option<String>,
    pub base_url: String,
    pub checked_at: String,
}

/// Validates a client-supplied provider `base_url` before it is used to send a
/// Bearer-token-bearing request. Without this, a caller could point `base_url`
/// at an internal/loopback/link-local host (or a fully attacker-controlled
/// host) and use these probe endpoints as an SSRF primitive / credential
/// exfiltration channel for the user's MinerU/Paddle/DeepSeek token.
///
/// `allow_private_urls` is the per-deployment escape hatch
/// (`RUST_API_ALLOW_PRIVATE_PROVIDER_URLS=1`) for self-hosted setups (e.g. a
/// local Ollama/OpenAI-compatible endpoint on `localhost`).
fn validate_provider_base_url(
    raw_base_url: &str,
    allow_private_urls: bool,
) -> Result<(), AppError> {
    let trimmed = raw_base_url.trim();
    let parsed = url::Url::parse(trimmed)
        .map_err(|_| AppError::bad_request("base_url must be a valid absolute http(s) URL"))?;

    if parsed.scheme() != "http" && parsed.scheme() != "https" {
        return Err(AppError::bad_request(
            "base_url scheme must be http or https",
        ));
    }

    if !parsed.username().is_empty() || parsed.password().is_some() {
        return Err(AppError::bad_request(
            "base_url must not contain embedded credentials",
        ));
    }

    if allow_private_urls {
        return Ok(());
    }

    match parsed.host() {
        Some(Host::Domain(domain)) => {
            if domain.eq_ignore_ascii_case("localhost") {
                return Err(AppError::bad_request(
                    "base_url host is not allowed; localhost/private targets are blocked",
                ));
            }
        }
        Some(Host::Ipv4(ip)) => {
            if is_disallowed_ipv4(ip) {
                return Err(AppError::bad_request(
                    "base_url host is not allowed; loopback/private/link-local IPs are blocked",
                ));
            }
        }
        Some(Host::Ipv6(ip)) => {
            if is_disallowed_ipv6(ip) {
                return Err(AppError::bad_request(
                    "base_url host is not allowed; loopback/private/link-local IPs are blocked",
                ));
            }
        }
        None => {
            return Err(AppError::bad_request("base_url must include a host"));
        }
    }

    Ok(())
}

fn is_disallowed_ipv4(ip: Ipv4Addr) -> bool {
    ip.is_loopback() || ip.is_link_local() || ip.is_private() || ip.is_unspecified()
}

fn is_disallowed_ipv6(ip: Ipv6Addr) -> bool {
    if ip.is_loopback() || ip.is_unspecified() {
        return true;
    }
    if let Some(mapped) = ip.to_ipv4_mapped() {
        return is_disallowed_ipv4(mapped);
    }
    let segments = ip.segments();
    // fc00::/7 (unique local addresses)
    if segments[0] & 0xfe00 == 0xfc00 {
        return true;
    }
    // fe80::/10 (link-local addresses)
    if segments[0] & 0xffc0 == 0xfe80 {
        return true;
    }
    false
}

pub async fn validate_mineru_token_view(
    payload: MineruTokenValidationRequest,
    runtime: MineruRuntimeConfig,
) -> Result<MineruTokenValidationView, AppError> {
    let token = payload.mineru_token.trim();
    if token.is_empty() {
        return Err(AppError::bad_request("mineru_token is required"));
    }

    let base_url = payload.base_url.trim().to_string();
    let model_version = payload.model_version.trim().to_string();
    let allow_private_urls = runtime.allow_private_urls;
    let client = MineruClient::with_runtime(base_url.clone(), token.to_string(), runtime);
    validate_provider_base_url(&client.base_url, allow_private_urls)?;
    let checked_at = now_iso();

    let view = match client
        .apply_upload_url(
            "retain-pdf-token-check.pdf",
            if model_version.is_empty() {
                "vlm"
            } else {
                model_version.as_str()
            },
            "",
            "retain-pdf-token-check",
            &crate::models::OcrInput::default(),
        )
        .await
    {
        Ok(result) => MineruTokenValidationView {
            ok: true,
            status: "valid",
            summary: "MinerU Token 可用".to_string(),
            retryable: false,
            provider_code: Some("0".to_string()),
            provider_message: Some("ok".to_string()),
            operator_hint: None,
            trace_id: result.trace_id,
            base_url: client.base_url.clone(),
            checked_at,
        },
        Err(err) => classify_probe_error(err.to_string(), client.base_url.clone(), checked_at),
    };

    Ok(view)
}

pub async fn validate_paddle_token_view(
    payload: PaddleTokenValidationRequest,
    runtime: PaddleRuntimeConfig,
) -> Result<MineruTokenValidationView, AppError> {
    let token = payload.paddle_token.trim();
    if token.is_empty() {
        return Err(AppError::bad_request("paddle_token is required"));
    }

    let base_url = payload.base_url.trim().to_string();
    let allow_private_urls = runtime.allow_private_urls;
    let client = PaddleClient::with_runtime(base_url.clone(), token.to_string(), runtime);
    validate_provider_base_url(&client.base_url, allow_private_urls)?;
    let checked_at = now_iso();

    let view = match client.probe_token().await {
        Ok(result) => MineruTokenValidationView {
            ok: true,
            status: "valid",
            summary: "Paddle Access Token 可用".to_string(),
            retryable: false,
            provider_code: Some("0".to_string()),
            provider_message: Some("ok".to_string()),
            operator_hint: Some(
                "鉴权已通过；当前使用随机任务 ID 进行只鉴权探测，不会触发真实 OCR 任务".to_string(),
            ),
            trace_id: result.trace_id,
            base_url: client.base_url.clone(),
            checked_at,
        },
        Err(err) => classify_paddle_probe_error(err, client.base_url.clone(), checked_at),
    };

    Ok(view)
}

pub async fn validate_deepseek_token_view(
    payload: DeepSeekTokenValidationRequest,
    runtime: DeepSeekRuntimeConfig,
) -> Result<MineruTokenValidationView, AppError> {
    let api_key = payload.api_key.trim();
    if api_key.is_empty() {
        return Err(AppError::bad_request("api_key is required"));
    }

    let base_url = normalize_deepseek_base_url(&payload.base_url, &runtime);
    validate_provider_base_url(&base_url, runtime.allow_private_urls)?;
    let checked_at = now_iso();
    let client = reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(runtime.probe_timeout_secs))
        .build()
        .map_err(|err| AppError::internal(format!("build deepseek probe client failed: {err}")))?;
    let model = payload.model.trim();
    if !model.is_empty() && payload.api_protocol.trim().eq_ignore_ascii_case("openai") {
        return Ok(
            probe_openai_chat_completion(&client, api_key, model, base_url, checked_at).await,
        );
    }
    let models_url = format!("{}/models", base_url.trim_end_matches('/'));

    let response = client.get(&models_url).bearer_auth(api_key).send().await;
    let view = match response {
        Ok(resp) => classify_deepseek_probe_response(resp, base_url.clone(), checked_at).await,
        Err(err) => classify_deepseek_probe_transport_error(err, base_url.clone(), checked_at),
    };

    Ok(view)
}

pub async fn query_deepseek_balance_view(
    payload: DeepSeekTokenValidationRequest,
    runtime: DeepSeekRuntimeConfig,
) -> Result<DeepSeekBalanceView, AppError> {
    let api_key = payload.api_key.trim();
    if api_key.is_empty() {
        return Err(AppError::bad_request("api_key is required"));
    }

    let base_url = normalize_deepseek_base_url(&payload.base_url, &runtime);
    validate_provider_base_url(&base_url, runtime.allow_private_urls)?;
    let checked_at = now_iso();
    let Some(balance_url) = deepseek_balance_url(&base_url, &runtime) else {
        return Ok(DeepSeekBalanceView {
            ok: false,
            status: "unsupported_provider",
            summary: "余额查询仅支持 DeepSeek 官方 API".to_string(),
            retryable: false,
            is_available: false,
            balance_infos: vec![],
            provider_code: None,
            provider_message: Some(format!("base_url={base_url}")),
            trace_id: None,
            base_url,
            checked_at,
        });
    };

    let client = reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(runtime.probe_timeout_secs))
        .build()
        .map_err(|err| {
            AppError::internal(format!("build deepseek balance client failed: {err}"))
        })?;
    let response = client.get(balance_url).bearer_auth(api_key).send().await;
    let view = match response {
        Ok(resp) => classify_deepseek_balance_response(resp, base_url.clone(), checked_at).await,
        Err(err) => classify_deepseek_balance_transport_error(err, base_url.clone(), checked_at),
    };

    Ok(view)
}

fn normalize_deepseek_base_url(raw: &str, runtime: &DeepSeekRuntimeConfig) -> String {
    let trimmed = raw.trim().trim_end_matches('/');
    if trimmed.is_empty() {
        runtime.default_base_url.trim_end_matches('/').to_string()
    } else {
        trimmed.to_string()
    }
}

fn deepseek_balance_url(base_url: &str, runtime: &DeepSeekRuntimeConfig) -> Option<String> {
    let trimmed = base_url.trim();
    let official_host = url::Url::parse(trimmed)
        .ok()
        .and_then(|url| url.host_str().map(str::to_ascii_lowercase))
        .is_some_and(|host| host == "api.deepseek.com");
    if trimmed.is_empty() || official_host {
        Some(runtime.balance_url.clone())
    } else {
        None
    }
}

async fn probe_openai_chat_completion(
    client: &reqwest::Client,
    api_key: &str,
    model: &str,
    base_url: String,
    checked_at: String,
) -> MineruTokenValidationView {
    let chat_url = format!("{}/chat/completions", base_url.trim_end_matches('/'));
    let send = |token_field: &str, token_limit: u32| {
        let mut body = serde_json::json!({
            "model": model,
            "messages": [{"role": "user", "content": "ping"}],
            "stream": false,
        });
        body[token_field] = serde_json::json!(token_limit);
        client
            .post(&chat_url)
            .bearer_auth(api_key)
            .json(&body)
            .send()
    };
    let mut reply = match send("max_tokens", 1).await {
        Ok(response) => ProbeReply::read(response).await,
        Err(error) => {
            return classify_deepseek_probe_transport_error(error, base_url, checked_at);
        }
    };
    if reply.status == reqwest::StatusCode::BAD_REQUEST
        && UpstreamProbeError::parse(&reply.body).wants_max_completion_tokens()
    {
        reply = match send("max_completion_tokens", 16).await {
            Ok(response) => ProbeReply::read(response).await,
            Err(error) => {
                return classify_deepseek_probe_transport_error(error, base_url, checked_at);
            }
        };
    }
    classify_openai_chat_probe_reply(reply, model, base_url, checked_at)
}

struct ProbeReply {
    status: reqwest::StatusCode,
    trace_id: Option<String>,
    body: String,
}

impl ProbeReply {
    async fn read(response: reqwest::Response) -> Self {
        let status = response.status();
        let trace_id = response
            .headers()
            .get("x-request-id")
            .and_then(|value| value.to_str().ok())
            .map(str::to_string);
        let body = response.text().await.unwrap_or_default();
        Self {
            status,
            trace_id,
            body,
        }
    }
}

#[derive(Default)]
struct UpstreamProbeError {
    message: Option<String>,
    code: Option<String>,
    param: Option<String>,
}

impl UpstreamProbeError {
    fn parse(body: &str) -> Self {
        let parsed: Value = serde_json::from_str(body).unwrap_or(Value::Null);
        let error = parsed.get("error").unwrap_or(&Value::Null);
        let text = |value: Option<&Value>| {
            value
                .and_then(Value::as_str)
                .filter(|text| !text.trim().is_empty())
                .map(str::to_string)
        };
        Self {
            message: summarize_deepseek_error_payload(body),
            code: text(error.get("code")).or_else(|| text(parsed.get("code"))),
            param: text(error.get("param")),
        }
    }

    fn wants_max_completion_tokens(&self) -> bool {
        self.param.as_deref() == Some("max_tokens")
            || self
                .message
                .as_deref()
                .is_some_and(|message| message.contains("max_completion_tokens"))
    }

    fn rejected_parameter(&self) -> Option<String> {
        let code = self.code.as_deref().unwrap_or_default();
        if code == "model_not_found" || self.param.as_deref() == Some("model") {
            return None;
        }
        let lowered = self.message.as_deref().unwrap_or_default().to_lowercase();
        let rejected = matches!(
            code,
            "unsupported_parameter" | "unsupported_value" | "invalid_parameter"
        ) || self.param.is_some()
            || lowered.contains("unsupported parameter")
            || lowered.contains("unsupported value");
        rejected.then(|| self.param.clone().unwrap_or_default())
    }
}

fn classify_openai_chat_probe_reply(
    reply: ProbeReply,
    model: &str,
    base_url: String,
    checked_at: String,
) -> MineruTokenValidationView {
    let ProbeReply {
        status: status_code,
        trace_id,
        body,
    } = reply;
    if status_code.is_success() {
        return MineruTokenValidationView {
            ok: true,
            status: "valid",
            summary: format!("DeepSeek API Key 与模型 {model} 可用"),
            retryable: false,
            provider_code: Some(status_code.as_u16().to_string()),
            provider_message: Some("chat completion probe ok".to_string()),
            operator_hint: None,
            trace_id,
            base_url,
            checked_at,
        };
    }

    let upstream = UpstreamProbeError::parse(&body);
    let unauthorized = matches!(
        status_code,
        reqwest::StatusCode::UNAUTHORIZED | reqwest::StatusCode::FORBIDDEN
    );
    let rejected_parameter = if status_code.is_client_error() && !unauthorized {
        upstream.rejected_parameter()
    } else {
        None
    };
    let model_unavailable = !unauthorized
        && rejected_parameter.is_none()
        && (status_code == reqwest::StatusCode::NOT_FOUND
            || upstream.code.as_deref() == Some("model_not_found")
            || upstream.message.as_deref().is_some_and(|message| {
                let lowered = message.to_lowercase();
                lowered.contains("model")
                    && (lowered.contains("not found")
                        || lowered.contains("does not exist")
                        || lowered.contains("unavailable"))
            }));
    let (status, summary, retryable, operator_hint) = if unauthorized {
        (
            "unauthorized",
            "DeepSeek API Key 无效".to_string(),
            false,
            Some("请确认 Key 与所选 API 服务是否匹配。".to_string()),
        )
    } else if let Some(param) = rejected_parameter.as_deref() {
        let parameter = if param.is_empty() {
            "检测请求的参数".to_string()
        } else {
            format!("参数 {param}")
        };
        (
            "provider_error",
            format!("Key 和模型 {model} 已被接受，但服务商不接受{parameter}"),
            false,
            Some("这是探测请求的参数兼容问题，不代表翻译请求不可用。".to_string()),
        )
    } else if model_unavailable {
        (
            "model_unavailable",
            format!("模型 {model} 不存在或当前 Key 无权访问"),
            false,
            None,
        )
    } else if status_code.is_server_error() {
        (
            "network_error",
            "DeepSeek 连通性校验失败".to_string(),
            true,
            None,
        )
    } else {
        (
            "provider_error",
            format!("DeepSeek 接口返回 {}", status_code.as_u16()),
            true,
            None,
        )
    };
    let provider_message = match (upstream.message, upstream.code) {
        (Some(message), Some(code)) if !message.contains(&code) => {
            Some(format!("{message}（{code}）"))
        }
        (message, _) => message,
    };
    MineruTokenValidationView {
        ok: false,
        status,
        summary,
        retryable,
        provider_code: Some(status_code.as_u16().to_string()),
        provider_message,
        operator_hint,
        trace_id,
        base_url,
        checked_at,
    }
}

async fn classify_deepseek_probe_response(
    response: reqwest::Response,
    base_url: String,
    checked_at: String,
) -> MineruTokenValidationView {
    let status_code = response.status();
    let trace_id = response
        .headers()
        .get("x-request-id")
        .and_then(|value| value.to_str().ok())
        .map(|value| value.to_string());
    let body_text = response.text().await.unwrap_or_default();

    if status_code.is_success() {
        return MineruTokenValidationView {
            ok: true,
            status: "valid",
            summary: "DeepSeek API Key 可用".to_string(),
            retryable: false,
            provider_code: Some(status_code.as_u16().to_string()),
            provider_message: summarize_deepseek_models_payload(&body_text),
            operator_hint: None,
            trace_id,
            base_url,
            checked_at,
        };
    }

    let status = if status_code == reqwest::StatusCode::UNAUTHORIZED
        || status_code == reqwest::StatusCode::FORBIDDEN
    {
        "unauthorized"
    } else if status_code.is_server_error() {
        "network_error"
    } else {
        "provider_error"
    };
    let summary = if status == "unauthorized" {
        "DeepSeek API Key 无效".to_string()
    } else if status == "network_error" {
        "DeepSeek 连通性校验失败".to_string()
    } else {
        format!("DeepSeek 接口返回 {}", status_code.as_u16())
    };

    MineruTokenValidationView {
        ok: false,
        status,
        summary,
        retryable: status != "unauthorized",
        provider_code: Some(status_code.as_u16().to_string()),
        provider_message: summarize_deepseek_error_payload(&body_text),
        operator_hint: None,
        trace_id,
        base_url,
        checked_at,
    }
}

fn classify_deepseek_probe_transport_error(
    err: reqwest::Error,
    base_url: String,
    checked_at: String,
) -> MineruTokenValidationView {
    let error_text = err.to_string();
    let lowered = error_text.to_lowercase();
    let (status, summary) = if lowered.contains("timed out")
        || lowered.contains("timeout")
        || lowered.contains("failed to resolve")
        || lowered.contains("dns")
        || lowered.contains("connection")
        || lowered.contains("connect")
    {
        ("network_error", "DeepSeek 连通性校验失败")
    } else {
        ("provider_error", "DeepSeek API Key 校验失败")
    };

    MineruTokenValidationView {
        ok: false,
        status,
        summary: summary.to_string(),
        retryable: true,
        provider_code: None,
        provider_message: Some(error_text),
        operator_hint: None,
        trace_id: None,
        base_url,
        checked_at,
    }
}

fn summarize_deepseek_models_payload(body_text: &str) -> Option<String> {
    let parsed: Value = serde_json::from_str(body_text).ok()?;
    let data = parsed.get("data")?.as_array()?;
    let models = data
        .iter()
        .filter_map(|item| item.get("id").and_then(|value| value.as_str()))
        .take(3)
        .collect::<Vec<_>>();
    if models.is_empty() {
        Some("models probe ok".to_string())
    } else {
        Some(format!("models probe ok: {}", models.join(", ")))
    }
}

fn summarize_deepseek_error_payload(body_text: &str) -> Option<String> {
    let parsed: Value = serde_json::from_str(body_text).ok()?;
    if let Some(message) = parsed
        .get("error")
        .and_then(|error| error.get("message"))
        .and_then(|value| value.as_str())
    {
        return Some(message.to_string());
    }
    if let Some(message) = parsed.get("message").and_then(|value| value.as_str()) {
        return Some(message.to_string());
    }
    let trimmed = body_text.trim();
    if trimmed.is_empty() {
        None
    } else {
        Some(trimmed.to_string())
    }
}

async fn classify_deepseek_balance_response(
    response: reqwest::Response,
    base_url: String,
    checked_at: String,
) -> DeepSeekBalanceView {
    let status_code = response.status();
    let trace_id = response
        .headers()
        .get("x-request-id")
        .and_then(|value| value.to_str().ok())
        .map(|value| value.to_string());
    let body_text = response.text().await.unwrap_or_default();

    if status_code.is_success() {
        let parsed: Value = serde_json::from_str(&body_text).unwrap_or(Value::Null);
        let is_available = parsed
            .get("is_available")
            .and_then(|value| value.as_bool())
            .unwrap_or(false);
        let balance_infos = parsed
            .get("balance_infos")
            .and_then(|value| value.as_array())
            .map(|items| {
                items
                    .iter()
                    .map(deepseek_balance_info_from_value)
                    .collect::<Vec<_>>()
            })
            .unwrap_or_default();
        let summary = summarize_deepseek_balance(is_available, &balance_infos);
        return DeepSeekBalanceView {
            ok: is_available,
            status: if is_available {
                "available"
            } else {
                "insufficient_balance"
            },
            summary,
            retryable: false,
            is_available,
            balance_infos,
            provider_code: Some(status_code.as_u16().to_string()),
            provider_message: None,
            trace_id,
            base_url,
            checked_at,
        };
    }

    let status = if status_code == reqwest::StatusCode::UNAUTHORIZED
        || status_code == reqwest::StatusCode::FORBIDDEN
    {
        "unauthorized"
    } else if status_code == reqwest::StatusCode::PAYMENT_REQUIRED {
        "insufficient_balance"
    } else if status_code.is_server_error() {
        "network_error"
    } else {
        "provider_error"
    };
    let summary = match status {
        "unauthorized" => "DeepSeek API Key 无效".to_string(),
        "insufficient_balance" => "DeepSeek 余额不足".to_string(),
        "network_error" => "DeepSeek 余额查询失败".to_string(),
        _ => format!("DeepSeek 余额接口返回 {}", status_code.as_u16()),
    };

    DeepSeekBalanceView {
        ok: false,
        status,
        summary,
        retryable: status == "network_error",
        is_available: false,
        balance_infos: vec![],
        provider_code: Some(status_code.as_u16().to_string()),
        provider_message: summarize_deepseek_error_payload(&body_text),
        trace_id,
        base_url,
        checked_at,
    }
}

fn classify_deepseek_balance_transport_error(
    err: reqwest::Error,
    base_url: String,
    checked_at: String,
) -> DeepSeekBalanceView {
    DeepSeekBalanceView {
        ok: false,
        status: "network_error",
        summary: "DeepSeek 余额查询失败".to_string(),
        retryable: true,
        is_available: false,
        balance_infos: vec![],
        provider_code: None,
        provider_message: Some(err.to_string()),
        trace_id: None,
        base_url,
        checked_at,
    }
}

fn deepseek_balance_info_from_value(value: &Value) -> DeepSeekBalanceInfoView {
    DeepSeekBalanceInfoView {
        currency: json_string_field(value, "currency"),
        total_balance: json_string_field(value, "total_balance"),
        granted_balance: json_string_field(value, "granted_balance"),
        topped_up_balance: json_string_field(value, "topped_up_balance"),
    }
}

fn json_string_field(value: &Value, key: &str) -> String {
    value
        .get(key)
        .and_then(|field| field.as_str())
        .unwrap_or("")
        .to_string()
}

fn summarize_deepseek_balance(
    is_available: bool,
    balance_infos: &[DeepSeekBalanceInfoView],
) -> String {
    if balance_infos.is_empty() {
        return if is_available {
            "DeepSeek 余额可用".to_string()
        } else {
            "DeepSeek 余额不足".to_string()
        };
    }
    let parts = balance_infos
        .iter()
        .filter(|item| !item.currency.is_empty())
        .map(|item| format!("{} {}", item.currency, item.total_balance))
        .collect::<Vec<_>>();
    if parts.is_empty() {
        return if is_available {
            "DeepSeek 余额可用".to_string()
        } else {
            "DeepSeek 余额不足".to_string()
        };
    }
    if is_available {
        format!("DeepSeek 余额可用：{}", parts.join("，"))
    } else {
        format!("DeepSeek 余额不足：{}", parts.join("，"))
    }
}

fn classify_probe_error(
    error_text: String,
    base_url: String,
    checked_at: String,
) -> MineruTokenValidationView {
    let provider_code = extract_provider_error_code(&error_text);
    let provider_message = extract_provider_message(&error_text);
    let trace_id = extract_provider_trace_id(&error_text);

    if let Some(code) = provider_code.as_deref() {
        let mapped = map_provider_error_code(
            code,
            provider_message.clone().unwrap_or_default(),
            trace_id.as_deref(),
        );
        return MineruTokenValidationView {
            ok: false,
            status: match mapped.category {
                OcrErrorCategory::Unauthorized => "unauthorized",
                OcrErrorCategory::CredentialExpired => "expired",
                _ => "provider_error",
            },
            summary: match mapped.category {
                OcrErrorCategory::Unauthorized => "MinerU Token 无效".to_string(),
                OcrErrorCategory::CredentialExpired => "MinerU Token 已过期".to_string(),
                _ => "MinerU Token 校验失败".to_string(),
            },
            retryable: !matches!(
                mapped.category,
                OcrErrorCategory::Unauthorized | OcrErrorCategory::CredentialExpired
            ),
            provider_code: mapped.provider_code,
            provider_message: mapped.provider_message,
            operator_hint: mapped.operator_hint,
            trace_id: mapped.trace_id,
            base_url,
            checked_at,
        };
    }

    let lowered = error_text.to_lowercase();
    let (status, summary, retryable) = if lowered.contains("timed out")
        || lowered.contains("timeout")
        || lowered.contains("failed to resolve")
        || lowered.contains("dns")
        || lowered.contains("connection")
    {
        ("network_error", "MinerU 连通性校验失败", true)
    } else {
        ("provider_error", "MinerU Token 校验失败", true)
    };

    MineruTokenValidationView {
        ok: false,
        status,
        summary: summary.to_string(),
        retryable,
        provider_code,
        provider_message: provider_message.or(Some(error_text)),
        operator_hint: None,
        trace_id,
        base_url,
        checked_at,
    }
}

fn classify_paddle_probe_error(
    err: anyhow::Error,
    base_url: String,
    checked_at: String,
) -> MineruTokenValidationView {
    if let Some(provider_err) = err.downcast_ref::<PaddleProviderError>() {
        let info = provider_err.info();
        let valid_404 = matches!(info.http_status, Some(404))
            || matches!(info.provider_code.as_deref(), Some("404"));
        if valid_404 {
            return MineruTokenValidationView {
                ok: true,
                status: "valid",
                summary: "Paddle Access Token 可用".to_string(),
                retryable: false,
                provider_code: info.provider_code.clone().or(Some("404".to_string())),
                provider_message: info
                    .provider_message
                    .clone()
                    .or(Some("probe task not found".to_string())),
                operator_hint: Some("鉴权已通过；随机探测任务不存在属于预期结果".to_string()),
                trace_id: info.trace_id.clone(),
                base_url,
                checked_at,
            };
        }

        let status = match info.category {
            OcrErrorCategory::Unauthorized | OcrErrorCategory::PermissionDenied => "unauthorized",
            OcrErrorCategory::RemoteReadTimeout | OcrErrorCategory::ServiceUnavailable => {
                "network_error"
            }
            _ => "provider_error",
        };
        let summary = match info.category {
            OcrErrorCategory::Unauthorized | OcrErrorCategory::PermissionDenied => {
                "Paddle Access Token 无效".to_string()
            }
            OcrErrorCategory::RemoteReadTimeout | OcrErrorCategory::ServiceUnavailable => {
                "Paddle 连通性校验失败".to_string()
            }
            _ => "Paddle Access Token 校验失败".to_string(),
        };
        return MineruTokenValidationView {
            ok: false,
            status,
            summary,
            retryable: !matches!(
                info.category,
                OcrErrorCategory::Unauthorized | OcrErrorCategory::PermissionDenied
            ),
            provider_code: info.provider_code.clone(),
            provider_message: info
                .provider_message
                .clone()
                .or_else(|| Some(provider_err.to_string())),
            operator_hint: info.operator_hint.clone(),
            trace_id: info.trace_id.clone(),
            base_url,
            checked_at,
        };
    }

    let error_text = err.to_string();
    let lowered = error_text.to_lowercase();
    let (status, summary, retryable) = if lowered.contains("timed out")
        || lowered.contains("timeout")
        || lowered.contains("failed to resolve")
        || lowered.contains("dns")
        || lowered.contains("connection")
    {
        ("network_error", "Paddle 连通性校验失败", true)
    } else {
        ("provider_error", "Paddle Access Token 校验失败", true)
    };

    MineruTokenValidationView {
        ok: false,
        status,
        summary: summary.to_string(),
        retryable,
        provider_code: None,
        provider_message: Some(error_text),
        operator_hint: None,
        trace_id: None,
        base_url,
        checked_at,
    }
}

#[cfg(test)]
mod tests {
    use super::{
        classify_paddle_probe_error, classify_probe_error, deepseek_balance_url,
        validate_deepseek_token_view, validate_provider_base_url, DeepSeekTokenValidationRequest,
    };
    use crate::config::DeepSeekRuntimeConfig;
    use crate::ocr_provider::paddle::PaddleProviderError;
    use axum::http::StatusCode;
    use axum::routing::post;
    use axum::Json;
    use serde_json::Value;
    use std::sync::{Arc, Mutex};

    #[test]
    fn validate_provider_base_url_allows_public_https_host() {
        assert!(validate_provider_base_url("https://api.deepseek.com/v1", false).is_ok());
    }

    #[test]
    fn validate_provider_base_url_rejects_non_http_scheme() {
        let err = validate_provider_base_url("ftp://example.com", false).unwrap_err();
        assert!(err.to_string().contains("scheme"));
    }

    #[test]
    fn validate_provider_base_url_rejects_localhost_hostname() {
        let err = validate_provider_base_url("http://localhost:11434", false).unwrap_err();
        assert!(err.to_string().contains("not allowed"));
    }

    #[test]
    fn validate_provider_base_url_rejects_loopback_ip() {
        let err = validate_provider_base_url("http://127.0.0.1:8080", false).unwrap_err();
        assert!(err.to_string().contains("not allowed"));
    }

    #[test]
    fn validate_provider_base_url_rejects_link_local_metadata_ip() {
        let err = validate_provider_base_url("http://169.254.169.254/latest", false).unwrap_err();
        assert!(err.to_string().contains("not allowed"));
    }

    #[test]
    fn validate_provider_base_url_rejects_private_network_ranges() {
        assert!(validate_provider_base_url("http://10.0.0.5", false).is_err());
        assert!(validate_provider_base_url("http://172.16.0.5", false).is_err());
        assert!(validate_provider_base_url("http://192.168.1.5", false).is_err());
    }

    #[test]
    fn validate_provider_base_url_rejects_ipv6_loopback_and_unique_local() {
        assert!(validate_provider_base_url("http://[::1]", false).is_err());
        assert!(validate_provider_base_url("http://[fc00::1]", false).is_err());
        assert!(validate_provider_base_url("http://[fe80::1]", false).is_err());
    }

    #[test]
    fn validate_provider_base_url_rejects_embedded_credentials() {
        let err = validate_provider_base_url("https://user:pass@example.com", false).unwrap_err();
        assert!(err.to_string().contains("credentials"));
    }

    #[test]
    fn validate_provider_base_url_allow_private_urls_escape_hatch() {
        assert!(validate_provider_base_url("http://127.0.0.1:11434", true).is_ok());
        assert!(validate_provider_base_url("http://localhost:11434", true).is_ok());
    }

    #[test]
    fn deepseek_balance_endpoint_is_only_used_for_the_official_host() {
        let runtime = DeepSeekRuntimeConfig {
            default_base_url: "https://api.deepseek.com/v1".to_string(),
            balance_url: "https://api.deepseek.com/user/balance".to_string(),
            probe_timeout_secs: 5,
            allow_private_urls: true,
        };
        assert_eq!(
            deepseek_balance_url("https://api.deepseek.com/v1", &runtime),
            Some(runtime.balance_url.clone())
        );
        assert_eq!(
            deepseek_balance_url("https://api.deepseek.com.attacker.invalid/v1", &runtime),
            None
        );
        assert_eq!(
            deepseek_balance_url("https://proxy.example/api.deepseek.com/v1", &runtime),
            None
        );
    }

    #[tokio::test]
    async fn openai_chat_probe_retries_max_tokens_with_max_completion_tokens() {
        let seen: Arc<Mutex<Vec<Value>>> = Arc::default();
        let recorder = seen.clone();
        let router = axum::Router::new().route(
            "/v1/chat/completions",
            post(move |Json(body): Json<Value>| {
                let recorder = recorder.clone();
                async move {
                    recorder.lock().unwrap().push(body.clone());
                    if body.get("max_tokens").is_some() {
                        (
                            StatusCode::BAD_REQUEST,
                            Json(serde_json::json!({"error": {
                                "message": "Unsupported parameter: max_tokens. Use max_completion_tokens instead.",
                                "param": "max_tokens",
                                "code": "unsupported_parameter"
                            }})),
                        )
                    } else {
                        (
                            StatusCode::OK,
                            Json(serde_json::json!({"choices": [{"message": {"content": "pong"}}]})),
                        )
                    }
                }
            }),
        );
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        tokio::spawn(async move {
            axum::serve(listener, router).await.unwrap();
        });
        let runtime = DeepSeekRuntimeConfig {
            default_base_url: format!("http://{address}/v1"),
            balance_url: String::new(),
            probe_timeout_secs: 5,
            allow_private_urls: true,
        };

        let view = validate_deepseek_token_view(
            DeepSeekTokenValidationRequest {
                api_key: "sk-test".to_string(),
                base_url: format!("http://{address}/v1"),
                model: "gpt-test".to_string(),
                api_protocol: "openai".to_string(),
            },
            runtime,
        )
        .await
        .expect("probe result");

        assert!(view.ok, "{}", view.summary);
        let seen = seen.lock().unwrap();
        assert_eq!(seen.len(), 2);
        assert_eq!(seen[0]["max_tokens"], 1);
        assert_eq!(seen[1]["max_completion_tokens"], 16);
        assert!(seen[1].get("max_tokens").is_none());
    }

    #[tokio::test]
    async fn parameter_rejection_is_neither_model_unavailable_nor_auth_failure() {
        let router = axum::Router::new().route(
            "/v1/chat/completions",
            post(|| async {
                (
                    StatusCode::BAD_REQUEST,
                    Json(serde_json::json!({"error": {
                        "message": "Unsupported value: stream is not supported with this model.",
                        "param": "stream",
                        "code": "unsupported_value"
                    }})),
                )
            }),
        );
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        tokio::spawn(async move {
            axum::serve(listener, router).await.unwrap();
        });
        let runtime = DeepSeekRuntimeConfig {
            default_base_url: format!("http://{address}/v1"),
            balance_url: String::new(),
            probe_timeout_secs: 5,
            allow_private_urls: true,
        };

        let view = validate_deepseek_token_view(
            DeepSeekTokenValidationRequest {
                api_key: "sk-test".to_string(),
                base_url: format!("http://{address}/v1"),
                model: "gpt-test".to_string(),
                api_protocol: "openai".to_string(),
            },
            runtime,
        )
        .await
        .expect("probe result");

        assert_eq!(view.status, "provider_error");
        assert!(!view.ok);
        assert!(!view.retryable);
        assert!(view.summary.contains("stream"));
    }

    #[test]
    fn classify_probe_error_maps_invalid_token() {
        let view = classify_probe_error(
            r#"MinerU API error code=A0202: invalid token trace_id=trace-1"#.to_string(),
            "https://mineru.net".to_string(),
            "2026-04-06T00:00:00Z".to_string(),
        );
        assert!(!view.ok);
        assert_eq!(view.status, "unauthorized");
        assert_eq!(view.provider_code.as_deref(), Some("A0202"));
    }

    #[test]
    fn classify_probe_error_maps_expired_token() {
        let view = classify_probe_error(
            r#"MinerU API error code=A0211: token expired trace_id=trace-2"#.to_string(),
            "https://mineru.net".to_string(),
            "2026-04-06T00:00:00Z".to_string(),
        );
        assert!(!view.ok);
        assert_eq!(view.status, "expired");
        assert_eq!(view.provider_code.as_deref(), Some("A0211"));
    }

    #[test]
    fn classify_probe_error_maps_network_failure() {
        let view = classify_probe_error(
            "POST https://mineru.net/api/v4/file-urls/batch failed: operation timed out"
                .to_string(),
            "https://mineru.net".to_string(),
            "2026-04-06T00:00:00Z".to_string(),
        );
        assert!(!view.ok);
        assert_eq!(view.status, "network_error");
        assert!(view.retryable);
    }

    #[test]
    fn classify_paddle_probe_error_maps_unauthorized() {
        let err = anyhow::Error::new(PaddleProviderError::http_status(
            "probe",
            reqwest::StatusCode::UNAUTHORIZED,
            r#"{"errorCode":401,"errorMsg":"unauthorized"}"#,
            Some("trace-1"),
            None,
        ));
        let view = classify_paddle_probe_error(
            err,
            "https://paddleocr.aistudio-app.com".to_string(),
            "2026-04-26T00:00:00Z".to_string(),
        );
        assert!(!view.ok);
        assert_eq!(view.status, "unauthorized");
    }

    #[test]
    fn classify_paddle_probe_error_maps_not_found_as_valid() {
        let err = anyhow::Error::new(PaddleProviderError::http_status(
            "probe",
            reqwest::StatusCode::NOT_FOUND,
            r#"{"errorCode":404,"errorMsg":"not found"}"#,
            Some("trace-2"),
            None,
        ));
        let view = classify_paddle_probe_error(
            err,
            "https://paddleocr.aistudio-app.com".to_string(),
            "2026-04-26T00:00:00Z".to_string(),
        );
        assert!(view.ok);
        assert_eq!(view.status, "valid");
    }
}
