use std::collections::HashMap;
use std::sync::{Mutex, OnceLock};

use anyhow::Result;
use rusqlite::{params, OptionalExtension, Transaction, TransactionBehavior};
use serde_json::Value;

use crate::models::api::{redact_text, sensitive_values};
use crate::models::domain::{JobArtifactRecord, JobSnapshot, JobStatusKind, ResolvedJobSpec};
use crate::ocr_provider::{
    configured_provider_credential_env, is_configured_command_provider, provider_token,
    provider_token_env_name, require_supported_provider,
};
use crate::storage_paths::{collect_job_artifact_entries, normalize_job_paths_for_storage};

use super::job_derivations::active_derived_job_in_transaction;
use super::Db;

/// Keys under `ocr.options` that hold configured-provider credentials. Mirrors
/// `models::redaction` and `worker_process::configured_provider_token`.
const OCR_OPTION_SECRET_KEYS: &[&str] = &["credential", "token", "api_key"];

/// In-memory credentials for jobs written by this process. `request_json` is
/// persisted redacted, so reads in the same process restore the secrets from
/// here (after a restart `rows` resolves them from the `env:` reference).
const SESSION_OCR_CACHE_LIMIT: usize = 1024;

#[derive(Default, Clone)]
struct SessionOcrSecrets {
    paddle_token: String,
    mineru_token: String,
    translation_api_key: String,
    option_credential_key: String,
    option_credential: String,
}

fn session_ocr_secrets() -> &'static Mutex<HashMap<String, SessionOcrSecrets>> {
    static CACHE: OnceLock<Mutex<HashMap<String, SessionOcrSecrets>>> = OnceLock::new();
    CACHE.get_or_init(|| Mutex::new(HashMap::new()))
}

fn session_option_credential(spec: &ResolvedJobSpec) -> (String, String) {
    for key in OCR_OPTION_SECRET_KEYS {
        if let Some(value) = spec
            .ocr
            .options
            .get(*key)
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|value| !value.is_empty())
        {
            return ((*key).to_string(), value.to_string());
        }
    }
    (String::new(), String::new())
}

fn remember_session_ocr_secrets(job_id: &str, spec: &ResolvedJobSpec) {
    if job_id.trim().is_empty() {
        return;
    }
    let (option_credential_key, option_credential) = session_option_credential(spec);
    let secrets = SessionOcrSecrets {
        paddle_token: spec.ocr.paddle_token.trim().to_string(),
        mineru_token: spec.ocr.mineru_token.trim().to_string(),
        translation_api_key: spec.translation.api_key.trim().to_string(),
        option_credential_key,
        option_credential,
    };
    let Ok(mut cache) = session_ocr_secrets().lock() else {
        return;
    };
    if secrets.paddle_token.is_empty()
        && secrets.mineru_token.is_empty()
        && secrets.translation_api_key.is_empty()
        && secrets.option_credential.is_empty()
    {
        cache.remove(job_id);
        return;
    }
    if cache.len() >= SESSION_OCR_CACHE_LIMIT && !cache.contains_key(job_id) {
        if let Some(key) = cache.keys().next().cloned() {
            cache.remove(&key);
        }
    }
    cache.insert(job_id.to_string(), secrets);
}

/// Restore only the fields the redacted `request_json` no longer carries.
pub(super) fn restore_session_ocr_secrets(job_id: &str, spec: &mut ResolvedJobSpec) {
    let cached = {
        let Ok(cache) = session_ocr_secrets().lock() else {
            return;
        };
        let Some(cached) = cache.get(job_id).cloned() else {
            return;
        };
        cached
    };
    if spec.ocr.paddle_token.trim().is_empty() && !cached.paddle_token.is_empty() {
        spec.ocr.paddle_token = cached.paddle_token;
    }
    if spec.ocr.mineru_token.trim().is_empty() && !cached.mineru_token.is_empty() {
        spec.ocr.mineru_token = cached.mineru_token;
    }
    if spec.translation.api_key.trim().is_empty() && !cached.translation_api_key.is_empty() {
        spec.translation.api_key = cached.translation_api_key;
    }
    if !cached.option_credential.is_empty() {
        let has_option_token = OCR_OPTION_SECRET_KEYS.iter().any(|key| {
            spec.ocr
                .options
                .get(*key)
                .and_then(Value::as_str)
                .map(str::trim)
                .is_some_and(|value| !value.is_empty())
        });
        if !has_option_token {
            spec.ocr.options.insert(
                cached.option_credential_key,
                Value::String(cached.option_credential),
            );
        }
    }
}

