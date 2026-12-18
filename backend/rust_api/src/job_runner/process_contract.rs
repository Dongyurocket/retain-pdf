use std::path::{Path, PathBuf};

use anyhow::{anyhow, Result};

use crate::models::domain::{JobArtifacts, JobRuntimeState};
use crate::storage_paths::TRANSLATION_MANIFEST_FILE_NAME;

use super::artifact_requirements::{required_existing_dir, required_existing_file};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) enum WorkerContract {
    Normalize,
    Translate,
    Render,
    Provider,
    Unknown,
}

impl WorkerContract {
    pub(super) fn from_command(command: &[String]) -> Self {
        let Some(first) = command.first() else {
            return WorkerContract::Unknown;
        };
        if let Some(contract) = Self::from_entrypoint_token(first) {
            return contract;
        }
        for arg in command.iter().skip(1) {
            if arg == "--spec" {
                break;
            }
            if arg.starts_with('-') {
                continue;
            }
            return Self::from_entrypoint_token(arg).unwrap_or(WorkerContract::Unknown);
        }
        WorkerContract::Unknown
    }

    fn from_entrypoint_token(token: &str) -> Option<Self> {
        let file_name = Path::new(token)
            .file_name()
            .and_then(|name| name.to_str())?;
        let normalized = file_name
            .strip_suffix(".exe")
            .or_else(|| file_name.strip_suffix(".EXE"))
            .unwrap_or(file_name);
        match normalized {
            "run_normalize_ocr.py" | "retainpdf-run-normalize-ocr" => {
                Some(WorkerContract::Normalize)
            }
            "run_translate_only.py" | "retainpdf-run-translate-only" => {
                Some(WorkerContract::Translate)
            }
            "run_render_only.py" | "retainpdf-run-render-only" => Some(WorkerContract::Render),
            "run_provider_ocr.py" | "retainpdf-run-provider-ocr" => Some(WorkerContract::Provider),
            _ => None,
        }
    }
}

pub(super) fn validate_successful_worker_outputs(
    job: &JobRuntimeState,
    data_root: &Path,
) -> Result<()> {
    match WorkerContract::from_command(&job.command) {
        WorkerContract::Normalize => validate_normalize_outputs(job, data_root),
        WorkerContract::Translate => validate_translation_outputs(job, data_root),
        WorkerContract::Render => validate_render_outputs(job, data_root),
        WorkerContract::Provider | WorkerContract::Unknown => Ok(()),
    }
}

fn validate_normalize_outputs(job: &JobRuntimeState, data_root: &Path) -> Result<()> {
    let artifacts = required_artifacts(job)?;
    require_worker_file(
        data_root,
        artifacts.normalized_document_json.as_deref(),
        "normalized_document_json",
        &job.job_id,
    )?;
    require_worker_file(
        data_root,
        artifacts.normalization_report_json.as_deref(),
        "normalization_report_json",
        &job.job_id,
    )?;
    Ok(())
}

fn validate_translation_outputs(job: &JobRuntimeState, data_root: &Path) -> Result<()> {
    let artifacts = required_artifacts(job)?;
    let translations_dir = require_worker_dir(
        data_root,
        artifacts.translations_dir.as_deref(),
        "translations_dir",
        &job.job_id,
    )?;
    let manifest_path = translations_dir.join(TRANSLATION_MANIFEST_FILE_NAME);
    if !manifest_path.is_file() {
        return Err(anyhow!(
            "{} missing after successful translate worker for {}: {}",
            TRANSLATION_MANIFEST_FILE_NAME,
            job.job_id,
            manifest_path.display()
        ));
    }
    require_worker_file(
        data_root,
        artifacts.summary.as_deref(),
        "summary",
        &job.job_id,
    )?;
    Ok(())
}

fn validate_render_outputs(job: &JobRuntimeState, data_root: &Path) -> Result<()> {
    let artifacts = required_artifacts(job)?;
    require_worker_file(
        data_root,
        artifacts.output_pdf.as_deref(),
        "output_pdf",
        &job.job_id,
    )?;
    require_worker_file(
        data_root,
        artifacts.summary.as_deref(),
        "summary",
        &job.job_id,
    )?;
    Ok(())
}

fn required_artifacts(job: &JobRuntimeState) -> Result<&JobArtifacts> {
    job.artifacts.as_ref().ok_or_else(|| {
        anyhow!(
            "worker succeeded but artifacts are missing for {}",
            job.job_id
        )
    })
}

fn require_worker_file(
    data_root: &Path,
    raw: Option<&str>,
    artifact_key: &str,
    job_id: &str,
) -> Result<PathBuf> {
    required_existing_file(
        data_root,
        raw,
        artifact_key,
        job_id,
        format!("worker succeeded but {artifact_key} was not published for {job_id}"),
        "missing after successful worker",
    )
}

