use std::path::Path;

use anyhow::Result;
use serde_json::Value;
use tracing::warn;

use crate::db::Db;
use crate::db::DerivedRunWrite;
use crate::models::api::{
    redact_json_value, redact_optional_text, redact_text, sensitive_values, JobEventRecord,
};
use crate::models::domain::JobStatusKind;
use crate::models::domain::{JobRuntimeState, JobSnapshot};
use crate::storage_paths::{resolve_data_path, resolve_job_root};
mod derivation;
mod jsonl;
pub(crate) use jsonl::repair_trailing_jsonl;

use derivation::{
    custom_event, derive_events, normalize_user_stage, progress_unit_for_event,
    user_stage_for_event, PendingJobEvent,
};
use jsonl::append_event_jsonl;

pub fn persist_job_with_resources(
    db: &Db,
    data_root: &Path,
    output_root: &Path,
    job: &JobSnapshot,
) -> Result<()> {
    let _ = persist_job_with_resources_guarded(db, data_root, output_root, job)?;
    Ok(())
}

/// Finalizes a job that was just atomically transitioned to `Canceled` in SQLite.
/// Uses the pre-cancel snapshot (`previous`) so cancel/terminal events
/// (`status_changed`, `job_terminal`, `stage_transition`) are emitted instead
/// of being dropped by comparing `Canceled` against `Canceled`.
pub fn finalize_canceled_job_with_resources(
    db: &Db,
    data_root: &Path,
    output_root: &Path,
    previous: &JobSnapshot,
    canceled_job: &mut JobSnapshot,
) -> Result<()> {
    let restore_result = restore_previous_output_on_failure(canceled_job, data_root);
    match restore_result {
        Ok(true) => {
            canceled_job.sync_runtime_state();
            let _ = db.save_job_guarded(canceled_job, true)?;
            emit_job_events_best_effort(db, data_root, output_root, Some(previous), canceled_job);
            Ok(())
        }
        Ok(false) => {
            emit_job_events_best_effort(db, data_root, output_root, Some(previous), canceled_job);
            Ok(())
        }
        Err(err) => {
            warn!(
                job_id = %canceled_job.job_id,
                error = %err,
                "failed to restore previous render artifacts on cancel; preserving backups"
            );
            emit_job_events_best_effort(db, data_root, output_root, Some(previous), canceled_job);
            Err(err)
        }
    }
}

/// Persists `job` only if its row still exists and its `execution_generation`
/// has not been superseded by a newer cancel or in-place rerun. Returns
/// `Ok(true)` if the write was applied, or `Ok(false)` if rejected as deleted
/// or stale (skipping backup restoration and event emission).
pub fn persist_job_with_resources_guarded(
    db: &Db,
    data_root: &Path,
    output_root: &Path,
    job: &JobSnapshot,
) -> Result<bool> {
    let Some(previous) = db.get_job(&job.job_id).ok() else {
        return Ok(false);
    };
    if previous.execution_generation > job.execution_generation {
        return Ok(false);
    }
    if previous.execution_generation == job.execution_generation
        && matches!(previous.status, JobStatusKind::Canceled)
        && !matches!(job.status, JobStatusKind::Canceled)
    {
        return Ok(false);
    }
    let mut current = job.clone();
    current.sync_runtime_state();
    let is_terminal = matches!(
        current.status,
        JobStatusKind::Succeeded | JobStatusKind::Failed | JobStatusKind::Canceled
    );
    // Commit to SQLite FIRST; only perform filesystem side effects (such as
    // restoring a previous output PDF backup) after DB confirms this write won.
    let applied = db.save_job_guarded(&current, is_terminal)?;
    if !applied {
        return Ok(false);
    }
    match restore_previous_output_on_failure(&mut current, data_root) {
        Ok(true) => {
            current.sync_runtime_state();
            let _ = db.save_job_guarded(&current, is_terminal)?;
        }
        Ok(false) => {
            if matches!(current.status, JobStatusKind::Succeeded) {
                cleanup_previous_render_backups(&current, data_root);
            }
        }
        Err(err) => {
            warn!(
                job_id = %current.job_id,
                error = %err,
                "failed to restore previous render artifacts; preserving backups"
            );
            emit_job_events_best_effort(db, data_root, output_root, Some(&previous), &current);
            return Err(err);
        }
    }
    emit_job_events_best_effort(db, data_root, output_root, Some(&previous), &current);
    Ok(true)
}

/// Explicitly inserts a newly created OCR child job if its parent job is still
/// active in the expected generation. Emits creation events only if the insert
/// committed.
pub fn persist_new_ocr_child_job_with_resources(
    db: &Db,
    data_root: &Path,
    output_root: &Path,
    parent_job: &JobSnapshot,
    child_job: &JobRuntimeState,
) -> Result<bool> {
    let mut current = child_job.snapshot();
    current.sync_runtime_state();
    let created = db.create_ocr_child_job(
        &parent_job.job_id,
        parent_job.execution_generation,
        &current,
    )?;
    if created {
        emit_job_events_best_effort(db, data_root, output_root, None, &current);
    }
    Ok(created)
}

pub fn persist_derived_job_with_resources(
    db: &Db,
    data_root: &Path,
    output_root: &Path,
    job: &JobSnapshot,
    source_job_id: &str,
) -> Result<DerivedRunWrite> {
    let mut current = job.clone();
    current.sync_runtime_state();
    let result = db.save_derived_job(&current, source_job_id)?;
    if result == DerivedRunWrite::Started {
        emit_job_events_best_effort(db, data_root, output_root, None, &current);
    }
    Ok(result)
}

#[derive(Debug, serde::Serialize, serde::Deserialize)]
struct RenderConfigBackupMeta {
    existed: bool,
    #[serde(default)]
    execution_generation: i64,
}

fn resolve_render_config_paths(
    job: &JobSnapshot,
    data_root: &Path,
) -> Option<(std::path::PathBuf, std::path::PathBuf, std::path::PathBuf)> {
    let config_path = job
        .artifacts
        .as_ref()
        .and_then(|artifacts| artifacts.render_config_json.as_deref())
        .and_then(|raw| resolve_data_path(data_root, raw).ok())
        .or_else(|| {
            resolve_job_root(job, data_root)
                .map(|root| root.join("artifacts").join("render_config.json"))
        })?;
    let backup_path = config_path.with_file_name("render_config.previous.json");
    let meta_path = config_path.with_file_name("render_config.previous.meta.json");
    Some((config_path, backup_path, meta_path))
}