impl Db {
    /// Atomically reserves a brand-new `job_id` before any job directory or
    /// config file is written. Returns `Ok(false)` without touching the
    /// existing row if `job_id` already exists.
    pub fn reserve_new_job(&self, job: &JobSnapshot) -> Result<bool> {
        let prepared = prepare_job_write_with_artifacts(self, job, false)?;
        let mut conn = self.connect()?;
        let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
        let exists: Option<i64> = tx
            .query_row(
                "SELECT 1 FROM jobs WHERE job_id = ?1",
                params![prepared.job.job_id],
                |row| row.get(0),
            )
            .optional()?;
        if exists.is_some() {
            return Ok(false);
        }
        persist_prepared_job(&tx, prepared)?;
        tx.commit()?;
        Ok(true)
    }

    pub fn save_job(&self, job: &JobSnapshot) -> Result<()> {
        let _ = self.save_job_guarded(job, true)?;
        Ok(())
    }

    /// Persist runtime state updates (logs, stage, progress) for non-terminal
    /// jobs without scanning the filesystem via `collect_job_artifact_entries`
    /// or rewriting `job_artifact_entries`.
    pub fn save_job_runtime_progress(&self, job: &JobSnapshot) -> Result<()> {
        let _ = self.save_job_guarded(job, false)?;
        Ok(())
    }

    /// Persists a job snapshot only if its `execution_generation` has not been
    /// superseded by a newer cancel or in-place rerun. Returns `Ok(false)` if
    /// the write was rejected as stale.
    pub fn save_job_guarded(
        &self,
        job: &JobSnapshot,
        sync_artifact_entries: bool,
    ) -> Result<bool> {
        let prepared = prepare_job_write_with_artifacts(self, job, sync_artifact_entries)?;
        let mut conn = self.connect()?;
        let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
        let existing: Option<(i64, String)> = tx
            .query_row(
                "SELECT execution_generation, status_json FROM jobs WHERE job_id = ?1",
                params![prepared.job.job_id],
                |row| Ok((row.get::<_, Option<i64>>(0)?.unwrap_or(1), row.get(1)?)),
            )
            .optional()?;
        if let Some((db_gen, db_status_json)) = existing {
            if db_gen > prepared.job.execution_generation {
                return Ok(false);
            }
            if db_gen == prepared.job.execution_generation {
                let db_status = serde_json::from_str::<JobStatusKind>(&db_status_json).ok();
                if matches!(db_status, Some(JobStatusKind::Canceled))
                    && !matches!(prepared.job.status, JobStatusKind::Canceled)
                {
                    return Ok(false);
                }
            }
        }
        persist_prepared_job(&tx, prepared)?;
        tx.commit()?;
        Ok(true)
    }

    /// Atomically transitions a `Queued`/`Running` job to `Canceled` while
    /// incrementing `execution_generation` so any late worker exit from the
    /// prior generation cannot overwrite the canceled state.
    ///
    /// Returns `Ok(None)` when cancel succeeded, or `Ok(Some(existing))` if
    /// the job had already reached a terminal state.
    pub fn cancel_job_atomically(&self, job: &mut JobSnapshot) -> Result<Option<JobSnapshot>> {
        let mut conn = self.connect()?;
        let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
        let existing: Option<(i64, String)> = tx
            .query_row(
                "SELECT execution_generation, status_json FROM jobs WHERE job_id = ?1",
                params![job.job_id],
                |row| Ok((row.get::<_, Option<i64>>(0)?.unwrap_or(1), row.get(1)?)),
            )
            .optional()?;
        let Some((db_gen, db_status_json)) = existing else {
            anyhow::bail!("job not found: {}", job.job_id);
        };
        let db_status = serde_json::from_str::<JobStatusKind>(&db_status_json)?;
        if !matches!(db_status, JobStatusKind::Queued | JobStatusKind::Running) {
            drop(tx);
            drop(conn);
            return Ok(Some(self.get_job(&job.job_id)?));
        }
        job.execution_generation = db_gen.saturating_add(1);
        job.status = JobStatusKind::Canceled;
        let prepared = prepare_job_write_with_artifacts(self, job, true)?;
        persist_prepared_job(&tx, prepared)?;
        tx.commit()?;
        Ok(None)
    }

    pub(crate) fn save_derived_job(
        &self,
        job: &JobSnapshot,
        source_job_id: &str,
    ) -> Result<crate::db::DerivedRunWrite> {
        let prepared = prepare_job_write(self, job)?;
        let mut conn = self.connect()?;
        let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
        if let Some(active_job_id) =
            active_derived_job_in_transaction(&tx, source_job_id, &job.job_id)?
        {
            return Ok(crate::db::DerivedRunWrite::SourceBusy { active_job_id });
        }
        persist_prepared_job(&tx, prepared)?;
        tx.execute(
            "INSERT INTO job_derivations (job_id, source_job_id, created_at) VALUES (?1, ?2, ?3)",
            params![job.job_id, source_job_id, crate::models::domain::now_iso()],
        )?;
        tx.commit()?;
        Ok(crate::db::DerivedRunWrite::Started)
    }
}

