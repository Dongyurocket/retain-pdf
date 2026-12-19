use serde::Serialize;
use serde_json::Value;
use std::collections::BTreeMap;

use super::common::WorkflowKind;
use super::input::{
    GlossaryEntryInput, RenderInput, ResolvedJobSpec, ResolvedSourceSpec, RuntimeInput,
};
use super::redaction::{redact_json_value, sensitive_values};

/// Credentials are delivered to workers via env/`credential_ref`; public
/// payloads must never expose option-sourced provider secrets.
const OCR_OPTION_SECRET_KEYS: &[&str] = &["credential", "token", "api_key"];

#[derive(Debug, Serialize, Clone)]
pub struct PublicResolvedJobSpec {
    pub workflow: WorkflowKind,
    pub job_id: String,
    pub source: ResolvedSourceSpec,
    pub ocr_defaults_version: u32,
    pub ocr: PublicOcrInput,
    pub translation: PublicTranslationInput,
    pub render: RenderInput,
    pub runtime: RuntimeInput,
}

#[derive(Debug, Serialize, Clone)]
pub struct PublicOcrInput {
    pub provider: String,
    pub mineru_token: String,
    pub mineru_token_configured: bool,
    pub model_version: String,
    pub paddle_token: String,
    pub paddle_token_configured: bool,
    pub credential_ref: String,
    pub paddle_api_url: String,
    pub paddle_model: String,
    pub is_ocr: bool,
    pub disable_formula: bool,
    pub disable_table: bool,
    pub language: String,
    pub page_ranges: String,
    pub data_id: String,
    pub no_cache: bool,
    pub cache_tolerance: i64,
    pub extra_formats: String,
    pub poll_interval: i64,
    pub poll_timeout: i64,
    pub options: BTreeMap<String, Value>,
}

#[derive(Debug, Serialize, Clone)]
pub struct PublicTranslationInput {
    pub mode: String,
    pub math_mode: String,
    pub skip_title_translation: bool,
    pub classify_batch_size: i64,
    pub rule_profile_name: String,
    pub custom_rules_text: String,
    pub glossary_id: String,
    pub glossary_name: String,
    pub glossary_resource_entry_count: i64,
    pub glossary_inline_entry_count: i64,
    pub glossary_overridden_entry_count: i64,
    pub glossary_entries: Vec<GlossaryEntryInput>,
    pub context_mode: String,
    pub glossary_mode: String,
    pub memory_mode: String,
    pub api_key: String,
    pub api_key_configured: bool,
    pub model: String,
    pub base_url: String,
    pub url: String,
    pub temperature: Option<f64>,
    pub top_p: Option<f64>,
    pub timeout_seconds: Option<i64>,
    pub max_retries: Option<i64>,
    pub reasoning_effort: Option<String>,
    pub options: std::collections::BTreeMap<String, serde_json::Value>,
    pub start_page: i64,
    pub end_page: i64,
    pub batch_size: i64,
    pub workers: i64,
}

pub fn public_request_payload(spec: &ResolvedJobSpec) -> PublicResolvedJobSpec {
    let secrets = sensitive_values(spec);
    let credential_ref = spec.ocr.credential_ref.trim().to_string();
    let provider_kind = crate::ocr_provider::parse_provider_kind(&spec.ocr.provider);
    let paddle_configured = !spec.ocr.paddle_token.trim().is_empty()
        || (provider_kind == super::ocr::OcrProviderKind::Paddle && !credential_ref.is_empty());
    let mineru_configured = !spec.ocr.mineru_token.trim().is_empty()
        || (provider_kind == super::ocr::OcrProviderKind::Mineru && !credential_ref.is_empty());
    PublicResolvedJobSpec {
        workflow: spec.workflow.clone(),
        job_id: spec.job_id.clone(),
        source: spec.source.clone(),
        ocr_defaults_version: spec.ocr_defaults_version,
        ocr: PublicOcrInput {
            provider: spec.ocr.provider.clone(),
            mineru_token: String::new(),
            mineru_token_configured: mineru_configured,
            model_version: spec.ocr.model_version.clone(),
            paddle_token: String::new(),
            paddle_token_configured: paddle_configured,
            credential_ref,
            paddle_api_url: spec.ocr.paddle_api_url.clone(),
            paddle_model: spec.ocr.paddle_model.clone(),
            is_ocr: spec.ocr.is_ocr,
            disable_formula: spec.ocr.disable_formula,
            disable_table: spec.ocr.disable_table,
            language: spec.ocr.language.clone(),
            page_ranges: if spec.original_page_ranges.is_empty() {
                spec.ocr.page_ranges.clone()
            } else {
                spec.original_page_ranges.clone()
            },
            data_id: spec.ocr.data_id.clone(),
            no_cache: spec.ocr.no_cache,
            cache_tolerance: spec.ocr.cache_tolerance,
            extra_formats: spec.ocr.extra_formats.clone(),
            poll_interval: spec.ocr.poll_interval,
            poll_timeout: spec.ocr.poll_timeout,
            options: public_ocr_options(&spec.ocr.options, &secrets),
        },
        translation: PublicTranslationInput {
            mode: spec.translation.mode.clone(),
            math_mode: spec.translation.math_mode.clone(),
            skip_title_translation: spec.translation.skip_title_translation,
            classify_batch_size: spec.translation.classify_batch_size,
            rule_profile_name: spec.translation.rule_profile_name.clone(),
            custom_rules_text: spec.translation.custom_rules_text.clone(),
            glossary_id: spec.translation.glossary_id.clone(),
            glossary_name: spec.translation.glossary_name.clone(),
            glossary_resource_entry_count: spec.translation.glossary_resource_entry_count,
            glossary_inline_entry_count: spec.translation.glossary_inline_entry_count,
            glossary_overridden_entry_count: spec.translation.glossary_overridden_entry_count,
            glossary_entries: spec.translation.glossary_entries.clone(),
            context_mode: spec.translation.context_mode.clone(),
            glossary_mode: spec.translation.glossary_mode.clone(),
            memory_mode: spec.translation.memory_mode.clone(),
            api_key: String::new(),
            api_key_configured: !spec.translation.api_key.trim().is_empty(),
            model: spec.translation.model.clone(),
            base_url: spec.translation.base_url.clone(),
            url: spec.translation.url.clone(),
            temperature: spec.translation.temperature,
            top_p: spec.translation.top_p,
            timeout_seconds: spec.translation.timeout_seconds,
            max_retries: spec.translation.max_retries,
            reasoning_effort: spec.translation.reasoning_effort.clone(),
            options: public_options(&spec.translation.options, &secrets),
            start_page: spec.translation.start_page,
            end_page: spec.translation.end_page,
            batch_size: spec.translation.batch_size,
            workers: spec.translation.workers,
        },
        render: spec.render.clone(),
        runtime: spec.runtime.clone(),
    }
}

fn public_ocr_options(
    options: &BTreeMap<String, Value>,
    secrets: &[String],
) -> BTreeMap<String, Value> {
    options
        .iter()
        .filter(|(key, _)| !OCR_OPTION_SECRET_KEYS.contains(&key.as_str()))
        .map(|(key, value)| (key.clone(), redact_json_value(value, secrets)))
        .collect()
}

fn public_options(
    options: &BTreeMap<String, Value>,
    secrets: &[String],
) -> BTreeMap<String, Value> {
    options
        .iter()
        .map(|(key, value)| (key.clone(), redact_json_value(value, secrets)))
        .collect()
}
