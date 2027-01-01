use std::path::Path;
use std::process::ExitStatus;
use std::time::Instant;

use crate::models::api::{redact_text, sensitive_values};
use crate::models::domain::{now_iso, JobRuntimeState, ProcessResult};

pub(super) const MAX_PERSISTED_PROCESS_OUTPUT_BYTES: usize = 64 * 1024;

pub(super) fn truncate_process_output(text: &str, max_bytes: usize) -> String {
    if text.len() <= max_bytes {
        return text.to_string();
    }
    let marker_reserve = 64usize.min(max_bytes);
    let usable = max_bytes.saturating_sub(marker_reserve);
    let mut head_end = usable / 2;
    while head_end > 0 && !text.is_char_boundary(head_end) {
        head_end -= 1;
    }
    let tail_budget = usable - (usable / 2);
    let mut tail_start = text.len().saturating_sub(tail_budget);
    while tail_start < text.len() && !text.is_char_boundary(tail_start) {
        tail_start += 1;
    }
    if tail_start <= head_end {
        return text.to_string();
    }
    let omitted = tail_start - head_end;
    format!(
        "{}\n... [truncated {omitted} bytes] ...\n{}",
        &text[..head_end],
        &text[tail_start..]
    )
}

pub(super) fn attach_process_result(
    job: &mut JobRuntimeState,
    status: &ExitStatus,
    started: Instant,
    stdout_text: String,
    stderr_text: &str,
    project_root: &Path,
) {
    job.updated_at = now_iso();
    job.finished_at = Some(now_iso());
    job.pid = None;
    job.pid_created_at = None;
    // Mirror the redaction applied to log_tail at presentation time (see
    // services::jobs::presentation::security::redacted_log_tail): raw stdout
    // and stderr from the worker process can contain credentials sourced
    // from the job's translation/OCR options, so scrub them before they are
    // persisted into result_json.
    let secrets = sensitive_values(&job.request_payload);
    let stdout = truncate_process_output(
        &redact_text(&stdout_text, &secrets),
        MAX_PERSISTED_PROCESS_OUTPUT_BYTES,
    );
    let stderr = truncate_process_output(
        &redact_text(stderr_text, &secrets),
        MAX_PERSISTED_PROCESS_OUTPUT_BYTES,
    );
    job.result = Some(ProcessResult {
        success: status.success(),
        return_code: status.code().unwrap_or(-1),
        duration_seconds: started.elapsed().as_secs_f64(),
        command: job.command.clone(),
        cwd: project_root.to_string_lossy().to_string(),
        stdout,
        stderr,
    });
}

#[cfg(test)]
mod tests {
    use super::{truncate_process_output, MAX_PERSISTED_PROCESS_OUTPUT_BYTES};

    #[test]
    fn truncate_process_output_caps_large_utf8_output_and_keeps_head_and_tail() {
        let short = "hello 世界";
        assert_eq!(
            truncate_process_output(short, MAX_PERSISTED_PROCESS_OUTPUT_BYTES),
            short
        );

        let mut huge = String::from("HEAD_MARKER_开始\n");
        for _ in 0..30_000 {
            huge.push_str("中文日志行-0123456789\n");
        }
        huge.push_str("TAIL_MARKER_结束\n");
        assert!(huge.len() > MAX_PERSISTED_PROCESS_OUTPUT_BYTES * 2);

        let truncated = truncate_process_output(&huge, MAX_PERSISTED_PROCESS_OUTPUT_BYTES);
        assert!(truncated.len() <= MAX_PERSISTED_PROCESS_OUTPUT_BYTES);
        assert!(truncated.starts_with("HEAD_MARKER_开始"));
        assert!(truncated.ends_with("TAIL_MARKER_结束\n"));
        assert!(truncated.contains("[truncated "));
    }
}
