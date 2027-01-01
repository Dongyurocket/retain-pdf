use std::process::Stdio;
use std::sync::OnceLock;

use serde::{Deserialize, Serialize};
use serde_json::json;
use tokio::process::Command;
use tokio::sync::Semaphore;
use tokio::time::{timeout, Duration};

use crate::job_events::{
    persist_runtime_job_with_resources_guarded, record_custom_runtime_event_with_resources,
};
use crate::job_runner::ProcessRuntimeDeps;
use crate::models::api::{
    public_request_payload, redact_json_value, redact_text, sensitive_values,
    PublicResolvedJobSpec,
};
use crate::models::domain::{
    now_iso, JobAiDiagnostic, JobFailureInfo, JobRuntimeInfo, JobRuntimeState, JobStatusKind,
    WorkflowKind,
};
use crate::storage_paths::resolve_data_path;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;
const MAX_CONCURRENT_AI_DIAGNOSES: usize = 2;

fn ai_diagnosis_semaphore() -> &'static Semaphore {
    static SEM: OnceLock<Semaphore> = OnceLock::new();
    SEM.get_or_init(|| Semaphore::new(MAX_CONCURRENT_AI_DIAGNOSES))
}

/// Runs AI failure diagnosis asynchronously outside of `job_slots` holding time
/// so slow LLM diagnostic calls never stall queued jobs.
pub(crate) fn spawn_async_ai_failure_diagnosis(
    deps: ProcessRuntimeDeps,
    mut job: JobRuntimeState,
) -> Option<tokio::task::JoinHandle<()>> {
    if !matches!(job.status, JobStatusKind::Failed) {
        return None;
    }
    let eligible = job
        .failure
        .as_ref()
        .is_some_and(|failure| failure.category == "unknown" && failure.ai_diagnostic.is_none());
    if !eligible || !deps.config.run_failure_ai_diagnosis_script.exists() {
        return None;
    }
    Some(tokio::spawn(async move {
        let Ok(_permit) = ai_diagnosis_semaphore().acquire().await else {
            return;
        };
        maybe_attach_ai_failure_diagnosis(
            deps.db.as_ref(),
            &deps.failure_ai_diagnosis_runtime(),
            &mut job,
        )
        .await;
        if job
            .failure
            .as_ref()
            .and_then(|failure| failure.ai_diagnostic.as_ref())
            .is_some()
        {
            let _ = persist_runtime_job_with_resources_guarded(
                deps.db.as_ref(),
                &deps.persist.data_root,
                &deps.persist.output_root,
                &job,
            );
        }
    }))
}

#[derive(Debug, Serialize)]
struct FailureAiDiagnosisRequest<'a> {
    job_id: &'a str,
    workflow: &'a WorkflowKind,
    status: &'a JobStatusKind,
    stage: Option<&'a str>,
    stage_detail: Option<&'a str>,
    failure: &'a JobFailureInfo,
    error: Option<&'a str>,
    log_tail: &'a [String],
    request_payload: &'a PublicResolvedJobSpec,
    runtime: Option<&'a JobRuntimeInfo>,
    ocr_provider_diagnostics: Option<&'a crate::ocr_provider::OcrProviderDiagnostics>,
}

#[derive(Debug, Deserialize)]
struct FailureAiDiagnosisResponse {
    status: Option<String>,
    summary: Option<String>,
    root_cause: Option<String>,
    suggestion: Option<String>,
    confidence: Option<String>,
    observed_signals: Option<Vec<String>>,
}

