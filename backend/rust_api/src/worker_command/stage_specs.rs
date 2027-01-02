use std::fs;
use std::path::{Path, PathBuf};

use anyhow::{Context, Result};
use serde_json::json;

use crate::models::api::{is_sensitive_option_key, sensitive_values, strip_sensitive_option_keys};
use crate::models::domain::ResolvedJobSpec;
use crate::ocr_provider::provider_public_definitions;
use crate::ocr_provider::{
    configured_provider_credential_env, is_configured_command_provider, provider_model_version,
    require_supported_provider,
};
use crate::ocr_provider::{provider_token, provider_token_env_name};
use crate::storage_paths::JobPaths;

const NORMALIZE_STAGE_SCHEMA_VERSION: &str = "normalize.stage.v1";
const TRANSLATE_STAGE_SCHEMA_VERSION: &str = "translate.stage.v1";
const RENDER_STAGE_SCHEMA_VERSION: &str = "render.stage.v1";
const PROVIDER_STAGE_SCHEMA_VERSION: &str = "provider.stage.v1";
const DOMAIN_PREWARM_STAGE_SCHEMA_VERSION: &str = "domain-prewarm.stage.v1";
pub(crate) const TRANSLATION_API_KEY_ENV_NAME: &str = "RETAIN_TRANSLATION_API_KEY";

/// Keys under `ocr.options` that hold configured-provider credentials. They are
/// delivered to workers through the environment/`credential_ref`, never through
/// the on-disk stage spec.
const OCR_OPTION_SECRET_KEYS: &[&str] = &["credential", "token", "api_key"];

fn normalize_stage_spec_path(job_paths: &JobPaths) -> PathBuf {
    job_paths.specs_dir.join("normalize.spec.json")
}

fn translate_stage_spec_path(job_paths: &JobPaths) -> PathBuf {
    job_paths.specs_dir.join("translate.spec.json")
}

fn render_stage_spec_path(job_paths: &JobPaths) -> PathBuf {
    job_paths.specs_dir.join("render.spec.json")
}

fn provider_stage_spec_path(job_paths: &JobPaths) -> PathBuf {
    job_paths.specs_dir.join("provider.spec.json")
}

fn domain_prewarm_stage_spec_path(job_paths: &JobPaths) -> PathBuf {
    job_paths.specs_dir.join("domain-prewarm.spec.json")
}

fn translation_credential_ref(request: &ResolvedJobSpec) -> String {
    if request.translation.api_key.trim().is_empty() {
        String::new()
    } else {
        format!("env:{TRANSLATION_API_KEY_ENV_NAME}")
    }
}

fn ensure_specs_dir(job_paths: &JobPaths) -> Result<()> {
    fs::create_dir_all(&job_paths.specs_dir)
        .with_context(|| format!("create specs dir: {}", job_paths.specs_dir.display()))
}

pub(crate) fn write_normalize_stage_spec(
    request: &ResolvedJobSpec,
    job_paths: &JobPaths,
    source_json_path: &Path,
    source_pdf_path: &Path,
    provider_result_json_path: &Path,
    provider_zip_path: &Path,
    provider_raw_dir: &Path,
) -> Result<PathBuf> {
    ensure_specs_dir(job_paths)?;
    let spec_path = normalize_stage_spec_path(job_paths);
    let provider_kind = require_supported_provider(&request.ocr.provider)
        .context("resolve OCR provider for normalize stage spec")?;
    let provider_version = provider_model_version(&provider_kind, &request.ocr).to_string();
    let payload = json!({
        "schema_version": NORMALIZE_STAGE_SCHEMA_VERSION,
        "stage": "normalize",
        "job": {
            "job_id": request.job_id,
            "job_root": job_paths.root,
            "workflow": request.workflow,
        },
        "inputs": {
            "provider": request.ocr.provider,
            "source_json": source_json_path,
            "source_pdf": source_pdf_path,
            "provider_version": provider_version,
            "provider_result_json": provider_result_json_path,
            "provider_zip": provider_zip_path,
            "provider_raw_dir": provider_raw_dir,
        },
        "params": {},
    });
    let content = serde_json::to_string_pretty(&payload)?;
    fs::write(&spec_path, content)
        .with_context(|| format!("write normalize stage spec: {}", spec_path.display()))?;
    Ok(spec_path)
}

