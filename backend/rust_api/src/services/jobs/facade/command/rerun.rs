use crate::error::AppError;
use crate::models::api::JobSubmissionView;
use crate::models::domain::{now_iso, JobSnapshot, JobStatusKind, WorkflowKind};
use crate::models::request::{CreateJobInput, JobSourceInput};
use crate::services::jobs::stage_plan::{resume_plan_with_root, JobResumePlan};
use crate::storage_paths::resolve_data_path;
use std::path::Path;
use std::sync::{Mutex, MutexGuard};

static IN_PLACE_RERUN_LOCK: Mutex<()> = Mutex::new(());

pub(super) fn lock_in_place_rerun() -> Result<MutexGuard<'static, ()>, AppError> {
    IN_PLACE_RERUN_LOCK
        .lock()
        .map_err(|_| AppError::internal("in-place rerun lock is unavailable"))
}

use super::super::super::creation::create_derived_translation_job;
use super::super::super::query::load_job_or_404;
use super::super::JobsFacade;
use crate::services::job_launcher::start_job_execution;

impl<'a> JobsFacade<'a> {
    pub fn rerun_submission(
        &self,
        base_url: &str,
        source_job_id: &str,
    ) -> Result<JobSubmissionView, AppError> {
        let _rerun_guard = lock_in_place_rerun()?;
        let source_job = load_job_or_404(self.command.db, source_job_id)?;
        if let Some(document_id) = self
            .command
            .db
            .is_document_deleting_for_job(source_job_id)?
        {
            return Err(AppError::conflict_because_with(
                "document_deleting",
                format!("document is currently being deleted: {document_id}"),
                serde_json::json!({ "document_id": document_id }),
            ));
        }
        let plan = resume_plan_with_root(&source_job, self.command.control.data_root);
        if !plan.can_resume {
            let reason = plan
                .reason
                .unwrap_or_else(|| "source job has no reusable checkpoint for rerun".to_string());
            if matches!(
                source_job.status,
                JobStatusKind::Queued | JobStatusKind::Running
            ) {
                return Err(AppError::conflict(reason));
            }
            return Err(AppError::bad_request(reason));
        }
        if plan.resume_workflow == Some(WorkflowKind::Render) {
            let _cleanup_guard =
                crate::services::derived_artifacts::intermediates::protect_job_from_cleanup(
                    source_job_id,
                );
            let job = prepare_in_place_render_job(source_job, self.command.control.data_root)?;
            let job = match start_job_execution(&self.command.submit.launcher, job.clone()) {
                Ok(job) => job,
                Err(error) => {
                    rollback_previous_output_pdf(&job, self.command.control.data_root);
                    return Err(error);
                }
            };
            return Ok(self.build_submission_view(
                base_url,
                &job,
                JobStatusKind::Queued,
                WorkflowKind::Render,
            ));
        }
        let request = build_rerun_request(&source_job, &plan)?;
        let workflow = request.workflow.clone();
        let job = create_derived_translation_job(&self.command.submit, &request, source_job_id)?;
        // 重跑即链文档（同 retry）：新任务无 upload_id，走源任务反查文档。
        match self.command.db.get_document_by_job_id(source_job_id) {
            Ok(Some(doc)) => {
                if let Err(error) =
                    self.command
                        .db
                        .set_document_active_job(&doc.document_id, &job.job_id, None)
                {
                    tracing::warn!(
                        "library: set active job for {} at rerun failed: {error}",
                        doc.document_id
                    );
                }
            }
            Ok(None) => {}
            Err(error) => {
                tracing::warn!(
                    "library: resolve document for rerun source {source_job_id} failed: {error}"
                );
            }
        }
        Ok(self.build_submission_view(base_url, &job, JobStatusKind::Queued, workflow))
    }
}

