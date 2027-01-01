mod catalog;
pub mod mineru;
pub mod paddle;
mod provider_config;
pub use provider_config::is_paddle_vl_18_model;
pub mod types;

use anyhow::{bail, Result};

#[allow(unused_imports)]
pub use catalog::{
    ensure_provider_diagnostics, is_supported_provider, provider_artifact_layout,
    provider_capabilities, provider_definition, provider_display_name, provider_model_version,
    provider_public_definitions, provider_token, provider_token_env_name,
    provider_token_field_name, supported_provider_keys,
};
pub use provider_config::{
    configured_provider_credential_env, normalize_paddle_model_name, paddle_default_model,
    server_owned_ocr_option_keys,
};
pub use types::{
    OcrArtifactSet, OcrErrorCategory, OcrProviderArtifactLayout, OcrProviderCapabilities,
    OcrProviderCredentialSpec, OcrProviderDiagnostics, OcrProviderErrorInfo, OcrProviderKind,
    OcrProviderOptionSpec, OcrProviderPublicDefinition, OcrTaskHandle, OcrTaskState, OcrTaskStatus,
};

pub fn parse_provider_kind(value: &str) -> OcrProviderKind {
    match value.trim().to_ascii_lowercase().as_str() {
        "mineru" => OcrProviderKind::Mineru,
        "paddle" => OcrProviderKind::Paddle,
        "local" => OcrProviderKind::Local,
        _ => OcrProviderKind::Unknown,
    }
}

pub fn require_supported_provider(value: &str) -> Result<OcrProviderKind> {
    let kind = parse_provider_kind(value);
    if is_supported_provider(&kind) {
        return Ok(kind);
    }
    if provider_config::is_configured_command_provider(value) {
        return Ok(OcrProviderKind::Local);
    }
    if !is_supported_provider(&kind) {
        bail!("unsupported OCR provider: {}", value.trim());
    }
    Ok(kind)
}

pub fn is_configured_command_provider(value: &str) -> bool {
    provider_config::is_configured_command_provider(value)
}

pub struct ProviderStderrFailure {
    pub error: OcrProviderErrorInfo,
    pub stage_detail: Option<String>,
}

/// Provider-dispatched stderr failure heuristic used by `stdout_parser` so
/// parser rules never couple directly to concrete provider modules.
/// MinerU error-code/text heuristics activate strictly for `provider == "mineru"`.
pub fn classify_provider_stderr_failure(
    provider: &str,
    stderr_text: &str,
) -> Option<ProviderStderrFailure> {
    if parse_provider_kind(provider) != OcrProviderKind::Mineru {
        return None;
    }
    let should_attach =
        stderr_text.contains("MinerU") || mineru::extract_provider_error_code(stderr_text).is_some();
    if !should_attach {
        return None;
    }
    let trace_id = mineru::extract_provider_trace_id(stderr_text);
    let provider_message = mineru::extract_provider_message(stderr_text);
    let mut error = mineru::classify_runtime_failure(stderr_text, trace_id.as_deref());
    if error.provider_message.is_none() {
        error.provider_message = provider_message;
    }
    let trace_suffix = error
        .trace_id
        .as_deref()
        .filter(|value| !value.trim().is_empty())
        .map(|value| format!(" trace_id={value}"))
        .unwrap_or_default();
    let stage_detail = match error.category {
        OcrErrorCategory::CredentialExpired => Some(format!(
            "MinerU Token 已过期，请更换新 Token{}",
            trace_suffix
        )),
        OcrErrorCategory::Unauthorized => Some(format!(
            "MinerU Token 无效或鉴权失败，请检查 Token 是否正确{}",
            trace_suffix
        )),
        _ => None,
    };
    Some(ProviderStderrFailure {
        error,
        stage_detail,
    })
}

pub struct ProviderStdoutStageUpdate {
    pub stage: Option<String>,
    pub detail: Option<String>,
    pub status: Option<OcrTaskStatus>,
}

/// Provider-dispatched stdout stage heuristic used by `stdout_parser`.
/// MinerU stage-text heuristics activate strictly for `provider == "mineru"`.
pub fn parse_provider_stdout_stage_line(
    provider: &str,
    line: &str,
    handle: &mut OcrTaskHandle,
    previous_error: Option<&OcrProviderErrorInfo>,
) -> Option<ProviderStdoutStageUpdate> {
    if parse_provider_kind(provider) != OcrProviderKind::Mineru {
        return None;
    }
    if line.starts_with("upload done: ") {
        return Some(ProviderStdoutStageUpdate {
            stage: Some("mineru_processing".to_string()),
            detail: Some("文件上传完成，等待 MinerU 处理".to_string()),
            status: None,
        });
    }
    let (task_id, batch_id, raw_state) = if let Some((id, state)) = parse_state_line(line, "batch ")
    {
        (None, Some(id), state)
    } else if let Some((id, state)) = parse_state_line(line, "task ") {
        (Some(id), None, state)
    } else {
        return None;
    };
    if let Some(task_id) = task_id {
        handle.task_id = Some(task_id);
    }
    if let Some(batch_id) = batch_id {
        handle.batch_id = Some(batch_id);
    }
    let mapped = mineru::map_task_status(
        raw_state,
        handle.clone(),
        previous_error.and_then(|item| item.provider_message.clone()),
        previous_error.and_then(|item| item.trace_id.clone()),
    );
    Some(ProviderStdoutStageUpdate {
        stage: mapped.stage.clone(),
        detail: mapped.detail.clone(),
        status: Some(mapped),
    })
}

fn parse_state_line<'a>(line: &'a str, prefix: &str) -> Option<(String, &'a str)> {
    let rest = line.strip_prefix(prefix)?;
    let (id, raw_state) = rest.split_once(": state=")?;
    let id = id.trim();
    let raw_state = raw_state.trim();
    if id.is_empty() || raw_state.is_empty() {
        return None;
    }
    Some((id.to_string(), raw_state))
}