fn resolve_rendered_dir(job: &JobSnapshot, data_root: &Path) -> Option<std::path::PathBuf> {
    if let Some(artifacts) = job.artifacts.as_ref() {
        for raw in [
            artifacts.output_pdf.as_deref(),
            artifacts.previous_output_pdf.as_deref(),
        ]
        .into_iter()
        .flatten()
        {
            if let Ok(resolved) = resolve_data_path(data_root, raw) {
                if let Some(parent) = resolved.parent() {
                    return Some(parent.to_path_buf());
                }
            }
        }
    }
    resolve_job_root(job, data_root).map(|root| root.join("rendered"))
}

/// Captures the pre-rerun state of `render_config.json` before overwriting it:
/// - If `render_config.json` exists, copies it to `render_config.previous.json`
///   and records `{"existed": true}` in `render_config.previous.meta.json`.
/// - If `render_config.json` does not exist (`NotFound`), removes any stale
///   backup and records `{"existed": false}` in `render_config.previous.meta.json`
///   so rollback deletes the newly written config instead of leaving it behind.
/// - Any other read failure (e.g. file lock, permission denied) aborts
///   preparation immediately with `Err`.
pub(crate) fn backup_render_config_for_rerun(
    config_path: &Path,
    backup_path: &Path,
    meta_path: &Path,
    execution_generation: i64,
) -> Result<()> {
    if let Some(parent) = meta_path.parent() {
        std::fs::create_dir_all(parent)?;
    }
    match std::fs::read(config_path) {
        Ok(bytes) => {
            std::fs::write(backup_path, &bytes)?;
            let meta = RenderConfigBackupMeta {
                existed: true,
                execution_generation,
            };
            if let Err(err) = std::fs::write(meta_path, serde_json::to_vec(&meta)?) {
                let _ = std::fs::remove_file(backup_path);
                return Err(err.into());
            }
            Ok(())
        }
        Err(err) if err.kind() == std::io::ErrorKind::NotFound => {
            if backup_path.exists() {
                std::fs::remove_file(backup_path)?;
            }
            let meta = RenderConfigBackupMeta {
                existed: false,
                execution_generation,
            };
            std::fs::write(meta_path, serde_json::to_vec(&meta)?)?;
            Ok(())
        }
        Err(err) => Err(anyhow::anyhow!(
            "read existing render_config.json failed ({}): {err}",
            config_path.display()
        )),
    }
}

/// Restores `render_config.json` from its backup/meta files.
/// Never deletes the backup or meta marker if restoration fails.
pub(crate) fn restore_render_config_backup_files(
    config_path: &Path,
    backup_path: &Path,
    meta_path: &Path,
) -> Result<bool> {
    if meta_path.is_file() {
        let meta_bytes = std::fs::read(meta_path).map_err(|err| {
            anyhow::anyhow!(
                "read render_config backup meta failed ({}): {err}",
                meta_path.display()
            )
        })?;
        let meta: RenderConfigBackupMeta = serde_json::from_slice(&meta_bytes).map_err(|err| {
            anyhow::anyhow!(
                "parse render_config backup meta failed ({}): {err}",
                meta_path.display()
            )
        })?;
        if !meta.existed {
            if config_path.exists() {
                std::fs::remove_file(config_path).map_err(|err| {
                    anyhow::anyhow!(
                        "remove newly created render_config.json failed ({}): {err}",
                        config_path.display()
                    )
                })?;
            }
            let _ = std::fs::remove_file(meta_path);
            if backup_path.exists() {
                let _ = std::fs::remove_file(backup_path);
            }
            return Ok(true);
        }
        let bytes = std::fs::read(backup_path).map_err(|err| {
            anyhow::anyhow!(
                "read render_config backup failed ({}): {err}",
                backup_path.display()
            )
        })?;
        std::fs::write(config_path, &bytes).map_err(|err| {
            anyhow::anyhow!(
                "restore render_config.json failed ({}): {err}",
                config_path.display()
            )
        })?;
        let _ = std::fs::remove_file(backup_path);
        let _ = std::fs::remove_file(meta_path);
        return Ok(true);
    }

    if !backup_path.is_file() {
        return Ok(false);
    }
    let bytes = std::fs::read(backup_path).map_err(|err| {
        anyhow::anyhow!(
            "read render_config backup failed ({}): {err}",
            backup_path.display()
        )
    })?;
    std::fs::write(config_path, &bytes).map_err(|err| {
        anyhow::anyhow!(
            "restore render_config.json failed ({}): {err}",
            config_path.display()
        )
    })?;
    let _ = std::fs::remove_file(backup_path);
    Ok(true)
}

fn restore_previous_render_config(job: &JobSnapshot, data_root: &Path) -> Result<bool> {
    let Some((config_path, backup_path, meta_path)) = resolve_render_config_paths(job, data_root)
    else {
        return Ok(false);
    };
    restore_render_config_backup_files(&config_path, &backup_path, &meta_path)
}

fn remove_path_tree(path: &Path) -> std::io::Result<()> {
    if !path.exists() {
        return Ok(());
    }
    if path.is_dir() {
        std::fs::remove_dir_all(path)
    } else {
        std::fs::remove_file(path)
    }
}

