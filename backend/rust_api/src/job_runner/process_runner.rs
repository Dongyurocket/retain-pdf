#[cfg(test)]
use crate::models::domain::JobArtifacts;
use crate::models::domain::JobRuntimeState;
use anyhow::Result;

use super::ProcessRuntimeDeps;

mod completion;
mod completion_pipeline;
mod execution;
mod failure_ai_diagnosis;
mod io_support;
mod result_support;
mod startup;
mod timeout_support;

#[cfg(test)]
use self::completion::apply_process_completion;
#[cfg(test)]
use self::completion::is_shutdown_noise;
#[cfg(test)]
use self::completion::ProcessCompletionKind;
#[cfg(test)]
use self::completion::{classify_process_completion, should_treat_shutdown_noise_as_success};
use self::completion_pipeline::finalize_completed_process;
use self::execution::{collect_process_execution, ProcessExecution};
pub(super) use self::failure_ai_diagnosis::spawn_async_ai_failure_diagnosis;
#[cfg(test)]
use self::failure_ai_diagnosis::maybe_attach_ai_failure_diagnosis;
#[cfg(test)]
use self::io_support::should_continue_after_cancel;
use self::startup::{spawn_started_process, SpawnOutcome};
#[cfg(test)]
use self::timeout_support::apply_timeout_failure;
#[cfg(test)]
use self::timeout_support::timeout_detail_for_stage;

pub(crate) async fn execute_process_job(
    deps: ProcessRuntimeDeps,
    job: JobRuntimeState,
    extra_cancel_job_ids: &[String],
) -> Result<JobRuntimeState> {
    let worker_runtime = deps.worker_process_runtime();
    let (job, mut child) = match spawn_started_process(
        &deps.persist,
        &deps.canceled_jobs,
        &worker_runtime,
        job,
        extra_cancel_job_ids,
    )
    .await?
    {
        SpawnOutcome::Started(job, child) => (job, child),
        SpawnOutcome::Canceled(canceled_job) => return Ok(canceled_job),
    };
    let execution = collect_process_execution(
        &deps.persist,
        &deps.canceled_jobs,
        &worker_runtime,
        &mut child,
        job,
        extra_cancel_job_ids,
    )
    .await;
    let execution = match execution {
        Ok(execution) => execution,
        Err(error) => {
            cleanup_failed_process(&mut child, &worker_runtime).await;
            return Err(error);
        }
    };
    let completed = match execution {
        ProcessExecution::Completed(completed) => completed,
        ProcessExecution::TimedOut(timed_out_job) => return Ok(timed_out_job),
    };
    finalize_completed_process(&deps, &worker_runtime, completed, extra_cancel_job_ids).await
}

async fn cleanup_failed_process(
    child: &mut tokio::process::Child,
    runtime: &crate::config::WorkerProcessRuntimeConfig<'_>,
) {
    if let Some(pid) = child.id() {
        if let Err(error) = super::terminate_job_process_tree(
            pid,
            runtime.worker_terminate_grace_secs,
            runtime.worker_terminate_poll_ms,
        )
        .await
        {
            tracing::warn!("failed to terminate worker tree after execution error: {error:#}");
        }
        // Use the owned handle as a fallback if tree termination failed.
        let _ = child.start_kill();
        if let Err(error) = child.wait().await {
            tracing::warn!("failed to reap worker after execution error: {error:#}");
        }
    }
}

#[cfg(test)]
mod tests {
    use std::collections::HashSet;
    use std::fs;
    use std::sync::Arc;

    use super::*;
    use crate::config::AppConfig;
    use crate::db::Db;
    use crate::job_events::persist_runtime_job_with_resources;
    use crate::models::domain::{now_iso, JobFailureInfo, JobSnapshot, JobStatusKind};
    use crate::models::request::CreateJobInput;
    use crate::ocr_provider::{provider_token_env_name, OcrProviderKind};
    use crate::AppState;
    use tokio::sync::{Mutex, RwLock, Semaphore};

    fn build_job() -> JobRuntimeState {
        JobSnapshot::new(
            "job-test".to_string(),
            CreateJobInput::default(),
            vec!["python".to_string()],
        )
        .into_runtime()
    }

