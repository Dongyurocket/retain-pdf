use crate::error::AppError;
use crate::job_failure::classify_job_failure;
use crate::models::api::{JobDiagnosticsView, JobResumePlanView};
use crate::models::domain::{JobFailureInfo, JobSnapshot, JobStatusKind};
use crate::services::jobs::stage_plan::resume_plan_with_root;
use crate::storage_paths::resolve_pipeline_summary;

use super::super::super::query::load_supported_job;
use super::super::JobsFacade;

impl<'a> JobsFacade<'a> {
    pub fn job_diagnostics_view(&self, job_id: &str) -> Result<JobDiagnosticsView, AppError> {
        let job = load_supported_job(self.query.db, self.query.data_root, job_id)?;
        Ok(build_job_diagnostics_view(&job, self.query.data_root))
    }

    pub fn resume_plan_view(&self, job_id: &str) -> Result<JobResumePlanView, AppError> {
        let job = load_supported_job(self.query.db, self.query.data_root, job_id)?;
        Ok(build_resume_plan_view(&job, self.query.data_root))
    }
}

fn build_job_diagnostics_view(
    job: &JobSnapshot,
    data_root: &std::path::Path,
) -> JobDiagnosticsView {
    let failure = resolved_failure(job);
    let resume_plan = build_resume_plan_view(job, data_root);
    let render_diagnostics = load_render_diagnostics(job, data_root);
    match failure {
        Some(failure) => JobDiagnosticsView {
            failed_stage: Some(failure.failed_stage_value().to_string()),
            failed_substage: failure.provider_stage.clone(),
            summary: failure.summary.clone(),
            detail: failure
                .root_cause
                .clone()
                .or_else(|| failure.raw_excerpt.clone())
                .or_else(|| failure.raw_error_excerpt.clone())
                .or_else(|| failure.last_log_line.clone()),
            suggestion: failure.suggestion.clone(),
            retryable: failure.retryable,
            resume_available: resume_plan.can_resume,
            render_diagnostics,
        },
        None => JobDiagnosticsView {
            failed_stage: job.stage.clone(),
            failed_substage: None,
            summary: if matches!(job.status, JobStatusKind::Failed) {
                job.error
                    .clone()
                    .filter(|value| !value.trim().is_empty())
                    .unwrap_or_else(|| "任务失败，但暂未识别出明确原因".to_string())
            } else {
                "任务当前没有失败诊断".to_string()
            },
            detail: job.error.clone(),
            suggestion: None,
            retryable: false,
            resume_available: resume_plan.can_resume,
            render_diagnostics,
        },
    }
}

fn load_render_diagnostics(
    job: &JobSnapshot,
    data_root: &std::path::Path,
) -> Option<serde_json::Value> {
    let path = resolve_pipeline_summary(job, data_root)?;
    let data = std::fs::read_to_string(path).ok()?;
    let summary: serde_json::Value = serde_json::from_str(&data).ok()?;
    let mut diagnostics = summary.get("render_diagnostics")
        .filter(|value| value.is_object()).cloned()
        .unwrap_or_else(|| serde_json::json!({}));
    if let Some(engine) = summary.get("render_engine").filter(|value| value.is_object()) {
        diagnostics["render_engine_metadata"] = engine.clone();
    }
    if diagnostics.as_object()?.is_empty() { None } else { Some(diagnostics) }
}

fn build_resume_plan_view(job: &JobSnapshot, data_root: &std::path::Path) -> JobResumePlanView {
    let plan = resume_plan_with_root(job, data_root);
    JobResumePlanView {
        can_resume: plan.can_resume,
        job_id: job.job_id.clone(),
        from_stage: plan.from_stage,
        resume_workflow: plan.resume_workflow,
        reuses_artifacts: plan.reuses_artifacts,
        reruns_stages: plan.reruns_stages,
        reason: plan.reason,
    }
}

fn resolved_failure(job: &JobSnapshot) -> Option<JobFailureInfo> {
    job.failure
        .clone()
        .map(JobFailureInfo::with_formal_fields)
        .or_else(|| classify_job_failure(job).map(JobFailureInfo::with_formal_fields))
}
