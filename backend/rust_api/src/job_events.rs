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
    let previous = db.get_job(&job.job_id).ok();
    let mut current = job.clone();
    restore_previous_output_on_failure(&mut current, data_root);
    current.sync_runtime_state();
    db.save_job(&current)?;
    emit_job_events_best_effort(db, data_root, output_root, previous.as_ref(), &current);
    Ok(())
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