    fn test_state(test_name: &str) -> AppState {
        let root = std::env::temp_dir().join(format!(
            "rust-api-process-runner-{test_name}-{}-{}",
            std::process::id(),
            now_iso().replace([':', '.'], "-")
        ));
        let data_root = root.join("data");
        let output_root = data_root.join("jobs");
        let downloads_dir = data_root.join("downloads");
        let uploads_dir = data_root.join("uploads");
        let db_dir = data_root.join("db");
        let rust_api_root = root.join("rust_api");
        let scripts_dir = root.join("scripts");
        fs::create_dir_all(&output_root).expect("create output root");
        fs::create_dir_all(&downloads_dir).expect("create downloads dir");
        fs::create_dir_all(&uploads_dir).expect("create uploads dir");
        fs::create_dir_all(&db_dir).expect("create db dir");
        fs::create_dir_all(&rust_api_root).expect("create rust_api root");
        fs::create_dir_all(&scripts_dir).expect("create scripts dir");

        let config = Arc::new(AppConfig {
            project_root: root.clone(),
            rust_api_root,
            data_root: data_root.clone(),
            scripts_dir: scripts_dir.clone(),
            run_provider_case_script: scripts_dir.join("run_provider_case.py"),
            run_provider_ocr_script: scripts_dir.join("run_provider_ocr.py"),
            run_normalize_ocr_script: scripts_dir.join("run_normalize_ocr.py"),
            run_translate_from_ocr_script: scripts_dir.join("run_translate_from_ocr.py"),
            run_translate_only_script: scripts_dir.join("run_translate_only.py"),
            run_render_only_script: scripts_dir.join("run_render_only.py"),
            run_failure_ai_diagnosis_script: scripts_dir.join("diagnose_failure_with_ai.py"),
            uploads_dir,
            downloads_dir,
            jobs_db_path: data_root.join("db").join("jobs.db"),
            output_root,
            python_bin: if cfg!(windows) {
                "python".to_string()
            } else {
                "python3".to_string()
            },
            python_entrypoint_mode: crate::config::PythonWorkerEntrypointMode::Script,
            bind_host: "127.0.0.1".to_string(),
            port: 41000,
            simple_port: 41001,
            upload_max_bytes: 0,
            upload_max_pages: 0,
            api_keys: HashSet::new(),
            max_running_jobs: 1,
            provider_limits: crate::config::ProviderLimitsConfig::default(),
            provider_runtime: crate::config::ProviderRuntimeConfig::default(),
            job_runner: crate::config::JobRunnerConfig::default(),
        });

        let db = Arc::new(Db::new(
            config.jobs_db_path.clone(),
            config.data_root.clone(),
        ));
        db.init().expect("init db");

        AppState {
            config,
            db,
            downloads_lock: Arc::new(Mutex::new(())),
            canceled_jobs: Arc::new(RwLock::new(HashSet::new())),
            job_slots: Arc::new(Semaphore::new(1)),
            runtime_id: crate::app::instance_lock::generate_runtime_id(),
        }
    }

    #[tokio::test]
    async fn failed_process_cleanup_stops_and_reaps_owned_worker() {
        let state = test_state("failed-process-cleanup");
        let deps = ProcessRuntimeDeps::new(
            state.config.clone(),
            state.db.clone(),
            state.canceled_jobs.clone(),
            state.job_slots.clone(),
        );
        let runtime = deps.worker_process_runtime();
        let mut job = build_job();
        #[cfg(windows)]
        {
            job.command = vec![
                "cmd.exe".into(),
                "/C".into(),
                "ping -n 30 127.0.0.1 >nul".into(),
            ];
        }
        #[cfg(unix)]
        {
            job.command = vec!["sh".into(), "-c".into(), "sleep 30".into()];
        }
        let mut child = super::super::worker_process::spawn_worker_process(&runtime, &job)
            .expect("spawn owned test worker");
        assert!(child.id().is_some());
        cleanup_failed_process(&mut child, &runtime).await;
        assert!(child.try_wait().expect("query worker").is_some());
        assert!(child.id().is_none());
        let _ = fs::remove_dir_all(&state.config.project_root);
    }

    #[test]
    fn should_continue_after_cancel_only_for_normalizing_stage() {
        let mut job = build_job();
        job.stage = Some("normalizing".to_string());
        assert!(should_continue_after_cancel(&job));

        job.stage = Some("translating".to_string());
        assert!(!should_continue_after_cancel(&job));
    }

    #[test]
    fn shutdown_noise_requires_known_patterns_and_excludes_tracebacks() {
        assert!(is_shutdown_noise("Exception ignored in sys.unraisablehook"));
        assert!(is_shutdown_noise("Exception ignored in"));
        assert!(!is_shutdown_noise("normal stderr"));
        assert!(!is_shutdown_noise(
            "Traceback (most recent call last):\nRuntimeError: real crash\nException ignored in sys.unraisablehook"
        ));
    }

