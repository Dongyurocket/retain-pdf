use std::path::Path;
use std::time::{Duration, SystemTime};

use crate::models::domain::{JobRuntimeState, JobStatusKind, WorkflowKind};
use crate::storage_paths::resolve_data_path;

use crate::job_runner::{
    attach_job_provider_failure, clear_canceled_runtime_artifacts, clear_job_failure,
    refresh_job_failure, sync_runtime_state,
};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) enum ProcessCompletionKind {
    Canceled,
    Succeeded,
    SucceededWithShutdownNoise,
    Failed,
}

pub(super) fn classify_process_completion(
    canceled: bool,
    process_success: bool,
    shutdown_noise_success: bool,
) -> ProcessCompletionKind {
    if canceled {
        ProcessCompletionKind::Canceled
    } else if process_success {
        ProcessCompletionKind::Succeeded
    } else if shutdown_noise_success {
        ProcessCompletionKind::SucceededWithShutdownNoise
    } else {
        ProcessCompletionKind::Failed
    }
}

pub(super) fn apply_process_completion(
    job: &mut JobRuntimeState,
    completion: ProcessCompletionKind,
    stderr_text: &str,
) {
    match completion {
        ProcessCompletionKind::Canceled => {
            job.status = JobStatusKind::Canceled;
            job.stage = Some("canceled".to_string());
            job.stage_detail = Some("任务已取消".to_string());
            clear_canceled_runtime_artifacts(job);
            clear_job_failure(job);
        }
        ProcessCompletionKind::Succeeded => {
            job.status = JobStatusKind::Succeeded;
            job.stage = Some("finished".to_string());
            job.stage_detail = Some("任务完成".to_string());
            clear_job_failure(job);
        }
        ProcessCompletionKind::SucceededWithShutdownNoise => {
            job.status = JobStatusKind::Succeeded;
            job.stage = Some("finished".to_string());
            job.stage_detail = Some("任务完成（已忽略 Python 退出阶段的收尾噪音）".to_string());
            job.error = None;
            clear_job_failure(job);
            job.append_log(
                "INFO: ignored Python shutdown noise after artifacts were already written successfully",
            );
        }
        ProcessCompletionKind::Failed => {
            attach_job_provider_failure(job, stderr_text);
            job.status = JobStatusKind::Failed;
            job.stage = Some("failed".to_string());
            if job
                .stage_detail
                .as_deref()
                .map(str::trim)
                .filter(|value| !value.is_empty())
                .is_none()
            {
                job.stage_detail = Some("Python worker 执行失败".to_string());
            }
            if stderr_text.trim().is_empty() {
                job.error = job.stage_detail.clone();
            } else {
                job.error = Some(stderr_text.to_string());
            }
            refresh_job_failure(job);
        }
    }
    sync_runtime_state(job);
}

pub(super) fn should_treat_shutdown_noise_as_success(
    job: &JobRuntimeState,
    data_root: &Path,
    stdout_text: &str,
    stderr_text: &str,
    run_started_at: SystemTime,
) -> bool {
    let stderr = stderr_text.trim();
    if stderr.is_empty() || !is_shutdown_noise(stderr) {
        return false;
    }
    let Some(artifacts) = job.artifacts.as_ref() else {
        return false;
    };
    let render_outputs = artifacts.render_outputs();
    let translation_outputs = artifacts.translation_outputs();
    let resolved_output_pdf = render_outputs
        .output_pdf
        .as_deref()
        .and_then(|raw| resolve_data_path(data_root, raw).ok())
        .filter(|path| path.is_file());
    let resolved_translations_dir = translation_outputs
        .translations_dir
        .as_deref()
        .and_then(|raw| resolve_data_path(data_root, raw).ok())
        .filter(|path| path.is_dir());
    let resolved_summary = render_outputs
        .summary
        .or(translation_outputs.summary)
        .as_deref()
        .and_then(|raw| resolve_data_path(data_root, raw).ok())
        .filter(|path| path.is_file());

    let (primary_path, summary_path) = match job.workflow {
        WorkflowKind::Translate => match (resolved_translations_dir, resolved_summary) {
            (Some(dir), Some(summary)) => (dir, summary),
            _ => return false,
        },
        _ => match (resolved_output_pdf, resolved_summary) {
            (Some(pdf), Some(summary)) => (pdf, summary),
            _ => return false,
        },
    };

    let mtime_updated = artifact_updated_since(&summary_path, run_started_at)
        && artifact_updated_since(&primary_path, run_started_at);
    let completion_evidence = evaluate_structured_completion_event(
        stdout_text,
        job,
        data_root,
        &primary_path,
        &summary_path,
    );
    match completion_evidence {
        StructuredCompletionEvidence::PublishedArtifacts => true,
        StructuredCompletionEvidence::TerminalStageOrJob => mtime_updated,
        StructuredCompletionEvidence::None => mtime_updated,
    }
}