pub(crate) fn write_translate_stage_spec(
    request: &ResolvedJobSpec,
    job_paths: &JobPaths,
    source_json_path: &Path,
    source_pdf_path: &Path,
    layout_json_path: Option<&Path>,
) -> Result<PathBuf> {
    ensure_specs_dir(job_paths)?;
    let spec_path = translate_stage_spec_path(job_paths);
    let secrets = sensitive_values(request);
    let mut translation_options =
        strip_sensitive_option_keys(&request.translation.options, &secrets);
    if request.ocr.no_cache {
        translation_options.insert("bypass_cache".to_string(), serde_json::Value::Bool(true));
    }
    let credential_ref = translation_credential_ref(request);
    let payload = json!({
        "schema_version": TRANSLATE_STAGE_SCHEMA_VERSION,
        "stage": "translate",
        "job": {
            "job_id": request.job_id,
            "job_root": job_paths.root,
            "workflow": request.workflow,
        },
        "inputs": {
            "source_json": source_json_path,
            "source_pdf": source_pdf_path,
            "layout_json": layout_json_path,
        },
        "params": {
            "start_page": request.translation.start_page,
            "end_page": request.translation.end_page,
            "batch_size": request.translation.batch_size,
            "workers": request.resolved_workers(),
            "mode": request.translation.mode,
            "math_mode": request.translation.math_mode,
            "skip_title_translation": request.translation.skip_title_translation,
            "classify_batch_size": request.translation.classify_batch_size,
            "rule_profile_name": request.translation.rule_profile_name,
            "custom_rules_text": request.translation.custom_rules_text,
            "glossary_id": request.translation.glossary_id,
            "glossary_name": request.translation.glossary_name,
            "glossary_resource_entry_count": request.translation.glossary_resource_entry_count,
            "glossary_inline_entry_count": request.translation.glossary_inline_entry_count,
            "glossary_overridden_entry_count": request.translation.glossary_overridden_entry_count,
            "glossary_entries": request.translation.glossary_entries,
            "context_mode": request.translation.context_mode,
            "glossary_mode": request.translation.glossary_mode,
            "memory_mode": request.translation.memory_mode,
            "model": request.translation.model,
            "base_url": request.translation.base_url,
            "url": request.translation.url,
            "temperature": request.translation.temperature,
            "top_p": request.translation.top_p,
            "timeout_seconds": request.translation.timeout_seconds,
            "max_retries": request.translation.max_retries,
            "reasoning_effort": request.translation.reasoning_effort,
            "options": translation_options,
            "credential_ref": credential_ref,
            "render_prewarm_output_pdf_path": job_paths.rendered_dir.join(
                if request.render.translated_pdf_name.trim().is_empty() {
                    format!("{}-translated.pdf", source_pdf_path.file_stem().and_then(|value| value.to_str()).unwrap_or("translated"))
                } else {
                    request.render.translated_pdf_name.clone()
                }
            ),
            "render_prewarm_mode": request.render.render_mode,
            "render_prewarm_pdf_compress_dpi": request.render.pdf_compress_dpi,
            "render_prewarm_source_cleanup_strategy": request.render.source_cleanup_strategy,
            "toc_mode": request.render.toc_mode,
            "symbol_replace": request.render.symbol_replace,
            "rpr_font_weight": request.render.rpr_font_weight,
        },
    });
    let content = serde_json::to_string_pretty(&payload)?;
    fs::write(&spec_path, content)
        .with_context(|| format!("write translate stage spec: {}", spec_path.display()))?;
    Ok(spec_path)
}