    #[test]
    fn shutdown_noise_success_resolves_relative_artifacts_and_requires_fresh_evidence() {
        let state = test_state("shutdown-noise-freshness");
        let data_root = &state.config.data_root;
        let rendered_dir = data_root.join("jobs/job-sn/rendered");
        let artifacts_dir = data_root.join("jobs/job-sn/artifacts");
        fs::create_dir_all(&rendered_dir).unwrap();
        fs::create_dir_all(&artifacts_dir).unwrap();
        let pdf_path = rendered_dir.join("out.pdf");
        let summary_path = artifacts_dir.join("pipeline_summary.json");
        fs::write(&pdf_path, b"%PDF-1.7").unwrap();
        fs::write(&summary_path, b"{}").unwrap();

        let mut job = build_job();
        job.artifacts = Some(JobArtifacts {
            output_pdf: Some("jobs/job-sn/rendered/out.pdf".to_string()),
            summary: Some("jobs/job-sn/artifacts/pipeline_summary.json".to_string()),
            ..JobArtifacts::default()
        });

        // Future run_started_at simulates stale pre-existing artifacts without structured completion event.
        let future_start = std::time::SystemTime::now() + std::time::Duration::from_secs(60);
        assert!(
            !should_treat_shutdown_noise_as_success(
                &job,
                data_root,
                "",
                "Exception ignored in sys.unraisablehook",
                future_start,
            ),
            "stale artifacts without completion event must not be treated as success"
        );

        // Structured completion event with matching job_id AND path confirms this run succeeded.
        let structured_stdout = concat!(
            r#"{"event_type":"artifact_published","job_id":"job-test","payload":{"artifact_key":"output_pdf","path":"jobs/job-sn/rendered/out.pdf"}}"#,
            "\n",
            r#"{"event_type":"artifact_published","job_id":"job-test","payload":{"artifact_key":"pipeline_summary_json","path":"jobs/job-sn/artifacts/pipeline_summary.json"}}"#
        );
        assert!(should_treat_shutdown_noise_as_success(
            &job,
            data_root,
            structured_stdout,
            "Exception ignored in sys.unraisablehook",
            future_start,
        ));

        // Fresh mtime after run_started_at also confirms this run succeeded.
        let past_start = std::time::SystemTime::now() - std::time::Duration::from_secs(5);
        assert!(should_treat_shutdown_noise_as_success(
            &job,
            data_root,
            "",
            "Exception ignored in sys.unraisablehook",
            past_start,
        ));

        // Traceback in stderr must always fail even with fresh artifacts.
        assert!(!should_treat_shutdown_noise_as_success(
            &job,
            data_root,
            structured_stdout,
            "Traceback (most recent call last):\nValueError: boom\nException ignored in sys.unraisablehook",
            past_start,
        ));

        let _ = fs::remove_dir_all(&state.config.project_root);
    }

    #[test]
    fn timeout_detail_distinguishes_stages() {
        assert_eq!(
            timeout_detail_for_stage(Some("normalizing")),
            "normalization timeout"
        );
        assert_eq!(
            timeout_detail_for_stage(Some("translating")),
            "translation timeout"
        );
        assert_eq!(
            timeout_detail_for_stage(Some("rendering")),
            "render timeout"
        );
        assert_eq!(
            timeout_detail_for_stage(Some("ocr_processing")),
            "provider timeout"
        );
        assert_eq!(
            timeout_detail_for_stage(Some("mineru_processing")),
            "provider timeout"
        );
        assert_eq!(timeout_detail_for_stage(Some("running")), "worker timeout");
        assert_eq!(timeout_detail_for_stage(None), "worker timeout");
    }

    #[test]
    fn classify_process_completion_prefers_cancel_then_success_then_noise() {
        assert_eq!(
            classify_process_completion(true, true, true),
            ProcessCompletionKind::Canceled
        );
        assert_eq!(
            classify_process_completion(false, true, true),
            ProcessCompletionKind::Succeeded
        );
        assert_eq!(
            classify_process_completion(false, false, true),
            ProcessCompletionKind::SucceededWithShutdownNoise
        );
        assert_eq!(
            classify_process_completion(false, false, false),
            ProcessCompletionKind::Failed
        );
    }

    #[test]
    fn apply_timeout_failure_marks_job_failed() {
        let mut job = JobSnapshot::new(
            "job-test".to_string(),
            CreateJobInput::default(),
            vec!["python".to_string()],
        );
        job.stage = Some("normalizing".to_string());
        apply_timeout_failure(&mut job, "2026-04-04T00:00:00Z".to_string());
        assert_eq!(job.status, JobStatusKind::Failed);
        assert_eq!(job.stage.as_deref(), Some("failed"));
        assert_eq!(job.stage_detail.as_deref(), Some("normalization timeout"));
        assert_eq!(job.error.as_deref(), Some("normalization timeout"));
    }