/// Restores `rendered/reader-layout` from `rendered/reader-layout.previous`
/// (directory) or deletes a newly created `rendered/reader-layout` when
/// `rendered/reader-layout.previous.absent` was recorded by the Python publisher.
/// Preserves the backup/marker on any failure.
fn restore_previous_reader_layout(job: &JobSnapshot, data_root: &Path) -> Result<bool> {
    let Some(rendered_dir) = resolve_rendered_dir(job, data_root) else {
        return Ok(false);
    };
    let layout_dir = rendered_dir.join("reader-layout");
    let backup_dir = rendered_dir.join("reader-layout.previous");
    let absent_marker = rendered_dir.join("reader-layout.previous.absent");

    if backup_dir.exists() {
        let displaced = rendered_dir.join(format!("reader-layout.rollback-{:016x}", fastrand::u64(..)));
        let moved_current = if layout_dir.exists() {
            std::fs::rename(&layout_dir, &displaced).map_err(|err| {
                anyhow::anyhow!(
                    "displace current reader-layout before rollback failed ({}): {err}",
                    layout_dir.display()
                )
            })?;
            true
        } else {
            false
        };
        if let Err(err) = std::fs::rename(&backup_dir, &layout_dir) {
            if moved_current {
                let _ = std::fs::rename(&displaced, &layout_dir);
            }
            return Err(anyhow::anyhow!(
                "restore reader-layout.previous failed ({}): {err}",
                backup_dir.display()
            ));
        }
        if moved_current {
            let _ = remove_path_tree(&displaced);
        }
        if absent_marker.exists() {
            let _ = std::fs::remove_file(&absent_marker);
        }
        return Ok(true);
    }

    if absent_marker.exists() {
        if layout_dir.exists() {
            remove_path_tree(&layout_dir).map_err(|err| {
                anyhow::anyhow!(
                    "remove newly published reader-layout during rollback failed ({}): {err}",
                    layout_dir.display()
                )
            })?;
        }
        let _ = std::fs::remove_file(&absent_marker);
        return Ok(true);
    }

    Ok(false)
}

fn cleanup_previous_render_backups(job: &JobSnapshot, data_root: &Path) {
    if let Some((_, backup_path, meta_path)) = resolve_render_config_paths(job, data_root) {
        if backup_path.exists() {
            let _ = std::fs::remove_file(&backup_path);
        }
        if meta_path.exists() {
            let _ = std::fs::remove_file(&meta_path);
        }
    }
    if let Some(rendered_dir) = resolve_rendered_dir(job, data_root) {
        let backup_dir = rendered_dir.join("reader-layout.previous");
        if backup_dir.exists() {
            let _ = remove_path_tree(&backup_dir);
        }
        let absent_marker = rendered_dir.join("reader-layout.previous.absent");
        if absent_marker.exists() {
            let _ = std::fs::remove_file(&absent_marker);
        }
    }
}

fn restore_previous_output_pdf(job: &mut JobSnapshot, data_root: &Path) -> Result<bool> {
    let Some(artifacts) = job.artifacts.as_mut() else {
        return Ok(false);
    };
    let Some(previous) = artifacts.previous_output_pdf.as_deref() else {
        return Ok(false);
    };
    let Ok(previous_path) = resolve_data_path(data_root, previous) else {
        return Ok(false);
    };
    if !previous_path.is_file() {
        return Ok(false);
    }
    if let Some(output) = artifacts.output_pdf.as_deref() {
        if let Ok(output_path) = resolve_data_path(data_root, output) {
            if output_path != previous_path {
                if output_path.exists() {
                    std::fs::remove_file(&output_path).map_err(|err| {
                        anyhow::anyhow!(
                            "remove newer output PDF before rollback failed ({}): {err}",
                            output_path.display()
                        )
                    })?;
                }
                std::fs::rename(&previous_path, &output_path).map_err(|err| {
                    anyhow::anyhow!(
                        "restore previous output PDF failed ({} -> {}): {err}",
                        previous_path.display(),
                        output_path.display()
                    )
                })?;
                artifacts.previous_output_pdf = None;
                return Ok(true);
            }
        }
    }
    artifacts.output_pdf = Some(previous.to_string());
    Ok(true)
}

fn restore_previous_output_on_failure(job: &mut JobSnapshot, data_root: &Path) -> Result<bool> {
    if !matches!(job.status, JobStatusKind::Failed | JobStatusKind::Canceled) {
        return Ok(false);
    }
    let mut restored_any = false;
    let mut errors = Vec::new();

    match restore_previous_render_config(job, data_root) {
        Ok(restored) => restored_any |= restored,
        Err(err) => errors.push(err.to_string()),
    }
    match restore_previous_reader_layout(job, data_root) {
        Ok(restored) => restored_any |= restored,
        Err(err) => errors.push(err.to_string()),
    }
    match restore_previous_output_pdf(job, data_root) {
        Ok(restored) => restored_any |= restored,
        Err(err) => errors.push(err.to_string()),
    }

    if !errors.is_empty() {
        anyhow::bail!("restore previous render artifacts failed: {}", errors.join("; "));
    }
    Ok(restored_any)
}

#[cfg(test)]
mod previous_output_tests {
    use super::restore_previous_output_on_failure;
    use crate::models::domain::{JobArtifacts, JobSnapshot, JobStatusKind};
    use crate::models::request::CreateJobInput;
    use std::fs;

    #[test]
    fn failed_or_canceled_render_repoints_output_to_existing_backup() {
        let root = std::env::temp_dir().join(format!("retainpdf-restore-{}", fastrand::u64(..)));
        let backup = root.join("jobs/job-a/rendered/book.previous.pdf");
        fs::create_dir_all(backup.parent().unwrap()).unwrap();
        fs::write(&backup, b"old").unwrap();
        for status in [JobStatusKind::Failed, JobStatusKind::Canceled] {
            let mut job = JobSnapshot::new("job-a".into(), CreateJobInput::default(), Vec::new());
            job.status = status;
            job.artifacts = Some(JobArtifacts {
                output_pdf: Some(
                    root.join("jobs/job-a/rendered/book.pdf")
                        .to_string_lossy()
                        .into_owned(),
                ),
                previous_output_pdf: Some(backup.to_string_lossy().into_owned()),
                ..JobArtifacts::default()
            });
            restore_previous_output_on_failure(&mut job, &root).unwrap();
            assert_eq!(
                job.artifacts.unwrap().output_pdf.as_deref(),
                Some(
                    root.join("jobs/job-a/rendered/book.pdf")
                        .to_string_lossy()
                        .as_ref()
                )
            );
            assert_eq!(
                fs::read(root.join("jobs/job-a/rendered/book.pdf")).unwrap(),
                b"old"
            );
        }
        let mut success = JobSnapshot::new("job-a".into(), CreateJobInput::default(), Vec::new());
        success.status = JobStatusKind::Succeeded;
        success.artifacts = Some(JobArtifacts {
            output_pdf: Some("new.pdf".into()),
            previous_output_pdf: Some(backup.to_string_lossy().into_owned()),
            ..JobArtifacts::default()
        });
        restore_previous_output_on_failure(&mut success, &root).unwrap();
        assert_eq!(
            success.artifacts.unwrap().output_pdf.as_deref(),
            Some("new.pdf")
        );
        fs::remove_dir_all(root).ok();
    }