pub(super) fn prepare_in_place_render_job(
    mut job: JobSnapshot,
    data_root: &Path,
) -> Result<JobSnapshot, AppError> {
    if matches!(job.status, JobStatusKind::Queued | JobStatusKind::Running) {
        return Err(AppError::conflict(
            "job is already queued or running; cancel it before rerender",
        ));
    }

    let now = now_iso();
    job.execution_generation = job.execution_generation.saturating_add(1);
    job.workflow = WorkflowKind::Render;
    job.request_payload.workflow = WorkflowKind::Render;
    job.request_payload.source.upload_id.clear();
    job.request_payload.source.source_url.clear();
    job.request_payload.source.artifact_job_id = job.job_id.clone();
    job.request_payload.runtime.job_id = job.job_id.clone();
    job.status = JobStatusKind::Queued;
    job.updated_at = now;
    job.started_at = None;
    job.finished_at = None;
    job.pid = None;
    job.pid_created_at = None;
    job.command.clear();
    job.error = None;
    job.stage = Some("queued".to_string());
    job.stage_detail = Some("重渲染任务排队中，等待可用执行槽位".to_string());
    job.progress_current = Some(0);
    job.progress_total = None;
    job.log_tail.clear();
    job.result = None;
    job.runtime = None;
    job.replace_failure_info(None);
    preserve_previous_output_pdf(&mut job, data_root)?;
    reset_render_artifacts(&mut job);
    job.sync_runtime_state();
    Ok(job)
}

fn preserve_previous_output_pdf(job: &mut JobSnapshot, data_root: &Path) -> Result<(), AppError> {
    let Some(artifacts) = job.artifacts.as_mut() else {
        return Ok(());
    };
    let Some(output) = artifacts.output_pdf.as_deref() else {
        return Ok(());
    };
    let source = resolve_data_path(data_root, output)
        .map_err(|error| AppError::bad_request(error.to_string()))?;
    if !source.is_file() {
        return Ok(());
    }
    let file_name = source
        .file_name()
        .and_then(|name| name.to_str())
        .ok_or_else(|| AppError::bad_request("output PDF has an invalid file name"))?;
    let stem = Path::new(file_name)
        .file_stem()
        .and_then(|name| name.to_str())
        .ok_or_else(|| AppError::bad_request("output PDF has an invalid file name"))?;
    let previous_name = format!("{stem}.previous.pdf");
    let previous = source.with_file_name(&previous_name);
    if previous.exists() {
        std::fs::remove_file(&previous)?;
    }
    std::fs::rename(&source, &previous)?;
    artifacts.previous_output_pdf = Some(previous.to_string_lossy().to_string());
    Ok(())
}

pub(super) fn rollback_previous_output_pdf(job: &JobSnapshot, data_root: &Path) {
    let Some(artifacts) = job.artifacts.as_ref() else {
        return;
    };
    let (Some(output), Some(previous)) = (
        artifacts.output_pdf.as_deref(),
        artifacts.previous_output_pdf.as_deref(),
    ) else {
        return;
    };
    let (Ok(output_path), Ok(previous_path)) = (
        resolve_data_path(data_root, output),
        resolve_data_path(data_root, previous),
    ) else {
        return;
    };
    if !previous_path.is_file() || output_path == previous_path {
        return;
    }
    let _ = std::fs::remove_file(&output_path);
    let _ = std::fs::rename(previous_path, output_path);
}

fn reset_render_artifacts(job: &mut JobSnapshot) {
    let Some(artifacts) = job.artifacts.as_mut() else {
        return;
    };
    if artifacts.previous_output_pdf.is_none() {
        artifacts.output_pdf = None;
    }
    artifacts.summary = None;
    artifacts.events_jsonl = None;
    artifacts.pages_processed = None;
    artifacts.translate_render_time_seconds = None;
    artifacts.save_time_seconds = None;
    artifacts.total_time_seconds = None;
}