pub(crate) fn write_domain_prewarm_stage_spec(
    request: &ResolvedJobSpec,
    job_paths: &JobPaths,
    source_pdf_path: &Path,
) -> Result<PathBuf> {
    ensure_specs_dir(job_paths)?;
    let spec_path = domain_prewarm_stage_spec_path(job_paths);
    let credential_ref = translation_credential_ref(request);
    let force_full_reprocess = request
        .translation
        .options
        .get("bypass_cache")
        .and_then(serde_json::Value::as_bool)
        .unwrap_or(false);
    let payload = json!({
        "schema_version": DOMAIN_PREWARM_STAGE_SCHEMA_VERSION,
        "stage": "domain_prewarm",
        "job": {
            "job_id": request.job_id,
            "job_root": job_paths.root,
            "workflow": request.workflow,
        },
        "inputs": {
            "source_pdf": source_pdf_path,
        },
        "params": {
            "mode": request.translation.mode,
            "model": request.translation.model,
            "base_url": request.translation.base_url,
            "url": request.translation.url,
            "credential_ref": credential_ref,
            "no_cache": request.ocr.no_cache,
            "force_full_reprocess": force_full_reprocess,
        },
    });
    let content = serde_json::to_string_pretty(&payload)?;
    fs::write(&spec_path, content)
        .with_context(|| format!("write domain prewarm stage spec: {}", spec_path.display()))?;
    Ok(spec_path)
}

pub(crate) fn write_render_stage_spec(
    request: &ResolvedJobSpec,
    job_paths: &JobPaths,
    source_pdf_path: &Path,
    translations_dir: &Path,
) -> Result<PathBuf> {
    ensure_specs_dir(job_paths)?;
    let spec_path = render_stage_spec_path(job_paths);
    let credential_ref = translation_credential_ref(request);
    let payload = json!({
        "schema_version": RENDER_STAGE_SCHEMA_VERSION,
        "stage": "render",
        "job": {
            "job_id": request.job_id,
            "job_root": job_paths.root,
            "workflow": request.workflow,
        },
        "inputs": {
            "source_pdf": source_pdf_path,
            "translations_dir": translations_dir,
            "translation_manifest": translations_dir.join("translation-manifest.json"),
        },
        "params": {
            "start_page": request.translation.start_page,
            "end_page": request.translation.end_page,
            "render_mode": request.render.render_mode,
            "engine": request.render.normalized_engine(),
            "compile_workers": request.render.compile_workers,
            "typst_font_family": request.render.typst_font_family,
            "pdf_compress_dpi": request.render.pdf_compress_dpi,
            "translated_pdf_name": request.render.translated_pdf_name,
            "body_font_size_factor": request.render.body_font_size_factor,
            "body_leading_factor": request.render.body_leading_factor,
            "inner_bbox_shrink_x": request.render.inner_bbox_shrink_x,
            "inner_bbox_shrink_y": request.render.inner_bbox_shrink_y,
            "inner_bbox_dense_shrink_x": request.render.inner_bbox_dense_shrink_x,
            "inner_bbox_dense_shrink_y": request.render.inner_bbox_dense_shrink_y,
            "font_unify_mode": request.render.font_unify_mode,
            "source_cleanup_strategy": request.render.source_cleanup_strategy,
            "toc_mode": request.render.toc_mode,
            "symbol_replace": request.render.symbol_replace,
            "rpr_font_weight": request.render.rpr_font_weight,
            "model": request.translation.model,
            "base_url": request.translation.base_url,
            "url": request.translation.url,
            "credential_ref": credential_ref,
        },
    });
    let content = serde_json::to_string_pretty(&payload)?;
    fs::write(&spec_path, content)
        .with_context(|| format!("write render stage spec: {}", spec_path.display()))?;
    Ok(spec_path)
}