    #[test]
    fn persist_job_skips_artifact_entries_while_non_terminal_and_syncs_on_terminal() {
        let root = std::env::temp_dir().join(format!(
            "retainpdf-nonterminal-artifacts-{}",
            fastrand::u64(..)
        ));
        let data_root = root.join("data");
        let output_root = data_root.join("jobs");
        let rendered_dir = output_root.join("job-nt").join("rendered");
        fs::create_dir_all(&rendered_dir).unwrap();
        let output_pdf = rendered_dir.join("out.pdf");
        fs::write(&output_pdf, b"%PDF-1.7").unwrap();
        let db = crate::db::Db::new(data_root.join("db").join("jobs.db"), data_root.clone());
        db.init().unwrap();

        let mut job = JobSnapshot::new("job-nt".into(), CreateJobInput::default(), Vec::new());
        job.status = JobStatusKind::Running;
        job.artifacts = Some(JobArtifacts {
            job_root: Some(output_root.join("job-nt").to_string_lossy().into_owned()),
            output_pdf: Some(output_pdf.to_string_lossy().into_owned()),
            ..JobArtifacts::default()
        });
        assert!(db.reserve_new_job(&job).unwrap());

        super::persist_job_with_resources(&db, &data_root, &output_root, &job).unwrap();
        assert!(
            db.list_job_artifact_entries("job-nt").unwrap().is_empty(),
            "non-terminal runtime persist must skip full artifact stat + table rewrite"
        );

        job.status = JobStatusKind::Succeeded;
        super::persist_job_with_resources(&db, &data_root, &output_root, &job).unwrap();
        let entries = db.list_job_artifact_entries("job-nt").unwrap();
        assert!(
            entries
                .iter()
                .any(|item| item.artifact_key == "translated_pdf"),
            "terminal persist must sync job_artifact_entries"
        );
        fs::remove_dir_all(root).ok();
    }

    #[test]
    fn stale_or_deleted_persist_does_not_restore_previous_output_pdf() {
        let root = std::env::temp_dir().join(format!(
            "retainpdf-stale-no-restore-{}",
            fastrand::u64(..)
        ));
        let data_root = root.join("data");
        let output_root = data_root.join("jobs");
        let rendered_dir = output_root.join("job-stale-fs").join("rendered");
        fs::create_dir_all(&rendered_dir).unwrap();
        let output_pdf = rendered_dir.join("book.pdf");
        let backup_pdf = rendered_dir.join("book.previous.pdf");
        fs::write(&output_pdf, b"gen2-new-pdf").unwrap();
        fs::write(&backup_pdf, b"gen1-old-backup").unwrap();

        let db = crate::db::Db::new(data_root.join("db").join("jobs.db"), data_root.clone());
        db.init().unwrap();

        let mut gen2 =
            JobSnapshot::new("job-stale-fs".into(), CreateJobInput::default(), Vec::new());
        gen2.status = JobStatusKind::Running;
        gen2.execution_generation = 2;
        db.save_job(&gen2).unwrap();

        // Stale generation-1 failure attempts to persist: DB rejects, so backup must NOT clobber gen2 output.
        let mut stale_gen1 = gen2.clone();
        stale_gen1.execution_generation = 1;
        stale_gen1.status = JobStatusKind::Failed;
        stale_gen1.artifacts = Some(JobArtifacts {
            job_root: Some(output_root.join("job-stale-fs").to_string_lossy().into_owned()),
            output_pdf: Some(output_pdf.to_string_lossy().into_owned()),
            previous_output_pdf: Some(backup_pdf.to_string_lossy().into_owned()),
            ..JobArtifacts::default()
        });
        let applied =
            super::persist_job_with_resources_guarded(&db, &data_root, &output_root, &stale_gen1)
                .unwrap();
        assert!(!applied);
        assert_eq!(fs::read(&output_pdf).unwrap(), b"gen2-new-pdf");
        assert!(backup_pdf.is_file());

        // Deleted job attempt must also NOT resurrect or touch disk files.
        db.delete_job("job-stale-fs").unwrap();
        let mut deleted_fail = gen2.clone();
        deleted_fail.status = JobStatusKind::Failed;
        deleted_fail.artifacts = stale_gen1.artifacts.clone();
        let applied = super::persist_job_with_resources_guarded(
            &db,
            &data_root,
            &output_root,
            &deleted_fail,
        )
        .unwrap();
        assert!(!applied);
        assert!(db.get_job("job-stale-fs").is_err());
        assert_eq!(fs::read(&output_pdf).unwrap(), b"gen2-new-pdf");
        assert!(backup_pdf.is_file());

        fs::remove_dir_all(root).ok();
    }

