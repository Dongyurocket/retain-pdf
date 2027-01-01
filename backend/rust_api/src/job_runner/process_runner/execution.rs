use std::collections::HashSet;
use std::future::Future;
use std::process::ExitStatus;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Instant, SystemTime};

use anyhow::{Context, Result};
use tokio::sync::{Notify, RwLock};
use tokio::time::{timeout, Duration};

use crate::config::WorkerProcessRuntimeConfig;
use crate::models::domain::JobRuntimeState;

use super::super::cancel_registry::{is_cancel_requested_any, register_cancel_notifier};
use super::super::{terminate_job_process_tree, JobPersistDeps};
use super::io_support::{read_stdout, read_stream, should_continue_after_cancel};
use super::timeout_support::{effective_worker_timeout_secs, persist_timeout_failure};

pub(super) struct CompletedProcess {
    pub(super) status: ExitStatus,
    pub(super) started: Instant,
    pub(super) started_wall_time: SystemTime,
    pub(super) stdout_text: String,
    pub(super) stderr_text: String,
    pub(super) latest_job: JobRuntimeState,
}

pub(super) enum ProcessExecution {
    Completed(CompletedProcess),
    TimedOut(JobRuntimeState),
}

async fn wait_for_cancel_signal(
    canceled_jobs: &Arc<RwLock<HashSet<String>>>,
    job_id: &str,
    extra_cancel_job_ids: &[String],
    notifiers: &[Arc<Notify>],
) {
    loop {
        // Register `notified()` futures BEFORE checking the registry so no
        // cancel wakeup occurring in the gap can be lost.
        let mut futures = notifiers
            .iter()
            .map(|notify| Box::pin(notify.notified()))
            .collect::<Vec<_>>();
        if is_cancel_requested_any(canceled_jobs, job_id, extra_cancel_job_ids).await {
            return;
        }
        if futures.is_empty() {
            tokio::time::sleep(Duration::from_millis(200)).await;
            continue;
        }
        std::future::poll_fn(|cx| {
            for fut in &mut futures {
                if fut.as_mut().poll(cx).is_ready() {
                    return std::task::Poll::Ready(());
                }
            }
            std::task::Poll::Pending
        })
        .await;
    }
}