    #[tokio::test]
    async fn execute_process_job_preserves_timeout_process_output() {
        let state = test_state("timeout-output");
        let mut job = JobSnapshot::new(
            "job-timeout-output".to_string(),
            CreateJobInput::default(),
            vec![
                state.config.python_bin.clone(),
                "-c".to_string(),
                "import sys, time; print('stdout-before-timeout', flush=True); print('stderr-before-timeout', file=sys.stderr, flush=True); time.sleep(5)".to_string(),
            ],
        )
        .into_runtime();
        job.request_payload.runtime.job_id = job.job_id.clone();
        job.request_payload.runtime.timeout_seconds = 1;
        state.db.save_job(&job.snapshot()).expect("seed timeout job");

        let finished = execute_process_job(
            ProcessRuntimeDeps::new(
                state.config.clone(),
                state.db.clone(),
                state.canceled_jobs.clone(),
                state.job_slots.clone(),
            ),
            job,
            &[],
        )
        .await
        .expect("execute process job");

        assert_eq!(finished.status, JobStatusKind::Failed);
        assert_eq!(finished.stage_detail.as_deref(), Some("worker timeout"));
        let result = finished.result.as_ref().expect("process result");
        assert!(!result.success);
        assert_eq!(result.return_code, -1);
        assert_eq!(
            finished
                .failure
                .as_ref()
                .and_then(|failure| failure.failure_code.as_deref()),
            Some("process_timeout")
        );
        assert_eq!(
            finished
                .failure
                .as_ref()
                .and_then(|failure| failure.failure_category.as_deref()),
            Some("timeout")
        );
        assert!(finished
            .failure
            .as_ref()
            .and_then(|failure| failure.root_cause.as_deref())
            .is_some_and(|root_cause| root_cause.contains("timeout_seconds=1")));
        assert!(result.stdout.contains("stdout-before-timeout"));
        assert!(result.stderr.contains("stderr-before-timeout"));
        assert!(result.duration_seconds >= 1.0);
        assert!(finished
            .log_tail
            .iter()
            .any(|line| line.contains("stdout-before-timeout")));
        assert!(finished
            .log_tail
            .iter()
            .any(|line| line.contains("stderr-before-timeout")));
    }

    #[test]
    fn apply_process_completion_marks_cancel_and_clears_runtime_artifacts() {
        let mut job = build_job();
        job.artifacts = Some(JobArtifacts {
            normalized_document_json: Some("/tmp/doc.json".to_string()),
            normalization_report_json: Some("/tmp/doc.report.json".to_string()),
            schema_version: Some("document.v1".to_string()),
            ..JobArtifacts::default()
        });
        apply_process_completion(&mut job, ProcessCompletionKind::Canceled, "");
        assert_eq!(job.status, JobStatusKind::Canceled);
        assert_eq!(job.stage.as_deref(), Some("canceled"));
        let artifacts = job.artifacts.as_ref().unwrap();
        assert!(artifacts.normalized_document_json.is_none());
        assert!(artifacts.normalization_report_json.is_none());
        assert!(artifacts.schema_version.is_none());
    }

    #[tokio::test]
    async fn maybe_attach_ai_failure_diagnosis_persists_ai_result_and_event() {
        let state = test_state("ai-diagnosis");
        let script = r#"#!/usr/bin/env python3
import argparse
import json
import os
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--input-json", required=True)
parser.add_argument("--model")
parser.add_argument("--base-url")
args = parser.parse_args()

payload = json.loads(Path(args.input_json).read_text(encoding="utf-8"))
assert payload["failure"]["category"] == "unknown"
assert payload["request_payload"]["translation"]["api_key"] == ""
assert payload["request_payload"]["translation"]["api_key_configured"] is True
assert payload["request_payload"]["ocr"]["mineru_token"] == ""
assert payload["request_payload"]["ocr"]["mineru_token_configured"] is False
assert os.environ.get("RETAIN_TRANSLATION_API_KEY") == "sk-test"
print(json.dumps({
    "status": "ok",
    "summary": "AI diagnosis summary",
    "root_cause": "AI root cause",
    "suggestion": "AI suggestion",
    "confidence": "medium",
    "observed_signals": ["unknown-category", "runtime-test"]
}))
"#;
        fs::write(&state.config.run_failure_ai_diagnosis_script, script).expect("write script");

        let mut job = build_job();
        job.job_id = "job-ai-diagnosis".to_string();
        job.request_payload.runtime.job_id = job.job_id.clone();
        job.request_payload.translation.api_key = "sk-test".to_string();
        job.request_payload.translation.model = "deepseek-v4-flash".to_string();
        job.request_payload.translation.base_url = "https://api.deepseek.com/v1".to_string();
        job.status = JobStatusKind::Failed;
        job.stage = Some("failed".to_string());
        job.stage_detail = Some("Python worker 执行失败".to_string());
        job.error = Some("Traceback (most recent call last):\nRuntimeError: boom".to_string());
        job.failure = Some(JobFailureInfo {
            stage: "translation".to_string(),
            category: "unknown".to_string(),
            code: None,
            failed_stage: Some("translation".to_string()),
            failure_code: Some("unknown".to_string()),
            failure_category: Some("internal".to_string()),
            provider_stage: None,
            provider_code: None,
            summary: "任务失败，但暂未识别出明确根因".to_string(),
            root_cause: Some("Traceback (most recent call last):".to_string()),
            retryable: true,
            upstream_host: None,
            provider: Some("translation".to_string()),
            suggestion: Some("查看日志".to_string()),
            last_log_line: Some("RuntimeError: boom".to_string()),
            raw_excerpt: Some("RuntimeError: boom".to_string()),
            raw_error_excerpt: Some("RuntimeError: boom".to_string()),
            raw_diagnostic: None,
            ai_diagnostic: None,
        });
        job.artifacts = Some(JobArtifacts {
            job_root: Some(format!("jobs/{}", job.job_id)),
            ..JobArtifacts::default()
        });
        persist_runtime_job_with_resources(
            state.db.as_ref(),
            &state.config.data_root,
            &state.config.output_root,
            &job,
        )
        .expect("persist runtime job");

        maybe_attach_ai_failure_diagnosis(
            state.db.as_ref(),
            &state.config.failure_ai_diagnosis_runtime(),
            &mut job,
        )
        .await;

        let failure = job.failure.as_ref().expect("failure");
        assert_eq!(failure.category, "unknown");
        let ai = failure.ai_diagnostic.as_ref().expect("ai diagnosis");
        assert_eq!(ai.summary, "AI diagnosis summary");
        assert_eq!(ai.root_cause.as_deref(), Some("AI root cause"));
        assert_eq!(ai.suggestion.as_deref(), Some("AI suggestion"));
        assert_eq!(ai.confidence.as_deref(), Some("medium"));
        assert_eq!(
            ai.observed_signals,
            vec!["unknown-category".to_string(), "runtime-test".to_string()]
        );

        let request_log = state
            .config
            .output_root
            .join(&job.job_id)
            .join("logs")
            .join("failure-ai-diagnosis.request.json");
        let response_log = state
            .config
            .output_root
            .join(&job.job_id)
            .join("logs")
            .join("failure-ai-diagnosis.response.json");
        assert!(request_log.exists());
        assert!(response_log.exists());
        let request_payload: serde_json::Value =
            serde_json::from_str(&fs::read_to_string(&request_log).expect("read request log"))
                .expect("parse request log");
        assert_eq!(
            request_payload["request_payload"]["translation"]["api_key"],
            ""
        );
        assert_eq!(
            request_payload["request_payload"]["translation"]["api_key_configured"],
            true
        );
        assert_eq!(
            request_payload["request_payload"]["ocr"]["mineru_token"],
            ""
        );
        assert_eq!(
            request_payload["request_payload"]["ocr"]["mineru_token_configured"],
            false
        );
        assert!(!fs::read_to_string(&request_log)
            .expect("request log text")
            .contains("sk-test"));

        let events = state
            .db
            .list_job_events(&job.job_id, 20, 0)
            .expect("list events");
        let event = events
            .iter()
            .find(|item| item.event == "failure_ai_diagnosed")
            .expect("failure_ai_diagnosed event");
        let payload = event.payload.as_ref().expect("event payload");
        assert_eq!(payload["category"], "unknown");
        assert_eq!(payload["summary"], "任务失败，但暂未识别出明确根因");
        assert_eq!(payload["ai_diagnostic"]["summary"], "AI diagnosis summary");
    }