pub(crate) struct PreparedJobWrite {
    job: JobSnapshot,
    artifacts_json: Option<String>,
    artifact_entries: Option<Vec<JobArtifactRecord>>,
    request_json: String,
    runtime_json: Option<String>,
    failure_json: Option<String>,
}

pub(crate) fn prepare_job_write(db: &Db, job: &JobSnapshot) -> Result<PreparedJobWrite> {
    prepare_job_write_with_artifacts(db, job, true)
}

fn prepare_job_write_with_artifacts(
    db: &Db,
    job: &JobSnapshot,
    sync_artifact_entries: bool,
) -> Result<PreparedJobWrite> {
    let mut stored_job = job.clone();
    stored_job.sync_runtime_state();
    normalize_job_paths_for_storage(&db.data_root, &mut stored_job)?;
    remember_session_ocr_secrets(&stored_job.job_id, &stored_job.request_payload);
    // Persist error/log lines already redacted: after a restart the API may no
    // longer hold the plaintext credentials, so read-time redaction cannot rely
    // on them.
    let secrets = sensitive_values(&stored_job.request_payload);
    if !secrets.is_empty() {
        stored_job.error = stored_job
            .error
            .as_deref()
            .map(|text| redact_text(text, &secrets));
        stored_job.log_tail = stored_job
            .log_tail
            .iter()
            .map(|line| redact_text(line, &secrets))
            .collect();
    }
    Ok(PreparedJobWrite {
        artifacts_json: stored_job
            .artifacts
            .as_ref()
            .map(serde_json::to_string)
            .transpose()?,
        artifact_entries: if sync_artifact_entries {
            Some(collect_job_artifact_entries(&stored_job, &db.data_root)?)
        } else {
            None
        },
        request_json: redacted_request_json(&stored_job.request_payload)?,
        runtime_json: stored_job
            .runtime
            .as_ref()
            .map(serde_json::to_string)
            .transpose()?,
        failure_json: stored_job
            .failure
            .as_ref()
            .map(serde_json::to_string)
            .transpose()?,
        job: stored_job,
    })
}

fn ocr_credential_ref(spec: &ResolvedJobSpec) -> String {
    let provider = spec.ocr.provider.trim();
    if let Ok(provider_kind) = require_supported_provider(provider) {
        if is_configured_command_provider(provider) {
            let has_option_token = OCR_OPTION_SECRET_KEYS.iter().any(|key| {
                spec.ocr
                    .options
                    .get(*key)
                    .and_then(Value::as_str)
                    .map(str::trim)
                    .is_some_and(|value| !value.is_empty())
            });
            let has_env_token = configured_provider_credential_env(provider)
                .and_then(|name| std::env::var(name).ok())
                .is_some_and(|value| !value.trim().is_empty());
            if has_option_token || has_env_token {
                return configured_provider_credential_env(provider)
                    .map(|name| format!("env:{name}"))
                    .unwrap_or_default();
            }
        } else if !provider_token(&provider_kind, &spec.ocr).trim().is_empty() {
            // Prefer a reference derived from the current provider so a retry
            // that switches provider cannot persist a stale `credential_ref`.
            if let Some(name) = provider_token_env_name(&provider_kind) {
                return format!("env:{name}");
            }
        }
    }
    // No inline token: preserve a reference already persisted for env-only
    // retries (the DB roundtrip case).
    spec.ocr.credential_ref.trim().to_string()
}

fn redact_request_strings(value: Value, secrets: &[String]) -> Value {
    match value {
        Value::String(text) => Value::String(redact_text(&text, secrets)),
        Value::Array(items) => Value::Array(
            items
                .into_iter()
                .map(|item| redact_request_strings(item, secrets))
                .collect(),
        ),
        Value::Object(map) => Value::Object(
            map.into_iter()
                .map(|(key, item)| (key, redact_request_strings(item, secrets)))
                .collect(),
        ),
        other => other,
    }
}

