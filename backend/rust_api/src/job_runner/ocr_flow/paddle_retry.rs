use std::time::Duration;

use anyhow::Result;

use crate::job_events::record_custom_runtime_event_with_resources;
use crate::job_runner::{register_job_retry, ProcessRuntimeDeps};
use crate::models::domain::{now_iso, JobRuntimeState};
use crate::ocr_provider::paddle::PaddleProviderError;
use crate::ocr_provider::OcrErrorCategory;

use super::{polling::should_stop_polling, save_ocr_job};

fn status_is_transient(status: u16) -> bool {
    status == 429 || (500..600).contains(&status)
}

fn has_permanent_failure(message: &str) -> bool {
    let text = message.to_lowercase();
    // Match complete status numbers, never substrings of larger provider codes.
    let codes = text
        .split(|c: char| !c.is_ascii_alphanumeric())
        .filter_map(|word| word.parse::<u16>().ok())
        .collect::<Vec<_>>();
    codes
        .iter()
        .any(|code| [400, 401, 403, 404, 413, 422].contains(code))
        || [
            "unauthorized",
            "forbidden",
            "invalid token",
            "invalid_token",
            "token expired",
            "invalid parameter",
            "bad request",
            "unsupported file",
            "50 mb",
            "canceled",
            "cancelled",
            "取消",
            "无效token",
            "无效 token",
            "token无效",
            "认证失败",
            "鉴权失败",
        ]
        .iter()
        .any(|needle| text.contains(needle))
}

pub(super) fn is_transient_paddle_task_failure(message: &str) -> bool {
    if has_permanent_failure(message) {
        return false;
    }
    let text = message.to_lowercase();
    let codes = text
        .split(|c: char| !c.is_ascii_alphanumeric())
        .filter_map(|word| word.parse::<u16>().ok());
    codes.into_iter().any(status_is_transient)
        || [
            "status 5xx",
            "service unavailable",
            "gateway timeout",
            "internal server error",
            "temporarily unavailable",
            "too many requests",
            "timeout",
            "timed out",
            "connection reset",
            "connection refused",
            "connection error",
            "server disconnected",
            "temporary failure",
            "超时",
        ]
        .iter()
        .any(|needle| text.contains(needle))
}

pub(super) fn should_retry_paddle_error(err: &anyhow::Error) -> bool {
    if let Some(provider) = err.downcast_ref::<PaddleProviderError>() {
        let info = provider.info();
        // Explicit permanent causes win even if a message also mentions a 5xx.
        if matches!(
            info.category,
            OcrErrorCategory::Unauthorized
                | OcrErrorCategory::PermissionDenied
                | OcrErrorCategory::InvalidRequest
                | OcrErrorCategory::TaskNotFound
                | OcrErrorCategory::PollTimeout
                | OcrErrorCategory::InvalidProviderResponse
                | OcrErrorCategory::ResultUnpackFailed
        ) {
            return false;
        }
        if info
            .provider_message
            .as_deref()
            .is_some_and(has_permanent_failure)
        {
            return false;
        }
        if let Some(status) = info.http_status {
            return status_is_transient(status);
        }
        if let Some(code) = info
            .provider_code
            .as_deref()
            .and_then(|c| c.parse::<u16>().ok())
        {
            if [400, 401, 403, 404, 413, 422].contains(&code) {
                return false;
            }
            if status_is_transient(code) {
                return true;
            }
        }
        if let Some(message) = &info.provider_message {
            return is_transient_paddle_task_failure(message);
        }
        if matches!(
            info.category,
            OcrErrorCategory::RemoteReadTimeout
                | OcrErrorCategory::ServiceUnavailable
                | OcrErrorCategory::QueueFull
        ) {
            return true;
        }
    }
    if let Some(http) = err.downcast_ref::<reqwest::Error>() {
        if let Some(status) = http.status() {
            return status_is_transient(status.as_u16());
        }
        return http.is_timeout() || http.is_connect() || http.is_body();
    }
    is_transient_paddle_task_failure(
        &err.chain()
            .map(ToString::to_string)
            .collect::<Vec<_>>()
            .join("\n"),
    )
}

fn retry_delay(retry: usize) -> Duration {
    if cfg!(test) {
        Duration::from_millis(1)
    } else {
        Duration::from_secs(if retry == 1 { 2 } else { 5 })
    }
}

/// Returns false as soon as either this job or its parent is canceled.
pub(super) async fn wait_paddle_backoff(
    deps: &ProcessRuntimeDeps,
    job_id: &str,
    parent_job_id: Option<&str>,
    delay: Duration,
) -> bool {
    let deadline = tokio::time::Instant::now() + delay;
    loop {
        if should_stop_polling(deps, job_id, parent_job_id).await {
            return false;
        }
        let remaining = deadline.saturating_duration_since(tokio::time::Instant::now());
        if remaining.is_zero() {
            return true;
        }
        tokio::time::sleep(remaining.min(Duration::from_millis(100))).await;
    }
}

pub(super) async fn schedule_paddle_retry(
    deps: &ProcessRuntimeDeps,
    job: &mut JobRuntimeState,
    parent_job_id: Option<&str>,
    scope: &str,
    resource: &str,
    retry: usize,
    max_retries: usize,
    err: &anyhow::Error,
) -> Result<bool> {
    if should_stop_polling(deps, &job.job_id, parent_job_id).await {
        return Ok(false);
    }
    let delay = retry_delay(retry);
    let reason = err
        .downcast_ref::<PaddleProviderError>()
        .map(PaddleProviderError::stage_detail)
        .unwrap_or_else(|| format!("{err:#}"));
    job.append_log(&format!(
        "Paddle {scope} retry {retry}/{max_retries} for {resource} in {}ms after error: {reason}",
        delay.as_millis(),
    ));
    job.stage = Some("ocr_processing".to_string());
    job.stage_detail = Some(format!(
        "Paddle 短暂异常，{}s 后重试（{retry}/{max_retries}）",
        delay.as_secs_f64(),
    ));
    job.updated_at = now_iso();
    register_job_retry(job);
    record_custom_runtime_event_with_resources(
        deps.db.as_ref(),
        &deps.persist.data_root,
        &deps.persist.output_root,
        &job.snapshot(),
        "warn",
        "retry_scheduled",
        "Paddle 短暂异常，准备重试",
        Some(serde_json::json!({
            "scope": format!("paddle_{scope}"), "resource_id": resource,
            "attempt": retry, "max_attempts": max_retries + 1,
            "delay_seconds": delay.as_secs_f64(), "reason": reason,
        })),
    );
    save_ocr_job(deps, job, parent_job_id).await?;
    Ok(wait_paddle_backoff(deps, &job.job_id, parent_job_id, delay).await)
}