    #[tokio::test]
    async fn execute_process_job_injects_provider_and_translation_envs() {
        let state = test_state("provider-envs");
        let paddle_env = provider_token_env_name(&OcrProviderKind::Paddle).expect("paddle env");
        let mineru_env = provider_token_env_name(&OcrProviderKind::Mineru).expect("mineru env");
        let mut job = JobSnapshot::new(
            "job-provider-envs".to_string(),
            CreateJobInput::default(),
            vec![
                state.config.python_bin.clone(),
                "-c".to_string(),
                format!(
                    r#"import json, os
print(json.dumps({{
  "translation": os.environ.get("RETAIN_TRANSLATION_API_KEY", ""),
  "paddle": os.environ.get({paddle_env:?}, ""),
  "mineru": os.environ.get({mineru_env:?}, "")
}}, ensure_ascii=False))"#
                ),
            ],
        )
        .into_runtime();
        job.request_payload.runtime.job_id = job.job_id.clone();
        job.request_payload.translation.api_key = "sk-env-test".to_string();
        job.request_payload.ocr.provider = "paddle".to_string();
        job.request_payload.ocr.paddle_token = "paddle-env-test".to_string();
        job.request_payload.ocr.mineru_token = String::new();
        state.db.save_job(&job.snapshot()).expect("seed provider env job");

        let finished = execute_process_job(
            ProcessRuntimeDeps::new(
                state.config.clone(),
                state.db.clone(),
                state.canceled_jobs.clone(),
                state.job_slots.clone(),
            ),
            job,
            &[],
        )
        .await
        .expect("execute process job");

        assert_eq!(finished.status, JobStatusKind::Succeeded);
        let result = finished.result.as_ref().expect("process result");
        assert!(result.success);
        // The worker process genuinely received the credentials via env vars
        // (that's what this test guards), but the raw stdout persisted into
        // result_json must have them redacted rather than leaking them into
        // the job's stored logs.
        assert!(!result.stdout.contains("sk-env-test"));
        assert!(!result.stdout.contains("paddle-env-test"));
        assert!(result.stdout.contains("\"translation\": \"[REDACTED]\""));
        assert!(result.stdout.contains("\"paddle\": \"[REDACTED]\""));
        assert!(result.stdout.contains("\"mineru\": \"\""));
    }