pub(crate) fn write_provider_stage_spec(
    request: &ResolvedJobSpec,
    job_paths: &JobPaths,
    upload_path: Option<&Path>,
) -> Result<PathBuf> {
    ensure_specs_dir(job_paths)?;
    let spec_path = provider_stage_spec_path(job_paths);
    let provider_kind = require_supported_provider(&request.ocr.provider)
        .context("resolve OCR provider for provider stage spec")?;
    let provider_credential_ref =
        provider_credential_ref_for_stage(&request.ocr.provider, &provider_kind, &request.ocr)?;
    let translation_credential_ref = translation_credential_ref(request);
    let secrets = sensitive_values(request);
    let mut sanitized_translation_options =
        strip_sensitive_option_keys(&request.translation.options, &secrets);
    if request.ocr.no_cache {
        sanitized_translation_options
            .insert("bypass_cache".to_string(), serde_json::Value::Bool(true));
    }
    let payload = json!({
        "schema_version": PROVIDER_STAGE_SCHEMA_VERSION,
        "stage": "provider",
        "job": {
            "job_id": request.job_id,
            "job_root": job_paths.root,
            "workflow": request.workflow,
        },
        "source": {
            "file_url": request.source.source_url,
            "file_path": upload_path,
        },
        "ocr": {
            "provider": request.ocr.provider,
            "credential_ref": provider_credential_ref,
            "model_version": request.ocr.model_version,
            "paddle_api_url": request.ocr.paddle_api_url,
            "paddle_model": request.ocr.paddle_model,
            "is_ocr": request.ocr.is_ocr,
            "disable_formula": request.ocr.disable_formula,
            "disable_table": request.ocr.disable_table,
            "language": request.ocr.language,
            "page_ranges": request.ocr.page_ranges,
            "data_id": request.ocr.data_id,
            "no_cache": request.ocr.no_cache,
            "cache_tolerance": request.ocr.cache_tolerance,
            "extra_formats": request.ocr.extra_formats,
            "poll_interval": request.ocr.poll_interval,
            "poll_timeout": request.ocr.poll_timeout,
            "options": provider_options_for_stage(&request.ocr.provider, &request.ocr.options),
        },
        "translation": {
            "start_page": request.translation.start_page,
            "end_page": request.translation.end_page,
            "batch_size": request.translation.batch_size,
            "workers": request.resolved_workers(),
            "mode": request.translation.mode,
            "math_mode": request.translation.math_mode,
            "skip_title_translation": request.translation.skip_title_translation,
            "classify_batch_size": request.translation.classify_batch_size,
            "rule_profile_name": request.translation.rule_profile_name,
            "custom_rules_text": request.translation.custom_rules_text,
            "glossary_id": request.translation.glossary_id,
            "glossary_name": request.translation.glossary_name,
            "glossary_resource_entry_count": request.translation.glossary_resource_entry_count,
            "glossary_inline_entry_count": request.translation.glossary_inline_entry_count,
            "glossary_overridden_entry_count": request.translation.glossary_overridden_entry_count,
            "glossary_entries": request.translation.glossary_entries,
            "context_mode": request.translation.context_mode,
            "glossary_mode": request.translation.glossary_mode,
            "memory_mode": request.translation.memory_mode,
            "model": request.translation.model,
            "base_url": request.translation.base_url,
            "url": request.translation.url,
            "temperature": request.translation.temperature,
            "top_p": request.translation.top_p,
            "timeout_seconds": request.translation.timeout_seconds,
            "max_retries": request.translation.max_retries,
            "reasoning_effort": request.translation.reasoning_effort,
            "options": sanitized_translation_options,
            "credential_ref": translation_credential_ref,
        },
        "render": {
            "render_mode": request.render.render_mode,
            "engine": request.render.normalized_engine(),
            "compile_workers": request.render.compile_workers,
            "typst_font_family": request.render.typst_font_family,
            "pdf_compress_dpi": request.render.pdf_compress_dpi,
            "translated_pdf_name": request.render.translated_pdf_name,
            "body_font_size_factor": request.render.body_font_size_factor,
            "body_leading_factor": request.render.body_leading_factor,
            "inner_bbox_shrink_x": request.render.inner_bbox_shrink_x,
            "inner_bbox_shrink_y": request.render.inner_bbox_shrink_y,
            "inner_bbox_dense_shrink_x": request.render.inner_bbox_dense_shrink_x,
            "inner_bbox_dense_shrink_y": request.render.inner_bbox_dense_shrink_y,
            "font_unify_mode": request.render.font_unify_mode,
            "source_cleanup_strategy": request.render.source_cleanup_strategy,
            "toc_mode": request.render.toc_mode,
            "symbol_replace": request.render.symbol_replace,
            "rpr_font_weight": request.render.rpr_font_weight,
        },
    });
    let content = serde_json::to_string_pretty(&payload)?;
    fs::write(&spec_path, content)
        .with_context(|| format!("write provider stage spec: {}", spec_path.display()))?;
    Ok(spec_path)
}

