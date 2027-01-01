use crate::models::domain::{job_stage_detail, job_stage_str, JobSnapshot, JobStage};
use crate::ocr_provider::parse_provider_stdout_stage_line;

use super::{
    job_artifacts_mut, ocr_provider_diagnostics_mut, parse_labeled_value,
    STDOUT_LABEL_NORMALIZATION_REPORT_JSON,
};

pub(super) fn apply_stage_line(job: &mut JobSnapshot, line: &str) {
    if apply_normalization_stage_marker(job, line) {
        return;
    }
    if !is_ocr_stage(job.stage.as_deref()) {
        return;
    }
    let provider = job.request_payload.ocr.provider.clone();
    let (mut handle, previous_error) = {
        let diagnostics = job
            .artifacts
            .as_ref()
            .and_then(|artifacts| artifacts.ocr_provider_diagnostics.as_ref());
        (
            diagnostics
                .map(|item| item.handle.clone())
                .unwrap_or_default(),
            diagnostics.and_then(|item| item.last_error.clone()),
        )
    };
    let Some(update) =
        parse_provider_stdout_stage_line(&provider, line, &mut handle, previous_error.as_ref())
    else {
        return;
    };
    if let Some(status) = update.status {
        if let Some(trace_id) = status.trace_id.clone() {
            job_artifacts_mut(job).provider_trace_id = Some(trace_id);
        }
        let diagnostics = ocr_provider_diagnostics_mut(job);
        diagnostics.handle = handle;
        diagnostics.last_status = Some(status);
    }
    if update.stage.is_some() {
        job.stage = update.stage;
    }
    if update.detail.is_some() {
        job.stage_detail = update.detail;
    }
}

fn apply_normalization_stage_marker(job: &mut JobSnapshot, line: &str) -> bool {
    if parse_labeled_value(line, STDOUT_LABEL_NORMALIZATION_REPORT_JSON).is_none() {
        return false;
    }
    if !is_ocr_stage(job.stage.as_deref()) {
        return false;
    }
    job.stage = Some(job_stage_str(JobStage::Normalizing).to_string());
    job.stage_detail = Some(job_stage_detail(JobStage::Normalizing).to_string());
    true
}

pub(super) fn is_ocr_stage(stage: Option<&str>) -> bool {
    match stage.and_then(JobStage::from_str) {
        Some(
            JobStage::Queued
            | JobStage::OcrSubmitting
            | JobStage::OcrUpload
            | JobStage::OcrProcessing
            | JobStage::OcrResultReady
            | JobStage::Normalizing
            | JobStage::MineruUpload
            | JobStage::MineruProcessing,
        ) => true,
        Some(
            JobStage::Running
            | JobStage::Translating
            | JobStage::Rendering
            | JobStage::Finished
            | JobStage::Canceled
            | JobStage::Failed,
        ) => false,
        None => {
            let normalized = stage.unwrap_or_default().trim();
            normalized.is_empty()
                || normalized == "translation_prepare"
                || normalized.starts_with("mineru_")
        }
    }
}