    #[tokio::test]
    async fn execute_process_job_skips_spawn_and_preserves_canceled_status_when_precanceled() {
        let state = test_state("precanceled-no-spawn");
        let sentinel = state.config.project_root.join("spawned.sentinel");
        let mut job = JobSnapshot::new(
            "job-precanceled-child".to_string(),
            CreateJobInput::default(),
            vec![
                "python".to_string(),
                "-c".to_string(),
                format!(
                    "open({:?}, 'w', encoding='utf-8').write('spawned')",
                    sentinel.to_string_lossy()
                ),
            ],
        )
        .into_runtime();
        job.request_payload.runtime.job_id = job.job_id.clone();
        job.status = JobStatusKind::Canceled;
        job.stage = Some("canceled".to_string());
        state
            .db
            .save_job(&job.snapshot())
            .expect("persist canceled job");
        state
            .canceled_jobs
            .write()
            .await
            .insert("parent-job-canceled".to_string());

        let finished = execute_process_job(
            ProcessRuntimeDeps::new(
                state.config.clone(),
                state.db.clone(),
                state.canceled_jobs.clone(),
                state.job_slots.clone(),
            ),
            job,
            &["parent-job-canceled".to_string()],
        )
        .await
        .expect("execute precanceled process job");

        assert_eq!(finished.status, JobStatusKind::Canceled);
        assert_eq!(finished.stage.as_deref(), Some("canceled"));
        assert_eq!(finished.pid, None);
        assert!(
            !sentinel.exists(),
            "worker process must never be spawned when job or parent is already canceled"
        );
        let persisted = state
            .db
            .get_job("job-precanceled-child")
            .expect("load persisted job");
        assert_eq!(
            persisted.status,
            JobStatusKind::Canceled,
            "DB status must not be clobbered back to Running"
        );
        let _ = fs::remove_dir_all(&state.config.project_root);
    }

    #[tokio::test]
    async fn execute_process_job_cancels_silent_worker_without_stdout_via_cancel_notify() {
        let state = test_state("silent-worker-cancel");
        let mut job = JobSnapshot::new(
            "job-silent-cancel".to_string(),
            CreateJobInput::default(),
            vec![
                state.config.python_bin.clone(),
                "-c".to_string(),
                "import time; time.sleep(30)".to_string(),
            ],
        )
        .into_runtime();
        job.request_payload.runtime.job_id = job.job_id.clone();
        job.request_payload.runtime.timeout_seconds = 30;
        state.db.save_job(&job.snapshot()).expect("seed silent job");

        let deps = ProcessRuntimeDeps::new(
            state.config.clone(),
            state.db.clone(),
            state.canceled_jobs.clone(),
            state.job_slots.clone(),
        );
        let canceled_jobs = state.canceled_jobs.clone();
        let cancel_task = tokio::spawn(async move {
            tokio::time::sleep(std::time::Duration::from_millis(250)).await;
            crate::job_runner::cancel_registry::request_cancel_with_registry(
                canceled_jobs.as_ref(),
                "job-silent-cancel",
            )
            .await;
        });

        let started = std::time::Instant::now();
        let finished = execute_process_job(deps, job, &[])
            .await
            .expect("execute silent worker");
        cancel_task.await.expect("cancel task");
        assert!(
            started.elapsed() < std::time::Duration::from_secs(10),
            "silent worker should be canceled promptly via cancel_notify, elapsed={:?}",
            started.elapsed()
        );
        assert_eq!(finished.status, JobStatusKind::Canceled);
        let _ = fs::remove_dir_all(&state.config.project_root);
    }

    #[tokio::test]
    async fn execute_process_job_allows_normalizing_stage_controlled_completion_after_cancel() {
        let state = test_state("normalizing-cancel-preserved");
        let marker = state.config.project_root.join("normalized.done");
        let mut job = JobSnapshot::new(
            "job-normalizing-cancel".to_string(),
            CreateJobInput::default(),
            vec![
                state.config.python_bin.clone(),
                "-c".to_string(),
                format!(
                    "import time; time.sleep(0.5); open({:?}, 'w', encoding='utf-8').write('ok')",
                    marker.to_string_lossy()
                ),
            ],
        )
        .into_runtime();
        job.request_payload.runtime.job_id = job.job_id.clone();
        job.stage = Some("normalizing".to_string());
        job.request_payload.runtime.timeout_seconds = 10;
        state
            .db
            .save_job(&job.snapshot())
            .expect("seed normalizing job");

        let deps = ProcessRuntimeDeps::new(
            state.config.clone(),
            state.db.clone(),
            state.canceled_jobs.clone(),
            state.job_slots.clone(),
        );
        let canceled_jobs = state.canceled_jobs.clone();
        let cancel_task = tokio::spawn(async move {
            tokio::time::sleep(std::time::Duration::from_millis(120)).await;
            crate::job_runner::cancel_registry::request_cancel_with_registry(
                canceled_jobs.as_ref(),
                "job-normalizing-cancel",
            )
            .await;
        });

        let _finished = execute_process_job(deps, job, &[])
            .await
            .expect("execute normalizing worker");
        cancel_task.await.expect("cancel task");
        assert!(
            marker.exists(),
            "normalizing stage worker must be allowed controlled completion instead of immediate kill"
        );
        let _ = fs::remove_dir_all(&state.config.project_root);
    }

