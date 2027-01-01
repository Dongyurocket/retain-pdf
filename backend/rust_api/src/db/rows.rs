use std::io::{Error as IoError, ErrorKind};

use anyhow::{Context, Result};
use rusqlite::types::Type;
use rusqlite::Row;

use crate::models::api::JobEventRecord;
use crate::models::domain::{
    event_progress_unit, job_user_stage, GlossaryRecord, JobArtifactRecord, JobFailureInfo,
    JobRecord, JobRuntimeInfo, JobSnapshot, ResolvedJobSpec,
};
use crate::ocr_provider::{
    configured_provider_credential_env, is_configured_command_provider, provider_token_env_name,
    require_supported_provider, OcrProviderKind,
};

pub(super) const JOB_SELECT_SQL: &str = r#"
    SELECT
        jobs.job_id, jobs.workflow, jobs.status_json, jobs.created_at, jobs.updated_at,
        jobs.started_at, jobs.finished_at, jobs.upload_id, jobs.pid, jobs.command_json,
        jobs.request_json, jobs.error, jobs.stage, jobs.stage_detail,
        jobs.progress_current, jobs.progress_total, jobs.log_tail_json, jobs.result_json,
        jobs.runtime_json, jobs.failure_json,
        artifacts.artifacts_json,
        jobs.execution_generation,
        jobs.pid_created_at
    FROM jobs
    LEFT JOIN artifacts ON artifacts.job_id = jobs.job_id
"#;

pub(super) fn row_to_job_snapshot(row: &Row<'_>) -> rusqlite::Result<JobSnapshot> {
    let result_json: Option<String> = row.get(17)?;
    let runtime_json: Option<String> = row.get(18)?;
    let failure_json: Option<String> = row.get(19)?;
    let artifacts_json: Option<String> = row.get(20)?;
    let execution_generation: i64 = row.get::<_, Option<i64>>(21)?.unwrap_or(1);
    let pid_created_at: Option<u64> = row.get::<_, Option<i64>>(22)?.map(|v| v as u64);
    let workflow_json: String = row.get(1)?;
    let status_json: String = row.get(2)?;
    let request_json: String = row.get(10)?;
    let job_id: String = row.get(0)?;
    let request_payload =
        deserialize_request_spec_column(10, &job_id, execution_generation, &request_json)?;
    Ok(JobSnapshot {
        record: JobRecord {
            job_id,
            workflow: parse_json_column(1, "workflow", &workflow_json)?,
            status: parse_json_column(2, "status_json", &status_json)?,
            execution_generation,
            created_at: row.get(3)?,
            updated_at: row.get(4)?,
            started_at: row.get(5)?,
            finished_at: row.get(6)?,
            upload_id: row.get(7)?,
            pid: row.get::<_, Option<i64>>(8)?.map(|v| v as u32),
            pid_created_at,
            command: serde_json::from_str(&row.get::<_, String>(9)?).unwrap_or_default(),
            request_payload,
            error: row.get(11)?,
            stage: row.get(12)?,
            stage_detail: row.get(13)?,
            progress_current: row.get(14)?,
            progress_total: row.get(15)?,
            log_tail: serde_json::from_str(&row.get::<_, String>(16)?).unwrap_or_default(),
            result: result_json
                .and_then(|text| serde_json::from_str(&text).ok())
                .unwrap_or(None),
            runtime: runtime_json
                .and_then(|text| serde_json::from_str::<JobRuntimeInfo>(&text).ok()),
            failure: failure_json
                .and_then(|text| serde_json::from_str::<JobFailureInfo>(&text).ok()),
        },
        artifacts: artifacts_json
            .and_then(|text| serde_json::from_str(&text).ok())
            .unwrap_or(None),
    })
}

