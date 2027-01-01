use std::collections::HashMap;
use std::sync::{Mutex, OnceLock};

use anyhow::Result;
use rusqlite::{params, OptionalExtension, Transaction, TransactionBehavior};
use serde_json::Value;

use crate::models::api::{
    redact_json_value, redact_optional_text, redact_text, sensitive_values,
    strip_sensitive_keys_in_value,
};
use crate::models::domain::{
    JobArtifactRecord, JobFailureInfo, JobRuntimeInfo, JobSnapshot, JobStatusKind, ResolvedJobSpec,
};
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

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ReserveJobOutcome {
    Reserved,
    JobIdConflict,
    DocumentDeleting { document_id: String },
}

#[derive(Default, Clone)]
struct SessionOcrSecrets {
    paddle_token: String,
    mineru_token: String,
    translation_api_key: String,
    option_credential_key: String,
    option_credential: String,
}

impl SessionOcrSecrets {
    fn is_empty(&self) -> bool {
        self.paddle_token.is_empty()
            && self.mineru_token.is_empty()
            && self.translation_api_key.is_empty()
            && self.option_credential.is_empty()
    }
}

fn session_ocr_secrets() -> &'static Mutex<HashMap<(String, i64), SessionOcrSecrets>> {
    static CACHE: OnceLock<Mutex<HashMap<(String, i64), SessionOcrSecrets>>> = OnceLock::new();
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

fn extract_session_ocr_secrets(spec: &ResolvedJobSpec) -> SessionOcrSecrets {
    let (option_credential_key, option_credential) = session_option_credential(spec);
    SessionOcrSecrets {
        paddle_token: spec.ocr.paddle_token.trim().to_string(),
        mineru_token: spec.ocr.mineru_token.trim().to_string(),
        translation_api_key: spec.translation.api_key.trim().to_string(),
        option_credential_key,
        option_credential,
    }
}

fn is_terminal_status(status: &JobStatusKind) -> bool {
    matches!(
        status,
        JobStatusKind::Succeeded | JobStatusKind::Failed | JobStatusKind::Canceled
    )
}

/// Commits `tx` and synchronizes the in-process credential cache under a strict
/// lock hierarchy (`SQLite write lock -> SESSION_CACHE_LOCK`). Because
/// `delete_job` commits its SQLite `DELETE` before locking `SESSION_CACHE_LOCK`,
/// a late write from a prior transaction can never repopulate the cache after a
/// delete. Terminal states (`Succeeded`/`Failed`/`Canceled`) always evict all
/// cached generations for `job_id`.
fn commit_tx_and_sync_session_secrets(
    tx: Transaction<'_>,
    job_id: &str,
    execution_generation: i64,
    status: &JobStatusKind,
    secrets: SessionOcrSecrets,
) -> Result<()> {
    let mut cache = session_ocr_secrets()
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner());
    tx.commit()?;
    if job_id.trim().is_empty() {
        return Ok(());
    }
    if is_terminal_status(status) {
        cache.retain(|(cached_id, _), _| cached_id != job_id);
        return Ok(());
    }
    // Remove superseded generations for this job.
    cache.retain(|(cached_id, cached_gen), _| {
        cached_id != job_id || *cached_gen >= execution_generation
    });
    if secrets.is_empty() {
        return Ok(());
    }
    if cache
        .keys()
        .any(|(cached_id, cached_gen)| cached_id == job_id && *cached_gen > execution_generation)
    {
        return Ok(());
    }
    let key = (job_id.to_string(), execution_generation);
    if cache.len() >= SESSION_OCR_CACHE_LIMIT && !cache.contains_key(&key) {
        if let Some(evict_key) = cache.keys().next().cloned() {
            cache.remove(&evict_key);
        }
    }
    cache.insert(key, secrets);
    Ok(())
}

pub(super) fn forget_session_ocr_secrets(job_id: &str) {
    if let Ok(mut cache) = session_ocr_secrets().lock() {
        cache.retain(|(cached_id, _), _| cached_id != job_id);
    }
}