pub(super) async fn maybe_attach_ai_failure_diagnosis(
    db: &crate::db::Db,
    config: &crate::config::FailureAiDiagnosisRuntimeConfig<'_>,
    job: &mut JobRuntimeState,
) {
    let Some(failure_snapshot) = job.failure.clone() else {
        return;
    };
    if failure_snapshot.category != "unknown" || failure_snapshot.ai_diagnostic.is_some() {
        return;
    }
    let script_path = config.script_path;
    if !script_path.exists() {
        return;
    }

    let job_root = job
        .artifacts
        .as_ref()
        .and_then(|artifacts| artifacts.job_root.as_ref())
        .and_then(|job_root| resolve_data_path(config.data_root, job_root).ok())
        .unwrap_or_else(|| config.output_root.join(&job.job_id));
    let logs_dir = job_root.join("logs");
    let request_path = logs_dir.join("failure-ai-diagnosis.request.json");
    let response_path = logs_dir.join("failure-ai-diagnosis.response.json");
    if std::fs::create_dir_all(&logs_dir).is_err() {
        return;
    }

    let secrets = sensitive_values(&job.request_payload);
    let public_request_payload = public_request_payload(&job.request_payload);
    let request_payload = FailureAiDiagnosisRequest {
        job_id: &job.job_id,
        workflow: &job.workflow,
        status: &job.status,
        stage: job.stage.as_deref(),
        stage_detail: job.stage_detail.as_deref(),
        failure: &failure_snapshot,
        error: job.error.as_deref(),
        log_tail: &job.log_tail,
        request_payload: &public_request_payload,
        runtime: job.runtime.as_ref(),
        ocr_provider_diagnostics: job
            .artifacts
            .as_ref()
            .and_then(|artifacts| artifacts.ocr_provider_diagnostics.as_ref()),
    };

    let request_json = match serde_json::to_value(&request_payload)
        .map(|value| redact_json_value(&value, &secrets))
        .and_then(|value| serde_json::to_string_pretty(&value))
    {
        Ok(value) => value,
        Err(_) => return,
    };
    if std::fs::write(&request_path, request_json).is_err() {
        return;
    }

    let mut command = Command::new(config.python_bin);
    command
        .arg("-u")
        .arg(script_path)
        .arg("--input-json")
        .arg(&request_path)
        .arg("--model")
        .arg(&job.request_payload.translation.model)
        .arg("--base-url")
        .arg(&job.request_payload.translation.base_url)
        .env("RUST_API_DATA_ROOT", config.data_root)
        .env("RUST_API_OUTPUT_ROOT", config.output_root)
        .env("OUTPUT_ROOT", config.output_root)
        .env("PYTHONUNBUFFERED", "1")
        .current_dir(config.project_root)
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .kill_on_drop(true);
    #[cfg(windows)]
    command.creation_flags(CREATE_NO_WINDOW);
    if !job.request_payload.translation.api_key.trim().is_empty() {
        command.env(
            "RETAIN_TRANSLATION_API_KEY",
            job.request_payload.translation.api_key.trim(),
        );
    }

    let output = match timeout(Duration::from_secs(config.timeout_secs), command.output()).await {
        Ok(Ok(value)) => value,
        _ => return,
    };

    let stdout = String::from_utf8_lossy(&output.stdout).trim().to_string();
    let stderr = String::from_utf8_lossy(&output.stderr).trim().to_string();
    let redacted_stdout = redact_text(&stdout, &secrets);
    let redacted_stderr = redact_text(&stderr, &secrets);
    let response_record = redact_json_value(
        &json!({
            "status_code": output.status.code(),
            "stdout": redacted_stdout,
            "stderr": redacted_stderr,
        }),
        &secrets,
    );
    let _ = std::fs::write(
        &response_path,
        serde_json::to_string_pretty(&response_record).unwrap_or_default(),
    );

    if !output.status.success() || stdout.is_empty() {
        return;
    }

    let Ok(response) = serde_json::from_str::<FailureAiDiagnosisResponse>(&stdout) else {
        return;
    };
    if response.status.as_deref() != Some("ok") {
        return;
    }
    let summary = redact_text(response.summary.unwrap_or_default().trim(), &secrets);
    if summary.is_empty() {
        return;
    }
    let ai_diagnostic = JobAiDiagnostic {
        summary: summary.clone(),
        root_cause: response
            .root_cause
            .filter(|value| !value.trim().is_empty())
            .map(|value| redact_text(&value, &secrets)),
        suggestion: response
            .suggestion
            .filter(|value| !value.trim().is_empty())
            .map(|value| redact_text(&value, &secrets)),
        confidence: response
            .confidence
            .filter(|value| !value.trim().is_empty())
            .map(|value| redact_text(&value, &secrets)),
        observed_signals: response
            .observed_signals
            .unwrap_or_default()
            .into_iter()
            .map(|value| redact_text(&value, &secrets))
            .collect(),
    };
    if let Some(failure) = job.failure.as_mut() {
        failure.ai_diagnostic = Some(ai_diagnostic.clone());
    }
    job.updated_at = now_iso();
    let event_payload = redact_json_value(
        &json!({
            "category": failure_snapshot.category,
            "summary": redact_text(&failure_snapshot.summary, &secrets),
            "ai_diagnostic": ai_diagnostic,
        }),
        &secrets,
    );
    record_custom_runtime_event_with_resources(
        db,
        config.data_root,
        config.output_root,
        &job.snapshot(),
        "info",
        "failure_ai_diagnosed",
        "AI 辅助诊断已生成",
        Some(event_payload),
    );
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::models::domain::{JobArtifacts, JobSnapshot};
    use crate::models::request::CreateJobInput;

    #[tokio::test]
    async fn failure_ai_diagnosis_redacts_request_and_response_files_before_disk_write() {
        let root = std::env::temp_dir().join(format!(
            "rust-api-ai-diag-redact-{}-{}",
            std::process::id(),
            fastrand::u64(..)
        ));
        let data_root = root.join("data");
        let output_root = data_root.join("jobs");
        let job_root = output_root.join("job-diag-redact");
        std::fs::create_dir_all(&job_root).unwrap();

        let script_path = root.join("fake_diag.py");
        std::fs::write(
            &script_path,
            r#"import json, sys
print(json.dumps({
    "status": "ok",
    "summary": "bad key sk-diag-secret",
    "root_cause": "header tok-diag-opt failed",
    "suggestion": "rotate sk-diag-secret",
    "confidence": "high",
    "observed_signals": ["seen sk-diag-secret"]
}))
print("stderr leaked tok-diag-opt", file=sys.stderr)
"#,
        )
        .unwrap();

        let db = crate::db::Db::new(data_root.join("db").join("jobs.db"), data_root.clone());
        db.init().unwrap();

        let mut input = CreateJobInput::default();
        input.translation.api_key = "sk-diag-secret".to_string();
        input.translation.options.insert(
            "token".to_string(),
            serde_json::Value::String("tok-diag-opt".to_string()),
        );
        let mut job = JobSnapshot::new("job-diag-redact".to_string(), input, vec![]).into_runtime();
        job.status = JobStatusKind::Failed;
        job.stage_detail = Some("failed sk-diag-secret".to_string());
        job.error = Some("error tok-diag-opt".to_string());
        job.log_tail = vec!["log sk-diag-secret".to_string()];
        job.artifacts = Some(JobArtifacts {
            job_root: Some(job_root.to_string_lossy().to_string()),
            ..JobArtifacts::default()
        });
        job.failure = Some(JobFailureInfo {
            stage: "translating".to_string(),
            category: "unknown".to_string(),
            summary: "unknown sk-diag-secret".to_string(),
            raw_excerpt: Some("excerpt tok-diag-opt".to_string()),
            ..JobFailureInfo::default()
        });
        db.save_job(&job.snapshot()).unwrap();

        let python_bin = if std::process::Command::new("python")
            .arg("--version")
            .output()
            .is_ok()
        {
            "python"
        } else {
            "python3"
        };
        let cfg = crate::config::FailureAiDiagnosisRuntimeConfig {
            python_bin,
            script_path: &script_path,
            project_root: &root,
            data_root: &data_root,
            output_root: &output_root,
            timeout_secs: 15,
        };
        maybe_attach_ai_failure_diagnosis(&db, &cfg, &mut job).await;

        let req_text =
            std::fs::read_to_string(job_root.join("logs/failure-ai-diagnosis.request.json"))
                .expect("request json written");
        let resp_text =
            std::fs::read_to_string(job_root.join("logs/failure-ai-diagnosis.response.json"))
                .expect("response json written");
        for (label, text) in [("request.json", &req_text), ("response.json", &resp_text)] {
            assert!(!text.contains("sk-diag-secret"), "{label} leaked api_key: {text}");
            assert!(!text.contains("tok-diag-opt"), "{label} leaked option token: {text}");
            assert!(text.contains("[REDACTED]"), "{label} should contain redaction marker");
        }
        let diag = job
            .failure
            .as_ref()
            .and_then(|f| f.ai_diagnostic.as_ref())
            .expect("ai_diagnostic attached");
        assert!(!diag.summary.contains("sk-diag-secret"));
        assert!(!diag.root_cause.as_deref().unwrap_or("").contains("tok-diag-opt"));

        let _ = std::fs::remove_dir_all(root);
    }
}