pub(super) fn row_to_job_event(row: &Row<'_>) -> rusqlite::Result<JobEventRecord> {
    let payload_json: Option<String> = row.get(12)?;
    let event: String = row.get(8)?;
    let event_type: Option<String> = row.get(9)?;
    let stage: Option<String> = row.get(4)?;
    let provider_stage: Option<String> = row.get(7)?;
    Ok(JobEventRecord {
        job_id: row.get(0)?,
        seq: row.get(1)?,
        ts: row.get(2)?,
        created_at: row.get(2)?,
        level: row.get(3)?,
        lane: None,
        display_stage: None,
        user_stage: job_user_stage(stage.as_deref()).map(str::to_string),
        stage: stage.clone(),
        substage: provider_stage.clone(),
        stage_detail: row.get(5)?,
        provider: row.get(6)?,
        provider_stage,
        event: event.clone(),
        event_type: event_type.or_else(|| Some(event.clone())),
        raw_event_type: Some(event.clone()),
        raw: None,
        progress: None,
        progress_current: row.get(10)?,
        progress_total: row.get(11)?,
        progress_unit: Some(event_progress_unit(stage.as_deref(), &event).to_string()),
        retry_count: row.get::<_, Option<i64>>(13)?.map(|value| value as u32),
        elapsed_ms: row.get(14)?,
        payload: payload_json.and_then(|text| serde_json::from_str(&text).ok()),
        message: row.get(15)?,
    })
}

pub(super) fn row_to_job_artifact_record(row: &Row<'_>) -> rusqlite::Result<JobArtifactRecord> {
    Ok(JobArtifactRecord {
        job_id: row.get(0)?,
        artifact_key: row.get(1)?,
        artifact_group: row.get(2)?,
        artifact_kind: row.get(3)?,
        relative_path: row.get(4)?,
        file_name: row.get(5)?,
        content_type: row.get(6)?,
        ready: row.get::<_, i64>(7)? != 0,
        size_bytes: row.get::<_, Option<i64>>(8)?.map(|value| value as u64),
        checksum: row.get(9)?,
        source_stage: row.get(10)?,
        created_at: row.get(11)?,
        updated_at: row.get(12)?,
    })
}

pub(super) fn row_to_glossary_record(row: &Row<'_>) -> rusqlite::Result<GlossaryRecord> {
    let entries_json: String = row.get(6)?;
    Ok(GlossaryRecord {
        glossary_id: row.get(0)?,
        name: row.get(1)?,
        description: row.get(2)?,
        source_lang: row.get(3)?,
        target_lang: row.get(4)?,
        enabled: row.get::<_, i64>(5)? != 0,
        entries: serde_json::from_str(&entries_json).unwrap_or_default(),
        created_at: row.get(7)?,
        updated_at: row.get(8)?,
    })
}

fn json_column_decode_error(
    column_idx: usize,
    column_name: &str,
    error: impl std::fmt::Display,
) -> rusqlite::Error {
    rusqlite::Error::FromSqlConversionFailure(
        column_idx,
        Type::Text,
        Box::new(IoError::new(
            ErrorKind::InvalidData,
            format!("failed to decode {column_name}: {error}"),
        )),
    )
}

fn parse_json_column<T>(column_idx: usize, column_name: &str, raw: &str) -> rusqlite::Result<T>
where
    T: serde::de::DeserializeOwned,
{
    serde_json::from_str::<T>(raw)
        .map_err(|error| json_column_decode_error(column_idx, column_name, error))
}

fn deserialize_request_spec_column(
    column_idx: usize,
    job_id: &str,
    execution_generation: i64,
    raw: &str,
) -> rusqlite::Result<ResolvedJobSpec> {
    deserialize_request_spec(job_id, execution_generation, raw)
        .map_err(|error| json_column_decode_error(column_idx, "request_json", error))
}