/// Restore only the fields the redacted `request_json` no longer carries,
/// strictly matching `(job_id, execution_generation)`.
pub(super) fn restore_session_ocr_secrets(
    job_id: &str,
    execution_generation: i64,
    spec: &mut ResolvedJobSpec,
) {
    let cached = {
        let Ok(cache) = session_ocr_secrets().lock() else {
            return;
        };
        let Some(cached) = cache.get(&(job_id.to_string(), execution_generation)).cloned() else {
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

fn resolve_document_id_for_upload_in_tx(
    tx: &Transaction<'_>,
    upload_id: Option<&str>,
) -> Result<Option<String>> {
    let Some(upload_id) = upload_id.map(str::trim).filter(|value| !value.is_empty()) else {
        return Ok(None);
    };
    Ok(tx
        .query_row(
            "SELECT NULLIF(content_hash, '') FROM uploads WHERE upload_id = ?1",
            params![upload_id],
            |row| row.get(0),
        )
        .optional()?
        .flatten())
}

fn resolve_document_id_for_job_in_tx(
    tx: &Transaction<'_>,
    job_id: &str,
) -> Result<Option<String>> {
    Ok(tx
        .query_row(
            r#"
            SELECT COALESCE(
                NULLIF(j.document_id, ''),
                (SELECT NULLIF(u.content_hash, '') FROM uploads u WHERE u.upload_id = j.upload_id)
            )
            FROM jobs j WHERE j.job_id = ?1
            "#,
            params![job_id],
            |row| row.get(0),
        )
        .optional()?
        .flatten())
}

fn is_document_deleting_in_tx(tx: &Transaction<'_>, document_id: &str) -> Result<bool> {
    let exists: Option<i64> = tx
        .query_row(
            "SELECT 1 FROM deleting_documents WHERE document_id = ?1",
            params![document_id],
            |row| row.get(0),
        )
        .optional()?;
    Ok(exists.is_some())
}

impl Db {
    /// Atomically reserves a brand-new `job_id` before any job directory or
    /// config file is written. Returns `Ok(false)` without touching the
    /// existing row or in-process credential cache if `job_id` already exists
    /// or its target document is currently being deleted.
    pub fn reserve_new_job(&self, job: &JobSnapshot) -> Result<bool> {
        Ok(self.reserve_new_job_checked(job)? == ReserveJobOutcome::Reserved)
    }

    /// Same as [`Self::reserve_new_job`], distinguishing `job_id` collisions
    /// from an active document deletion lock.
    pub fn reserve_new_job_checked(&self, job: &JobSnapshot) -> Result<ReserveJobOutcome> {
        let prepared = prepare_job_write_with_artifacts(self, job, false)?;
        let job_id = prepared.job.job_id.clone();
        let execution_generation = prepared.job.execution_generation;
        let status = prepared.job.status.clone();
        let upload_id = prepared.job.upload_id.clone();
        let session_secrets = prepared.session_secrets.clone();
        let mut conn = self.connect()?;
        let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
        let document_id = resolve_document_id_for_upload_in_tx(&tx, upload_id.as_deref())?;
        if let Some(doc_id) = document_id.as_deref() {
            if is_document_deleting_in_tx(&tx, doc_id)? {
                return Ok(ReserveJobOutcome::DocumentDeleting {
                    document_id: doc_id.to_string(),
                });
            }
        }
        let exists: Option<i64> = tx
            .query_row(
                "SELECT 1 FROM jobs WHERE job_id = ?1",
                params![job_id],
                |row| row.get(0),
            )
            .optional()?;
        if exists.is_some() {
            return Ok(ReserveJobOutcome::JobIdConflict);
        }
        insert_new_prepared_job(&tx, prepared, document_id.as_deref())?;
        commit_tx_and_sync_session_secrets(
            tx,
            &job_id,
            execution_generation,
            &status,
            session_secrets,
        )?;
        Ok(ReserveJobOutcome::Reserved)
    }

    /// Explicitly creates an OCR child job row using a conflict-safe plain
    /// `INSERT` (never UPSERT) only if:
    /// - its parent job still exists in `parent_generation` and is not `Canceled`;
    /// - its owning document is not currently marked for deletion;
    /// - `child.job_id` does not already exist (whether active, completed,
    ///   canceled, or belonging to another document).
    pub fn create_ocr_child_job(
        &self,
        parent_job_id: &str,
        parent_generation: i64,
        child: &JobSnapshot,
    ) -> Result<bool> {
        let prepared = prepare_job_write_with_artifacts(self, child, false)?;
        let child_job_id = prepared.job.job_id.clone();
        let execution_generation = prepared.job.execution_generation;
        let status = prepared.job.status.clone();
        let session_secrets = prepared.session_secrets.clone();
        let mut conn = self.connect()?;
        let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
        let parent: Option<(i64, String)> = tx
            .query_row(
                "SELECT execution_generation, status_json FROM jobs WHERE job_id = ?1",
                params![parent_job_id],
                |row| Ok((row.get::<_, Option<i64>>(0)?.unwrap_or(1), row.get(1)?)),
            )
            .optional()?;
        let Some((parent_db_gen, parent_status_json)) = parent else {
            return Ok(false);
        };
        if parent_db_gen != parent_generation {
            return Ok(false);
        }
        let parent_status = serde_json::from_str::<JobStatusKind>(&parent_status_json).ok();
        if matches!(parent_status, Some(JobStatusKind::Canceled)) {
            return Ok(false);
        }
        let parent_doc_id = resolve_document_id_for_job_in_tx(&tx, parent_job_id)?;
        if let Some(doc_id) = parent_doc_id.as_deref() {
            if is_document_deleting_in_tx(&tx, doc_id)? {
                return Ok(false);
            }
        }
        let child_exists: Option<i64> = tx
            .query_row(
                "SELECT 1 FROM jobs WHERE job_id = ?1",
                params![child_job_id],
                |row| row.get(0),
            )
            .optional()?;
        if child_exists.is_some() {
            return Ok(false);
        }
        insert_new_prepared_job(&tx, prepared, parent_doc_id.as_deref())?;
        commit_tx_and_sync_session_secrets(
            tx,
            &child_job_id,
            execution_generation,
            &status,
            session_secrets,
        )?;
        Ok(true)
    }

    /// Explicit upsert for initial job seeding / fixtures. Respects generation
    /// and same-generation `Canceled` guards when a row already exists.
    pub fn save_job(&self, job: &JobSnapshot) -> Result<()> {
        let prepared = prepare_job_write_with_artifacts(self, job, true)?;
        let job_id = prepared.job.job_id.clone();
        let execution_generation = prepared.job.execution_generation;
        let status = prepared.job.status.clone();
        let session_secrets = prepared.session_secrets.clone();
        let mut conn = self.connect()?;
        let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
        let existing: Option<(i64, String)> = tx
            .query_row(
                "SELECT execution_generation, status_json FROM jobs WHERE job_id = ?1",
                params![job_id],
                |row| Ok((row.get::<_, Option<i64>>(0)?.unwrap_or(1), row.get(1)?)),
            )
            .optional()?;
        if let Some((db_gen, db_status_json)) = existing {
            if is_stale_or_canceled_write(
                db_gen,
                &db_status_json,
                prepared.job.execution_generation,
                &prepared.job.status,
            ) {
                return Ok(());
            }
        }
        persist_prepared_job(&tx, prepared)?;
        commit_tx_and_sync_session_secrets(
            tx,
            &job_id,
            execution_generation,
            &status,
            session_secrets,
        )?;
        Ok(())
    }

    /// Persist runtime state updates (logs, stage, progress) for non-terminal
    /// jobs without scanning the filesystem via `collect_job_artifact_entries`
    /// or rewriting `job_artifact_entries`. Refuses to resurrect deleted rows.
    pub fn save_job_runtime_progress(&self, job: &JobSnapshot) -> Result<()> {
        let _ = self.save_job_guarded(job, false)?;
        Ok(())
    }

    /// Persists runtime updates for an **already existing** job row only if
    /// the row still exists and its `execution_generation` has not been
    /// superseded by a newer cancel or in-place rerun (and preserves the
    /// same-generation `Canceled` guard). Returns `Ok(false)` if the row was
    /// deleted, the write was rejected as stale, or an in-place rerun attempts
    /// to reactivate a job whose document is currently being deleted.
    pub fn save_job_guarded(
        &self,
        job: &JobSnapshot,
        sync_artifact_entries: bool,
    ) -> Result<bool> {
        let prepared = prepare_job_write_with_artifacts(self, job, sync_artifact_entries)?;
        let job_id = prepared.job.job_id.clone();
        let execution_generation = prepared.job.execution_generation;
        let status = prepared.job.status.clone();
        let session_secrets = prepared.session_secrets.clone();
        let mut conn = self.connect()?;
        let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
        let existing: Option<(i64, String)> = tx
            .query_row(
                "SELECT execution_generation, status_json FROM jobs WHERE job_id = ?1",
                params![job_id],
                |row| Ok((row.get::<_, Option<i64>>(0)?.unwrap_or(1), row.get(1)?)),
            )
            .optional()?;
        let Some((db_gen, db_status_json)) = existing else {
            return Ok(false);
        };
        if is_stale_or_canceled_write(
            db_gen,
            &db_status_json,
            prepared.job.execution_generation,
            &prepared.job.status,
        ) {
            return Ok(false);
        }
        // Block in-place reactivation (terminal -> Queued/Running) if the owning
        // document is currently locked for deletion.
        let db_status = serde_json::from_str::<JobStatusKind>(&db_status_json).ok();
        let is_reactivating = db_status.as_ref().is_some_and(is_terminal_status)
            && matches!(status, JobStatusKind::Queued | JobStatusKind::Running);
        if is_reactivating {
            if let Some(doc_id) = resolve_document_id_for_job_in_tx(&tx, &job_id)? {
                if is_document_deleting_in_tx(&tx, &doc_id)? {
                    return Ok(false);
                }
            }
        }
        let updated = update_prepared_job(&tx, prepared)?;
        if !updated {
            return Ok(false);
        }
        commit_tx_and_sync_session_secrets(
            tx,
            &job_id,
            execution_generation,
            &status,
            session_secrets,
        )?;
        Ok(true)
    }

    /// Atomically transitions a `Queued`/`Running` job to `Canceled` while
    /// incrementing `execution_generation` so any late worker exit from the
    /// prior generation cannot overwrite the canceled state.
    ///
    /// Returns `Ok(None)` when cancel succeeded, or `Ok(Some(existing))` if
    /// the job had already reached a terminal state.
    pub fn cancel_job_atomically(&self, job: &mut JobSnapshot) -> Result<Option<JobSnapshot>> {
        let (existing_terminal, _previous_pid, _previous_created_at) =
            self.cancel_job_atomically_with_pid(job)?;
        Ok(existing_terminal)
    }

    /// Same as [`Self::cancel_job_atomically`], additionally returning the
    /// `pid` and `pid_created_at` stored in SQLite right before the atomic
    /// transition so callers can terminate any worker that registered its PID
    /// right before cancel.
    pub fn cancel_job_atomically_with_pid(
        &self,
        job: &mut JobSnapshot,
    ) -> Result<(Option<JobSnapshot>, Option<u32>, Option<u64>)> {
        match self.cancel_job_atomically_inner(job, false)? {
            Some(outcome) => Ok(outcome),
            None => anyhow::bail!("job not found: {}", job.job_id),
        }
    }

    /// Same as [`Self::cancel_job_atomically_with_pid`], returning `Ok(None)`
    /// ONLY when the job row genuinely does not exist in SQLite, while
    /// propagating real database errors as `Err(...)`.
    ///
    /// Preserves the pending-exit `pid` and `pid_created_at` in SQLite until
    /// the caller confirms process exit and clears them conditionally via
    /// [`Self::clear_job_pid_for_generation`].
    pub fn cancel_job_atomically_for_delete(
        &self,
        job: &mut JobSnapshot,
    ) -> Result<Option<(Option<JobSnapshot>, Option<u32>, Option<u64>)>> {
        self.cancel_job_atomically_inner(job, true)
    }

    fn cancel_job_atomically_inner(
        &self,
        job: &mut JobSnapshot,
        preserve_existing_pid: bool,
    ) -> Result<Option<(Option<JobSnapshot>, Option<u32>, Option<u64>)>> {
        let mut conn = self.connect()?;
        let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
        let existing: Option<(i64, String, Option<i64>, Option<i64>)> = tx
            .query_row(
                "SELECT execution_generation, status_json, pid, pid_created_at FROM jobs WHERE job_id = ?1",
                params![job.job_id],
                |row| {
                    Ok((
                        row.get::<_, Option<i64>>(0)?.unwrap_or(1),
                        row.get(1)?,
                        row.get(2)?,
                        row.get(3)?,
                    ))
                },
            )
            .optional()?;
        let Some((db_gen, db_status_json, db_pid, db_pid_created_at)) = existing else {
            return Ok(None);
        };
        let previous_pid = db_pid.map(|value| value as u32);
        let previous_pid_created_at = db_pid_created_at.map(|value| value as u64);
        let db_status = serde_json::from_str::<JobStatusKind>(&db_status_json)?;
        if !matches!(db_status, JobStatusKind::Queued | JobStatusKind::Running) {
            drop(tx);
            drop(conn);
            return Ok(Some((
                self.get_job_optional(&job.job_id)?,
                previous_pid,
                previous_pid_created_at,
            )));
        }
        job.execution_generation = db_gen.saturating_add(1);
        job.status = JobStatusKind::Canceled;
        if preserve_existing_pid {
            if let Some(pid) = previous_pid {
                job.pid = Some(pid);
                job.pid_created_at = previous_pid_created_at.or(job.pid_created_at);
            }
        }
        let prepared = prepare_job_write_with_artifacts(self, job, true)?;
        let job_id = prepared.job.job_id.clone();
        let execution_generation = prepared.job.execution_generation;
        let status = prepared.job.status.clone();
        let session_secrets = prepared.session_secrets.clone();
        update_prepared_job(&tx, prepared)?;
        commit_tx_and_sync_session_secrets(
            tx,
            &job_id,
            execution_generation,
            &status,
            session_secrets,
        )?;
        Ok(Some((None, previous_pid, previous_pid_created_at)))
    }

    pub(crate) fn save_derived_job(
        &self,
        job: &JobSnapshot,
        source_job_id: &str,
    ) -> Result<crate::db::DerivedRunWrite> {
        let prepared = prepare_job_write(self, job)?;
        let job_id = prepared.job.job_id.clone();
        let execution_generation = prepared.job.execution_generation;
        let status = prepared.job.status.clone();
        let upload_id = prepared.job.upload_id.clone();
        let session_secrets = prepared.session_secrets.clone();
        let mut conn = self.connect()?;
        let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
        let document_id = match resolve_document_id_for_job_in_tx(&tx, source_job_id)? {
            Some(doc_id) => Some(doc_id),
            None => resolve_document_id_for_upload_in_tx(&tx, upload_id.as_deref())?,
        };
        if let Some(doc_id) = document_id.as_deref() {
            if is_document_deleting_in_tx(&tx, doc_id)? {
                return Ok(crate::db::DerivedRunWrite::DocumentDeleting {
                    document_id: doc_id.to_string(),
                });
            }
        }
        if let Some(active_job_id) =
            active_derived_job_in_transaction(&tx, source_job_id, &job_id)?
        {
            return Ok(crate::db::DerivedRunWrite::SourceBusy { active_job_id });
        }
        let exists: Option<i64> = tx
            .query_row(
                "SELECT 1 FROM jobs WHERE job_id = ?1",
                params![job_id],
                |row| row.get(0),
            )
            .optional()?;
        if exists.is_some() {
            return Ok(crate::db::DerivedRunWrite::JobIdConflict);
        }
        insert_new_prepared_job(&tx, prepared, document_id.as_deref())?;
        tx.execute(
            "INSERT INTO job_derivations (job_id, source_job_id, created_at) VALUES (?1, ?2, ?3)",
            params![job_id, source_job_id, crate::models::domain::now_iso()],
        )?;
        commit_tx_and_sync_session_secrets(
            tx,
            &job_id,
            execution_generation,
            &status,
            session_secrets,
        )?;
        Ok(crate::db::DerivedRunWrite::Started)
    }
}

fn is_stale_or_canceled_write(
    db_gen: i64,
    db_status_json: &str,
    candidate_gen: i64,
    candidate_status: &JobStatusKind,
) -> bool {
    if db_gen > candidate_gen {
        return true;
    }
    if db_gen == candidate_gen {
        let db_status = serde_json::from_str::<JobStatusKind>(db_status_json).ok();
        if matches!(db_status, Some(JobStatusKind::Canceled))
            && !matches!(candidate_status, JobStatusKind::Canceled)
        {
            return true;
        }
    }
    false
}

pub(crate) struct PreparedJobWrite {
    job: JobSnapshot,
    artifacts_json: Option<String>,
    artifact_entries: Option<Vec<JobArtifactRecord>>,
    request_json: String,
    runtime_json: Option<String>,
    failure_json: Option<String>,
    session_secrets: SessionOcrSecrets,
}

pub(crate) fn prepare_job_write(db: &Db, job: &JobSnapshot) -> Result<PreparedJobWrite> {
    prepare_job_write_with_artifacts(db, job, true)
}

fn redact_serializable<T>(value: &T, secrets: &[String]) -> Option<T>
where
    T: serde::Serialize + serde::de::DeserializeOwned,
{
    let raw = serde_json::to_value(value).ok()?;
    let redacted = redact_json_value(&raw, secrets);
    serde_json::from_value(redacted).ok()
}

fn prepare_job_write_with_artifacts(
    db: &Db,
    job: &JobSnapshot,
    sync_artifact_entries: bool,
) -> Result<PreparedJobWrite> {
    let mut stored_job = job.clone();
    let session_secrets = extract_session_ocr_secrets(&stored_job.request_payload);
    // Persist error/stage_detail/log/failure/runtime fields already redacted
    // BEFORE `sync_runtime_state()` snapshots `stage_detail` / `failure` into
    // `runtime.stage_history` and `runtime.final_failure_summary`.
    let secrets = sensitive_values(&stored_job.request_payload);
    if !secrets.is_empty() {
        stored_job.error = redact_optional_text(stored_job.error.as_deref(), &secrets);
        stored_job.stage_detail =
            redact_optional_text(stored_job.stage_detail.as_deref(), &secrets);
        stored_job.log_tail = stored_job
            .log_tail
            .iter()
            .map(|line| redact_text(line, &secrets))
            .collect();
        if let Some(failure) = stored_job.failure.as_ref() {
            if let Some(redacted) = redact_serializable::<JobFailureInfo>(failure, &secrets) {
                stored_job.failure = Some(redacted);
            }
        }
        if let Some(runtime) = stored_job.runtime.as_ref() {
            if let Some(redacted) = redact_serializable::<JobRuntimeInfo>(runtime, &secrets) {
                stored_job.runtime = Some(redacted);
            }
        }
    }
    stored_job.sync_runtime_state();
    normalize_job_paths_for_storage(&db.data_root, &mut stored_job)?;

    let runtime_json = stored_job
        .runtime
        .as_ref()
        .map(|runtime| -> Result<String> {
            let value = serde_json::to_value(runtime)?;
            Ok(serde_json::to_string(&redact_json_value(&value, &secrets))?)
        })
        .transpose()?;
    let failure_json = stored_job
        .failure
        .as_ref()
        .map(|failure| -> Result<String> {
            let value = serde_json::to_value(failure)?;
            Ok(serde_json::to_string(&redact_json_value(&value, &secrets))?)
        })
        .transpose()?;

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
        runtime_json,
        failure_json,
        job: stored_job,
        session_secrets,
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
        if let Some(options) = ocr.get_mut("options") {
            *options = strip_sensitive_keys_in_value(options, &secrets);
        }
    }
    if let Some(translation) = value.get_mut("translation").and_then(Value::as_object_mut) {
        translation.insert("api_key".to_string(), Value::String(String::new()));
        if let Some(options) = translation.get_mut("options") {
            *options = strip_sensitive_keys_in_value(options, &secrets);
        }
    }
    let redacted = redact_request_strings(value, &secrets);
    Ok(serde_json::to_string(&redacted)?)
}

fn insert_new_prepared_job(
    tx: &Transaction<'_>,
    prepared: PreparedJobWrite,
    document_id: Option<&str>,
) -> Result<()> {
    let PreparedJobWrite {
        job: stored_job,
        artifacts_json,
        artifact_entries,
        request_json,
        runtime_json,
        failure_json,
        session_secrets: _,
    } = prepared;
    tx.execute(
        r#"
        INSERT INTO jobs (
            job_id, workflow, status_json, created_at, updated_at, started_at, finished_at,
            upload_id, pid, pid_created_at, command_json, request_json, error, stage, stage_detail,
            progress_current, progress_total, log_tail_json, result_json, runtime_json, failure_json,
            document_id, execution_generation
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
            stored_job.pid_created_at.map(|v| v as i64),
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
            document_id,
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

pub(crate) fn persist_prepared_job(tx: &Transaction<'_>, prepared: PreparedJobWrite) -> Result<()> {
    let PreparedJobWrite {
        job: stored_job,
        artifacts_json,
        artifact_entries,
        request_json,
        runtime_json,
        failure_json,
        session_secrets: _,
    } = prepared;
    tx.execute(
        r#"
        INSERT INTO jobs (
            job_id, workflow, status_json, created_at, updated_at, started_at, finished_at,
            upload_id, pid, pid_created_at, command_json, request_json, error, stage, stage_detail,
            progress_current, progress_total, log_tail_json, result_json, runtime_json, failure_json,
            execution_generation
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(job_id) DO UPDATE SET
            workflow=excluded.workflow,
            status_json=excluded.status_json,
            created_at=excluded.created_at,
            updated_at=excluded.updated_at,
            started_at=excluded.started_at,
            finished_at=excluded.finished_at,
            upload_id=excluded.upload_id,
            pid=excluded.pid,
            pid_created_at=excluded.pid_created_at,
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
            stored_job.pid_created_at.map(|v| v as i64),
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

fn update_prepared_job(tx: &Transaction<'_>, prepared: PreparedJobWrite) -> Result<bool> {
    let PreparedJobWrite {
        job: stored_job,
        artifacts_json,
        artifact_entries,
        request_json,
        runtime_json,
        failure_json,
        session_secrets: _,
    } = prepared;
    let changed = tx.execute(
        r#"
        UPDATE jobs SET
            workflow = ?2,
            status_json = ?3,
            created_at = ?4,
            updated_at = ?5,
            started_at = ?6,
            finished_at = ?7,
            upload_id = ?8,
            pid = ?9,
            pid_created_at = ?10,
            command_json = ?11,
            request_json = ?12,
            error = ?13,
            stage = ?14,
            stage_detail = ?15,
            progress_current = ?16,
            progress_total = ?17,
            log_tail_json = ?18,
            result_json = ?19,
            runtime_json = ?20,
            failure_json = ?21,
            execution_generation = ?22
        WHERE job_id = ?1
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
            stored_job.pid_created_at.map(|v| v as i64),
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
    if changed == 0 {
        return Ok(false);
    }
    persist_job_artifacts(
        tx,
        &stored_job.job_id,
        artifacts_json,
        artifact_entries.as_deref(),
    )?;
    Ok(true)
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

#[cfg(test)]
mod tests {
    use std::fs;
    use std::path::PathBuf;

    use super::*;
    use crate::models::domain::{JobFailureInfo, JobRawDiagnostic, JobStatusKind, WorkflowKind};
    use crate::models::request::CreateJobInput;

    fn test_db(name: &str) -> (Db, PathBuf) {
        let root = std::env::temp_dir().join(format!(
            "rust-api-job-writes-{name}-{}-{}",
            std::process::id(),
            fastrand::u64(..)
        ));
        let data_root = root.join("data");
        fs::create_dir_all(&data_root).expect("create data root");
        let db = Db::new(data_root.join("db").join("jobs.db"), data_root.clone());
        db.init().expect("init db");
        (db, root)
    }

    #[test]
    fn save_job_guarded_refuses_to_resurrect_deleted_job_and_preserves_same_gen_cancel() {
        let (db, root) = test_db("no-resurrect");
        let mut job = JobSnapshot::new(
            "job-no-resurrect".to_string(),
            CreateJobInput::default(),
            vec!["python".to_string()],
        );
        job.status = JobStatusKind::Running;
        assert!(db.reserve_new_job(&job).unwrap());

        // Delete the job row; runtime progress update must NOT resurrect it.
        assert!(db.delete_job(&job.job_id).unwrap());
        job.stage_detail = Some("late progress".to_string());
        assert!(!db.save_job_guarded(&job, false).unwrap());
        assert!(db.get_job(&job.job_id).is_err());

        // Same-generation Canceled protection must remain intact.
        let mut canceled_job = JobSnapshot::new(
            "job-same-gen-cancel".to_string(),
            CreateJobInput::default(),
            vec!["python".to_string()],
        );
        canceled_job.status = JobStatusKind::Canceled;
        canceled_job.execution_generation = 2;
        db.save_job(&canceled_job).unwrap();

        let mut late_running = canceled_job.clone();
        late_running.status = JobStatusKind::Running;
        assert!(!db.save_job_guarded(&late_running, false).unwrap());
        assert_eq!(
            db.get_job("job-same-gen-cancel").unwrap().status,
            JobStatusKind::Canceled
        );

        let _ = fs::remove_dir_all(root);
    }

    #[test]
    fn create_ocr_child_job_inserts_for_active_parent_and_rejects_deleted_parent() {
        let (db, root) = test_db("ocr-child-create");
        let mut parent = JobSnapshot::new(
            "job-parent".to_string(),
            CreateJobInput::default(),
            vec!["python".to_string()],
        );
        parent.status = JobStatusKind::Running;
        assert!(db.reserve_new_job(&parent).unwrap());

        let mut child_input = CreateJobInput::default();
        child_input.workflow = WorkflowKind::Ocr;
        let child = JobSnapshot::new(
            "job-parent-ocr".to_string(),
            child_input.clone(),
            vec!["ocr".to_string()],
        );
        assert!(db
            .create_ocr_child_job(&parent.job_id, parent.execution_generation, &child)
            .unwrap());
        assert!(db.get_job("job-parent-ocr").is_ok());

        // Once parent is deleted, creating an OCR child must be refused.
        assert!(db.delete_job(&parent.job_id).unwrap());
        let orphan_child = JobSnapshot::new(
            "job-parent-ocr-2".to_string(),
            child_input,
            vec!["ocr".to_string()],
        );
        assert!(!db
            .create_ocr_child_job(&parent.job_id, parent.execution_generation, &orphan_child)
            .unwrap());
        assert!(db.get_job("job-parent-ocr-2").is_err());

        let _ = fs::remove_dir_all(root);
    }

    #[test]
    fn session_ocr_secrets_are_bound_to_committed_transaction_only() {
        let (db, root) = test_db("session-secrets-tx");
        let job_id = format!("job-secret-tx-{}", fastrand::u64(..));

        let mut input1 = CreateJobInput::default();
        input1.translation.api_key = "sk-good-gen1".to_string();
        input1.ocr.paddle_token = "paddle-good-gen1".to_string();
        let mut job1 = JobSnapshot::new(job_id.clone(), input1, vec!["python".to_string()]);
        job1.status = JobStatusKind::Running;
        assert!(db.reserve_new_job(&job1).unwrap());

        // Conflicting reserve_new_job with different secrets must NOT pollute cache.
        let mut input_conflict = CreateJobInput::default();
        input_conflict.translation.api_key = "sk-conflict-poison".to_string();
        input_conflict.ocr.paddle_token = "paddle-conflict-poison".to_string();
        let conflict_job =
            JobSnapshot::new(job_id.clone(), input_conflict, vec!["python".to_string()]);
        assert!(!db.reserve_new_job(&conflict_job).unwrap());

        let loaded = db.get_job(&job_id).unwrap();
        assert_eq!(loaded.request_payload.translation.api_key, "sk-good-gen1");
        assert_eq!(loaded.request_payload.ocr.paddle_token, "paddle-good-gen1");

        // Deleting the job forgets its in-process secrets.
        assert!(db.delete_job(&job_id).unwrap());
        let mut check_spec = ResolvedJobSpec::from_input(CreateJobInput::default());
        restore_session_ocr_secrets(&job_id, 1, &mut check_spec);
        assert!(check_spec.translation.api_key.is_empty());
        assert!(check_spec.ocr.paddle_token.is_empty());

        let _ = fs::remove_dir_all(root);
    }

    #[test]
    fn create_ocr_child_job_never_overwrites_existing_or_canceled_row() {
        let (db, root) = test_db("ocr-child-no-upsert");
        let mut parent = JobSnapshot::new(
            "job-parent-no-upsert".to_string(),
            CreateJobInput::default(),
            vec!["python".to_string()],
        );
        parent.status = JobStatusKind::Running;
        assert!(db.reserve_new_job(&parent).unwrap());

        let mut existing_input = CreateJobInput::default();
        existing_input.workflow = WorkflowKind::Ocr;
        let mut existing_child = JobSnapshot::new(
            "job-parent-no-upsert-ocr".to_string(),
            existing_input.clone(),
            vec!["ocr".to_string()],
        );
        existing_child.status = JobStatusKind::Canceled;
        existing_child.stage_detail = Some("previously canceled".to_string());
        db.save_job(&existing_child).unwrap();

        let mut replacement = JobSnapshot::new(
            "job-parent-no-upsert-ocr".to_string(),
            existing_input,
            vec!["ocr".to_string()],
        );
        replacement.status = JobStatusKind::Queued;
        replacement.stage_detail = Some("must not overwrite".to_string());
        assert!(
            !db.create_ocr_child_job(&parent.job_id, parent.execution_generation, &replacement)
                .unwrap(),
            "existing/canceled OCR child row must be rejected instead of UPSERTed"
        );
        let stored = db.get_job("job-parent-no-upsert-ocr").unwrap();
        assert_eq!(stored.status, JobStatusKind::Canceled);
        assert_eq!(stored.stage_detail.as_deref(), Some("previously canceled"));

        let _ = fs::remove_dir_all(root);
    }

    #[test]
    fn session_ocr_secrets_enforce_generation_match_and_evict_on_terminal_states() {
        let (db, root) = test_db("session-secrets-gen-terminal");
        let job_id = format!("job-secret-gen-{}", fastrand::u64(..));

        let mut input1 = CreateJobInput::default();
        input1.translation.api_key = "sk-gen1-secret".to_string();
        input1.ocr.paddle_token = "paddle-gen1-secret".to_string();
        let mut job = JobSnapshot::new(job_id.clone(), input1, vec!["python".to_string()]);
        job.status = JobStatusKind::Running;
        job.execution_generation = 1;
        assert!(db.reserve_new_job(&job).unwrap());

        // Matching generation restores secrets; mismatched generation does not.
        let mut spec_gen1 = ResolvedJobSpec::from_input(CreateJobInput::default());
        restore_session_ocr_secrets(&job_id, 1, &mut spec_gen1);
        assert_eq!(spec_gen1.translation.api_key, "sk-gen1-secret");
        assert_eq!(spec_gen1.ocr.paddle_token, "paddle-gen1-secret");

        let mut spec_gen2 = ResolvedJobSpec::from_input(CreateJobInput::default());
        restore_session_ocr_secrets(&job_id, 2, &mut spec_gen2);
        assert!(spec_gen2.translation.api_key.is_empty());
        assert!(spec_gen2.ocr.paddle_token.is_empty());

        // Transitioning to terminal (Succeeded/Failed/Canceled) evicts cached secrets.
        for terminal_status in [
            JobStatusKind::Succeeded,
            JobStatusKind::Failed,
            JobStatusKind::Canceled,
        ] {
            let tid = format!("job-term-{terminal_status:?}-{}", fastrand::u64(..));
            let mut t_input = CreateJobInput::default();
            t_input.translation.api_key = "sk-term-secret".to_string();
            let mut t_job = JobSnapshot::new(tid.clone(), t_input, vec!["python".to_string()]);
            t_job.status = JobStatusKind::Running;
            assert!(db.reserve_new_job(&t_job).unwrap());
            assert_eq!(
                db.get_job(&tid).unwrap().request_payload.translation.api_key,
                "sk-term-secret"
            );

            t_job.status = terminal_status;
            assert!(db.save_job_guarded(&t_job, true).unwrap());
            let mut after = ResolvedJobSpec::from_input(CreateJobInput::default());
            restore_session_ocr_secrets(&tid, t_job.execution_generation, &mut after);
            assert!(
                after.translation.api_key.is_empty(),
                "terminal status must evict cached session secrets"
            );
        }

        let _ = fs::remove_dir_all(root);
    }

    #[test]
    fn prepare_job_write_redacts_stage_detail_failure_runtime_and_translation_options() {
        let (db, root) = test_db("full-redaction");
        let mut input = CreateJobInput::default();
        input.translation.api_key = "sk-main-secret".to_string();
        input.translation.options.insert(
            "api_key".to_string(),
            Value::String("sk-opt-secret".to_string()),
        );
        input.translation.options.insert(
            "extra_headers".to_string(),
            serde_json::json!({
                "Authorization": "Bearer sk-header-secret",
                "X-Trace": "keep-me"
            }),
        );
        let mut job = JobSnapshot::new(
            "job-full-redaction".to_string(),
            input,
            vec!["python".to_string()],
        );
        job.status = JobStatusKind::Failed;
        job.stage = Some("translating".to_string());
        job.stage_detail = Some("failed with sk-main-secret and sk-opt-secret".to_string());
        job.error = Some("auth error Bearer sk-header-secret".to_string());
        job.log_tail = vec!["log line sk-opt-secret".to_string()];
        job.failure = Some(JobFailureInfo {
            stage: "translating".to_string(),
            category: "auth_failed".to_string(),
            summary: "bad key sk-main-secret".to_string(),
            raw_excerpt: Some("raw sk-opt-secret".to_string()),
            raw_error_excerpt: Some("err sk-header-secret".to_string()),
            raw_diagnostic: Some(JobRawDiagnostic {
                raw_exception_message: Some("exc sk-main-secret".to_string()),
                traceback: Some("tb sk-header-secret".to_string()),
                ..JobRawDiagnostic::default()
            }),
            ..JobFailureInfo::default()
        });
        db.save_job(&job).unwrap();

        let conn = rusqlite::Connection::open(root.join("data/db/jobs.db")).unwrap();
        let (request_json, stage_detail, error, runtime_json, failure_json): (
            String,
            Option<String>,
            Option<String>,
            Option<String>,
            Option<String>,
        ) = conn
            .query_row(
                "SELECT request_json, stage_detail, error, runtime_json, failure_json FROM jobs WHERE job_id = ?1",
                params!["job-full-redaction"],
                |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?, row.get(3)?, row.get(4)?)),
            )
            .unwrap();

        for (label, text) in [
            ("request_json", request_json.as_str()),
            ("stage_detail", stage_detail.as_deref().unwrap_or("")),
            ("error", error.as_deref().unwrap_or("")),
            ("runtime_json", runtime_json.as_deref().unwrap_or("")),
            ("failure_json", failure_json.as_deref().unwrap_or("")),
        ] {
            for secret in ["sk-main-secret", "sk-opt-secret", "sk-header-secret"] {
                assert!(
                    !text.contains(secret),
                    "{label} leaked secret {secret}: {text}"
                );
            }
        }
        assert!(request_json.contains("keep-me"));
        assert!(stage_detail.unwrap().contains("[REDACTED]"));
        assert!(runtime_json.unwrap().contains("[REDACTED]"));
        assert!(failure_json.unwrap().contains("[REDACTED]"));

        let _ = fs::remove_dir_all(root);
    }
}
