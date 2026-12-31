use std::path::Path;

use anyhow::Result;
use serde_json::Value;
use tracing::warn;

use crate::db::Db;
use crate::db::DerivedRunWrite;
use crate::models::api::JobEventRecord;
use crate::models::domain::JobStatusKind;
use crate::models::domain::{JobRuntimeState, JobSnapshot};
use crate::storage_paths::resolve_data_path;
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

/// Persists `job` only if its `execution_generation` has not been superseded by
/// a newer cancel or in-place rerun. Returns `Ok(true)` if the write was
/// applied, or `Ok(false)` if rejected as stale (skipping event emission and
/// backup restoration).
pub fn persist_job_with_resources_guarded(
    db: &Db,
    data_root: &Path,
    output_root: &Path,
    job: &JobSnapshot,
) -> Result<bool> {
    let previous = db.get_job(&job.job_id).ok();
    if let Some(prev) = previous.as_ref() {
        if prev.execution_generation > job.execution_generation {
            return Ok(false);
        }
        if prev.execution_generation == job.execution_generation
            && matches!(prev.status, JobStatusKind::Canceled)
            && !matches!(job.status, JobStatusKind::Canceled)
        {
            return Ok(false);
        }
    }
    let mut current = job.clone();
    restore_previous_output_on_failure(&mut current, data_root);
    current.sync_runtime_state();
    let is_terminal = matches!(
        current.status,
        JobStatusKind::Succeeded | JobStatusKind::Failed | JobStatusKind::Canceled
    );
    let applied = db.save_job_guarded(&current, is_terminal)?;
    if applied {
        emit_job_events_best_effort(db, data_root, output_root, previous.as_ref(), &current);
    }
    Ok(applied)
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

fn restore_previous_output_on_failure(job: &mut JobSnapshot, data_root: &Path) {
    if !matches!(job.status, JobStatusKind::Failed | JobStatusKind::Canceled) {
        return;
    }
    let Some(artifacts) = job.artifacts.as_mut() else {
        return;
    };
    let Some(previous) = artifacts.previous_output_pdf.as_deref() else {
        return;
    };
    let Ok(previous_path) = resolve_data_path(data_root, previous) else {
        return;
    };
    if !previous_path.is_file() {
        return;
    }
    if let Some(output) = artifacts.output_pdf.as_deref() {
        if let Ok(output_path) = resolve_data_path(data_root, output) {
            if output_path != previous_path {
                let _ = std::fs::remove_file(&output_path);
                if std::fs::rename(&previous_path, &output_path).is_ok() {
                    artifacts.previous_output_pdf = None;
                    return;
                }
            }
        }
    }
    artifacts.output_pdf = Some(previous.to_string());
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
            restore_previous_output_on_failure(&mut job, &root);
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
        restore_previous_output_on_failure(&mut success, &root);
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
    for pending in derive_events(previous, current) {
        if let Err(err) = append_pending_event(db, data_root, output_root, current, pending) {
            warn!("failed to append job event for {}: {}", current.job_id, err);
        }
    }
}

fn append_pending_event(
    db: &Db,
    data_root: &Path,
    output_root: &Path,
    job: &JobSnapshot,
    pending: PendingJobEvent,
) -> Result<JobEventRecord> {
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
