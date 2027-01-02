use anyhow::Result;
use std::path::Path;
use std::time::Instant;

use crate::job_events::persist_job_with_resources;
use crate::models::api::{redact_text, sensitive_values};
use crate::models::domain::{now_iso, JobRuntimeState, JobSnapshot, JobStatusKind, ProcessResult};

use super::super::JobPersistDeps;
use super::result_support::{truncate_process_output, MAX_PERSISTED_PROCESS_OUTPUT_BYTES};

/// 设置项「单次请求超时」的最大档。与前端 TIMEOUT_OPTIONS 上限一致。
pub(super) const PER_REQUEST_TIMEOUT_CEILING_SECS: i64 = 300;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(super) enum WorkerTimeoutStage {
    NormalizeOcr,
    LocalCommandOcr,
    BookOrTranslate,
    Render,
}

/// Only the default process timeout scales with document size. Legacy copies of
/// the UI request timeout (60..=300s) first fall back to that default; short
/// process deadlines and other explicit overrides retain their exact value.
pub(super) fn effective_worker_timeout_secs(
    runtime_timeout_secs: i64,
    translation_timeout_secs: Option<i64>,
    stage: WorkerTimeoutStage,
    page_count: Option<u32>,
) -> i64 {
    let default_timeout = crate::models::default_timeout_seconds();
    let mut process_timeout = runtime_timeout_secs;
    if let Some(request_timeout) = translation_timeout_secs {
        if runtime_timeout_secs == request_timeout
            && (60..=PER_REQUEST_TIMEOUT_CEILING_SECS).contains(&runtime_timeout_secs)
        {
            process_timeout = default_timeout;
        }
    }
    if process_timeout != default_timeout {
        return process_timeout;
    }
    let (per_page, cap) = match stage {
        WorkerTimeoutStage::NormalizeOcr => (2, 7_200),
        WorkerTimeoutStage::LocalCommandOcr | WorkerTimeoutStage::Render => (15, 28_800),
        WorkerTimeoutStage::BookOrTranslate => (45, 86_400),
    };
    default_timeout.max((i64::from(page_count.unwrap_or_default()) * per_page).min(cap))
}

pub(super) fn timeout_detail_for_stage(stage: Option<&str>) -> &'static str {
    match stage.map(str::trim) {
        Some("normalizing") => "normalization timeout",
        Some("translating" | "translation_prepare") => "translation timeout",
        Some("rendering" | "render_prepare") => "render timeout",
        Some(other)
            if other == "ocr" || other.starts_with("ocr_") || other.starts_with("mineru_") =>
        {
            "provider timeout"
        }
        _ => "worker timeout",
    }
}

pub(super) fn apply_timeout_failure(job: &mut JobSnapshot, timestamp: String) {
    let timeout_detail = timeout_detail_for_stage(job.stage.as_deref()).to_string();
    job.pid = None;
    job.pid_created_at = None;
    job.updated_at = timestamp.clone();
    job.finished_at = Some(timestamp);
    job.status = JobStatusKind::Failed;
    job.stage = Some("failed".to_string());
    job.stage_detail = Some(timeout_detail.clone());
    job.error = Some(timeout_detail);
    job.sync_runtime_state();
    job.replace_failure_info(crate::job_failure::classify_job_failure(job));
}

fn attach_timeout_process_result(
    job: &mut JobSnapshot,
    started: Instant,
    stdout_text: String,
    stderr_text: String,
    project_root: &Path,
) {
    let secrets = sensitive_values(&job.request_payload);
    let stdout = truncate_process_output(
        &redact_text(&stdout_text, &secrets),
        MAX_PERSISTED_PROCESS_OUTPUT_BYTES,
    );
    let stderr = truncate_process_output(
        &redact_text(&stderr_text, &secrets),
        MAX_PERSISTED_PROCESS_OUTPUT_BYTES,
    );
    job.result = Some(ProcessResult {
        success: false,
        return_code: -1,
        duration_seconds: started.elapsed().as_secs_f64(),
        command: job.command.clone(),
        cwd: project_root.to_string_lossy().to_string(),
        stdout,
        stderr,
    });
}

