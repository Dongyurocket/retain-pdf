use std::path::Path;

use crate::models::api::RetryStageKind;
use crate::models::domain::{JobArtifacts, JobSnapshot, JobStatusKind, WorkflowKind};
use crate::storage_paths::{resolve_data_path, resolve_translation_manifest};

#[derive(Debug, Clone)]
pub(crate) struct JobStagePlan {
    pub stage: RetryStageKind,
    pub label: String,
    pub can_retry: bool,
    pub disabled_reason: String,
    pub will_reuse: Vec<String>,
    pub will_rerun: Vec<String>,
    pub retry_workflow: WorkflowKind,
    pub danger: bool,
}

#[derive(Debug, Clone)]
pub(crate) struct JobResumePlan {
    pub can_resume: bool,
    pub from_stage: Option<String>,
    pub resume_workflow: Option<WorkflowKind>,
    pub reuses_artifacts: Vec<String>,
    pub reruns_stages: Vec<String>,
    pub reason: Option<String>,
}

pub(crate) fn stage_plans(job: &JobSnapshot) -> Vec<JobStagePlan> {
    vec![
        stage_plan(job, RetryStageKind::Ocr),
        stage_plan(job, RetryStageKind::Translation),
        stage_plan(job, RetryStageKind::Render),
    ]
}

pub(crate) fn stage_plan(job: &JobSnapshot, stage: RetryStageKind) -> JobStagePlan {
    let availability = StageArtifactAvailability::from_job(job);
    let running = matches!(job.status, JobStatusKind::Queued | JobStatusKind::Running);
    let mut plan = base_stage_plan(stage, &availability);

    if running {
        plan.can_retry = false;
        plan.disabled_reason =
            "job is queued or running; cancel it before retrying a stage".to_string();
    } else if !plan.can_retry {
        plan.disabled_reason = disabled_reason_for_stage(&plan.stage, &availability);
    }
    plan
}

#[allow(dead_code)]
pub(crate) fn resume_plan(job: &JobSnapshot) -> JobResumePlan {
    resume_plan_inner(job, None)
}

/// Unified eligibility check shared by `GET /resume-plan` and `POST /resume` /
/// `POST /rerun`: verifies the job is not currently queued/running and that
/// referenced checkpoint files (`source_pdf`, `normalized_document_json`, and
/// `translation-manifest.json` inside `translations_dir`) actually exist on disk.
pub(crate) fn resume_plan_with_root(job: &JobSnapshot, data_root: &Path) -> JobResumePlan {
    resume_plan_inner(job, Some(data_root))
}

fn resume_plan_inner(job: &JobSnapshot, data_root: Option<&Path>) -> JobResumePlan {
    if matches!(job.status, JobStatusKind::Queued | JobStatusKind::Running) {
        return JobResumePlan {
            can_resume: false,
            from_stage: None,
            resume_workflow: None,
            reuses_artifacts: Vec::new(),
            reruns_stages: Vec::new(),
            reason: Some(
                "job is currently queued or running; cancel it or wait for completion before resuming"
                    .to_string(),
            ),
        };
    }
    let availability = StageArtifactAvailability::from_job_with_root(job, data_root);
    let failure = job.failure.as_ref();
    let failed_stage = failure
        .and_then(|failure| failure.failed_stage.as_deref())
        .unwrap_or("")
        .trim()
        .to_ascii_lowercase();
    let failure_code = failure
        .and_then(|failure| failure.failure_code.as_deref())
        .unwrap_or_else(|| {
            failure
                .map(|failure| failure.category.as_str())
                .unwrap_or("")
        });

    // A failed OCR stage can leave old translation artifacts in a rerun directory.
    // Do not treat those as a valid checkpoint for resuming past OCR.
    if failed_stage.starts_with("ocr") || failed_stage.starts_with("mineru") {
        return JobResumePlan {
            can_resume: false,
            from_stage: None,
            resume_workflow: None,
            reuses_artifacts: Vec::new(),
            reruns_stages: Vec::new(),
            reason: Some(
                "OCR failed; rerun from the original input to recreate OCR artifacts".to_string(),
            ),
        };
    }
    // Translation credentials/quota may fail after a partial translations directory
    // is written. Reuse completed OCR and rerun translation to finish missing blocks.
    if failed_stage == "translation"
        && matches!(failure_code, "auth_failed" | "upstream_quota_exhausted")
        && availability.ocr_available
    {
        return JobResumePlan {
            can_resume: true,
            from_stage: Some("translate".to_string()),
            resume_workflow: Some(WorkflowKind::Book),
            reuses_artifacts: vec![
                "source_pdf".to_string(),
                "normalized_document_json".to_string(),
                "normalization_report_json".to_string(),
            ],
            reruns_stages: vec!["translation".to_string(), "rendering".to_string()],
            reason: None,
        };
    }
    if availability.translations_available {
        return JobResumePlan {
            can_resume: true,
            from_stage: Some("render".to_string()),
            resume_workflow: Some(WorkflowKind::Render),
            reuses_artifacts: vec![
                "source_pdf".to_string(),
                "translations_dir".to_string(),
                "normalized_document_json".to_string(),
            ],
            reruns_stages: vec!["rendering".to_string()],
            reason: None,
        };
    }
    if availability.ocr_available {
        return JobResumePlan {
            can_resume: true,
            from_stage: Some("translate".to_string()),
            resume_workflow: Some(WorkflowKind::Book),
            reuses_artifacts: vec![
                "source_pdf".to_string(),
                "normalized_document_json".to_string(),
                "normalization_report_json".to_string(),
            ],
            reruns_stages: vec!["translation".to_string(), "rendering".to_string()],
            reason: None,
        };
    }
    JobResumePlan {
        can_resume: false,
        from_stage: None,
        resume_workflow: None,
        reuses_artifacts: Vec::new(),
        reruns_stages: Vec::new(),
        reason: Some(resume_unavailable_reason(&availability)),
    }
}

