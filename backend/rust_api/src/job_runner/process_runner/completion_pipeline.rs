use anyhow::Result;

use crate::config::WorkerProcessRuntimeConfig;
use crate::job_failure::{unresolved_items_count, TRANSLATION_UNRESOLVED_ITEMS_CODE};
use crate::job_runner::cancel_registry::is_cancel_requested_any;
use crate::job_runner::process_contract::validate_successful_worker_outputs;
use crate::job_runner::ProcessRuntimeDeps;
use crate::models::domain::{JobRuntimeState, JobStatusKind};

use super::completion::{
    apply_process_completion, classify_process_completion, should_treat_shutdown_noise_as_success,
    ProcessCompletionKind,
};
use super::execution::CompletedProcess;
use super::failure_ai_diagnosis::maybe_attach_ai_failure_diagnosis;
use super::result_support::attach_process_result;

pub(super) async fn finalize_completed_process(
    deps: &ProcessRuntimeDeps,
    worker_runtime: &WorkerProcessRuntimeConfig<'_>,
    completed: CompletedProcess,
    extra_cancel_job_ids: &[String],
) -> Result<JobRuntimeState> {
    let mut latest_job = completed.latest_job;
    attach_process_result(
        &mut latest_job,
        &completed.status,
        completed.started,
        completed.stdout_text,
        &completed.stderr_text,
        worker_runtime.project_root,
    );

    let mut completion = classify_process_completion(
        is_cancel_requested_any(
            &deps.canceled_jobs,
            &latest_job.job_id,
            extra_cancel_job_ids,
        )
        .await,
        completed.status.success(),
        should_treat_shutdown_noise_as_success(&latest_job, &completed.stderr_text),
    );
    if matches!(
        completion,
        ProcessCompletionKind::Succeeded | ProcessCompletionKind::SucceededWithShutdownNoise
    ) {
        ensure_successful_worker_contract(
            &mut latest_job,
            &deps.persist.data_root,
            &mut completion,
        );
    }
    apply_process_completion(&mut latest_job, completion, &completed.stderr_text);
    if matches!(
        completion,
        ProcessCompletionKind::Succeeded | ProcessCompletionKind::SucceededWithShutdownNoise
    ) {
        attach_untranslated_content_warning(&mut latest_job, &deps.persist.data_root);
    }
    maybe_attach_ai_failure_diagnosis(
        deps.db.as_ref(),
        &deps.failure_ai_diagnosis_runtime(),
        &mut latest_job,
    )
    .await;
    if let Some(line) = terminal_failure_log_line(&latest_job) {
        tracing::error!("{line}");
    }
    Ok(latest_job)
}

/// Build the single, greppable main-log line for a job that reached `failed`.
/// Only identifiers and the failure code are logged; never tokens, keys or
/// document body text.
fn terminal_failure_log_line(job: &JobRuntimeState) -> Option<String> {
    if !matches!(job.status, JobStatusKind::Failed) {
        return None;
    }
    let failure = job.failure.as_ref()?;
    let stage = failure
        .failed_stage
        .as_deref()
        .filter(|value| !value.trim().is_empty())
        .unwrap_or(failure.stage.as_str());
    let code = failure
        .failure_code
        .as_deref()
        .filter(|value| !value.trim().is_empty())
        .unwrap_or(failure.category.as_str());
    let count = unresolved_items_count_for_job(job, code);
    Some(format!(
        "job terminal failure job_id={} stage={} code={} count={count}",
        job.job_id, stage, code
    ))
}

fn unresolved_items_count_for_job(job: &JobRuntimeState, code: &str) -> usize {
    if code != TRANSLATION_UNRESOLVED_ITEMS_CODE {
        return 0;
    }
    let mut haystack = job.error.clone().unwrap_or_default();
    for line in &job.log_tail {
        haystack.push('\n');
        haystack.push_str(line);
    }
    unresolved_items_count(&haystack).unwrap_or(0)
}

fn ensure_successful_worker_contract(
    latest_job: &mut JobRuntimeState,
    data_root: &std::path::Path,
    completion: &mut ProcessCompletionKind,
) {
    if let Err(err) = validate_successful_worker_outputs(latest_job, data_root) {
        latest_job.append_log(&format!("ERROR: worker output contract failed: {err}"));
        latest_job.stage_detail = Some(format!("Python worker 成功退出，但必需产物缺失：{err}"));
        *completion = ProcessCompletionKind::Failed;
    }
}