fn build_rerun_request(
    source_job: &JobSnapshot,
    plan: &JobResumePlan,
) -> Result<CreateJobInput, AppError> {
    let workflow = plan.resume_workflow.clone().ok_or_else(|| {
        AppError::bad_request(
            plan.reason
                .clone()
                .unwrap_or_else(|| "source job has no reusable checkpoint for rerun".to_string()),
        )
    })?;
    let mut request = CreateJobInput {
        workflow,
        source: JobSourceInput {
            upload_id: source_job.request_payload.source.upload_id.clone(),
            source_url: source_job.request_payload.source.source_url.clone(),
            artifact_job_id: source_job.request_payload.source.artifact_job_id.clone(),
        },
        ocr: source_job.request_payload.ocr.clone(),
        translation: source_job.request_payload.translation.clone(),
        render: source_job.request_payload.render.clone(),
        runtime: source_job.request_payload.runtime.clone(),
    };
    if request.workflow != crate::models::domain::WorkflowKind::Render
        && (!request.translation.glossary_inline_entries.is_empty()
            || request.translation.glossary_inline_entry_count == 0)
    {
        request.translation.glossary_entries = request.translation.glossary_inline_entries.clone();
    }
    let server_owned = crate::ocr_provider::server_owned_ocr_option_keys(&request.ocr.provider);
    request
        .ocr
        .options
        .retain(|key, _| !server_owned.contains(key));
    request.source.upload_id.clear();
    request.source.source_url.clear();
    request.source.artifact_job_id = source_job.job_id.clone();
    request.runtime.job_id.clear();
    Ok(request)
}

#[cfg(test)]
mod tests {
    use super::prepare_in_place_render_job;
    use crate::models::domain::{JobArtifacts, JobSnapshot, JobStatusKind};
    use crate::models::request::CreateJobInput;
    use std::fs;

    #[test]
    fn in_place_rerun_backs_up_existing_pdf_and_rejects_second_active_rerun() {
        let root = std::env::temp_dir().join(format!("retainpdf-rerun-{}", fastrand::u64(..)));
        let output = root.join("jobs/job-a/rendered/book.pdf");
        fs::create_dir_all(output.parent().unwrap()).unwrap();
        fs::write(&output, b"previous output").unwrap();
        let mut job = JobSnapshot::new("job-a".into(), CreateJobInput::default(), Vec::new());
        job.status = JobStatusKind::Succeeded;
        job.artifacts = Some(JobArtifacts {
            output_pdf: Some(output.to_string_lossy().into_owned()),
            ..JobArtifacts::default()
        });
        let queued = prepare_in_place_render_job(job, &root).expect("rerun prepared");
        let backup = root.join("jobs/job-a/rendered/book.previous.pdf");
        assert_eq!(fs::read(&backup).unwrap(), b"previous output");
        assert!(std::path::Path::new(
            queued
                .artifacts
                .as_ref()
                .unwrap()
                .previous_output_pdf
                .as_ref()
                .unwrap()
        )
        .ends_with("book.previous.pdf"));
        assert_eq!(
            queued.artifacts.as_ref().unwrap().output_pdf.as_deref(),
            Some(output.to_string_lossy().as_ref())
        );
        assert_eq!(fs::read(&output).is_ok(), false);
        assert!(
            prepare_in_place_render_job(queued, &root).is_err(),
            "queued rerun is already active"
        );
        fs::remove_dir_all(root).ok();
    }

    #[test]
    fn successful_render_target_can_be_replaced_while_backup_is_retained() {
        let root =
            std::env::temp_dir().join(format!("retainpdf-rerun-success-{}", fastrand::u64(..)));
        let output = root.join("jobs/job-a/rendered/book.pdf");
        fs::create_dir_all(output.parent().unwrap()).unwrap();
        fs::write(&output, b"old").unwrap();
        let mut job = JobSnapshot::new("job-a".into(), CreateJobInput::default(), Vec::new());
        job.status = JobStatusKind::Succeeded;
        job.artifacts = Some(JobArtifacts {
            output_pdf: Some(output.to_string_lossy().into_owned()),
            ..JobArtifacts::default()
        });
        let rerun = prepare_in_place_render_job(job, &root).unwrap();
        fs::write(&output, b"new").unwrap();
        assert_eq!(fs::read(&output).unwrap(), b"new");
        assert_eq!(
            fs::read(root.join("jobs/job-a/rendered/book.previous.pdf")).unwrap(),
            b"old"
        );
        assert!(rerun.artifacts.unwrap().previous_output_pdf.is_some());
        fs::remove_dir_all(root).ok();
    }
}
