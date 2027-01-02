use crate::config::ProviderLimitsConfig;
use crate::error::AppError;
use std::path::Path;

use crate::models::domain::{
    OcrProviderKind, PageSelection, UploadRecord, SOURCE_CLEANUP_STRATEGIES,
};
use crate::models::request::CreateJobInput;
use crate::ocr_provider::paddle::{
    paddle_upload_bytes, resolve_paddle_submission_policy_for_base_url, PaddleSubmissionPolicy,
};
use crate::ocr_provider::{
    configured_provider_credential_env, is_configured_command_provider, parse_provider_kind,
    provider_display_name, provider_token, provider_token_env_name, provider_token_field_name,
    require_supported_provider,
};

pub fn resolve_job_credentials(input: &mut CreateJobInput) -> Result<(), AppError> {
    resolve_job_credentials_with(input, |name| std::env::var(name).ok())
}

fn resolve_job_credentials_with(
    input: &mut CreateJobInput,
    env: impl Fn(&str) -> Option<String>,
) -> Result<(), AppError> {
    reject_encrypted_credentials(input)?;
    let reference = input.ocr.credential_ref.trim();
    if !reference.is_empty() {
        let provider = input.ocr.provider.trim();
        let kind = require_supported_provider(provider)
            .map_err(|e| AppError::bad_request(e.to_string()))?;
        let configured = is_configured_command_provider(provider);
        let expected = if configured {
            configured_provider_credential_env(provider)
        } else {
            provider_token_env_name(&kind).map(str::to_string)
        };
        let name = expected.ok_or_else(|| {
            AppError::bad_request("ocr.credential_ref is not allowed for this provider")
        })?;
        if reference != format!("env:{name}") {
            return Err(AppError::bad_request(
                "ocr.credential_ref is not allowed for this provider",
            ));
        }
        let has_token = if configured {
            ["credential", "token", "api_key"].iter().any(|key| {
                input
                    .ocr
                    .options
                    .get(*key)
                    .and_then(serde_json::Value::as_str)
                    .is_some_and(|v| !v.trim().is_empty())
            })
        } else {
            !provider_token(&kind, &input.ocr).trim().is_empty()
        };
        if !has_token {
            let token = env(&name)
                .filter(|v| !v.trim().is_empty())
                .ok_or_else(|| AppError::bad_request(format!("{name} is unset or empty")))?;
            let token = token.trim().to_string();
            if configured {
                input.ocr.options.insert("credential".into(), token.into());
            } else {
                match kind {
                    OcrProviderKind::Paddle => input.ocr.paddle_token = token,
                    OcrProviderKind::Mineru => input.ocr.mineru_token = token,
                    _ => {}
                }
            }
        }
    }
    let reference = input.translation.credential_ref.trim();
    if !reference.is_empty() {
        const NAME: &str = "RETAIN_TRANSLATION_API_KEY";
        if reference != "env:RETAIN_TRANSLATION_API_KEY" {
            return Err(AppError::bad_request(
                "translation.credential_ref is not allowed",
            ));
        }
        if input.translation.api_key.trim().is_empty() {
            input.translation.api_key = env(NAME)
                .filter(|v| !v.trim().is_empty())
                .ok_or_else(|| AppError::bad_request(format!("{NAME} is unset or empty")))?
                .trim()
                .to_string();
        }
    }
    reject_encrypted_credentials(input)
}

pub fn reject_encrypted_credentials(input: &CreateJobInput) -> Result<(), AppError> {
    let values = [
        &input.ocr.paddle_token,
        &input.ocr.mineru_token,
        &input.translation.api_key,
    ];
    let encrypted = values
        .iter()
        .any(|v| v.trim_start().starts_with("safe:v1:"))
        || ["credential", "token", "api_key"].iter().any(|key| {
            input
                .ocr
                .options
                .get(*key)
                .and_then(serde_json::Value::as_str)
                .is_some_and(|v| v.trim_start().starts_with("safe:v1:"))
        });
    if encrypted {
        return Err(AppError::bad_request_because(
            "encrypted_credential_rejected",
            "Encrypted desktop credentials cannot be used as API credentials",
        ));
    }
    Ok(())
}

const RENDER_MODES: &[&str] = &["auto", "overlay", "typst", "typst_visual", "dual"];
const RENDER_ENGINES: &[&str] = &["", "typst", "rpr_fit", "rpr"];
const FONT_UNIFY_MODES: &[&str] = &["role_min", "off"];
const REASONING_EFFORT_VALUES: &[&str] = &["auto", "disabled", "none", "low", "medium", "high"];

pub fn validate_provider_credentials(input: &CreateJobInput) -> Result<(), AppError> {
    let provider_kind = require_supported_provider(input.ocr.provider.trim())
        .map_err(|err| AppError::bad_request(err.to_string()))?;
    validate_provider_token(input, &provider_kind)?;
    validate_translation_credentials(input)
}