    #[test]
    fn failed_or_canceled_render_restores_previous_render_config_alongside_pdf() {
        for terminal in [JobStatusKind::Failed, JobStatusKind::Canceled] {
            let root = std::env::temp_dir().join(format!(
                "retainpdf-restore-config-{terminal:?}-{}",
                fastrand::u64(..)
            ));
            let data_root = root.join("data");
            let output_root = data_root.join("jobs");
            let rendered_dir = output_root.join("job-cfg").join("rendered");
            let artifacts_dir = output_root.join("job-cfg").join("artifacts");
            fs::create_dir_all(&rendered_dir).unwrap();
            fs::create_dir_all(&artifacts_dir).unwrap();

            let output_pdf = rendered_dir.join("book.pdf");
            let backup_pdf = rendered_dir.join("book.previous.pdf");
            let render_cfg = artifacts_dir.join("render_config.json");
            let backup_cfg = artifacts_dir.join("render_config.previous.json");
            fs::write(&backup_pdf, b"old-pdf").unwrap();
            fs::write(&render_cfg, br#"{"render":{"body_font_size_factor":1.35}}"#).unwrap();
            fs::write(&backup_cfg, br#"{"render":{"body_font_size_factor":0.95}}"#).unwrap();

            let db = crate::db::Db::new(data_root.join("db").join("jobs.db"), data_root.clone());
            db.init().unwrap();

            let mut running =
                JobSnapshot::new("job-cfg".into(), CreateJobInput::default(), Vec::new());
            running.status = JobStatusKind::Running;
            running.artifacts = Some(JobArtifacts {
                job_root: Some(output_root.join("job-cfg").to_string_lossy().into_owned()),
                output_pdf: Some(output_pdf.to_string_lossy().into_owned()),
                previous_output_pdf: Some(backup_pdf.to_string_lossy().into_owned()),
                render_config_json: Some(render_cfg.to_string_lossy().into_owned()),
                ..JobArtifacts::default()
            });
            db.save_job(&running).unwrap();

            let mut finished = running.clone();
            finished.status = terminal;
            assert!(
                super::persist_job_with_resources_guarded(&db, &data_root, &output_root, &finished)
                    .unwrap()
            );
            assert_eq!(fs::read(&output_pdf).unwrap(), b"old-pdf");
            assert_eq!(
                fs::read_to_string(&render_cfg).unwrap(),
                r#"{"render":{"body_font_size_factor":0.95}}"#
            );
            assert!(!backup_cfg.exists());

            fs::remove_dir_all(root).ok();
        }
    }

    #[test]
    fn job_events_are_redacted_in_both_sqlite_and_jsonl() {
        let root = std::env::temp_dir().join(format!(
            "retainpdf-event-redaction-{}",
            fastrand::u64(..)
        ));
        let data_root = root.join("data");
        let output_root = data_root.join("jobs");
        let job_root = output_root.join("job-ev-redact");
        fs::create_dir_all(job_root.join("logs")).unwrap();
        let db = crate::db::Db::new(data_root.join("db").join("jobs.db"), data_root.clone());
        db.init().unwrap();

        let mut input = CreateJobInput::default();
        input.translation.api_key = "sk-ev-secret-111".to_string();
        input.ocr.paddle_token = "paddle-ev-secret-222".to_string();
        let mut initial = JobSnapshot::new("job-ev-redact".into(), input, Vec::new());
        initial.status = JobStatusKind::Running;
        initial.artifacts = Some(JobArtifacts {
            job_root: Some(job_root.to_string_lossy().into_owned()),
            ..JobArtifacts::default()
        });
        assert!(db.reserve_new_job(&initial).unwrap());

        let mut failed = initial.clone();
        failed.status = JobStatusKind::Failed;
        failed.stage = Some("failed".to_string());
        failed.stage_detail = Some("failed using sk-ev-secret-111".to_string());
        failed.error = Some("auth rejected paddle-ev-secret-222".to_string());
        failed.replace_failure_info(Some(crate::models::domain::JobFailureInfo {
            stage: "translation".to_string(),
            category: "auth_failed".to_string(),
            summary: "bad key sk-ev-secret-111".to_string(),
            raw_excerpt: Some("excerpt paddle-ev-secret-222".to_string()),
            raw_error_excerpt: Some("raw sk-ev-secret-111".to_string()),
            ..crate::models::domain::JobFailureInfo::default()
        }));

        assert!(
            super::persist_job_with_resources_guarded(&db, &data_root, &output_root, &failed)
                .unwrap()
        );
        super::record_custom_job_event_with_resources(
            &db,
            &data_root,
            &output_root,
            &failed,
            "error",
            "custom_diag",
            "custom message sk-ev-secret-111",
            Some(serde_json::json!({
                "raw_excerpt": "nested paddle-ev-secret-222",
                "authorization": "Bearer sk-ev-secret-111"
            })),
        );

        let db_events = db.list_job_events("job-ev-redact", 100, 0).unwrap();
        assert!(!db_events.is_empty());
        let db_serialized = serde_json::to_string(&db_events).unwrap();
        assert!(!db_serialized.contains("sk-ev-secret-111"), "SQLite events leaked translation key: {db_serialized}");
        assert!(!db_serialized.contains("paddle-ev-secret-222"), "SQLite events leaked paddle token: {db_serialized}");
        assert!(db_serialized.contains("[REDACTED]"));

        let jsonl_path = job_root.join("logs").join("events.jsonl");
        let jsonl_text = fs::read_to_string(&jsonl_path).expect("read events jsonl");
        assert!(!jsonl_text.contains("sk-ev-secret-111"), "JSONL events leaked translation key: {jsonl_text}");
        assert!(!jsonl_text.contains("paddle-ev-secret-222"), "JSONL events leaked paddle token: {jsonl_text}");
        assert!(jsonl_text.contains("[REDACTED]"));

        fs::remove_dir_all(root).ok();
    }

    #[test]
    fn missing_original_render_config_is_deleted_on_failure_and_read_error_aborts_backup() {
        let root = std::env::temp_dir().join(format!(
            "retainpdf-absent-cfg-{}",
            fastrand::u64(..)
        ));
        let data_root = root.join("data");
        let output_root = data_root.join("jobs");
        let job_root = output_root.join("job-absent-cfg");
        let rendered_dir = job_root.join("rendered");
        let artifacts_dir = job_root.join("artifacts");
        fs::create_dir_all(&rendered_dir).unwrap();
        fs::create_dir_all(&artifacts_dir).unwrap();

        let output_pdf = rendered_dir.join("book.pdf");
        let backup_pdf = rendered_dir.join("book.previous.pdf");
        let render_cfg = artifacts_dir.join("render_config.json");
        let backup_cfg = artifacts_dir.join("render_config.previous.json");
        let meta_cfg = artifacts_dir.join("render_config.previous.meta.json");
        fs::write(&backup_pdf, b"old-pdf").unwrap();

        // 1. Original render_config.json does NOT exist -> backup records existed=false.
        super::backup_render_config_for_rerun(&render_cfg, &backup_cfg, &meta_cfg, 2).unwrap();
        assert!(meta_cfg.is_file());
        assert!(!backup_cfg.exists());

        // Rerender writes new render_config.json (1.25), then fails.
        fs::write(&render_cfg, br#"{"render":{"body_font_size_factor":1.25}}"#).unwrap();

        let db = crate::db::Db::new(data_root.join("db").join("jobs.db"), data_root.clone());
        db.init().unwrap();
        let mut running =
            JobSnapshot::new("job-absent-cfg".into(), CreateJobInput::default(), Vec::new());
        running.status = JobStatusKind::Running;
        running.execution_generation = 2;
        running.artifacts = Some(JobArtifacts {
            job_root: Some(job_root.to_string_lossy().into_owned()),
            output_pdf: Some(output_pdf.to_string_lossy().into_owned()),
            previous_output_pdf: Some(backup_pdf.to_string_lossy().into_owned()),
            render_config_json: Some(render_cfg.to_string_lossy().into_owned()),
            ..JobArtifacts::default()
        });
        db.save_job(&running).unwrap();

        let mut failed = running.clone();
        failed.status = JobStatusKind::Failed;
        assert!(
            super::persist_job_with_resources_guarded(&db, &data_root, &output_root, &failed)
                .unwrap()
        );
        assert_eq!(fs::read(&output_pdf).unwrap(), b"old-pdf");
        assert!(
            !render_cfg.exists(),
            "newly created render_config.json must be removed on failure when original was absent"
        );
        assert!(!meta_cfg.exists());

        // 2. Real read error (non-NotFound, e.g. directory at config path) must abort backup!
        fs::create_dir_all(&render_cfg).unwrap();
        let err = super::backup_render_config_for_rerun(&render_cfg, &backup_cfg, &meta_cfg, 3)
            .expect_err("real read error must NOT be treated as NotFound");
        assert!(err.to_string().contains("read existing render_config.json failed"));

        fs::remove_dir_all(root).ok();
    }

    #[test]
    fn locked_render_config_restore_returns_error_and_preserves_sole_backup() {
        let root = std::env::temp_dir().join(format!(
            "retainpdf-locked-cfg-{}",
            fastrand::u64(..)
        ));
        let data_root = root.join("data");
        let output_root = data_root.join("jobs");
        let job_root = output_root.join("job-locked-cfg");
        let rendered_dir = job_root.join("rendered");
        let artifacts_dir = job_root.join("artifacts");
        fs::create_dir_all(&rendered_dir).unwrap();
        fs::create_dir_all(&artifacts_dir).unwrap();

        let output_pdf = rendered_dir.join("book.pdf");
        let backup_pdf = rendered_dir.join("book.previous.pdf");
        let render_cfg = artifacts_dir.join("render_config.json");
        let backup_cfg = artifacts_dir.join("render_config.previous.json");
        let meta_cfg = artifacts_dir.join("render_config.previous.meta.json");
        fs::write(&backup_pdf, b"old-pdf").unwrap();
        fs::write(&render_cfg, br#"{"render":{"body_font_size_factor":1.0}}"#).unwrap();
        super::backup_render_config_for_rerun(&render_cfg, &backup_cfg, &meta_cfg, 2).unwrap();
        fs::write(&render_cfg, br#"{"render":{"body_font_size_factor":1.25}}"#).unwrap();

        let db = crate::db::Db::new(data_root.join("db").join("jobs.db"), data_root.clone());
        db.init().unwrap();
        let mut running =
            JobSnapshot::new("job-locked-cfg".into(), CreateJobInput::default(), Vec::new());
        running.status = JobStatusKind::Running;
        running.execution_generation = 2;
        running.artifacts = Some(JobArtifacts {
            job_root: Some(job_root.to_string_lossy().into_owned()),
            output_pdf: Some(output_pdf.to_string_lossy().into_owned()),
            previous_output_pdf: Some(backup_pdf.to_string_lossy().into_owned()),
            render_config_json: Some(render_cfg.to_string_lossy().into_owned()),
            ..JobArtifacts::default()
        });
        db.save_job(&running).unwrap();

        // Block writes to render_config.json (exclusive Windows file lock / read-only on Unix).
        #[cfg(windows)]
        let lock_handle = {
            use std::os::windows::fs::OpenOptionsExt;
            fs::OpenOptions::new()
                .read(true)
                .write(true)
                .share_mode(0)
                .open(&render_cfg)
                .expect("acquire exclusive Windows file lock")
        };
        #[cfg(not(windows))]
        {
            let mut perms = fs::metadata(&render_cfg).unwrap().permissions();
            perms.set_readonly(true);
            fs::set_permissions(&render_cfg, perms).unwrap();
        }

        let mut failed = running.clone();
        failed.status = JobStatusKind::Failed;
        let result =
            super::persist_job_with_resources_guarded(&db, &data_root, &output_root, &failed);
        assert!(
            result.is_err(),
            "restore failure must return Err instead of silently succeeding"
        );
        assert!(
            backup_cfg.is_file(),
            "sole backup render_config.previous.json must NOT be deleted when restore fails"
        );
        assert!(meta_cfg.is_file());

        #[cfg(windows)]
        drop(lock_handle);
        #[cfg(not(windows))]
        {
            let mut perms = fs::metadata(&render_cfg).unwrap().permissions();
            perms.set_readonly(false);
            fs::set_permissions(&render_cfg, perms).unwrap();
        }

        // After releasing lock, retry restore succeeds and cleans up backup.
        assert!(super::restore_render_config_backup_files(&render_cfg, &backup_cfg, &meta_cfg).unwrap());
        assert_eq!(
            fs::read_to_string(&render_cfg).unwrap(),
            r#"{"render":{"body_font_size_factor":1.0}}"#
        );
        assert!(!backup_cfg.exists());
        assert!(!meta_cfg.exists());

        fs::remove_dir_all(root).ok();
    }

    #[test]
    fn publish_then_cancel_restores_pdf_reader_layout_and_config_and_success_cleans_all_backups() {
        // Subcase 1: rpr_fit -> rpr_fit publish-then-cancel restores PDF, reader-layout, and config together.
        {
            let root = std::env::temp_dir().join(format!(
                "retainpdf-pub-cancel-layout-{}",
                fastrand::u64(..)
            ));
            let data_root = root.join("data");
            let output_root = data_root.join("jobs");
            let job_root = output_root.join("job-pub-cancel");
            let rendered_dir = job_root.join("rendered");
            let artifacts_dir = job_root.join("artifacts");
            let layout_dir = rendered_dir.join("reader-layout");
            let layout_prev = rendered_dir.join("reader-layout.previous");
            fs::create_dir_all(&layout_dir).unwrap();
            fs::create_dir_all(&layout_prev).unwrap();
            fs::create_dir_all(&artifacts_dir).unwrap();

            let output_pdf = rendered_dir.join("book.pdf");
            let backup_pdf = rendered_dir.join("book.previous.pdf");
            let render_cfg = artifacts_dir.join("render_config.json");
            let backup_cfg = artifacts_dir.join("render_config.previous.json");
            let meta_cfg = artifacts_dir.join("render_config.previous.meta.json");

            // Simulate post-publish state: new PDF & new layout already published, old backups intact.
            fs::write(&output_pdf, b"gen2-new-pdf").unwrap();
            fs::write(&backup_pdf, b"gen1-old-pdf").unwrap();
            fs::write(layout_dir.join("manifest.json"), b"gen2-new-layout").unwrap();
            fs::write(layout_prev.join("manifest.json"), b"gen1-old-layout").unwrap();
            fs::write(&render_cfg, br#"{"factor":1.0}"#).unwrap();
            super::backup_render_config_for_rerun(&render_cfg, &backup_cfg, &meta_cfg, 2).unwrap();
            fs::write(&render_cfg, br#"{"factor":1.25}"#).unwrap();

            let db = crate::db::Db::new(data_root.join("db").join("jobs.db"), data_root.clone());
            db.init().unwrap();
            let mut running =
                JobSnapshot::new("job-pub-cancel".into(), CreateJobInput::default(), Vec::new());
            running.status = JobStatusKind::Running;
            running.execution_generation = 2;
            running.artifacts = Some(JobArtifacts {
                job_root: Some(job_root.to_string_lossy().into_owned()),
                output_pdf: Some(output_pdf.to_string_lossy().into_owned()),
                previous_output_pdf: Some(backup_pdf.to_string_lossy().into_owned()),
                render_config_json: Some(render_cfg.to_string_lossy().into_owned()),
                ..JobArtifacts::default()
            });
            db.save_job(&running).unwrap();

            let mut canceled = running.clone();
            canceled.status = JobStatusKind::Canceled;
            assert!(db.cancel_job_atomically(&mut canceled).unwrap().is_none());
            super::finalize_canceled_job_with_resources(
                &db,
                &data_root,
                &output_root,
                &running,
                &mut canceled,
            )
            .unwrap();

            assert_eq!(fs::read(&output_pdf).unwrap(), b"gen1-old-pdf");
            assert_eq!(
                fs::read(layout_dir.join("manifest.json")).unwrap(),
                b"gen1-old-layout"
            );
            assert_eq!(fs::read_to_string(&render_cfg).unwrap(), r#"{"factor":1.0}"#);
            assert!(!layout_prev.exists());
            assert!(!backup_cfg.exists());
            assert!(!meta_cfg.exists());
            assert!(!backup_pdf.exists());

            fs::remove_dir_all(root).ok();
        }

        // Subcase 2: typst -> rpr_fit publish-then-cancel removes newly created reader-layout via .absent marker.
        {
            let root = std::env::temp_dir().join(format!(
                "retainpdf-pub-cancel-absent-{}",
                fastrand::u64(..)
            ));
            let data_root = root.join("data");
            let output_root = data_root.join("jobs");
            let job_root = output_root.join("job-pub-absent");
            let rendered_dir = job_root.join("rendered");
            let layout_dir = rendered_dir.join("reader-layout");
            let absent_marker = rendered_dir.join("reader-layout.previous.absent");
            fs::create_dir_all(&layout_dir).unwrap();
            fs::write(layout_dir.join("manifest.json"), b"new-rpr-layout").unwrap();
            fs::write(&absent_marker, b"1").unwrap();
            let output_pdf = rendered_dir.join("book.pdf");
            let backup_pdf = rendered_dir.join("book.previous.pdf");
            fs::write(&output_pdf, b"new-pdf").unwrap();
            fs::write(&backup_pdf, b"old-typst-pdf").unwrap();

            let db = crate::db::Db::new(data_root.join("db").join("jobs.db"), data_root.clone());
            db.init().unwrap();
            let mut running =
                JobSnapshot::new("job-pub-absent".into(), CreateJobInput::default(), Vec::new());
            running.status = JobStatusKind::Running;
            running.artifacts = Some(JobArtifacts {
                job_root: Some(job_root.to_string_lossy().into_owned()),
                output_pdf: Some(output_pdf.to_string_lossy().into_owned()),
                previous_output_pdf: Some(backup_pdf.to_string_lossy().into_owned()),
                ..JobArtifacts::default()
            });
            db.save_job(&running).unwrap();

            let mut canceled = running.clone();
            canceled.status = JobStatusKind::Canceled;
            assert!(
                super::persist_job_with_resources_guarded(&db, &data_root, &output_root, &canceled)
                    .unwrap()
            );
            assert_eq!(fs::read(&output_pdf).unwrap(), b"old-typst-pdf");
            assert!(!layout_dir.exists(), "newly published reader-layout must be removed on cancel");
            assert!(!absent_marker.exists());

            fs::remove_dir_all(root).ok();
        }

        // Subcase 3: Succeeded cleans up render_config.previous.* and rendered/reader-layout.previous*
        {
            let root = std::env::temp_dir().join(format!(
                "retainpdf-success-cleanup-{}",
                fastrand::u64(..)
            ));
            let data_root = root.join("data");
            let output_root = data_root.join("jobs");
            let job_root = output_root.join("job-succ-clean");
            let rendered_dir = job_root.join("rendered");
            let artifacts_dir = job_root.join("artifacts");
            let layout_dir = rendered_dir.join("reader-layout");
            let layout_prev = rendered_dir.join("reader-layout.previous");
            let absent_marker = rendered_dir.join("reader-layout.previous.absent");
            fs::create_dir_all(&layout_dir).unwrap();
            fs::create_dir_all(&layout_prev).unwrap();
            fs::create_dir_all(&artifacts_dir).unwrap();
            fs::write(layout_dir.join("manifest.json"), b"new").unwrap();
            fs::write(layout_prev.join("manifest.json"), b"old").unwrap();
            fs::write(&absent_marker, b"1").unwrap();
            let output_pdf = rendered_dir.join("book.pdf");
            fs::write(&output_pdf, b"new-pdf").unwrap();
            let render_cfg = artifacts_dir.join("render_config.json");
            let backup_cfg = artifacts_dir.join("render_config.previous.json");
            let meta_cfg = artifacts_dir.join("render_config.previous.meta.json");
            fs::write(&render_cfg, br#"{"factor":1.0}"#).unwrap();
            super::backup_render_config_for_rerun(&render_cfg, &backup_cfg, &meta_cfg, 2).unwrap();

            let db = crate::db::Db::new(data_root.join("db").join("jobs.db"), data_root.clone());
            db.init().unwrap();
            let mut running =
                JobSnapshot::new("job-succ-clean".into(), CreateJobInput::default(), Vec::new());
            running.status = JobStatusKind::Running;
            running.artifacts = Some(JobArtifacts {
                job_root: Some(job_root.to_string_lossy().into_owned()),
                output_pdf: Some(output_pdf.to_string_lossy().into_owned()),
                render_config_json: Some(render_cfg.to_string_lossy().into_owned()),
                ..JobArtifacts::default()
            });
            db.save_job(&running).unwrap();

            let mut succeeded = running.clone();
            succeeded.status = JobStatusKind::Succeeded;
            assert!(
                super::persist_job_with_resources_guarded(&db, &data_root, &output_root, &succeeded)
                    .unwrap()
            );
            assert!(layout_dir.join("manifest.json").is_file());
            assert!(!layout_prev.exists());
            assert!(!absent_marker.exists());
            assert!(!backup_cfg.exists());
            assert!(!meta_cfg.exists());

            fs::remove_dir_all(root).ok();
        }
    }
}

pub fn persist_runtime_job_with_resources(
    db: &Db,
    data_root: &Path,
    output_root: &Path,
    job: &JobRuntimeState,
) -> Result<()> {
    let snapshot = job.snapshot();
    persist_job_with_resources(db, data_root, output_root, &snapshot)
}

pub fn persist_runtime_job_with_resources_guarded(
    db: &Db,
    data_root: &Path,
    output_root: &Path,
    job: &JobRuntimeState,
) -> Result<bool> {
    let snapshot = job.snapshot();
    persist_job_with_resources_guarded(db, data_root, output_root, &snapshot)
}

pub fn record_custom_job_event_with_resources(
    db: &Db,
    data_root: &Path,
    output_root: &Path,
    job: &JobSnapshot,
    level: &str,
    event: &str,
    message: impl Into<String>,
    payload: Option<Value>,
) {
    let pending = custom_event(job, level, event, message, payload);
    if let Err(err) = append_pending_event(db, data_root, output_root, job, pending) {
        warn!("failed to append job event for {}: {}", job.job_id, err);
    }
}

pub fn record_custom_runtime_event_with_resources(
    db: &Db,
    data_root: &Path,
    output_root: &Path,
    job: &JobSnapshot,
    level: &str,
    event: &str,
    message: impl Into<String>,
    payload: Option<Value>,
) {
    record_custom_job_event_with_resources(
        db,
        data_root,
        output_root,
        job,
        level,
        event,
        message,
        payload,
    );
}

fn emit_job_events_best_effort(
    db: &Db,
    data_root: &Path,
    output_root: &Path,
    previous: Option<&JobSnapshot>,
    current: &JobSnapshot,
) {
    let mut extra_secrets = previous
        .map(|prev| sensitive_values(&prev.request_payload))
        .unwrap_or_default();
    for secret in sensitive_values(&current.request_payload) {
        if !extra_secrets.contains(&secret) {
            extra_secrets.push(secret);
        }
    }
    for pending in derive_events(previous, current) {
        if let Err(err) = append_pending_event_with_secrets(
            db,
            data_root,
            output_root,
            current,
            pending,
            &extra_secrets,
        ) {
            warn!("failed to append job event for {}: {}", current.job_id, err);
        }
    }
}

fn redact_pending_event(
    mut pending: PendingJobEvent,
    secrets: &[String],
) -> PendingJobEvent {
    pending.stage_detail = redact_optional_text(pending.stage_detail.as_deref(), secrets);
    pending.message = redact_text(&pending.message, secrets);
    pending.payload = pending
        .payload
        .map(|value| redact_json_value(&value, secrets));
    pending
}

fn append_pending_event(
    db: &Db,
    data_root: &Path,
    output_root: &Path,
    job: &JobSnapshot,
    pending: PendingJobEvent,
) -> Result<JobEventRecord> {
    let secrets = sensitive_values(&job.request_payload);
    append_pending_event_with_secrets(db, data_root, output_root, job, pending, &secrets)
}

fn append_pending_event_with_secrets(
    db: &Db,
    data_root: &Path,
    output_root: &Path,
    job: &JobSnapshot,
    pending: PendingJobEvent,
    secrets: &[String],
) -> Result<JobEventRecord> {
    let pending = redact_pending_event(pending, secrets);
    let event = db.append_event(
        &job.job_id,
        &pending.level,
        pending.stage.clone(),
        pending.stage_detail.clone(),
        pending.provider.clone(),
        pending.provider_stage.clone(),
        &pending.event,
        Some(pending.event.clone()),
        &pending.message,
        pending.progress_current,
        pending.progress_total,
        pending.payload.clone(),
        pending.retry_count,
        pending.elapsed_ms,
    )?;
    let event = JobEventRecord {
        user_stage: pending
            .user_stage
            .clone()
            .map(normalize_user_stage)
            .or_else(|| user_stage_for_event(event.stage.as_deref())),
        substage: pending
            .substage
            .clone()
            .or_else(|| event.provider_stage.clone()),
        progress_unit: pending
            .progress_unit
            .clone()
            .or_else(|| progress_unit_for_event(event.stage.as_deref(), &event.event)),
        ..event
    };
    append_event_jsonl(data_root, output_root, job, &event)?;
    Ok(event)
}