    #[tokio::test]
    async fn async_ai_failure_diagnosis_runs_outside_job_slots_and_updates_db() {
        let state = test_state("async-ai-diag");
        let script = r#"import json, time
time.sleep(0.15)
print(json.dumps({
    "status": "ok",
    "summary": "Async diagnosis summary",
    "root_cause": "Async root cause",
    "suggestion": "Retry later",
    "confidence": "high",
    "observed_signals": ["async"]
}))
"#;
        fs::write(&state.config.run_failure_ai_diagnosis_script, script).expect("write script");

        let mut job = build_job();
        job.job_id = "job-async-diag".to_string();
        job.status = JobStatusKind::Failed;
        job.stage = Some("failed".to_string());
        job.artifacts = Some(JobArtifacts {
            job_root: Some(format!("jobs/{}", job.job_id)),
            ..JobArtifacts::default()
        });
        job.failure = Some(JobFailureInfo {
            stage: "translation".to_string(),
            category: "unknown".to_string(),
            summary: "unknown failure".to_string(),
            ..JobFailureInfo::default()
        });
        state.db.save_job(&job.snapshot()).expect("seed failed job");

        let deps = ProcessRuntimeDeps::new(
            state.config.clone(),
            state.db.clone(),
            state.canceled_jobs.clone(),
            state.job_slots.clone(),
        );
        // Simulate releasing the sole job slot permit before spawning async diagnosis.
        assert_eq!(state.job_slots.available_permits(), 1);
        let handle = spawn_async_ai_failure_diagnosis(deps, job)
            .expect("eligible unknown failure should spawn async diagnosis");
        // Slot remains completely free while diagnosis is in flight.
        assert_eq!(state.job_slots.available_permits(), 1);
        handle.await.expect("async diagnosis join");

        let updated = state.db.get_job("job-async-diag").expect("reload job");
        assert_eq!(
            updated
                .failure
                .as_ref()
                .and_then(|f| f.ai_diagnostic.as_ref())
                .map(|d| d.summary.as_str()),
            Some("Async diagnosis summary")
        );
        let _ = fs::remove_dir_all(&state.config.project_root);
    }

    #[tokio::test]
    async fn spawn_started_process_immediately_kills_worker_when_pid_registration_rejected() {
        let state = test_state("pid-reg-rejected");
        let mut job = build_job();
        job.job_id = "job-stale-gen-spawn".to_string();
        job.execution_generation = 1;
        #[cfg(windows)]
        {
            job.command = vec![
                "cmd.exe".into(),
                "/C".into(),
                "ping -n 30 127.0.0.1 >nul".into(),
            ];
        }
        #[cfg(unix)]
        {
            job.command = vec!["sh".into(), "-c".into(), "sleep 30".into()];
        }

        // Seed DB with execution_generation = 2 so the stale gen-1 worker passes
        // initial `is_job_canceled` check (status is Running, not Canceled) but
        // gets REJECTED at `persist_runtime_job_with_resources_guarded`.
        let mut newer = job.snapshot();
        newer.status = JobStatusKind::Running;
        newer.execution_generation = 2;
        state.db.save_job(&newer).expect("seed newer generation");

        let deps = ProcessRuntimeDeps::new(
            state.config.clone(),
            state.db.clone(),
            state.canceled_jobs.clone(),
            state.job_slots.clone(),
        );
        let runtime = deps.worker_process_runtime();
        let outcome = spawn_started_process(
            &deps.persist,
            &deps.canceled_jobs,
            &runtime,
            job,
            &[],
        )
        .await
        .expect("spawn_started_process should return Canceled cleanly");
        match outcome {
            SpawnOutcome::Canceled(canceled_job) => {
                assert_eq!(canceled_job.status, JobStatusKind::Canceled);
                assert_eq!(canceled_job.pid, None);
            }
            SpawnOutcome::Started(_, mut child) => {
                cleanup_failed_process(&mut child, &runtime).await;
                panic!("stale PID registration must NOT return SpawnOutcome::Started");
            }
        }
        // DB row must remain untouched at generation 2 with no stale PID written.
        let persisted = state.db.get_job("job-stale-gen-spawn").expect("reload job");
        assert_eq!(persisted.execution_generation, 2);
        assert_eq!(persisted.pid, None);

        let _ = fs::remove_dir_all(&state.config.project_root);
    }