fn append_timeout_stderr_tail(job: &mut JobSnapshot, stderr_text: &str) {
    let lines: Vec<&str> = stderr_text
        .lines()
        .map(str::trim)
        .filter(|line| !line.is_empty())
        .collect();
    if lines.is_empty() {
        return;
    }
    job.append_log("stderr before timeout:");
    for line in lines.iter().rev().take(8).rev() {
        job.append_log(line);
    }
}

pub(super) fn persist_timeout_failure(
    persist: &JobPersistDeps,
    project_root: &Path,
    stdout_job: JobRuntimeState,
    started: Instant,
    stdout_text: String,
    stderr_text: String,
    effective_timeout_secs: i64,
) -> Result<JobRuntimeState> {
    let mut timed_out_job = persist.db.get_job(&stdout_job.job_id)?;
    if effective_timeout_secs > 0 {
        timed_out_job.request_payload.runtime.timeout_seconds = effective_timeout_secs;
    }
    append_timeout_stderr_tail(&mut timed_out_job, &stderr_text);
    attach_timeout_process_result(
        &mut timed_out_job,
        started,
        stdout_text,
        stderr_text,
        project_root,
    );
    apply_timeout_failure(&mut timed_out_job, now_iso());
    persist_job_with_resources(
        persist.db.as_ref(),
        &persist.data_root,
        &persist.output_root,
        &timed_out_job,
    )?;
    Ok(timed_out_job.into_runtime())
}

#[cfg(test)]
mod tests {
    use super::{effective_worker_timeout_secs, WorkerTimeoutStage::*};

    #[test]
    fn copied_request_timeout_uses_the_stage_budget_only_within_legacy_bounds() {
        for (value, expected) in [
            (59, 59),
            (60, 4005),
            (120, 4005),
            (180, 4005),
            (300, 4005),
            (301, 301),
        ] {
            assert_eq!(
                effective_worker_timeout_secs(value, Some(value), BookOrTranslate, Some(89)),
                expected
            );
        }
        assert_eq!(
            effective_worker_timeout_secs(120, Some(120), Render, Some(1169)),
            17_535
        );
        assert_eq!(
            effective_worker_timeout_secs(120, Some(120), NormalizeOcr, None),
            1800
        );
    }

    #[test]
    fn explicit_process_timeout_is_preserved() {
        for stage in [BookOrTranslate, NormalizeOcr, LocalCommandOcr, Render] {
            for pages in [None, Some(40), Some(89), Some(u32::MAX)] {
                for process in [-1, 0, 1, 10, 59, 60, 120, 300, 301, 600, 7200, 18_000] {
                    for request in [None, Some(180), Some(3600)] {
                        assert_eq!(
                            effective_worker_timeout_secs(process, request, stage, pages),
                            process
                        );
                    }
                }
            }
        }
    }

    #[test]
    fn default_timeout_for_short_or_unknown_documents_is_unchanged() {
        assert_eq!(crate::models::default_timeout_seconds(), 1800);
        for stage in [BookOrTranslate, NormalizeOcr, LocalCommandOcr, Render] {
            for pages in [None, Some(0), Some(1), Some(40)] {
                assert_eq!(
                    effective_worker_timeout_secs(1800, Some(120), stage, pages),
                    1800
                );
            }
        }
    }

    #[test]
    fn default_timeout_scales_at_each_stage_floor_and_cap() {
        for (stage, floor_pages, rate, long_book, cap) in [
            (BookOrTranslate, 40, 45, 52_605, 86_400),
            (NormalizeOcr, 900, 2, 2338, 7200),
            (LocalCommandOcr, 120, 15, 17_535, 28_800),
            (Render, 120, 15, 17_535, 28_800),
        ] {
            let cap_pages = (cap / rate) as u32;
            for (pages, expected) in [
                (floor_pages, 1800),
                (floor_pages + 1, 1800 + rate),
                (1169, long_book),
                (cap_pages - 1, cap - rate),
                (cap_pages, cap),
                (cap_pages + 1, cap),
                (u32::MAX, cap),
            ] {
                assert_eq!(
                    effective_worker_timeout_secs(1800, Some(120), stage, Some(pages)),
                    expected,
                    "{stage:?}, pages={pages}"
                );
            }
        }
    }
}
