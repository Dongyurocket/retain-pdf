//! Optional domain-context cache prewarm while OCR is running.

use std::fs::File;
use std::path::Path;
use std::process::Stdio;
use std::time::{Duration, Instant};

use anyhow::{Context, Result};
use tokio::process::{Child, Command};
use tracing::{info, warn};

use crate::config::WorkerProcessRuntimeConfig;
use crate::models::domain::JobRuntimeState;
use crate::storage_paths::JobPaths;
use crate::worker_command::{build_worker_stage_command, WorkerStageCommand};

use super::ProcessRuntimeDeps;

pub(super) const DOMAIN_PREWARM_FINISH_TIMEOUT: Duration = Duration::from_secs(30);
const DOMAIN_PREWARM_LOG_FILE_NAME: &str = "domain-prewarm.log";

pub(super) struct DomainPrewarmProcess {
    job_id: String,
    child: Option<Child>,
    started: Instant,
    reaped: bool,
}

fn force_full_reprocess(job: &JobRuntimeState) -> bool {
    job.request_payload
        .translation
        .options
        .get("bypass_cache")
        .and_then(serde_json::Value::as_bool)
        .unwrap_or(false)
}

fn wanted(job: &JobRuntimeState, source_pdf_path: &Path) -> bool {
    job.request_payload
        .translation
        .mode
        .trim()
        .eq_ignore_ascii_case("sci")
        && !job.request_payload.ocr.no_cache
        && !force_full_reprocess(job)
        && !job.request_payload.translation.api_key.trim().is_empty()
        && source_pdf_path.is_file()
}

pub(super) fn start_domain_prewarm(
    deps: &ProcessRuntimeDeps,
    job: &JobRuntimeState,
    job_paths: &JobPaths,
    source_pdf_path: &Path,
) -> Option<DomainPrewarmProcess> {
    if !wanted(job, source_pdf_path) {
        return None;
    }
    match spawn(deps, job, job_paths, source_pdf_path) {
        Ok(child) => {
            info!(job_id = %job.job_id, "domain cache prewarm started alongside OCR");
            Some(DomainPrewarmProcess {
                job_id: job.job_id.clone(),
                child: Some(child),
                started: Instant::now(),
                reaped: false,
            })
        }
        Err(error) => {
            warn!(
                job_id = %job.job_id,
                error = %format!("{error:#}"),
                "domain cache prewarm did not start"
            );
            None
        }
    }
}

fn spawn(
    deps: &ProcessRuntimeDeps,
    job: &JobRuntimeState,
    job_paths: &JobPaths,
    source_pdf_path: &Path,
) -> Result<Child> {
    let api_key = job.request_payload.translation.api_key.trim();
    let argv = build_worker_stage_command(
        &deps.worker_command_runtime(),
        &job.request_payload,
        job_paths,
        WorkerStageCommand::DomainPrewarm { source_pdf_path },
    )?;
    let (program, args) = argv
        .split_first()
        .context("domain prewarm command is empty")?;
    std::fs::create_dir_all(&job_paths.logs_dir)
        .with_context(|| format!("create logs dir: {}", job_paths.logs_dir.display()))?;
    let log_path = job_paths.logs_dir.join(DOMAIN_PREWARM_LOG_FILE_NAME);
    let log = File::create(&log_path)
        .with_context(|| format!("create domain prewarm log: {}", log_path.display()))?;
    let runtime: WorkerProcessRuntimeConfig<'_> = deps.worker_process_runtime();
    let mut command = Command::new(program);
    command
        .args(args)
        .env("RUST_API_DATA_ROOT", runtime.data_root)
        .env("RUST_API_OUTPUT_ROOT", runtime.output_root)
        .env("OUTPUT_ROOT", runtime.output_root)
        .env("PYTHONUNBUFFERED", "1")
        .env("RETAIN_TRANSLATION_API_KEY", api_key)
        .env_remove("RETAIN_OCR_CREDENTIAL")
        .env_remove("RETAIN_MINERU_API_TOKEN")
        .env_remove("MINERU_API_TOKEN")
        .env_remove("RETAIN_PADDLE_API_TOKEN")
        .env_remove("PADDLE_API_TOKEN")
        .current_dir(runtime.project_root)
        .stdin(Stdio::null())
        .stdout(Stdio::from(log.try_clone()?))
        .stderr(Stdio::from(log))
        .kill_on_drop(true);
    command
        .spawn()
        .with_context(|| format!("spawn domain prewarm helper: {program}"))
}