    #[test]
    fn shutdown_noise_rejects_intermediate_stage_completed_wrong_job_id_and_stale_mtime() {
        let state = test_state("shutdown-noise-stage-guard");
        let data_root = &state.config.data_root;
        let rendered_dir = data_root.join("jobs/job-sn2/rendered");
        let artifacts_dir = data_root.join("jobs/job-sn2/artifacts");
        fs::create_dir_all(&rendered_dir).unwrap();
        fs::create_dir_all(&artifacts_dir).unwrap();
        let pdf_path = rendered_dir.join("out.pdf");
        let summary_path = artifacts_dir.join("pipeline_summary.json");
        fs::write(&pdf_path, b"%PDF-1.7").unwrap();
        fs::write(&summary_path, b"{}").unwrap();

        let mut job = build_job();
        job.job_id = "job-sn2".to_string();
        job.workflow = crate::models::domain::WorkflowKind::Book;
        job.artifacts = Some(JobArtifacts {
            output_pdf: Some("jobs/job-sn2/rendered/out.pdf".to_string()),
            summary: Some("jobs/job-sn2/artifacts/pipeline_summary.json".to_string()),
            ..JobArtifacts::default()
        });

        let future_start = std::time::SystemTime::now() + std::time::Duration::from_secs(60);
        let past_start = std::time::SystemTime::now() - std::time::Duration::from_secs(5);

        // 1. Intermediate `stage_completed` ("translate") on Book workflow with stale artifacts must fail!
        let intermediate_stage =
            r#"{"event_type":"stage_completed","job_id":"job-sn2","stage":"translate"}"#;
        assert!(
            !should_treat_shutdown_noise_as_success(
                &job,
                data_root,
                intermediate_stage,
                "Exception ignored in sys.unraisablehook",
                future_start,
            ),
            "intermediate stage_completed must NOT mask failure with stale artifacts"
        );

        // 2. Wrong job_id in `artifact_published` must be rejected!
        let wrong_job_events = concat!(
            r#"{"event_type":"artifact_published","job_id":"other-job","payload":{"artifact_key":"output_pdf","path":"jobs/job-sn2/rendered/out.pdf"}}"#,
            "\n",
            r#"{"event_type":"artifact_published","job_id":"other-job","payload":{"artifact_key":"pipeline_summary_json","path":"jobs/job-sn2/artifacts/pipeline_summary.json"}}"#
        );
        assert!(
            !should_treat_shutdown_noise_as_success(
                &job,
                data_root,
                wrong_job_events,
                "Exception ignored in sys.unraisablehook",
                future_start,
            ),
            "mismatched job_id events must NOT count as completion"
        );

        // 3. Terminal `stage_completed` ("render") with stale mtime must STILL be rejected!
        let terminal_stage =
            r#"{"event_type":"stage_completed","job_id":"job-sn2","stage":"render"}"#;
        assert!(
            !should_treat_shutdown_noise_as_success(
                &job,
                data_root,
                terminal_stage,
                "Exception ignored in sys.unraisablehook",
                future_start,
            ),
            "stage_completed without fresh artifact mtime must NOT mask stale artifacts"
        );

        // 4. Terminal `stage_completed` ("render") WITH fresh artifact mtime succeeds.
        assert!(should_treat_shutdown_noise_as_success(
            &job,
            data_root,
            terminal_stage,
            "Exception ignored in sys.unraisablehook",
            past_start,
        ));

        // 5. Codex P1-B4 counterexamples: `artifact_published` missing job_id or path
        //    must NEVER be accepted as standalone evidence for stale artifacts.
        let missing_both_events = concat!(
            r#"{"event_type":"artifact_published","payload":{"artifact_key":"output_pdf"}}"#,
            "\n",
            r#"{"event_type":"artifact_published","payload":{"artifact_key":"pipeline_summary_json"}}"#
        );
        assert!(
            !should_treat_shutdown_noise_as_success(
                &job,
                data_root,
                missing_both_events,
                "Exception ignored in sys.unraisablehook",
                future_start,
            ),
            "artifact_published missing job_id and path must NOT accept stale artifacts"
        );
        let missing_job_id_events = concat!(
            r#"{"event_type":"artifact_published","payload":{"artifact_key":"output_pdf","path":"jobs/job-sn2/rendered/out.pdf"}}"#,
            "\n",
            r#"{"event_type":"artifact_published","payload":{"artifact_key":"pipeline_summary_json","path":"jobs/job-sn2/artifacts/pipeline_summary.json"}}"#
        );
        assert!(
            !should_treat_shutdown_noise_as_success(
                &job,
                data_root,
                missing_job_id_events,
                "Exception ignored in sys.unraisablehook",
                future_start,
            ),
            "artifact_published missing job_id must fall back to mtime freshness"
        );
        let missing_path_events = concat!(
            r#"{"event_type":"artifact_published","job_id":"job-sn2","payload":{"artifact_key":"output_pdf"}}"#,
            "\n",
            r#"{"event_type":"artifact_published","job_id":"job-sn2","payload":{"artifact_key":"pipeline_summary_json"}}"#
        );
        assert!(
            !should_treat_shutdown_noise_as_success(
                &job,
                data_root,
                missing_path_events,
                "Exception ignored in sys.unraisablehook",
                future_start,
            ),
            "artifact_published missing path must fall back to mtime freshness"
        );
        // Same missing-field events with fresh mtime fall back to mtime and succeed.
        assert!(should_treat_shutdown_noise_as_success(
            &job,
            data_root,
            missing_both_events,
            "Exception ignored in sys.unraisablehook",
            past_start,
        ));

        let _ = fs::remove_dir_all(&state.config.project_root);
    }
}