pub fn validate_translation_credentials(input: &CreateJobInput) -> Result<(), AppError> {
    let base_url = input.translation.base_url.trim();
    let url = input.translation.url.trim();
    if base_url.is_empty() && url.is_empty() {
        return Err(AppError::bad_request("base_url is required"));
    }
    if !base_url.is_empty()
        && !(base_url.starts_with("http://") || base_url.starts_with("https://"))
    {
        return Err(AppError::bad_request(
            "base_url must start with http:// or https://",
        ));
    }
    if !url.is_empty() && !(url.starts_with("http://") || url.starts_with("https://")) {
        return Err(AppError::bad_request(
            "url must start with http:// or https://",
        ));
    }

    let api_key = input.translation.api_key.trim();
    if api_key.is_empty() {
        return Err(AppError::bad_request("api_key is required"));
    }
    if looks_like_url(api_key) {
        return Err(AppError::bad_request(
            "api_key looks like a URL, not a model API key; check whether frontend fields were mixed up",
        ));
    }
    if input.translation.model.trim().is_empty() {
        return Err(AppError::bad_request("model is required"));
    }

    if let Some(temperature) = input.translation.temperature {
        if !temperature.is_finite() || !(0.0..=2.0).contains(&temperature) {
            return Err(AppError::bad_request(
                "translation.temperature must be between 0.0 and 2.0",
            ));
        }
    }
    if let Some(top_p) = input.translation.top_p {
        if !top_p.is_finite() || !(0.0..=1.0).contains(&top_p) {
            return Err(AppError::bad_request(
                "translation.top_p must be between 0.0 and 1.0",
            ));
        }
    }
    if let Some(timeout_seconds) = input.translation.timeout_seconds {
        if timeout_seconds <= 0 {
            return Err(AppError::bad_request(
                "translation.timeout_seconds must be positive",
            ));
        }
    }
    if let Some(max_retries) = input.translation.max_retries {
        if max_retries < 0 {
            return Err(AppError::bad_request(
                "translation.max_retries must be non-negative",
            ));
        }
    }
    if let Some(reasoning_effort) = &input.translation.reasoning_effort {
        if !reasoning_effort.trim().is_empty() {
            validate_allowed_value(
                "translation.reasoning_effort",
                reasoning_effort,
                REASONING_EFFORT_VALUES,
            )?;
        }
    }
    Ok(())
}

pub fn validate_render_options(input: &CreateJobInput) -> Result<(), AppError> {
    if let Some(mode) = &input.render.toc_mode {
        if !["reflow", "replace"].contains(&mode.as_str()) {
            return Err(AppError::bad_request(
                "render.toc_mode must be reflow or replace",
            ));
        }
    }
    if let Some(weight) = input.render.rpr_font_weight {
        if ![300, 400].contains(&weight) {
            return Err(AppError::bad_request(
                "render.rpr_font_weight must be 300 or 400",
            ));
        }
    }
    if let Some(profile) = input.translation.options.get("repair_profile") {
        if !matches!(profile.as_str(), Some("fast" | "quality")) {
            return Err(AppError::bad_request(
                "translation.options.repair_profile must be fast or quality",
            ));
        }
    }
    if input.runtime.timeout_seconds <= 0 {
        return Err(AppError::bad_request(
            "runtime.timeout_seconds must be positive",
        ));
    }
    validate_optional_output_filename(
        "render.translated_pdf_name",
        &input.render.translated_pdf_name,
    )?;
    validate_typst_font_family("render.typst_font_family", &input.render.typst_font_family)?;
    validate_allowed_value(
        "render.render_mode",
        &input.render.render_mode,
        RENDER_MODES,
    )?;
    validate_allowed_value("render.engine", &input.render.engine, RENDER_ENGINES)?;
    validate_allowed_value(
        "render.font_unify_mode",
        &input.render.font_unify_mode,
        FONT_UNIFY_MODES,
    )?;
    validate_allowed_value(
        "render.source_cleanup_strategy",
        &input.render.source_cleanup_strategy,
        SOURCE_CLEANUP_STRATEGIES,
    )?;
    if input.render.compile_workers < 0 {
        return Err(AppError::bad_request(
            "render.compile_workers must be greater than or equal to 0",
        ));
    }
    if input.render.pdf_compress_dpi < 0 {
        return Err(AppError::bad_request(
            "render.pdf_compress_dpi must be greater than or equal to 0",
        ));
    }
    validate_positive_finite(
        "render.body_font_size_factor",
        input.render.body_font_size_factor,
    )?;
    validate_positive_finite(
        "render.body_leading_factor",
        input.render.body_leading_factor,
    )?;
    validate_non_negative_finite(
        "render.inner_bbox_shrink_x",
        input.render.inner_bbox_shrink_x,
    )?;
    validate_non_negative_finite(
        "render.inner_bbox_shrink_y",
        input.render.inner_bbox_shrink_y,
    )?;
    validate_non_negative_finite(
        "render.inner_bbox_dense_shrink_x",
        input.render.inner_bbox_dense_shrink_x,
    )?;
    validate_non_negative_finite(
        "render.inner_bbox_dense_shrink_y",
        input.render.inner_bbox_dense_shrink_y,
    )?;
    Ok(())
}

fn validate_typst_font_family(field: &str, value: &str) -> Result<(), AppError> {
    let trimmed = value.trim();
    if trimmed.is_empty() {
        return Ok(());
    }
    if trimmed.chars().count() > 128 {
        return Err(AppError::bad_request(format!(
            "{field} must be at most 128 characters"
        )));
    }
    let valid = trimmed.chars().all(|ch| {
        !ch.is_control()
            && (ch.is_alphanumeric() || matches!(ch, ' ' | '-' | '_' | '.' | ',' | '+'))
    });
    if !valid {
        return Err(AppError::bad_request(format!(
            "{field} contains disallowed characters; only letters, digits, spaces, and - _ . , + are allowed"
        )));
    }
    Ok(())
}