fn deserialize_request_spec(
    job_id: &str,
    execution_generation: i64,
    raw: &str,
) -> Result<ResolvedJobSpec> {
    let mut stored: serde_json::Value = serde_json::from_str(raw)
        .context("failed to deserialize job request/spec")?;
    if let Some(ocr) = stored.get_mut("ocr").and_then(|value| value.as_object_mut()) {
        if ocr.get("paddle_model").and_then(|v| v.as_str()).unwrap_or("").trim().is_empty() {
            if let Some(model) = ocr.get("options").and_then(|o| o.get("paddle_model")).cloned() {
                if model.is_string() {
                    ocr.insert("paddle_model".to_owned(), model);
                }
            }
        }
    }
    let mut spec = serde_json::from_value::<ResolvedJobSpec>(stored)
        .context("failed to deserialize job request/spec")?;
    // Local request_json rows written before the first policy version used the shared VL defaults.
    spec.ocr.resolve_cross_page_defaults(spec.ocr_defaults_version == 0);
    super::job_writes::restore_session_ocr_secrets(job_id, execution_generation, &mut spec);
    rehydrate_persisted_credentials(&mut spec);
    Ok(spec)
}

const TRANSLATION_API_KEY_ENV_NAME: &str = "RETAIN_TRANSLATION_API_KEY";

fn rehydrate_persisted_credentials(spec: &mut ResolvedJobSpec) {
    rehydrate_translation_api_key_with(spec, |name| std::env::var(name).ok());
    rehydrate_ocr_credentials_with(spec, |name| std::env::var(name).ok());
}

fn rehydrate_translation_api_key_with(
    spec: &mut ResolvedJobSpec,
    resolve_env: impl Fn(&str) -> Option<String>,
) {
    if !spec.translation.api_key.trim().is_empty() {
        return;
    }
    let Some(api_key) = resolve_env(TRANSLATION_API_KEY_ENV_NAME) else {
        return;
    };
    let api_key = api_key.trim();
    if !api_key.is_empty() {
        spec.translation.api_key = api_key.to_string();
    }
}

/// Restore an OCR credential that `job_writes` replaced with `env:` reference.
///
/// Only provider-declared environment names are accepted, so a tampered
/// `request_json` cannot read arbitrary environment variables into a token.
fn rehydrate_ocr_credentials_with(
    spec: &mut ResolvedJobSpec,
    resolve_env: impl Fn(&str) -> Option<String>,
) {
    let reference = spec.ocr.credential_ref.trim();
    let Some(env_name) = reference.strip_prefix("env:").map(str::trim) else {
        return;
    };
    if env_name.is_empty() {
        return;
    }
    let provider = spec.ocr.provider.trim();
    let Ok(provider_kind) = require_supported_provider(provider) else {
        return;
    };
    let configured_provider = is_configured_command_provider(provider);
    if configured_provider {
        let has_option_token = ["credential", "token", "api_key"].iter().any(|key| {
            spec.ocr
                .options
                .get(*key)
                .and_then(serde_json::Value::as_str)
                .map(str::trim)
                .is_some_and(|value| !value.is_empty())
        });
        if has_option_token {
            return;
        }
    } else {
        let inline_token = match provider_kind {
            OcrProviderKind::Mineru => spec.ocr.mineru_token.trim(),
            OcrProviderKind::Paddle => spec.ocr.paddle_token.trim(),
            _ => "",
        };
        if !inline_token.is_empty() {
            return;
        }
    }
    let expected_env_name = if configured_provider {
        configured_provider_credential_env(provider)
    } else {
        provider_token_env_name(&provider_kind).map(str::to_string)
    };
    if expected_env_name.as_deref() != Some(env_name) {
        return;
    }
    let Some(token) = resolve_env(env_name) else {
        return;
    };
    let token = token.trim().to_string();
    if token.is_empty() {
        return;
    }
    if configured_provider {
        spec.ocr
            .options
            .insert("credential".to_string(), serde_json::Value::String(token));
        return;
    }
    match provider_kind {
        OcrProviderKind::Mineru => spec.ocr.mineru_token = token,
        OcrProviderKind::Paddle => spec.ocr.paddle_token = token,
        _ => {}
    }
}