#[cfg(test)]
mod tests {
    use super::resume_plan;
    use crate::models::domain::{
        JobArtifacts, JobFailureInfo, JobSnapshot, JobStatusKind, WorkflowKind,
    };
    use crate::models::request::CreateJobInput;

    fn job_with_failure(failed_stage: &str, failure_code: &str, include_ocr: bool) -> JobSnapshot {
        let mut job = JobSnapshot::new(
            "resume-failure-stage".to_string(),
            CreateJobInput::default(),
            vec!["python".to_string()],
        );
        job.status = JobStatusKind::Failed;
        job.failure = Some(JobFailureInfo {
            failed_stage: Some(failed_stage.to_string()),
            failure_code: Some(failure_code.to_string()),
            category: failure_code.to_string(),
            ..JobFailureInfo::default()
        });
        job.artifacts = Some(JobArtifacts {
            source_pdf: Some("jobs/j1/source/input.pdf".to_string()),
            normalized_document_json: include_ocr
                .then(|| "jobs/j1/ocr/document.v1.json".to_string()),
            translations_dir: Some("jobs/j1/translations".to_string()),
            ..JobArtifacts::default()
        });
        job
    }

    #[test]
    fn translation_auth_and_quota_failures_resume_from_translation_even_with_partial_translations()
    {
        for failure_code in ["auth_failed", "upstream_quota_exhausted"] {
            let plan = resume_plan(&job_with_failure("translation", failure_code, true));
            assert!(plan.can_resume, "{failure_code}");
            assert_eq!(
                plan.from_stage.as_deref(),
                Some("translate"),
                "{failure_code}"
            );
            assert_eq!(
                plan.resume_workflow,
                Some(WorkflowKind::Book),
                "{failure_code}"
            );
        }
    }

    #[test]
    fn ocr_stage_failure_does_not_resume_from_stale_translation_artifacts() {
        let plan = resume_plan(&job_with_failure("ocr_processing", "auth_failed", false));
        assert!(!plan.can_resume);
        assert_eq!(plan.from_stage, None);
        assert!(plan
            .reason
            .as_deref()
            .unwrap_or_default()
            .contains("OCR failed"));
    }
}

pub(crate) fn stage_name(stage: &RetryStageKind) -> &'static str {
    match stage {
        RetryStageKind::Ocr => "ocr",
        RetryStageKind::Translation => "translation",
        RetryStageKind::Render => "render",
    }
}

fn has_request_source(job: &JobSnapshot) -> bool {
    !job.request_payload.source.upload_id.trim().is_empty()
        || !job.request_payload.source.source_url.trim().is_empty()
}