fn validate_optional_output_filename(field: &str, value: &str) -> Result<(), AppError> {
    let trimmed = value.trim();
    if trimmed.is_empty() {
        return Ok(());
    }
    let path = Path::new(trimmed);
    if path.is_absolute()
        || path.components().count() != 1
        || trimmed.contains('/')
        || trimmed.contains('\\')
    {
        return Err(AppError::bad_request(format!(
            "{field} must be a file name, not a path"
        )));
    }
    Ok(())
}

pub fn validate_ocr_provider_request(input: &CreateJobInput) -> Result<(), AppError> {
    validate_client_ocr_options(input)?;
    let provider = input.ocr.provider.trim();
    if provider.is_empty() {
        return Err(AppError::bad_request("provider is required"));
    }
    let provider_kind = require_supported_provider(provider)
        .map_err(|err| AppError::bad_request(err.to_string()))?;
    validate_remote_page_ranges(input, &provider_kind)?;
    validate_provider_token(input, &provider_kind)?;
    if !input.source.source_url.trim().is_empty()
        && !(input.source.source_url.starts_with("http://")
            || input.source.source_url.starts_with("https://"))
    {
        return Err(AppError::bad_request(
            "source_url must start with http:// or https://",
        ));
    }
    if input.runtime.timeout_seconds <= 0 {
        return Err(AppError::bad_request(
            "timeout_seconds must be a positive integer",
        ));
    }
    Ok(())
}

pub fn validate_client_ocr_options(input: &CreateJobInput) -> Result<(), AppError> {
    reject_encrypted_credentials(input)?;
    let owned_keys = crate::ocr_provider::server_owned_ocr_option_keys(&input.ocr.provider);
    let supplied = input
        .ocr
        .options
        .keys()
        .filter(|key| owned_keys.contains(key))
        .collect::<Vec<_>>();
    if !supplied.is_empty() {
        let fields = supplied
            .iter()
            .map(|key| format!("ocr.options.{key}"))
            .collect::<Vec<_>>()
            .join(", ");
        return Err(AppError::bad_request(format!(
            "{fields} are server-managed and cannot be supplied by clients"
        )));
    }
    Ok(())
}

fn validate_remote_page_ranges(
    input: &CreateJobInput,
    provider: &OcrProviderKind,
) -> Result<(), AppError> {
    let ranges = input.ocr.page_ranges.trim();
    if *provider == OcrProviderKind::Paddle
        && !input.source.source_url.trim().is_empty()
        && !ranges.is_empty()
        && !ranges.eq_ignore_ascii_case("all")
    {
        return Err(AppError::bad_request(
            "Paddle 远程链接暂不支持指定页码范围，请上传本地 PDF",
        ));
    }
    Ok(())
}

pub fn validate_provider_submission_limits(
    input: &CreateJobInput,
    upload: &UploadRecord,
    limits: &ProviderLimitsConfig,
    over_999_chunking_enabled: bool,
) -> Result<(), AppError> {
    validate_provider_submission_limits_with_default_base_url(
        input,
        upload,
        limits,
        over_999_chunking_enabled,
        &crate::config::PaddleRuntimeConfig::from_env().default_base_url,
    )
}

pub fn validate_provider_submission_limits_with_default_base_url(
    input: &CreateJobInput,
    upload: &UploadRecord,
    limits: &ProviderLimitsConfig,
    over_999_chunking_enabled: bool,
    default_base_url: &str,
) -> Result<(), AppError> {
    let provider = parse_provider_kind(&input.ocr.provider);
    validate_remote_page_ranges(input, &provider)?;
    let selection = PageSelection::parse(&input.ocr.page_ranges, upload.page_count)
        .map_err(AppError::bad_request)?;
    let pages = selection.effective_page_count();
    let start = input.translation.start_page;
    let end = input.translation.end_page;
    if input.source.source_url.trim().is_empty()
        && (start != 0 || end >= 0)
        && (start < 0
            || start >= i64::from(pages)
            || (end >= 0 && (end < start || end >= i64::from(pages))))
    {
        return Err(AppError::bad_request(format!(
            "ocr.page_ranges 选取了 {pages} 页，translation.start_page/end_page ({start}/{end}) 超出子集范围或顺序错误。子集页码从 0 开始，有效范围为 0..{}",
            pages - 1
        )));
    }

    if provider == OcrProviderKind::Paddle
        && resolve_paddle_submission_policy_for_base_url(
            &input.workflow,
            &input.source.source_url,
            &input.ocr.paddle_api_url,
            default_base_url,
            &input.ocr.options,
        ) == PaddleSubmissionPolicy::BoundedLocalChunks
    {
        let max_pages = if over_999_chunking_enabled {
            0
        } else {
            limits.paddle_max_pages
        };
        return validate_upload_limit(pages, None, "PaddleOCR", 0, max_pages, true);
    }

    // The original file size says nothing about the size of a physical subset.
    let bytes = (!selection.is_subset()).then_some(paddle_upload_bytes(upload.bytes, input.ocr.no_cache));
    validate_single_upload_limits(&provider, pages, bytes, limits)
}