fn redacted_request_json(spec: &ResolvedJobSpec) -> Result<String> {
    let secrets = sensitive_values(spec);
    let credential_ref = ocr_credential_ref(spec);
    let mut value = serde_json::to_value(spec)?;
    if let Some(ocr) = value.get_mut("ocr").and_then(Value::as_object_mut) {
        ocr.insert("paddle_token".to_string(), Value::String(String::new()));
        ocr.insert("mineru_token".to_string(), Value::String(String::new()));
        ocr.insert("credential_ref".to_string(), Value::String(credential_ref));
        if let Some(options) = ocr.get_mut("options").and_then(Value::as_object_mut) {
            for key in OCR_OPTION_SECRET_KEYS {
                options.remove(*key);
            }
        }
    }
    if let Some(translation) = value.get_mut("translation").and_then(Value::as_object_mut) {
        translation.insert("api_key".to_string(), Value::String(String::new()));
    }
    let redacted = redact_request_strings(value, &secrets);
    Ok(serde_json::to_string(&redacted)?)
}

pub(crate) fn persist_prepared_job(tx: &Transaction<'_>, prepared: PreparedJobWrite) -> Result<()> {
    let PreparedJobWrite {
        job: stored_job,
        artifacts_json,
        artifact_entries,
        request_json,
        runtime_json,
        failure_json,
    } = prepared;
    tx.execute(
        r#"
        INSERT INTO jobs (
            job_id, workflow, status_json, created_at, updated_at, started_at, finished_at,
            upload_id, pid, command_json, request_json, error, stage, stage_detail,
            progress_current, progress_total, log_tail_json, result_json, runtime_json, failure_json,
            execution_generation
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(job_id) DO UPDATE SET
            workflow=excluded.workflow,
            status_json=excluded.status_json,
            created_at=excluded.created_at,
            updated_at=excluded.updated_at,
            started_at=excluded.started_at,
            finished_at=excluded.finished_at,
            upload_id=excluded.upload_id,
            pid=excluded.pid,
            command_json=excluded.command_json,
            request_json=excluded.request_json,
            error=excluded.error,
            stage=excluded.stage,
            stage_detail=excluded.stage_detail,
            progress_current=excluded.progress_current,
            progress_total=excluded.progress_total,
            log_tail_json=excluded.log_tail_json,
            result_json=excluded.result_json,
            runtime_json=excluded.runtime_json,
            failure_json=excluded.failure_json,
            execution_generation=excluded.execution_generation
        "#,
        params![
            stored_job.job_id,
            serde_json::to_string(&stored_job.workflow)?,
            serde_json::to_string(&stored_job.status)?,
            stored_job.created_at,
            stored_job.updated_at,
            stored_job.started_at,
            stored_job.finished_at,
            stored_job.upload_id,
            stored_job.pid.map(|v| v as i64),
            serde_json::to_string(&stored_job.command)?,
            request_json,
            stored_job.error,
            stored_job.stage,
            stored_job.stage_detail,
            stored_job.progress_current,
            stored_job.progress_total,
            serde_json::to_string(&stored_job.log_tail)?,
            serde_json::to_string(&stored_job.result)?,
            runtime_json,
            failure_json,
            stored_job.execution_generation,
        ],
    )?;
    persist_job_artifacts(
        tx,
        &stored_job.job_id,
        artifacts_json,
        artifact_entries.as_deref(),
    )?;
    Ok(())
}

fn persist_job_artifacts(
    tx: &rusqlite::Transaction<'_>,
    job_id: &str,
    artifacts_json: Option<String>,
    artifact_entries: Option<&[JobArtifactRecord]>,
) -> Result<()> {
    if let Some(artifacts_json) = artifacts_json {
        tx.execute(
            r#"
            INSERT INTO artifacts (job_id, artifacts_json)
            VALUES (?1, ?2)
            ON CONFLICT(job_id) DO UPDATE SET
                artifacts_json=excluded.artifacts_json
            "#,
            params![job_id, artifacts_json],
        )?;
    } else {
        tx.execute("DELETE FROM artifacts WHERE job_id = ?1", params![job_id])?;
    }
    let Some(artifact_entries) = artifact_entries else {
        return Ok(());
    };
    tx.execute(
        "DELETE FROM job_artifact_entries WHERE job_id = ?1",
        params![job_id],
    )?;
    for item in artifact_entries {
        tx.execute(
            r#"
            INSERT INTO job_artifact_entries (
                job_id, artifact_key, artifact_group, artifact_kind, relative_path,
                file_name, content_type, ready, size_bytes, checksum, source_stage,
                created_at, updated_at
            ) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13)
            "#,
            params![
                item.job_id,
                item.artifact_key,
                item.artifact_group,
                item.artifact_kind,
                item.relative_path,
                item.file_name,
                item.content_type,
                if item.ready { 1 } else { 0 },
                item.size_bytes.map(|value| value as i64),
                item.checksum,
                item.source_stage,
                item.created_at,
                item.updated_at,
            ],
        )?;
    }
    Ok(())
}
