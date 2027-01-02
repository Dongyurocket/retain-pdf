use anyhow::Result;

#[cfg(test)]
use crate::models::domain::JobSnapshot;
use crate::models::domain::{
    job_stage_detail, job_stage_str, JobRuntimeState, JobStage, JobStatusKind,
};

use crate::job_runner::cancel_registry::mark_job_canceled;
use crate::job_runner::{job_artifacts_mut, refresh_job_failure, sync_runtime_state};

pub(super) fn finalize_parent_after_ocr(
    parent_job: &mut JobRuntimeState,
    ocr_finished: &JobRuntimeState,
    timestamp: String,
) -> Result<bool> {
    if matches!(parent_job.status, JobStatusKind::Canceled)
        || matches!(ocr_finished.status, JobStatusKind::Canceled)
    {
        mark_job_canceled(parent_job, None, false, Some(timestamp));
        return Ok(true);
    }
    match ocr_finished.status {
        JobStatusKind::Succeeded => Ok(false),
        _ => {
            if let Some(child_artifacts) = ocr_finished.artifacts.as_ref() {
                let parent_artifacts = job_artifacts_mut(parent_job);
                parent_artifacts.ocr_job_id = Some(ocr_finished.job_id.clone());
                parent_artifacts.ocr_status = Some(ocr_finished.status.clone());
                parent_artifacts.ocr_provider_diagnostics =
                    child_artifacts.ocr_provider_diagnostics.clone();
                parent_artifacts.ocr_provider_trace_id = child_artifacts.provider_trace_id.clone();
                parent_artifacts.ocr_trace_id = child_artifacts.trace_id.clone();
            }
            parent_job.status = JobStatusKind::Failed;
            parent_job.stage = Some(job_stage_str(JobStage::Failed).to_string());
            parent_job.stage_detail = ocr_finished
                .stage_detail
                .clone()
                .or_else(|| Some(job_stage_detail(JobStage::Failed).to_string()));
            parent_job.progress_current = ocr_finished.progress_current;
            parent_job.progress_total = ocr_finished.progress_total;
            parent_job.error = ocr_finished
                .error
                .clone()
                .or(ocr_finished.stage_detail.clone());
            parent_job.finished_at = Some(timestamp.clone());
            parent_job.updated_at = timestamp;
            refresh_job_failure(parent_job);
            sync_runtime_state(parent_job);
            Ok(true)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::models::request::CreateJobInput;

    fn build_job() -> JobRuntimeState {
        JobSnapshot::new(
            "job-test".to_string(),
            CreateJobInput::default(),
            vec!["python".to_string()],
        )
        .into_runtime()
    }

    #[test]
    fn finalize_parent_after_ocr_keeps_success_running_path() {
        let mut parent = build_job();
        let mut ocr = build_job();
        ocr.status = JobStatusKind::Succeeded;
        let done = finalize_parent_after_ocr(&mut parent, &ocr, "2026-04-04T00:00:00Z".to_string())
            .expect("finalize");
        assert!(!done);
    }

    #[test]
    fn finalize_parent_after_ocr_marks_canceled() {
        let mut parent = build_job();
        let mut ocr = build_job();
        ocr.status = JobStatusKind::Canceled;
        let done = finalize_parent_after_ocr(&mut parent, &ocr, "2026-04-04T00:00:00Z".to_string())
            .expect("finalize");
        assert!(done);
        assert_eq!(parent.status, JobStatusKind::Canceled);
        assert_eq!(parent.stage.as_deref(), Some("canceled"));
    }

    #[test]
    fn finalize_parent_after_ocr_marks_failed_and_copies_error() {
        let mut parent = build_job();
        let mut ocr = build_job();
        ocr.status = JobStatusKind::Failed;
        ocr.error = Some("ocr failed".to_string());
        let done = finalize_parent_after_ocr(&mut parent, &ocr, "2026-04-04T00:00:00Z".to_string())
            .expect("finalize");
        assert!(done);
        assert_eq!(parent.status, JobStatusKind::Failed);
        assert_eq!(parent.error.as_deref(), Some("ocr failed"));
    }

    #[test]
    fn finalize_parent_after_ocr_preserves_quota_detail_progress_and_diagnostics() {
        let mut parent = build_job();
        let mut ocr = build_job();
        ocr.status = JobStatusKind::Failed;
        ocr.stage_detail = Some("今日 PaddleOCR 额度已用尽。已保存 790/1170 页识别结果".into());
        ocr.progress_current = Some(790);
        ocr.progress_total = Some(1170);
        let mut diagnostics = crate::models::domain::OcrProviderDiagnostics::new(
            crate::models::domain::OcrProviderKind::Paddle,
        );
        diagnostics.last_error = Some(crate::models::domain::OcrProviderErrorInfo {
            provider_code: Some("12001".into()),
            trace_id: Some("quota-trace".into()),
            ..Default::default()
        });
        ocr.artifacts = Some(crate::models::domain::JobArtifacts {
            ocr_provider_diagnostics: Some(diagnostics),
            provider_trace_id: Some("quota-trace".into()),
            ..Default::default()
        });
        finalize_parent_after_ocr(&mut parent, &ocr, "2026-04-04T00:00:00Z".into()).unwrap();
        assert!(parent.stage_detail.as_deref().unwrap().contains("额度已用尽"));
        assert!(parent.stage_detail.as_deref().unwrap().contains("已保存"));
        assert_eq!(parent.progress_current, Some(790));
        assert_eq!(parent.progress_total, Some(1170));
        assert_eq!(parent.artifacts.as_ref().unwrap().ocr_provider_trace_id.as_deref(), Some("quota-trace"));
        assert_eq!(
            parent
                .artifacts
                .as_ref()
                .unwrap()
                .ocr_provider_diagnostics
                .as_ref()
                .unwrap()
                .last_error
                .as_ref()
                .unwrap()
                .provider_code
                .as_deref(),
            Some("12001")
        );
    }

    #[test]
    fn finalize_parent_after_ocr_stops_when_parent_was_canceled_even_if_ocr_succeeded() {
        let mut parent = build_job();
        parent.status = JobStatusKind::Canceled;
        parent.stage = Some("canceled".to_string());
        let mut ocr = build_job();
        ocr.status = JobStatusKind::Succeeded;

        let done = finalize_parent_after_ocr(&mut parent, &ocr, "2026-04-04T00:00:00Z".to_string())
            .expect("finalize");
        assert!(
            done,
            "canceled parent must halt after OCR instead of advancing to translation"
        );
        assert_eq!(parent.status, JobStatusKind::Canceled);
        assert_eq!(parent.stage.as_deref(), Some("canceled"));
    }
}