pub(crate) fn validate_single_upload_limits(
    provider: &OcrProviderKind,
    pages: u32,
    bytes: Option<u64>,
    limits: &ProviderLimitsConfig,
) -> Result<(), AppError> {
    match provider {
        OcrProviderKind::Mineru => validate_upload_limit(
            pages,
            bytes,
            "MinerU",
            limits.mineru_max_bytes,
            limits.mineru_max_pages,
            false,
        ),
        OcrProviderKind::Paddle => validate_upload_limit(
            pages,
            bytes,
            "PaddleOCR",
            limits.paddle_max_bytes,
            limits.paddle_max_pages,
            true,
        ),
        OcrProviderKind::Local | OcrProviderKind::Unknown => Ok(()),
    }
}

fn validate_upload_limit(
    effective_pages: u32,
    bytes: Option<u64>,
    provider_name: &str,
    max_bytes: u64,
    max_pages: u32,
    bytes_inclusive: bool,
) -> Result<(), AppError> {
    if let Some(bytes) = bytes.filter(|&size| {
        max_bytes > 0
            && if bytes_inclusive {
                size > max_bytes
            } else {
                size >= max_bytes
            }
    }) {
        let relation = if bytes_inclusive {
            "不超过"
        } else {
            "小于"
        };
        return Err(AppError::bad_request(format!(
            "{provider_name} API 限制：PDF 文件大小必须{relation} {:.0}MB；当前文件为 {:.2}MB",
            max_bytes as f64 / 1024.0 / 1024.0,
            bytes as f64 / 1024.0 / 1024.0
        )));
    }
    if max_pages > 0 && effective_pages > max_pages {
        return Err(AppError::bad_request(format!(
            "{provider_name} API 限制：PDF 页数必须不超过 {max_pages} 页；当前文件为 {effective_pages} 页"
        )));
    }
    Ok(())
}

fn looks_like_url(value: &str) -> bool {
    let value = value.trim().to_ascii_lowercase();
    value.starts_with("http://") || value.starts_with("https://")
}

fn validate_allowed_value(field: &str, value: &str, allowed: &[&str]) -> Result<(), AppError> {
    let normalized = value.trim().to_ascii_lowercase();
    if allowed.iter().any(|candidate| *candidate == normalized) {
        return Ok(());
    }
    Err(AppError::bad_request(format!(
        "{field} must be one of: {}",
        allowed.join(", ")
    )))
}

fn validate_positive_finite(field: &str, value: f64) -> Result<(), AppError> {
    if value.is_finite() && value > 0.0 {
        return Ok(());
    }
    Err(AppError::bad_request(format!(
        "{field} must be a positive finite number"
    )))
}

fn validate_non_negative_finite(field: &str, value: f64) -> Result<(), AppError> {
    if value.is_finite() && value >= 0.0 {
        return Ok(());
    }
    Err(AppError::bad_request(format!(
        "{field} must be a non-negative finite number"
    )))
}

