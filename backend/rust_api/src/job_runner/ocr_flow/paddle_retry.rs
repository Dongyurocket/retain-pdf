use std::time::Duration;

use anyhow::Result;

use crate::job_events::record_custom_runtime_event_with_resources;
use crate::job_runner::{register_job_retry, ProcessRuntimeDeps};
use crate::models::domain::{now_iso, JobRuntimeState};
use crate::ocr_provider::paddle::PaddleProviderError;
use crate::ocr_provider::OcrErrorCategory;

use super::{polling::should_stop_polling, save_ocr_job};

pub(super) const MAX_RETRY_AFTER_WAIT_SECS: u64 = 120;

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
        if info
            .retry_after_secs
            .is_some_and(|seconds| seconds > MAX_RETRY_AFTER_WAIT_SECS)
        {
            return false;
        }
        if matches!(
            info.category,
            OcrErrorCategory::QuotaExceeded
                | OcrErrorCategory::Unauthorized
                | OcrErrorCategory::PermissionDenied
                | OcrErrorCategory::InvalidRequest
                | OcrErrorCategory::TaskNotFound
                | OcrErrorCategory::PollTimeout
                | OcrErrorCategory::InvalidProviderResponse
                | OcrErrorCategory::ResultUnpackFailed
        ) {
            return false;
        }
        if matches!(info.category, OcrErrorCategory::QueueFull) || info.http_status == Some(429) {
            return true;
        }
        if info.http_status == Some(413) {
            return false;
        }
        if matches!(
            info.category,
            OcrErrorCategory::RemoteReadTimeout | OcrErrorCategory::ServiceUnavailable
        ) || info.http_status.is_some_and(|s| (500..600).contains(&s))
        {
            return true;
        }
        if !matches!(
            info.category,
            OcrErrorCategory::ProviderFailed
                | OcrErrorCategory::HttpStatus
                | OcrErrorCategory::ResultDownloadFailed
                | OcrErrorCategory::Unknown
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

pub(super) fn is_quota_exceeded_error(err: &anyhow::Error) -> bool {
    err.downcast_ref::<PaddleProviderError>()
        .is_some_and(|e| e.info().category == OcrErrorCategory::QuotaExceeded)
}

pub(super) fn is_fatal_stop_all_error(err: &anyhow::Error) -> bool {
    err.downcast_ref::<PaddleProviderError>().is_some_and(|e| {
        matches!(
            e.info().category,
            OcrErrorCategory::QuotaExceeded
                | OcrErrorCategory::Unauthorized
                | OcrErrorCategory::PermissionDenied
                | OcrErrorCategory::InvalidRequest
                | OcrErrorCategory::TaskNotFound
                | OcrErrorCategory::PollTimeout
                | OcrErrorCategory::InvalidProviderResponse
                | OcrErrorCategory::ResultUnpackFailed
        )
    })
}

pub(super) fn is_queue_full_error(err: &anyhow::Error) -> bool {
    err.downcast_ref::<PaddleProviderError>().is_some_and(|e| {
        e.info().category == OcrErrorCategory::QueueFull || e.info().http_status == Some(429)
    })
}

pub(super) fn max_retries_for_paddle_error(err: &anyhow::Error, default_max: usize) -> usize {
    if is_queue_full_error(err) {
        4
    } else {
        default_max
    }
}

pub(super) fn paddle_retry_delay(retry: usize, err: &anyhow::Error) -> Duration {
    let delay = compute_paddle_retry_delay_secs(retry, err);
    if cfg!(test) {
        return Duration::from_millis(1);
    }
    if err
        .downcast_ref::<PaddleProviderError>()
        .and_then(|e| e.info().retry_after_secs)
        .is_some()
    {
        return delay;
    }
    let jitter = if is_queue_full_error(err) {
        fastrand::u64(0..=1000)
    } else {
        fastrand::u64(0..=250)
    };
    delay + Duration::from_millis(jitter)
}

pub(super) fn compute_paddle_retry_delay_secs(retry: usize, err: &anyhow::Error) -> Duration {
    if let Some(seconds) = err
        .downcast_ref::<PaddleProviderError>()
        .and_then(|e| e.info().retry_after_secs)
        .filter(|seconds| *seconds <= MAX_RETRY_AFTER_WAIT_SECS)
    {
        return Duration::from_secs(seconds);
    }
    if is_queue_full_error(err) {
        Duration::from_secs([5, 10, 20, 30][retry.saturating_sub(1).min(3)])
    } else {
        Duration::from_secs([2, 5, 10][retry.saturating_sub(1).min(2)])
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
    let delay = paddle_retry_delay(retry, err);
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

#[cfg(test)]
mod contract_tests {
    use super::*;
    #[test]
    fn structured_categories_win_over_http_and_message_heuristics() {
        for status in [400, 429] {
            let error = anyhow::Error::new(
                PaddleProviderError::http_status(
                    "submit",
                    reqwest::StatusCode::from_u16(status).unwrap(),
                    r#"{"code":10010,"msg":"HTTP 400 bad request queue full"}"#,
                    None,
                    None,
                )
                .with_retry_after_secs(Some(900)),
            );
            assert!(!should_retry_paddle_error(&error));
            assert_eq!(max_retries_for_paddle_error(&error, 2), 4);
            assert_eq!(
                error
                    .downcast_ref::<PaddleProviderError>()
                    .unwrap()
                    .info()
                    .retry_after_secs,
                Some(900)
            );
        }
        for status in [403, 503] {
            let error = anyhow::Error::new(PaddleProviderError::http_status(
                "submit",
                reqwest::StatusCode::from_u16(status).unwrap(),
                r#"{"code":12001,"msg":"HTTP 503 quota"}"#,
                None,
                None,
            ));
            assert!(!should_retry_paddle_error(&error));
            assert!(is_quota_exceeded_error(&error));
            assert!(is_fatal_stop_all_error(&error));
        }
        let invalid = anyhow::Error::new(PaddleProviderError::http_status(
            "submit",
            reqwest::StatusCode::BAD_REQUEST,
            "bad request",
            None,
            None,
        ));
        assert!(!should_retry_paddle_error(&invalid));
    }

    #[test]
    fn retry_delay_uses_full_server_seconds_and_rejects_over_budget() {
        let forty_five = anyhow::Error::new(
            PaddleProviderError::http_status(
                "download",
                reqwest::StatusCode::TOO_MANY_REQUESTS,
                "busy",
                None,
                None,
            )
            .with_retry_after_secs(Some(45)),
        );
        assert_eq!(compute_paddle_retry_delay_secs(1, &forty_five), Duration::from_secs(45));
        assert_eq!(paddle_retry_delay(1, &forty_five), Duration::from_millis(1));

        let too_long = anyhow::Error::new(
            PaddleProviderError::http_status(
                "download",
                reqwest::StatusCode::TOO_MANY_REQUESTS,
                "busy",
                None,
                None,
            )
            .with_retry_after_secs(Some(300)),
        );
        assert!(!should_retry_paddle_error(&too_long));
        assert!(
            PaddleProviderError::stage_detail(
                too_long.downcast_ref::<PaddleProviderError>().unwrap()
            )
            .contains("超过本地最大退避预算")
        );

        let exponential = PaddleProviderError::provider_error("submit", 10010, "busy", None);
        assert_eq!(
            compute_paddle_retry_delay_secs(3, &anyhow::Error::new(exponential)),
            Duration::from_secs(20)
        );
    }
}