fn provider_credential_ref_for_stage(
    provider: &str,
    provider_kind: &crate::ocr_provider::OcrProviderKind,
    ocr: &crate::models::request::OcrInput,
) -> Result<String> {
    if is_configured_command_provider(provider) {
        return Ok(configured_provider_credential_env(provider)
            .map(|env_name| format!("env:{env_name}"))
            .unwrap_or_default());
    }
    // A job loaded from the database carries the reference instead of the
    // plaintext token; keep it so the worker can resolve it from its env.
    let stored_reference = ocr.credential_ref.trim();
    if !stored_reference.is_empty() {
        let expected = provider_token_env_name(provider_kind)
            .map(|env_name| format!("env:{env_name}"))
            .unwrap_or_default();
        if stored_reference == expected {
            return Ok(stored_reference.to_string());
        }
    }
    if provider_token(provider_kind, ocr).is_empty() {
        return Ok(String::new());
    }
    let env_name = provider_token_env_name(provider_kind)
        .context("resolve OCR provider token env for provider stage spec")?;
    Ok(format!("env:{env_name}"))
}

fn provider_options_for_stage(
    provider: &str,
    overrides: &std::collections::BTreeMap<String, serde_json::Value>,
) -> serde_json::Value {
    let mut options = provider_public_definitions()
        .into_iter()
        .find(|definition| definition.key == provider.trim().to_ascii_lowercase())
        .map(|definition| {
            let mut options = serde_json::Map::new();
            for (key, spec) in definition.options {
                if !spec.default.is_null()
                    && !OCR_OPTION_SECRET_KEYS.contains(&key.as_str())
                    && !is_sensitive_option_key(&key)
                {
                    options.insert(key, spec.default);
                }
            }
            options
        })
        .unwrap_or_default();
    for (key, value) in overrides {
        if OCR_OPTION_SECRET_KEYS.contains(&key.as_str()) || is_sensitive_option_key(key) {
            continue;
        }
        options.insert(key.clone(), value.clone());
    }
    if provider.trim().eq_ignore_ascii_case("paddle") {
        options.remove("paddle_model");
    }
    serde_json::Value::Object(options)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::models::request::CreateJobInput;

    #[test]
    fn translate_and_provider_stage_specs_strip_translation_option_secrets() {
        let root = std::env::temp_dir().join(format!(
            "rust-api-stage-specs-redact-{}-{}",
            std::process::id(),
            fastrand::u64(..)
        ));
        let job_paths = JobPaths::for_job(&root, "job-spec-redact");

        let mut input = CreateJobInput::default();
        input.ocr.provider = "paddle".to_string();
        input.ocr.paddle_token = "paddle-spec-secret".to_string();
        input.translation.api_key = "sk-spec-main-secret".to_string();
        input.translation.options.insert(
            "api_key".to_string(),
            serde_json::Value::String("sk-spec-opt-secret".to_string()),
        );
        input.translation.options.insert(
            "token".to_string(),
            serde_json::Value::String("tok-spec-opt-secret".to_string()),
        );
        input.translation.options.insert(
            "extra_headers".to_string(),
            json!({
                "Authorization": "Bearer sk-spec-header-secret",
                "X-Safe": "keep-header"
            }),
        );
        input.translation.options.insert(
            "custom_flag".to_string(),
            serde_json::Value::String("echo sk-spec-main-secret".to_string()),
        );
        let spec = ResolvedJobSpec::from_input(input);

        let translate_path = write_translate_stage_spec(
            &spec,
            &job_paths,
            &root.join("doc.json"),
            &root.join("source.pdf"),
            None,
        )
        .expect("write translate spec");
        let provider_path =
            write_provider_stage_spec(&spec, &job_paths, Some(&root.join("source.pdf")))
                .expect("write provider spec");

        for (label, path) in [
            ("translate.spec.json", translate_path),
            ("provider.spec.json", provider_path),
        ] {
            let text = fs::read_to_string(&path).expect("read spec");
            for secret in [
                "paddle-spec-secret",
                "sk-spec-main-secret",
                "sk-spec-opt-secret",
                "tok-spec-opt-secret",
                "sk-spec-header-secret",
            ] {
                assert!(
                    !text.contains(secret),
                    "{label} leaked secret {secret}: {text}"
                );
            }
            assert!(
                text.contains("keep-header"),
                "{label} must keep safe header"
            );
        }

        let _ = fs::remove_dir_all(root);
    }

    #[test]
    fn provider_stage_spec_syncs_ocr_no_cache_to_translation_bypass_cache() {
        let root = std::env::temp_dir().join(format!(
            "rust-api-stage-specs-nocache-{}-{}",
            std::process::id(),
            fastrand::u64(..)
        ));
        let job_paths = JobPaths::for_job(&root, "job-spec-nocache");

        let mut input = CreateJobInput::default();
        input.ocr.provider = "paddle".to_string();
        input.ocr.no_cache = true;
        let spec = ResolvedJobSpec::from_input(input);

        let provider_path =
            write_provider_stage_spec(&spec, &job_paths, Some(&root.join("source.pdf")))
                .expect("write provider spec");
        let payload: serde_json::Value =
            serde_json::from_str(&fs::read_to_string(&provider_path).unwrap()).unwrap();
        assert_eq!(payload["ocr"]["no_cache"], true);
        assert_eq!(payload["translation"]["options"]["bypass_cache"], true);

        let _ = fs::remove_dir_all(root);
    }
}

pub(crate) fn write_split_paddle_chunks_stage_spec(
    job_paths: &JobPaths,
    source_pdf: &Path,
    output_dir: &Path,
    manifest_path: &Path,
    pages_per_chunk: u32,
    max_chunk_bytes: u64,
    reserve_tail_bytes: u64,
    reuse_intervals: Option<&[(u32, u32)]>,
) -> Result<PathBuf> {
    ensure_specs_dir(job_paths)?;
    let path = job_paths.specs_dir.join("split_paddle_chunks.spec.json");
    let payload = json!({
        "schema_version": "split-paddle-chunks.stage.v1", "stage": "split_paddle_chunks",
        "inputs": { "source_pdf": source_pdf },
        "outputs": { "output_dir": output_dir, "manifest_path": manifest_path },
        "params": { "pages_per_chunk": pages_per_chunk, "max_chunk_bytes": max_chunk_bytes,
            "reserve_tail_bytes": reserve_tail_bytes, "reuse_intervals": reuse_intervals }
    });
    fs::write(&path, serde_json::to_vec_pretty(&payload)?)?;
    Ok(path)
}