fn validate_provider_token(
    input: &CreateJobInput,
    provider_kind: &OcrProviderKind,
) -> Result<(), AppError> {
    if matches!(provider_kind, OcrProviderKind::Local) {
        return Ok(());
    }
    let token = provider_token(provider_kind, &input.ocr);
    let field_name = provider_token_field_name(provider_kind).unwrap_or("provider_token");
    let display_name = provider_display_name(provider_kind).unwrap_or("Provider");
    if token.is_empty() {
        return Err(AppError::bad_request(format!("{field_name} is required")));
    }
    if looks_like_url(token) {
        return Err(AppError::bad_request(format!(
            "{field_name} looks like a URL, not a {display_name} API key; check whether frontend fields were mixed up",
        )));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::models::domain::{now_iso, DEFAULT_SOURCE_CLEANUP_STRATEGY};

    #[test]
    fn credential_references_are_allowlisted_and_require_nonempty_values() {
        for (provider, env_name) in [
            ("paddle", "RETAIN_PADDLE_API_TOKEN"),
            ("mineru", "RETAIN_MINERU_API_TOKEN"),
        ] {
            let mut input = CreateJobInput::default();
            input.ocr.provider = provider.into();
            input.ocr.credential_ref = format!("env:{env_name}");
            input.translation.credential_ref = "env:RETAIN_TRANSLATION_API_KEY".into();
            assert!(resolve_job_credentials_with(&mut input.clone(), |_| None)
                .unwrap_err()
                .to_string()
                .contains("unset or empty"));
            resolve_job_credentials_with(&mut input, |name| Some(format!(" {name}-secret ")))
                .unwrap();
            assert_eq!(
                provider_token(&require_supported_provider(provider).unwrap(), &input.ocr),
                format!("{env_name}-secret")
            );
            assert_eq!(
                input.translation.api_key,
                "RETAIN_TRANSLATION_API_KEY-secret"
            );
            input.ocr.credential_ref = "env:PATH".into();
            assert!(resolve_job_credentials_with(&mut input, |_| Some("x".into())).is_err());
            input.ocr.credential_ref.clear();
            input.translation.credential_ref = "env:PATH".into();
            assert!(resolve_job_credentials_with(&mut input, |_| Some("x".into())).is_err());
            input.translation.credential_ref = "env:RETAIN_TRANSLATION_API_KEY".into();
            input.translation.api_key.clear();
            assert!(
                resolve_job_credentials_with(&mut input, |_| Some("  ".into()))
                    .unwrap_err()
                    .to_string()
                    .contains("unset or empty")
            );
        }
    }

    #[test]
    fn encrypted_credentials_are_rejected_in_every_field_and_after_env_resolution() {
        for field in [
            "paddle",
            "mineru",
            "translation",
            "credential",
            "token",
            "api_key",
        ] {
            let mut input = CreateJobInput::default();
            match field {
                "paddle" => input.ocr.paddle_token = "safe:v1:cipher".into(),
                "mineru" => input.ocr.mineru_token = "safe:v1:cipher".into(),
                "translation" => input.translation.api_key = "safe:v1:cipher".into(),
                _ => {
                    input
                        .ocr
                        .options
                        .insert(field.into(), "safe:v1:cipher".into());
                }
            }
            assert!(matches!(
                reject_encrypted_credentials(&input),
                Err(AppError::ReasonedBadRequest {
                    reason: "encrypted_credential_rejected",
                    ..
                })
            ));
        }
        let mut input = CreateJobInput::default();
        input.translation.credential_ref = "env:RETAIN_TRANSLATION_API_KEY".into();
        assert!(matches!(
            resolve_job_credentials_with(&mut input, |_| Some("safe:v1:cipher".into())),
            Err(AppError::ReasonedBadRequest { .. })
        ));
    }

    #[test]
    fn all_translation_workflows_require_positive_runtime_timeout() {
        for workflow in [
            crate::models::WorkflowKind::Book,
            crate::models::WorkflowKind::Translate,
            crate::models::WorkflowKind::Render,
        ] {
            let mut input = CreateJobInput {
                workflow,
                ..Default::default()
            };
            input.render.source_cleanup_strategy = "typst_fill".into();
            for timeout in [0, -1] {
                input.runtime.timeout_seconds = timeout;
                assert!(validate_render_options(&input)
                    .unwrap_err()
                    .to_string()
                    .contains("runtime.timeout_seconds"));
            }
            input.runtime.timeout_seconds = 1;
            assert!(validate_render_options(&input).is_ok());
        }
    }

    #[test]
    fn server_only_ocr_options_are_rejected_but_public_options_are_allowed() {
        for key in ["command", "raw_provider", "paddle_chunk_policy"] {
            let mut input = CreateJobInput::default();
            input
                .ocr
                .options
                .insert(key.to_string(), serde_json::json!("client"));
            let error = validate_client_ocr_options(&input).expect_err("server option rejected");
            assert!(error.to_string().contains(&format!("ocr.options.{key}")));
        }
        let mut input = CreateJobInput::default();
        input.ocr.options.insert(
            "paddle_model".to_string(),
            serde_json::json!("PaddleOCR-VL-1.6"),
        );
        assert!(validate_client_ocr_options(&input).is_ok());
    }

    fn default_limits() -> ProviderLimitsConfig {
        ProviderLimitsConfig::from_env()
    }

    fn paddle_input() -> CreateJobInput {
        let mut input = CreateJobInput::default();
        input.ocr.provider = "paddle".to_string();
        input
    }

    fn local_input() -> CreateJobInput {
        let mut input = CreateJobInput::default();
        input.ocr.provider = "local".to_string();
        input
    }

    fn upload_with_pages(page_count: u32) -> UploadRecord {
        UploadRecord {
            upload_id: "upload-test".to_string(),
            filename: "paper.pdf".to_string(),
            stored_path: "/tmp/paper.pdf".to_string(),
            bytes: 1,
            page_count,
            uploaded_at: now_iso(),
            developer_mode: false,
            content_hash: String::new(),
        }
    }

    fn upload_with_size(page_count: u32, bytes: u64) -> UploadRecord {
        UploadRecord {
            bytes,
            ..upload_with_pages(page_count)
        }
    }

    fn fixed_provider_limits() -> ProviderLimitsConfig {
        ProviderLimitsConfig {
            mineru_max_bytes: 200 * 1024 * 1024,
            mineru_max_pages: 600,
            paddle_max_bytes: 100 * 1024 * 1024,
            paddle_max_pages: 999,
        }
    }

    #[test]
    fn paddle_upload_limit_allows_533_pages() {
        assert!(validate_provider_submission_limits(
            &paddle_input(),
            &upload_with_pages(533),
            &default_limits(),
            false,
        )
        .is_ok());
    }

    #[test]
    fn paddle_upload_limit_rejects_pages_above_999() {
        let err = validate_provider_submission_limits(
            &paddle_input(),
            &upload_with_pages(1000),
            &default_limits(),
            false,
        )
        .expect_err("1000 pages should exceed Paddle limit");
        assert!(err.to_string().contains("不超过 999 页"));
    }

    #[test]
    fn paddle_chunk_eligible_book_upload_bypasses_whole_file_limit() {
        let input = paddle_input();
        assert!(validate_provider_submission_limits(
            &input,
            &upload_with_size(250, 300 * 1024 * 1024),
            &fixed_provider_limits(),
            true,
        )
        .is_ok());
    }

    #[test]
    fn paddle_uploaded_translate_workflow_uses_chunked_file_size_exemption() {
        let mut input = paddle_input();
        input.workflow = crate::models::domain::WorkflowKind::Translate;
        assert!(validate_provider_submission_limits(
            &input,
            &upload_with_size(250, 300 * 1024 * 1024),
            &fixed_provider_limits(),
            true,
        )
        .is_ok());
    }

    #[test]
    fn paddle_size_exemption_covers_ocr_and_ranges_but_excludes_single_uploads() {
        let large = upload_with_size(25, 300 * 1024 * 1024);
        let limits = fixed_provider_limits();

        let mut ocr_only = paddle_input();
        ocr_only.workflow = crate::models::domain::WorkflowKind::Ocr;
        assert!(validate_provider_submission_limits(&ocr_only, &large, &limits, false).is_ok());

        let mut selected_pages = paddle_input();
        selected_pages.ocr.page_ranges = "2-10".to_string();
        assert!(
            validate_provider_submission_limits(&selected_pages, &large, &limits, true).is_ok()
        );

        let mut self_hosted = paddle_input();
        self_hosted.ocr.paddle_api_url = "http://paddle.internal".to_string();
        assert!(validate_provider_submission_limits(&self_hosted, &large, &limits, true).is_err());

        let mut official_cli = paddle_input();
        official_cli.ocr.options.insert(
            "transport".to_string(),
            serde_json::Value::String("official_cli".to_string()),
        );
        assert!(validate_provider_submission_limits(&official_cli, &large, &limits, true).is_err());

        let mut remote_url = paddle_input();
        remote_url.source.source_url = "https://example.com/book.pdf".to_string();
        assert!(validate_provider_submission_limits(&remote_url, &large, &limits, true).is_err());
    }

    #[test]
    fn paddle_chunk_eligible_book_obeys_page_limit_with_flag_off() {
        let input = paddle_input();
        let err = validate_provider_submission_limits(
            &input,
            &upload_with_size(1000, 10 * 1024 * 1024),
            &fixed_provider_limits(),
            false,
        )
        .expect_err("Paddle page limit remains in force");
        assert!(err.to_string().contains("不超过 999 页"));
    }

    #[test]
    fn local_provider_does_not_require_remote_provider_token() {
        assert!(validate_ocr_provider_request(&local_input()).is_ok());
    }

    #[test]
    fn local_provider_does_not_apply_remote_upload_limits() {
        assert!(validate_provider_submission_limits(
            &local_input(),
            &upload_with_pages(5000),
            &default_limits(),
            false,
        )
        .is_ok());
    }

    #[test]
    fn render_options_accept_current_defaults() {
        let input = CreateJobInput::default();
        assert_eq!(
            input.render.source_cleanup_strategy,
            DEFAULT_SOURCE_CLEANUP_STRATEGY
        );
        assert!(SOURCE_CLEANUP_STRATEGIES.contains(&DEFAULT_SOURCE_CLEANUP_STRATEGY));
        assert!(validate_render_options(&input).is_ok());
    }

    #[test]
    fn promoted_options_accept_supported_values_and_reject_invalid_values() {
        let mut input = CreateJobInput::default();
        for (toc, weight, profile) in [("reflow", 300, "fast"), ("replace", 400, "quality")] {
            input.render.toc_mode = Some(toc.into());
            input.render.symbol_replace = Some(false);
            input.render.rpr_font_weight = Some(weight);
            input
                .translation
                .options
                .insert("repair_profile".into(), serde_json::json!(profile));
            assert!(validate_render_options(&input).is_ok());
        }
        for patch in [
            serde_json::json!({"render": {"toc_mode": "unknown"}}),
            serde_json::json!({"render": {"rpr_font_weight": 350}}),
            serde_json::json!({"translation": {"options": {"repair_profile": "unknown"}}}),
            serde_json::json!({"translation": {"options": {"repair_profile": false}}}),
        ] {
            let invalid: CreateJobInput = serde_json::from_value(patch).unwrap();
            assert!(validate_render_options(&invalid).is_err());
        }
    }

    #[test]
    fn render_engine_accepts_default_and_legacy_aliases() {
        for engine in ["", "typst", "rpr_fit", "rpr"] {
            let mut input = CreateJobInput::default();
            input.render.engine = engine.to_string();
            assert!(validate_render_options(&input).is_ok(), "engine={engine}");
        }
    }

    #[test]
    fn render_engine_rejects_unknown_values() {
        let mut input = CreateJobInput::default();
        input.render.engine = "other".to_string();
        let error = validate_render_options(&input).expect_err("unknown engine should fail");
        assert!(error.to_string().contains("render.engine must be one of"));
    }

    #[test]
    fn render_options_accept_pikepdf_text_strip_cleanup_strategy() {
        let mut input = CreateJobInput::default();
        input.render.source_cleanup_strategy = "pikepdf_text_strip".to_string();
        assert!(validate_render_options(&input).is_ok());
    }

    #[test]
    fn render_options_reject_unknown_cleanup_strategy() {
        let mut input = CreateJobInput::default();
        input.render.source_cleanup_strategy = "delete_everything".to_string();
        let err = validate_render_options(&input).expect_err("unknown strategy should fail");
        assert!(err
            .to_string()
            .contains("render.source_cleanup_strategy must be one of"));
    }

    #[test]
    fn render_options_reject_negative_compress_dpi() {
        let mut input = CreateJobInput::default();
        input.render.pdf_compress_dpi = -1;
        let err = validate_render_options(&input).expect_err("negative dpi should fail");
        assert!(err
            .to_string()
            .contains("render.pdf_compress_dpi must be greater than or equal to 0"));
    }

    #[test]
    fn render_options_reject_translated_pdf_name_path_escape() {
        let mut input = CreateJobInput::default();
        input.render.translated_pdf_name = "../outside.pdf".to_string();
        let err = validate_render_options(&input).expect_err("path output should fail");
        assert!(err
            .to_string()
            .contains("render.translated_pdf_name must be a file name"));
    }

    #[test]
    fn translation_credentials_accept_custom_model_url_and_parameters() {
        let mut input = CreateJobInput::default();
        input.translation.model = "gpt-4o".to_string();
        input.translation.api_key = "sk-test-key".to_string();
        input.translation.url = "https://custom-gateway.com/v1/chat/completions".to_string();
        input.translation.temperature = Some(0.7);
        input.translation.top_p = Some(0.9);
        input.translation.timeout_seconds = Some(180);
        input.translation.max_retries = Some(3);
        assert!(validate_translation_credentials(&input).is_ok());
    }

    #[test]
    fn translation_credentials_reject_invalid_temperature_or_top_p() {
        let mut input = CreateJobInput::default();
        input.translation.model = "deepseek-chat".to_string();
        input.translation.api_key = "sk-test-key".to_string();
        input.translation.base_url = "https://api.deepseek.com/v1".to_string();

        input.translation.temperature = Some(2.5);
        let err =
            validate_translation_credentials(&input).expect_err("temperature > 2 should fail");
        assert!(err
            .to_string()
            .contains("temperature must be between 0.0 and 2.0"));

        input.translation.temperature = Some(0.2);
        input.translation.top_p = Some(1.5);
        let err_top_p =
            validate_translation_credentials(&input).expect_err("top_p > 1.0 should fail");
        assert!(err_top_p
            .to_string()
            .contains("top_p must be between 0.0 and 1.0"));
    }

    #[test]
    fn paddle_official_default_url_keeps_chunked_upload_exemption() {
        let large = upload_with_size(250, 300 * 1024 * 1024);
        let limits = fixed_provider_limits();

        for url in [
            "",
            "   ",
            "https://paddleocr.aistudio-app.com",
            "https://paddleocr.aistudio-app.com/",
            "  https://PADDLEOCR.AISTUDIO-APP.COM///  ",
        ] {
            let mut input = paddle_input();
            input.ocr.paddle_api_url = url.to_string();
            assert!(
                validate_provider_submission_limits(&input, &large, &limits, true).is_ok(),
                "expected official default URL to keep chunk exemption: {url:?}"
            );
        }

        for custom_url in [
            "http://paddle.internal",
            "https://paddleocr.aistudio-app.com/custom",
            "https://paddleocr.aistudio-app.com.proxy.example",
        ] {
            let mut input = paddle_input();
            input.ocr.paddle_api_url = custom_url.to_string();
            assert!(
                validate_provider_submission_limits(&input, &large, &limits, true).is_err(),
                "expected custom URL to enforce single-request upload limit: {custom_url:?}"
            );
        }
    }

    #[test]
    fn reasoning_effort_whitelist_accepts_allowed_and_rejects_invalid_values() {
        let base_input = || {
            let mut input = CreateJobInput::default();
            input.translation.model = "deepseek-flash".to_string();
            input.translation.api_key = "sk-test-key".to_string();
            input.translation.base_url = "https://api.deepseek.com/v1".to_string();
            input
        };

        for allowed in [
            None,
            Some(""),
            Some("   "),
            Some("auto"),
            Some("disabled"),
            Some("none"),
            Some("low"),
            Some("medium"),
            Some("high"),
            Some(" HIGH "),
            Some("Auto"),
            Some("Disabled"),
        ] {
            let mut input = base_input();
            input.translation.reasoning_effort = allowed.map(str::to_string);
            assert!(
                validate_translation_credentials(&input).is_ok(),
                "reasoning_effort={allowed:?}"
            );
        }

        for invalid in ["off", "ultra", "max", "minimal", "true"] {
            let mut input = base_input();
            input.translation.reasoning_effort = Some(invalid.to_string());
            let err = validate_translation_credentials(&input)
                .expect_err("invalid reasoning_effort should fail");
            assert!(
                err.to_string().contains("translation.reasoning_effort"),
                "unexpected error for {invalid}: {err}"
            );
        }
    }

    #[test]
    fn typst_font_family_allowlist_accepts_safe_names_and_rejects_control_or_quotes() {
        for allowed in [
            "",
            "   ",
            "Noto Serif CJK SC",
            "Source Han Sans CN, Arial, Times New Roman",
            "LXGW WenKai Mono_v1.2+Regular-Bold",
        ] {
            let mut input = CreateJobInput::default();
            input.render.typst_font_family = allowed.to_string();
            assert!(
                validate_render_options(&input).is_ok(),
                "typst_font_family={allowed:?} should be allowed"
            );
        }

        for disallowed in [
            "\"Noto Serif\"",
            "'Noto Serif'",
            "Font\n#panic()",
            "Font\x00Name",
            "Font; #import",
            "Font\\Escape",
            "Font(1)",
        ] {
            let mut input = CreateJobInput::default();
            input.render.typst_font_family = disallowed.to_string();
            let err = validate_render_options(&input)
                .expect_err("disallowed typst_font_family must fail");
            assert!(
                err.to_string().contains("render.typst_font_family"),
                "unexpected error for {disallowed:?}: {err}"
            );
        }
    }

    #[test]
    fn paddle_long_document_admission_uses_flag_and_effective_pages() {
        use crate::models::domain::WorkflowKind;
        for workflow in [
            WorkflowKind::Ocr,
            WorkflowKind::Translate,
            WorkflowKind::Book,
        ] {
            let mut input = paddle_input();
            input.workflow = workflow;
            let mut limits = fixed_provider_limits();
            for pages in [998, 999, 1000, 1169] {
                let upload = upload_with_pages(pages);
                assert_eq!(
                    validate_provider_submission_limits(&input, &upload, &limits, false).is_ok(),
                    pages <= 999
                );
                assert!(
                    validate_provider_submission_limits(&input, &upload, &limits, true).is_ok()
                );
            }
            let upload = upload_with_pages(1169);
            input.ocr.page_ranges = "1-1050".into();
            assert!(validate_provider_submission_limits(&input, &upload, &limits, false).is_err());
            assert!(validate_provider_submission_limits(&input, &upload, &limits, true).is_ok());
            input.ocr.page_ranges = "1000-1169".into();
            assert!(validate_provider_submission_limits(&input, &upload, &limits, false).is_ok());
            limits.paddle_max_pages = 8;
            assert!(validate_provider_submission_limits(&input, &upload, &limits, false).is_err());
            assert!(validate_provider_submission_limits(&input, &upload, &limits, true).is_ok());
            input.ocr.paddle_api_url = "https://custom.invalid".into();
            assert!(validate_provider_submission_limits(&input, &upload, &limits, true).is_err());
        }
    }

    #[test]
    fn paddle_long_document_zero_limit_is_unlimited() {
        let mut limits = fixed_provider_limits();
        limits.paddle_max_pages = 0;
        assert!(validate_provider_submission_limits(
            &paddle_input(),
            &upload_with_pages(1169),
            &limits,
            false
        )
        .is_ok());
    }

    #[test]
    fn paddle_long_document_dual_ranges_use_subset_coordinates() {
        let mut input = paddle_input();
        input.ocr.page_ranges = "501-1000".into();
        let upload = upload_with_pages(1169);
        let limits = fixed_provider_limits();
        for (start, end) in [
            (501, 1000),
            (0, 500),
            (500, -1),
            (-1, 10),
            (19, 10),
            (i64::MAX, -1),
        ] {
            input.translation.start_page = start;
            input.translation.end_page = end;
            let err =
                validate_provider_submission_limits(&input, &upload, &limits, true).unwrap_err();
            assert!(err.to_string().contains("0..499"), "{err}");
        }
        input.translation.start_page = 10;
        input.translation.end_page = 19;
        assert!(validate_provider_submission_limits(&input, &upload, &limits, false).is_ok());
        for full in ["", " ALL ", "1-1169"] {
            input.ocr.page_ranges = full.into();
            input.translation.end_page = 1168;
            assert!(validate_provider_submission_limits(&input, &upload, &limits, true).is_ok());
        }
    }

    #[test]
    fn single_upload_byte_limits_and_subset_deferral_preserve_provider_boundaries() {
        let limits = fixed_provider_limits();
        for (provider, max, inclusive) in [
            ("mineru", limits.mineru_max_bytes, false),
            ("paddle", limits.paddle_max_bytes, true),
        ] {
            let mut input = paddle_input();
            input.ocr.provider = provider.into();
            input.ocr.options.insert(
                "paddle_chunk_policy".into(),
                serde_json::json!("single_upload"),
            );
            for bytes in [max - 1, max, max + 1] {
                let upload = upload_with_size(500, bytes);
                assert_eq!(
                    validate_provider_submission_limits(&input, &upload, &limits, true).is_ok(),
                    bytes < max || (inclusive && bytes == max)
                );
            }
            input.ocr.page_ranges = "499-500".into();
            assert!(validate_provider_submission_limits(
                &input,
                &upload_with_size(1169, max + 1),
                &limits,
                false
            )
            .is_ok());
            input.ocr.page_ranges = "all".into();
            assert!(validate_provider_submission_limits(
                &input,
                &upload_with_size(1169, max + 1),
                &limits,
                true
            )
            .is_err());
        }
    }

    #[test]
    fn remote_paddle_rejects_selected_pages_in_both_validation_entrypoints() {
        let mut input = paddle_input();
        input.ocr.paddle_token = "token".into();
        input.source.source_url = "https://example.org/input.pdf".into();
        for range in ["1", "1-5", "1-1169", "malformed"] {
            input.ocr.page_ranges = range.into();
            for err in [
                validate_ocr_provider_request(&input).unwrap_err(),
                validate_provider_submission_limits(
                    &input,
                    &upload_with_pages(1169),
                    &fixed_provider_limits(),
                    true,
                )
                .unwrap_err(),
            ] {
                assert!(err
                    .to_string()
                    .contains("Paddle 远程链接暂不支持指定页码范围，请上传本地 PDF"));
            }
        }
        for range in ["", " aLL "] {
            input.ocr.page_ranges = range.into();
            assert!(validate_ocr_provider_request(&input).is_ok());
            assert!(validate_provider_submission_limits(
                &input,
                &upload_with_pages(999),
                &fixed_provider_limits(),
                true
            )
            .is_ok());
        }
    }
}