fn require_worker_dir(
    data_root: &Path,
    raw: Option<&str>,
    artifact_key: &str,
    job_id: &str,
) -> Result<PathBuf> {
    required_existing_dir(
        data_root,
        raw,
        artifact_key,
        job_id,
        format!("worker succeeded but {artifact_key} was not published for {job_id}"),
        "missing after successful worker",
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::models::domain::{JobArtifacts, JobSnapshot};
    use crate::models::request::CreateJobInput;

    fn build_job(command_script: &str) -> JobRuntimeState {
        JobSnapshot::new(
            "job-test".to_string(),
            CreateJobInput::default(),
            vec![
                "python".to_string(),
                format!("/tmp/scripts/{command_script}"),
                "--spec".to_string(),
                "/tmp/spec.json".to_string(),
            ],
        )
        .into_runtime()
    }

    fn temp_root(name: &str) -> PathBuf {
        let root = std::env::temp_dir().join(format!(
            "rust-api-process-contract-{name}-{}",
            fastrand::u64(..)
        ));
        std::fs::create_dir_all(&root).expect("create temp root");
        root
    }

    #[test]
    fn worker_contract_detects_known_scripts() {
        assert_eq!(
            WorkerContract::from_command(&build_job("run_render_only.py").command),
            WorkerContract::Render
        );
        assert_eq!(
            WorkerContract::from_command(&build_job("run_translate_only.py").command),
            WorkerContract::Translate
        );
        assert_eq!(
            WorkerContract::from_command(&build_job("custom.py").command),
            WorkerContract::Unknown
        );
    }

    #[test]
    fn translate_worker_success_requires_manifest_and_summary() {
        let root = temp_root("translate");
        let translated_dir = root.join("jobs/job-test/translated");
        let summary = root.join("jobs/job-test/artifacts/pipeline_summary.json");
        std::fs::create_dir_all(&translated_dir).expect("translated dir");
        std::fs::create_dir_all(summary.parent().expect("summary parent")).expect("summary dir");
        std::fs::write(&summary, b"{}").expect("summary");

        let mut job = build_job("run_translate_only.py");
        job.artifacts = Some(JobArtifacts {
            translations_dir: Some("jobs/job-test/translated".to_string()),
            summary: Some("jobs/job-test/artifacts/pipeline_summary.json".to_string()),
            ..JobArtifacts::default()
        });

        assert!(validate_successful_worker_outputs(&job, &root).is_err());
        std::fs::write(
            translated_dir.join(TRANSLATION_MANIFEST_FILE_NAME),
            br#"{"pages":[]}"#,
        )
        .expect("manifest");
        validate_successful_worker_outputs(&job, &root).expect("valid translate outputs");
    }

    #[test]
    fn render_worker_success_requires_output_pdf() {
        let root = temp_root("render");
        let summary = root.join("jobs/job-test/artifacts/pipeline_summary.json");
        std::fs::create_dir_all(summary.parent().expect("summary parent")).expect("summary dir");
        std::fs::write(&summary, b"{}").expect("summary");

        let mut job = build_job("run_render_only.py");
        job.artifacts = Some(JobArtifacts {
            output_pdf: Some("jobs/job-test/rendered/output.pdf".to_string()),
            summary: Some("jobs/job-test/artifacts/pipeline_summary.json".to_string()),
            ..JobArtifacts::default()
        });
        assert!(validate_successful_worker_outputs(&job, &root).is_err());
    }

    #[test]
    fn unbuffered_script_and_console_commands_enforce_worker_output_contracts() {
        let root = temp_root("unbuffered-and-console");
        let translated_dir = root.join("jobs/job-test/translated");
        let summary = root.join("jobs/job-test/artifacts/pipeline_summary.json");
        std::fs::create_dir_all(&translated_dir).expect("translated dir");
        std::fs::create_dir_all(summary.parent().expect("summary parent")).expect("summary dir");
        std::fs::write(&summary, b"{}").expect("summary");

        // Real production Script-mode command includes `-u` before script path.
        let mut translate_job = JobSnapshot::new(
            "job-test".to_string(),
            CreateJobInput::default(),
            vec![
                "python".to_string(),
                "-u".to_string(),
                "/tmp/scripts/run_translate_only.py".to_string(),
                "--spec".to_string(),
                "/tmp/spec.json".to_string(),
            ],
        )
        .into_runtime();
        translate_job.artifacts = Some(JobArtifacts {
            translations_dir: Some("jobs/job-test/translated".to_string()),
            summary: Some("jobs/job-test/artifacts/pipeline_summary.json".to_string()),
            ..JobArtifacts::default()
        });
        assert!(
            validate_successful_worker_outputs(&translate_job, &root).is_err(),
            "unbuffered translate command must reject missing translation-manifest.json"
        );

        let mut render_job = JobSnapshot::new(
            "job-test".to_string(),
            CreateJobInput::default(),
            vec![
                "python".to_string(),
                "-u".to_string(),
                "/tmp/scripts/run_render_only.py".to_string(),
                "--spec".to_string(),
                "/tmp/spec.json".to_string(),
            ],
        )
        .into_runtime();
        render_job.artifacts = Some(JobArtifacts {
            output_pdf: Some("jobs/job-test/rendered/missing.pdf".to_string()),
            summary: Some("jobs/job-test/artifacts/pipeline_summary.json".to_string()),
            ..JobArtifacts::default()
        });
        assert!(
            validate_successful_worker_outputs(&render_job, &root).is_err(),
            "unbuffered render command must reject missing output_pdf"
        );

        // Console entrypoint mode (including Windows `.exe` suffix) must enforce contracts.
        for (bin, expected) in [
            ("retainpdf-run-normalize-ocr", WorkerContract::Normalize),
            ("retainpdf-run-normalize-ocr.exe", WorkerContract::Normalize),
            ("retainpdf-run-translate-only", WorkerContract::Translate),
            ("retainpdf-run-render-only.exe", WorkerContract::Render),
            ("retainpdf-run-provider-ocr", WorkerContract::Provider),
        ] {
            let cmd = vec![bin.to_string(), "--spec".to_string(), "/tmp/spec.json".to_string()];
            assert_eq!(WorkerContract::from_command(&cmd), expected, "bin={bin}");
        }

        let _ = std::fs::remove_dir_all(&root);
    }
}