#[cfg(test)]
mod tests {
    use super::{rehydrate_ocr_credentials_with, rehydrate_translation_api_key_with};
    use crate::models::{CreateJobInput, ResolvedJobSpec};

    #[test]
    fn historical_defaults_and_explicit_options_survive_reload() {
        let mut input = CreateJobInput::default();
        input.ocr.provider = "paddle".into();
        input.ocr.paddle_model = "PaddleOCR-VL-1.8".into();
        let mut row = serde_json::to_value(ResolvedJobSpec::from_input(input)).unwrap();
        assert_eq!(row["ocr"]["options"]["merge_tables"], false);
        row.as_object_mut().unwrap().remove("ocr_defaults_version");
        row["ocr"].as_object_mut().unwrap().remove("paddle_model");
        row["ocr"]["options"] = serde_json::json!({
            "paddle_model": "PaddleOCR-VL-1.8", "merge_tables": false
        });
        let spec = super::deserialize_request_spec("legacy", 1, &row.to_string()).unwrap();
        assert_eq!(spec.ocr.options["merge_tables"], false);
        assert_eq!(spec.ocr.options["restructure_pages"], true);
        assert!(!spec.ocr.options.contains_key("paddle_model"));
    }

    fn redacted_paddle_spec(credential_ref: &str) -> ResolvedJobSpec {
        let mut input = CreateJobInput::default();
        input.ocr.provider = "paddle".to_string();
        input.ocr.paddle_token = String::new();
        input.ocr.credential_ref = credential_ref.to_string();
        ResolvedJobSpec::from_input(input)
    }

    #[test]
    fn redacted_paddle_token_is_resolved_from_its_provider_env() {
        let mut spec = redacted_paddle_spec("env:RETAIN_PADDLE_API_TOKEN");

        rehydrate_ocr_credentials_with(&mut spec, |name| {
            (name == "RETAIN_PADDLE_API_TOKEN").then(|| "paddle-db-retry-token".to_string())
        });

        assert_eq!(spec.ocr.paddle_token, "paddle-db-retry-token");
        assert_eq!(spec.ocr.credential_ref, "env:RETAIN_PADDLE_API_TOKEN");
    }

    #[test]
    fn redacted_translation_api_key_is_resolved_from_its_env() {
        let mut spec = redacted_paddle_spec("");
        spec.translation.api_key = String::new();

        rehydrate_translation_api_key_with(&mut spec, |name| {
            (name == "RETAIN_TRANSLATION_API_KEY").then(|| "sk-db-retry".to_string())
        });

        assert_eq!(spec.translation.api_key, "sk-db-retry");
    }

    #[test]
    fn inline_translation_api_key_is_not_overwritten() {
        let mut spec = redacted_paddle_spec("");
        spec.translation.api_key = "sk-inline".to_string();

        rehydrate_translation_api_key_with(&mut spec, |_name| Some("sk-from-env".to_string()));

        assert_eq!(spec.translation.api_key, "sk-inline");
    }

    #[test]
    fn credential_ref_cannot_resolve_arbitrary_environment_variables() {
        let mut spec = redacted_paddle_spec("env:RETAIN_UNRELATED_SECRET");

        rehydrate_ocr_credentials_with(&mut spec, |_name| Some("must-not-be-copied".to_string()));

        assert!(spec.ocr.paddle_token.is_empty());
    }

    #[test]
    fn inline_token_from_legacy_rows_is_not_overwritten() {
        let mut spec = redacted_paddle_spec("env:RETAIN_PADDLE_API_TOKEN");
        spec.ocr.paddle_token = "legacy-inline-token".to_string();

        rehydrate_ocr_credentials_with(&mut spec, |_name| Some("from-env".to_string()));

        assert_eq!(spec.ocr.paddle_token, "legacy-inline-token");
    }
}