/// If the translation diagnostics report blocks kept in source language
/// (e.g. upstream 402/429/timeout later recorded as keep-origin), keep the
/// job successful but say so in `stage_detail` instead of "任务完成".
/// Without this, users see a green success with English leftovers and file
/// it as a rendering bug.
fn attach_untranslated_content_warning(job: &mut JobRuntimeState, data_root: &std::path::Path) {
    let path = data_root
        .join("jobs")
        .join(&job.job_id)
        .join("artifacts")
        .join("translation_diagnostics.json");
    let text = match std::fs::read_to_string(&path) {
        Ok(text) => text,
        Err(_) => return,
    };
    let value: serde_json::Value = match serde_json::from_str(&text) {
        Ok(value) => value,
        Err(_) => return,
    };
    let dead = value
        .get("dead_letter_count")
        .and_then(serde_json::Value::as_u64)
        .unwrap_or(0);
    // unresolved_translation_count is derived from policy-translatable blocks
    // that remained untranslated. kept_origin also contains formulas by design.
    let unresolved = value
        .get("unresolved_translation_count")
        .and_then(serde_json::Value::as_u64)
        .unwrap_or(0);
    let count = dead.max(unresolved);
    if count == 0 {
        return;
    }
    job.stage_detail = Some(format!(
        "任务完成，但有 {count} 个内容块保留原文未翻译（多为余额不足、上游限流或超时），充值或稍后重试可补翻"
    ));
    job.append_log(&format!(
        "WARN: {count} block(s) kept in source language (see translation_diagnostics.json); job stays succeeded with a partial-translation warning"
    ));
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::models::domain::{CreateJobInput, JobSnapshot, JobStatusKind};

    fn write_diagnostics(data_root: &std::path::Path, job_id: &str, body: &str) {
        let dir = data_root.join("jobs").join(job_id).join("artifacts");
        std::fs::create_dir_all(&dir).expect("diagnostics dir");
        std::fs::write(dir.join("translation_diagnostics.json"), body).expect("diagnostics file");
    }

    fn warning_job(job_id: &str) -> JobRuntimeState {
        let mut job = JobSnapshot::new(
            job_id.to_string(),
            CreateJobInput::default(),
            vec!["python".to_string()],
        )
        .into_runtime();
        job.stage_detail = Some("任务完成".to_string());
        job
    }

    #[test]
    fn kept_origin_blocks_amend_stage_detail() {
        let root = std::env::temp_dir().join(format!(
            "rust-api-dead-letter-{}-{}",
            std::process::id(),
            fastrand::u64(..)
        ));
        let data_root = root.join("data");
        write_diagnostics(
            &data_root,
            "job-1",
            r#"{"status_summary": {"translated": 121, "kept_origin": 18}, "dead_letter_count": 18}"#,
        );
        let mut job = warning_job("job-1");
        attach_untranslated_content_warning(&mut job, &data_root);
        let detail = job.stage_detail.clone().unwrap_or_default();
        assert!(detail.contains("18"), "detail: {detail}");
        assert!(detail.contains("保留原文未翻译"), "detail: {detail}");
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn clean_translation_leaves_stage_detail_untouched() {
        let root = std::env::temp_dir().join(format!(
            "rust-api-dead-letter-clean-{}-{}",
            std::process::id(),
            fastrand::u64(..)
        ));
        let data_root = root.join("data");
        write_diagnostics(
            &data_root,
            "job-1",
            r#"{"status_summary": {"translated": 139, "kept_origin": 0}, "dead_letter_count": 0}"#,
        );
        let mut job = warning_job("job-1");
        attach_untranslated_content_warning(&mut job, &data_root);
        assert_eq!(job.stage_detail.as_deref(), Some("任务完成"));
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn warning_uses_unresolved_translation_count_instead_of_all_kept_origin() {
        let root = std::env::temp_dir().join(format!(
            "rust-api-dead-letter-formulas-{}-{}",
            std::process::id(),
            fastrand::u64(..)
        ));
        let data_root = root.join("data");
        write_diagnostics(
            &data_root,
            "job-1",
            r#"{"status_summary":{"kept_origin":246},"dead_letter_count":0,"unresolved_translation_count":12}"#,
        );
        let mut job = warning_job("job-1");
        attach_untranslated_content_warning(&mut job, &data_root);
        assert!(job
            .stage_detail
            .as_deref()
            .unwrap_or_default()
            .contains("12"));
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn formula_only_kept_origin_does_not_add_untranslated_warning() {
        let root = std::env::temp_dir().join(format!(
            "rust-api-dead-letter-formulas-only-{}-{}",
            std::process::id(),
            fastrand::u64(..)
        ));
        let data_root = root.join("data");
        write_diagnostics(
            &data_root,
            "job-1",
            r#"{"status_summary":{"kept_origin":246,"translated":0},"dead_letter_count":0,"unresolved_translation_count":0}"#,
        );
        let mut job = warning_job("job-1");
        attach_untranslated_content_warning(&mut job, &data_root);
        assert_eq!(job.stage_detail.as_deref(), Some("任务完成"));
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn mixed_formula_and_translated_blocks_report_only_untranslated_count() {
        let root = std::env::temp_dir().join(format!(
            "rust-api-dead-letter-mixed-{}-{}",
            std::process::id(),
            fastrand::u64(..)
        ));
        let data_root = root.join("data");
        write_diagnostics(
            &data_root,
            "job-1",
            r#"{"status_summary":{"kept_origin":8,"translated":11},"dead_letter_count":2,"unresolved_translation_count":2}"#,
        );
        let mut job = warning_job("job-1");
        attach_untranslated_content_warning(&mut job, &data_root);
        let detail = job.stage_detail.as_deref().unwrap_or_default();
        assert!(detail.contains("2"), "detail: {detail}");
        assert!(!detail.contains("8"), "detail: {detail}");
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn missing_diagnostics_file_is_silent() {
        let root = std::env::temp_dir().join(format!(
            "rust-api-dead-letter-missing-{}-{}",
            std::process::id(),
            fastrand::u64(..)
        ));
        let mut job = warning_job("job-1");
        attach_untranslated_content_warning(&mut job, &root.join("data"));
        assert_eq!(job.stage_detail.as_deref(), Some("任务完成"));
        let _ = std::fs::remove_dir_all(&root);
    }

    fn failed_job_with_unresolved_items() -> JobRuntimeState {
        let mut job = JobSnapshot::new(
            "job-terminal-log".to_string(),
            CreateJobInput::default(),
            vec!["python".to_string()],
        )
        .into_runtime();
        job.status = JobStatusKind::Failed;
        job.stage = Some("failed".to_string());
        let payload = serde_json::json!({
            "failed_stage": "translation",
            "failure_code": "translation_unresolved_items",
            "failure_category": "translation",
            "summary": "翻译未完成：6 个片段未解决",
            "detail": "StreamFrameDecodeError: invalid chunk header",
            "unresolved_count": 6,
            "unresolved_items": [
                {"item_id": "p001-b001", "page": 1, "reason": "stream_decode_failed"}
            ],
            "raw_exception_type": "TranslationUnresolvedItemsError"
        });
        job.error = Some(format!(
            "Traceback (most recent call last):\nstructured failure json: {payload}"
        ));
        let failure = crate::job_failure::classify_job_failure(&job.snapshot());
        job.replace_failure_info(failure);
        job
    }

    #[test]
    fn failed_job_emits_terminal_failure_line_with_unresolved_count() {
        let job = failed_job_with_unresolved_items();
        let line = terminal_failure_log_line(&job).expect("failed job should log");
        assert_eq!(
            line,
            "job terminal failure job_id=job-terminal-log stage=translation code=translation_unresolved_items count=6"
        );
    }

    #[test]
    fn succeeded_job_does_not_emit_terminal_failure_line() {
        let mut job = failed_job_with_unresolved_items();
        job.status = JobStatusKind::Succeeded;
        job.stage = Some("finished".to_string());
        assert!(terminal_failure_log_line(&job).is_none());
    }

    #[test]
    fn non_unresolved_failure_logs_zero_count() {
        let mut job = JobSnapshot::new(
            "job-rate-limit".to_string(),
            CreateJobInput::default(),
            vec!["python".to_string()],
        )
        .into_runtime();
        job.status = JobStatusKind::Failed;
        job.stage = Some("translation".to_string());
        job.error = Some("HTTP 429 Too Many Requests".to_string());
        let failure = crate::job_failure::classify_job_failure(&job.snapshot());
        job.replace_failure_info(failure);
        let line = terminal_failure_log_line(&job).expect("failed job should log");
        assert_eq!(
            line,
            "job terminal failure job_id=job-rate-limit stage=translation code=rate_limited count=0"
        );
    }
}