pub(super) async fn collect_process_execution(
    persist: &JobPersistDeps,
    canceled_jobs: &Arc<RwLock<HashSet<String>>>,
    worker_runtime: &WorkerProcessRuntimeConfig<'_>,
    child: &mut tokio::process::Child,
    job: JobRuntimeState,
    extra_cancel_job_ids: &[String],
) -> Result<ProcessExecution> {
    let stdout = child.stdout.take().context("missing stdout pipe")?;
    let stderr = child.stderr.take().context("missing stderr pipe")?;
    let child_pid = job.pid.or_else(|| child.id());
    let job_id = job.job_id.clone();
    let in_normalizing_stage = Arc::new(AtomicBool::new(should_continue_after_cancel(&job)));
    let mut notifiers = Vec::with_capacity(1 + extra_cancel_job_ids.len());
    notifiers.push(register_cancel_notifier(&job_id));
    for extra_id in extra_cancel_job_ids {
        notifiers.push(register_cancel_notifier(extra_id));
    }

    let page_count = job
        .upload_id
        .as_deref()
        .filter(|id| !id.trim().is_empty())
        .or_else(|| {
            let id = job.request_payload.source.upload_id.as_str();
            (!id.trim().is_empty()).then_some(id)
        })
        .and_then(|id| persist.db.get_upload(id).ok())
        .map(|upload| upload.page_count);
    let timeout_secs = effective_worker_timeout_secs(
        job.request_payload.runtime.timeout_seconds,
        job.request_payload.translation.timeout_seconds,
        &job.workflow,
        page_count,
    );
    let mut stdout_handle = tokio::spawn(read_stdout(
        persist.clone(),
        canceled_jobs.clone(),
        job,
        stdout,
        extra_cancel_job_ids.to_vec(),
        in_normalizing_stage.clone(),
    ));
    let mut stderr_handle = tokio::spawn(read_stream(stderr));
    let started = Instant::now();
    let started_wall_time = SystemTime::now();

    let result = async {
        let deadline = (timeout_secs > 0)
            .then(|| tokio::time::Instant::now() + Duration::from_secs(timeout_secs as u64));
        let mut cancel_watch_active = true;

        let status = loop {
            let sleep_fut = async {
                match deadline {
                    Some(until) => tokio::time::sleep_until(until).await,
                    None => std::future::pending::<()>().await,
                }
            };
            tokio::select! {
                biased;
                wait_result = child.wait() => {
                    break wait_result?;
                }
                () = wait_for_cancel_signal(canceled_jobs, &job_id, extra_cancel_job_ids, &notifiers), if cancel_watch_active => {
                    if in_normalizing_stage.load(Ordering::Acquire) {
                        // Preserve io_support.rs controlled completion semantics
                        // for the `normalizing` stage: do not kill the worker;
                        // let it finish (still bounded by the stage timeout).
                        tracing::info!(
                            "cancel requested for {} during normalizing stage; allowing controlled completion",
                            job_id
                        );
                        cancel_watch_active = false;
                        continue;
                    }
                    if let Some(pid) = child_pid {
                        let _ = terminate_job_process_tree(
                            pid,
                            worker_runtime.worker_terminate_grace_secs,
                            worker_runtime.worker_terminate_poll_ms,
                        )
                        .await;
                    }
                    let _ = child.start_kill();
                    match timeout(Duration::from_secs(5), child.wait()).await {
                        Ok(Ok(exit_status)) => break exit_status,
                        Ok(Err(error)) => return Err(error.into()),
                        Err(_) => {
                            anyhow::bail!("timed out waiting to reap canceled worker process")
                        }
                    }
                }
                () = sleep_fut => {
                    if let Some(pid) = child_pid {
                        let _ = terminate_job_process_tree(
                            pid,
                            worker_runtime.worker_terminate_grace_secs,
                            worker_runtime.worker_terminate_poll_ms,
                        )
                        .await;
                    }
                    let _ = child.start_kill();
                    match timeout(Duration::from_secs(5), child.wait()).await {
                        Ok(Ok(_)) => {}
                        Ok(Err(error)) => {
                            tracing::warn!("failed to reap timed-out worker process: {error:#}")
                        }
                        Err(_) => tracing::warn!(
                            "timed out waiting to reap worker process after termination; it may remain a zombie until the server exits"
                        ),
                    }
                    let (stdout_text, stdout_job) = timeout(Duration::from_secs(5), &mut stdout_handle)
                        .await
                        .context("worker stdout did not close after exit")???;
                    let stderr_text = timeout(Duration::from_secs(5), &mut stderr_handle)
                        .await
                        .context("worker stderr did not close after exit")???;
                    return Ok(ProcessExecution::TimedOut(persist_timeout_failure(
                        persist,
                        worker_runtime.project_root,
                        stdout_job,
                        started,
                        stdout_text,
                        stderr_text,
                        timeout_secs,
                    )?));
                }
            }
        };

        let (stdout_text, latest_job) = timeout(Duration::from_secs(5), &mut stdout_handle)
            .await
            .context("worker stdout did not close after exit")???;
        let stderr_text = timeout(Duration::from_secs(5), &mut stderr_handle)
            .await
            .context("worker stderr did not close after exit")???;
        Ok(ProcessExecution::Completed(CompletedProcess {
            status,
            started,
            started_wall_time,
            stdout_text,
            stderr_text,
            latest_job,
        }))
    }
    .await;
    // No detached reader may overwrite the terminal state after this returns.
    if !stdout_handle.is_finished() {
        stdout_handle.abort();
        let _ = stdout_handle.await;
    }
    if !stderr_handle.is_finished() {
        stderr_handle.abort();
        let _ = stderr_handle.await;
    }
    result
}
