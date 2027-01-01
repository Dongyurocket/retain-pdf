use std::sync::OnceLock;
use std::time::Duration;

use tokio::process::Command;
use tokio::sync::Semaphore;

use crate::error::AppError;
use crate::models::api::{redact_json_value, redact_text, sensitive_values, TranslationReplayView};
use crate::models::domain::JobSnapshot;
use crate::storage_paths::resolve_job_root;

use super::super::creation::context::ReplayDeps;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;
const REPLAY_TIMEOUT: Duration = Duration::from_secs(120);
const MAX_CONCURRENT_REPLAYS: usize = 4;

fn replay_semaphore() -> &'static Semaphore {
    static SEM: OnceLock<Semaphore> = OnceLock::new();
    SEM.get_or_init(|| Semaphore::new(MAX_CONCURRENT_REPLAYS))
}

fn format_replay_failure_message(
    status: std::process::ExitStatus,
    stderr: &[u8],
    secrets: &[String],
) -> String {
    let stderr = redact_text(String::from_utf8_lossy(stderr).trim(), secrets);
    format!(
        "translation replay failed: {}",
        if stderr.is_empty() {
            format!("exit status {status}")
        } else {
            stderr
        }
    )
}

fn format_replay_parse_error_message(
    err: &serde_json::Error,
    stdout: &[u8],
    stderr: &[u8],
    secrets: &[String],
) -> String {
    let stdout_raw = redact_text(String::from_utf8_lossy(stdout).trim(), secrets);
    let stderr_raw = redact_text(String::from_utf8_lossy(stderr).trim(), secrets);
    let stdout_excerpt = if stdout_raw.is_empty() {
        "<empty>".to_string()
    } else {
        stdout_raw.chars().take(240).collect()
    };
    let stderr_excerpt = if stderr_raw.is_empty() {
        "<empty>".to_string()
    } else {
        stderr_raw.chars().take(240).collect()
    };
    redact_text(
        &format!("parse replay payload: {err}; stdout={stdout_excerpt}; stderr={stderr_excerpt}"),
        secrets,
    )
}

async fn run_replay_command_with_timeout(
    command: &mut Command,
    timeout_duration: Duration,
    secrets: &[String],
) -> Result<std::process::Output, AppError> {
    let _permit = replay_semaphore()
        .acquire()
        .await
        .map_err(|_| AppError::internal("replay concurrency limiter closed"))?;
    command.kill_on_drop(true);
    #[cfg(windows)]
    command.creation_flags(CREATE_NO_WINDOW);
    tokio::time::timeout(timeout_duration, command.output())
        .await
        .map_err(|_| {
            AppError::internal(format!(
                "translation replay timed out after {}s",
                timeout_duration.as_secs()
            ))
        })?
        .map_err(|err| {
            AppError::internal(redact_text(&format!("spawn replay script: {err}"), secrets))
        })
}

pub(crate) async fn replay_translation_item(
    deps: &ReplayDeps<'_>,
    job: &JobSnapshot,
    item_id: &str,
) -> Result<TranslationReplayView, AppError> {
    let job_root = resolve_job_root(job, deps.data_root)
        .ok_or_else(|| AppError::not_found(format!("job root not found: {}", job.job_id)))?;
    let script_path = deps
        .scripts_dir
        .join("devtools")
        .join("replay_translation_item.py");
    if !script_path.exists() {
        return Err(AppError::internal(format!(
            "replay script not found: {}",
            script_path.display()
        )));
    }

    let secrets = sensitive_values(&job.request_payload);

    let mut command = Command::new(deps.python_bin);
    command
        .arg(&script_path)
        .arg("--job-root")
        .arg(&job_root)
        .arg("--item-id")
        .arg(item_id)
        .current_dir(deps.project_root)
        .kill_on_drop(true)
        .env("PYTHONUNBUFFERED", "1");
    if !job.request_payload.translation.api_key.trim().is_empty() {
        command.env(
            "RETAIN_TRANSLATION_API_KEY",
            job.request_payload.translation.api_key.trim(),
        );
    }

    let output = run_replay_command_with_timeout(&mut command, REPLAY_TIMEOUT, &secrets).await?;
    if !output.status.success() {
        return Err(AppError::internal(format_replay_failure_message(
            output.status,
            &output.stderr,
            &secrets,
        )));
    }
    let payload: serde_json::Value = serde_json::from_slice(&output.stdout).map_err(|err| {
        AppError::internal(format_replay_parse_error_message(
            &err,
            &output.stdout,
            &output.stderr,
            &secrets,
        ))
    })?;
    Ok(TranslationReplayView {
        job_id: job.job_id.clone(),
        item_id: item_id.to_string(),
        payload: redact_json_value(&payload, &secrets),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn replay_error_paths_redact_stdout_and_stderr_secrets() {
        let secrets = vec!["sk-replay-secret".to_string(), "tok-opt-secret".to_string()];
        let err = serde_json::from_slice::<serde_json::Value>(b"not-json sk-replay-secret")
            .expect_err("must fail to parse");
        let parse_msg = format_replay_parse_error_message(
            &err,
            b"stdout leaked sk-replay-secret",
            b"stderr leaked tok-opt-secret",
            &secrets,
        );
        assert!(!parse_msg.contains("sk-replay-secret"));
        assert!(!parse_msg.contains("tok-opt-secret"));
        assert!(parse_msg.contains("[REDACTED]"));

        #[cfg(windows)]
        let failed_status = std::process::Command::new("cmd")
            .args(["/C", "exit 1"])
            .status()
            .expect("exit 1");
        #[cfg(unix)]
        let failed_status = std::process::Command::new("sh")
            .args(["-c", "exit 1"])
            .status()
            .expect("exit 1");
        let fail_msg = format_replay_failure_message(
            failed_status,
            b"upstream error with sk-replay-secret and tok-opt-secret",
            &secrets,
        );
        assert!(!fail_msg.contains("sk-replay-secret"));
        assert!(!fail_msg.contains("tok-opt-secret"));
        assert!(fail_msg.contains("[REDACTED]"));
    }

    #[tokio::test]
    async fn replay_command_enforces_timeout_and_kills_child_on_drop() {
        let python_bin = if cfg!(windows) { "python" } else { "python3" };
        let mut cmd = Command::new(python_bin);
        cmd.args(["-c", "import time; time.sleep(10)"]);
        let err = run_replay_command_with_timeout(&mut cmd, Duration::from_millis(80), &[])
            .await
            .expect_err("replay command must time out");
        assert!(err.to_string().contains("timed out"));
    }
}