impl DomainPrewarmProcess {
    pub(super) async fn finish(mut self, timeout: Duration) {
        let Some(child) = self.child.as_mut() else {
            self.reaped = true;
            return;
        };
        match tokio::time::timeout(timeout, child.wait()).await {
            Ok(Ok(status)) => {
                self.reaped = true;
                if status.success() {
                    info!(
                        job_id = %self.job_id,
                        elapsed_ms = self.started.elapsed().as_millis() as u64,
                        "domain cache prewarm finished"
                    );
                } else {
                    warn!(
                        job_id = %self.job_id,
                        status = %status,
                        "domain cache prewarm exited with failure"
                    );
                }
            }
            Ok(Err(error)) => {
                warn!(job_id = %self.job_id, error = %error, "domain prewarm wait failed");
                self.terminate_and_reap().await;
            }
            Err(_) => {
                warn!(
                    job_id = %self.job_id,
                    timeout_secs = timeout.as_secs(),
                    "domain cache prewarm timed out after OCR; stopping helper"
                );
                self.terminate_and_reap().await;
            }
        }
    }

    pub(super) async fn stop(mut self, reason: &str) {
        warn!(
            job_id = %self.job_id,
            reason,
            "stopping domain cache prewarm helper"
        );
        self.terminate_and_reap().await;
    }

    async fn terminate_and_reap(&mut self) {
        if self.reaped {
            return;
        }
        if let Some(mut child) = self.child.take() {
            let _ = child.kill().await;
            let _ = child.wait().await;
        }
        self.reaped = true;
    }
}

impl Drop for DomainPrewarmProcess {
    fn drop(&mut self) {
        if !self.reaped {
            if let Some(mut child) = self.child.take() {
                if let Ok(runtime) = tokio::runtime::Handle::try_current() {
                    runtime.spawn(async move {
                        let _ = child.kill().await;
                        let _ = child.wait().await;
                    });
                } else {
                    // `kill_on_drop` is also enabled on spawn; without a Tokio
                    // runtime this still terminates the child as the handle drops.
                    let _ = child.start_kill();
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::{force_full_reprocess, wanted};
    use crate::models::domain::JobSnapshot;
    use crate::models::request::CreateJobInput;

    fn test_job() -> crate::models::domain::JobRuntimeState {
        let mut input = CreateJobInput::default();
        input.translation.mode = "sci".to_string();
        input.translation.api_key = "sk-test".to_string();
        JobSnapshot::new(
            "job-domain-prewarm".to_string(),
            input,
            vec!["noop".to_string()],
        )
        .into_runtime()
    }

    #[test]
    fn prewarm_requires_sci_mode_key_and_source() {
        let source = std::env::temp_dir().join(format!(
            "retainpdf-domain-prewarm-{}.pdf",
            std::process::id()
        ));
        std::fs::write(&source, b"%PDF-1.7").expect("write source");
        let mut job = test_job();
        assert!(wanted(&job, &source));

        job.request_payload.translation.mode = "fast".to_string();
        assert!(!wanted(&job, &source));
        job.request_payload.translation.mode = "sci".to_string();
        job.request_payload.translation.api_key.clear();
        assert!(!wanted(&job, &source));
        let _ = std::fs::remove_file(source);
    }

    #[test]
    fn no_cache_and_force_full_reprocess_strictly_skip_prewarm() {
        let source = std::env::temp_dir().join(format!(
            "retainpdf-domain-prewarm-guard-{}.pdf",
            std::process::id()
        ));
        std::fs::write(&source, b"%PDF-1.7").expect("write source");
        let mut job = test_job();
        job.request_payload.ocr.no_cache = true;
        assert!(!wanted(&job, &source));
        assert!(!force_full_reprocess(&job));

        job.request_payload.ocr.no_cache = false;
        job.request_payload
            .translation
            .options
            .insert("bypass_cache".to_string(), serde_json::Value::Bool(true));
        assert!(force_full_reprocess(&job));
        assert!(!wanted(&job, &source));
        let _ = std::fs::remove_file(source);
    }
}