fn artifact_updated_since(path: &Path, run_started_at: SystemTime) -> bool {
    let Ok(modified) = path.metadata().and_then(|meta| meta.modified()) else {
        return false;
    };
    let threshold = run_started_at
        .checked_sub(Duration::from_millis(50))
        .unwrap_or(SystemTime::UNIX_EPOCH);
    modified >= threshold
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum StructuredCompletionEvidence {
    None,
    TerminalStageOrJob,
    PublishedArtifacts,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum JobIdMatch {
    Exact,
    Missing,
    Mismatch,
}

fn match_event_job_id(value: &serde_json::Value, job_id: &str) -> JobIdMatch {
    let candidate = value
        .get("job_id")
        .and_then(serde_json::Value::as_str)
        .or_else(|| {
            value
                .get("payload")
                .and_then(|payload| payload.get("job_id"))
                .and_then(serde_json::Value::as_str)
        })
        .map(str::trim)
        .filter(|id| !id.is_empty());
    match candidate {
        Some(event_job_id) if event_job_id == job_id => JobIdMatch::Exact,
        Some(_) => JobIdMatch::Mismatch,
        None => JobIdMatch::Missing,
    }
}

fn is_terminal_stage_for_workflow(workflow: &WorkflowKind, stage: &str) -> bool {
    let normalized = stage.trim().to_ascii_lowercase();
    match workflow {
        WorkflowKind::Translate => {
            matches!(normalized.as_str(), "translate" | "translating" | "translation")
        }
        WorkflowKind::Ocr => {
            matches!(normalized.as_str(), "ocr" | "normalize" | "normalizing")
        }
        WorkflowKind::Book | WorkflowKind::Render => {
            matches!(normalized.as_str(), "render" | "rendering" | "finished")
        }
    }
}

fn published_path_matches(
    payload: &serde_json::Value,
    data_root: &Path,
    expected_path: &Path,
) -> bool {
    let Some(raw) = payload
        .get("path")
        .and_then(serde_json::Value::as_str)
        .map(str::trim)
        .filter(|value| !value.is_empty())
    else {
        return false;
    };
    resolve_data_path(data_root, raw)
        .map(|resolved| resolved == expected_path)
        .unwrap_or(false)
}

fn evaluate_structured_completion_event(
    stdout_text: &str,
    job: &JobRuntimeState,
    data_root: &Path,
    primary_path: &Path,
    summary_path: &Path,
) -> StructuredCompletionEvidence {
    let mut published_summary = false;
    let mut published_primary = false;
    let mut saw_terminal_event = false;
    for line in stdout_text.lines() {
        let trimmed = line.trim();
        if !trimmed.starts_with('{') {
            continue;
        }
        let Ok(value) = serde_json::from_str::<serde_json::Value>(trimmed) else {
            continue;
        };
        let Some(event_type) = value.get("event_type").and_then(serde_json::Value::as_str) else {
            continue;
        };
        let job_id_match = match_event_job_id(&value, &job.job_id);
        if job_id_match == JobIdMatch::Mismatch {
            continue;
        }
        if matches!(event_type, "pipeline_completed" | "job_completed") {
            saw_terminal_event = true;
            continue;
        }
        if event_type == "stage_completed" {
            let stage = value
                .get("stage")
                .and_then(serde_json::Value::as_str)
                .or_else(|| {
                    value
                        .get("payload")
                        .and_then(|payload| payload.get("stage"))
                        .and_then(serde_json::Value::as_str)
                })
                .unwrap_or_default();
            if is_terminal_stage_for_workflow(&job.workflow, stage) {
                saw_terminal_event = true;
            }
            continue;
        }
        if event_type == "artifact_published" {
            // Standalone artifact completion evidence requires BOTH explicit
            // current job_id match AND explicit actual artifact path match;
            // missing either field must fall back to artifact mtime freshness.
            if job_id_match != JobIdMatch::Exact {
                continue;
            }
            let Some(payload) = value.get("payload") else {
                continue;
            };
            let key = payload
                .get("artifact_key")
                .and_then(serde_json::Value::as_str)
                .unwrap_or_default();
            if (key == "pipeline_summary_json" || key == "summary")
                && published_path_matches(payload, data_root, summary_path)
            {
                published_summary = true;
            }
            match job.workflow {
                WorkflowKind::Translate
                    if key == "translations_dir"
                        && published_path_matches(payload, data_root, primary_path) =>
                {
                    published_primary = true;
                }
                WorkflowKind::Translate => {}
                _ if key == "output_pdf"
                    && published_path_matches(payload, data_root, primary_path) =>
                {
                    published_primary = true;
                }
                _ => {}
            }
            if published_summary && published_primary {
                return StructuredCompletionEvidence::PublishedArtifacts;
            }
        }
    }
    if saw_terminal_event {
        StructuredCompletionEvidence::TerminalStageOrJob
    } else {
        StructuredCompletionEvidence::None
    }
}

pub(super) fn is_shutdown_noise(stderr: &str) -> bool {
    if stderr.contains("Traceback") {
        return false;
    }
    stderr.contains("Exception ignored in") || stderr.contains("sys.unraisablehook")
}
