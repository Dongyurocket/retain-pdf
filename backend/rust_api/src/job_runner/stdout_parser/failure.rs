use crate::models::domain::JobSnapshot;
use crate::ocr_provider::classify_provider_stderr_failure;

use super::stage_rules::is_ocr_stage;
use super::{job_artifacts_mut, ocr_provider_diagnostics_mut};

pub fn attach_provider_failure(job: &mut JobSnapshot, stderr_text: &str) {
    if stderr_text.trim().is_empty() {
        return;
    }
    if !is_ocr_stage(job.stage.as_deref()) {
        return;
    }
    let Some(classified) =
        classify_provider_stderr_failure(&job.request_payload.ocr.provider, stderr_text)
    else {
        return;
    };
    let provider_trace_id = classified.error.trace_id.clone();
    ocr_provider_diagnostics_mut(job).last_error = Some(classified.error);
    if let Some(trace_id) = provider_trace_id {
        job_artifacts_mut(job).provider_trace_id = Some(trace_id);
    }
    if let Some(detail) = classified.stage_detail {
        job.stage_detail = Some(detail);
    }
}
