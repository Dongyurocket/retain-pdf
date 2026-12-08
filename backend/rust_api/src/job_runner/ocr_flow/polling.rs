use std::time::Instant;

use anyhow::{anyhow, Result};
use tokio::time::{sleep, Duration};

use super::super::cancel_registry::is_cancel_requested_any;
use crate::job_runner::ProcessRuntimeDeps;
use crate::models::domain::JobStatusKind;

pub(super) async fn should_stop_polling(
    deps: &ProcessRuntimeDeps,
    job_id: &str,
    parent_job_id: Option<&str>,
) -> bool {
    let extra = parent_job_id
        .map(str::to_string)
        .into_iter()
        .collect::<Vec<_>>();
    if is_cancel_requested_any(deps.canceled_jobs.as_ref(), job_id, &extra).await {
        return true;
    }
    parent_job_id
        .and_then(|id| deps.db.get_job(id).ok())
        .is_some_and(|job| job.status == JobStatusKind::Canceled)
}

pub(super) async fn wait_next_poll_or_timeout<M>(
    started: Instant,
    timeout_secs: u64,
    poll_interval_secs: u64,
    timeout_message: M,
) -> Result<()>
where
    M: FnOnce() -> String,
{
    wait_next_poll_or_timeout_for(
        started,
        timeout_secs,
        Duration::from_secs(poll_interval_secs),
        timeout_message,
    )
    .await
}

pub(super) async fn wait_next_poll_or_timeout_for<M>(
    started: Instant,
    timeout_secs: u64,
    poll_interval: Duration,
    timeout_message: M,
) -> Result<()>
where
    M: FnOnce() -> String,
{
    if started.elapsed().as_secs() > timeout_secs {
        return Err(anyhow!(timeout_message()));
    }
    sleep(poll_interval).await;
    Ok(())
}

/// Poll Paddle once per second after it has extracted at least 90% of the pages.
pub(super) fn near_done_poll_interval(
    configured_secs: u64,
    extracted_pages: Option<i64>,
    total_pages: Option<i64>,
) -> Duration {
    let configured = Duration::from_secs(configured_secs.max(1));
    let near_done = matches!(
        (extracted_pages, total_pages),
        (Some(done), Some(total))
            if total > 0 && done.saturating_mul(10) >= total.saturating_mul(9)
    );
    if near_done {
        configured.min(Duration::from_secs(1))
    } else {
        configured
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn timeout_detects_expired_window() {
        let started = Instant::now() - Duration::from_secs(3);
        let result = futures_like_block_on(wait_next_poll_or_timeout(started, 1, 0, || {
            "timeout".to_string()
        }));
        assert!(result.is_err());
    }

    #[test]
    fn timeout_allows_fresh_window() {
        let started = Instant::now();
        let result = futures_like_block_on(wait_next_poll_or_timeout(started, 1, 0, || {
            "timeout".to_string()
        }));
        assert!(result.is_ok());
    }

    #[test]
    fn paddle_poll_interval_speeds_up_at_ninety_percent() {
        assert_eq!(
            near_done_poll_interval(5, Some(37), Some(41)),
            Duration::from_secs(1)
        );
        assert_eq!(
            near_done_poll_interval(5, Some(36), Some(41)),
            Duration::from_secs(5)
        );
        assert_eq!(
            near_done_poll_interval(5, None, Some(41)),
            Duration::from_secs(5)
        );
        assert_eq!(
            near_done_poll_interval(1, Some(1), Some(41)),
            Duration::from_secs(1)
        );
    }

    fn futures_like_block_on<F: std::future::Future>(future: F) -> F::Output {
        tokio::runtime::Runtime::new()
            .expect("runtime")
            .block_on(future)
    }
}