fn base_stage_plan(
    stage: RetryStageKind,
    availability: &StageArtifactAvailability,
) -> JobStagePlan {
    match stage {
        RetryStageKind::Ocr => JobStagePlan {
            stage,
            label: "重试 OCR".to_string(),
            can_retry: availability.source_retryable_from_request,
            disabled_reason: String::new(),
            will_reuse: vec!["source_pdf".to_string()],
            will_rerun: vec![
                "ocr".to_string(),
                "translation".to_string(),
                "render".to_string(),
            ],
            retry_workflow: WorkflowKind::Book,
            danger: true,
        },
        RetryStageKind::Translation => JobStagePlan {
            stage,
            label: "重试翻译".to_string(),
            can_retry: availability.ocr_available,
            disabled_reason: String::new(),
            will_reuse: vec!["source_pdf".to_string(), "ocr_result".to_string()],
            will_rerun: vec!["translation".to_string(), "render".to_string()],
            retry_workflow: WorkflowKind::Book,
            danger: false,
        },
        RetryStageKind::Render => JobStagePlan {
            stage,
            label: "重新渲染".to_string(),
            can_retry: availability.translations_available,
            disabled_reason: String::new(),
            will_reuse: vec![
                "source_pdf".to_string(),
                "ocr_result".to_string(),
                "translation_result".to_string(),
            ],
            will_rerun: vec!["render".to_string()],
            retry_workflow: WorkflowKind::Render,
            danger: false,
        },
    }
}

fn disabled_reason_for_stage(
    stage: &RetryStageKind,
    availability: &StageArtifactAvailability,
) -> String {
    match stage {
        RetryStageKind::Ocr if !availability.has_request_source => {
            "OCR retry currently requires the original upload_id or source_url on the job"
                .to_string()
        }
        RetryStageKind::Ocr => "source PDF is not available".to_string(),
        RetryStageKind::Translation => {
            "need source_pdf and normalized_document_json to retry translation".to_string()
        }
        RetryStageKind::Render => {
            "need source_pdf and translations_dir to retry render".to_string()
        }
    }
}

fn resume_unavailable_reason(availability: &StageArtifactAvailability) -> String {
    if !availability.source_available {
        "need source_pdf before resuming a job".to_string()
    } else {
        "need translations_dir+source_pdf or normalized_document_json+source_pdf".to_string()
    }
}

#[derive(Debug)]
struct StageArtifactAvailability {
    has_request_source: bool,
    source_available: bool,
    source_retryable_from_request: bool,
    ocr_available: bool,
    translations_available: bool,
}

impl StageArtifactAvailability {
    fn from_job(job: &JobSnapshot) -> Self {
        Self::from_job_with_root(job, None)
    }

    fn from_job_with_root(job: &JobSnapshot, data_root: Option<&Path>) -> Self {
        let artifacts = job.artifacts.as_ref();
        let has_request_source = has_request_source(job);
        let source_artifact_available = match data_root {
            Some(root) => has_existing_file(artifacts, root, |item| &item.source_pdf),
            None => has_artifact(artifacts, |item| &item.source_pdf),
        };
        let normalized_available = match data_root {
            Some(root) => {
                has_existing_file(artifacts, root, |item| &item.normalized_document_json)
            }
            None => has_artifact(artifacts, |item| &item.normalized_document_json),
        };
        let translations_available = match data_root {
            Some(root) => {
                source_artifact_available
                    && has_existing_dir(artifacts, root, |item| &item.translations_dir)
                    && resolve_translation_manifest(job, root)
                        .is_some_and(|manifest| manifest.is_file())
            }
            None => {
                source_artifact_available
                    && has_artifact(artifacts, |item| &item.translations_dir)
            }
        };
        let source_available = has_request_source || source_artifact_available;
        Self {
            has_request_source,
            source_available,
            source_retryable_from_request: source_available && has_request_source,
            ocr_available: source_artifact_available && normalized_available,
            translations_available,
        }
    }
}

fn has_existing_file(
    artifacts: Option<&JobArtifacts>,
    data_root: &Path,
    pick: impl Fn(&JobArtifacts) -> &Option<String>,
) -> bool {
    artifacts
        .and_then(|item| pick(item).as_deref())
        .map(str::trim)
        .filter(|item| !item.is_empty())
        .and_then(|raw| resolve_data_path(data_root, raw).ok())
        .is_some_and(|path| path.is_file())
}

fn has_existing_dir(
    artifacts: Option<&JobArtifacts>,
    data_root: &Path,
    pick: impl Fn(&JobArtifacts) -> &Option<String>,
) -> bool {
    artifacts
        .and_then(|item| pick(item).as_deref())
        .map(str::trim)
        .filter(|item| !item.is_empty())
        .and_then(|raw| resolve_data_path(data_root, raw).ok())
        .is_some_and(|path| path.is_dir())
}

fn has_artifact(
    artifacts: Option<&JobArtifacts>,
    pick: impl Fn(&JobArtifacts) -> &Option<String>,
) -> bool {
    artifacts
        .and_then(|item| pick(item).as_deref())
        .map(str::trim)
        .is_some_and(|item| !item.is_empty())
}
