use crate::error::AppError;
use crate::models::api::RetryStageKind;
use crate::models::domain::{CreateJobInput, JobSnapshot, WorkflowKind};
use crate::models::request::JobSourceInput;

pub(super) fn build_retry_request(
    source_job: &JobSnapshot,
    stage: &RetryStageKind,
    force_full_reprocess: bool,
) -> Result<CreateJobInput, AppError> {
    let artifacts = source_job
        .artifacts
        .as_ref()
        .ok_or_else(|| AppError::bad_request("source job has no reusable artifacts"))?;
    let workflow = match stage {
        RetryStageKind::Ocr => WorkflowKind::Book,
        RetryStageKind::Translation => WorkflowKind::Book,
        RetryStageKind::Render => WorkflowKind::Render,
    };
    let mut request = CreateJobInput {
        workflow,
        source: JobSourceInput::default(),
        ocr: source_job.request_payload.ocr.clone(),
        translation: source_job.request_payload.translation.clone(),
        render: source_job.request_payload.render.clone(),
        runtime: source_job.request_payload.runtime.clone(),
    };
    let server_owned = crate::ocr_provider::server_owned_ocr_option_keys(&request.ocr.provider);
    request
        .ocr
        .options
        .retain(|key, _| !server_owned.contains(key));
    match stage {
        RetryStageKind::Ocr => {
            if !force_full_reprocess {
                request.ocr.no_cache = false;
                request.ocr.options.remove("force_full_reprocess");
                request.translation.options.remove("bypass_cache");
            }
            if !source_job.request_payload.original_page_ranges.is_empty() {
                request.ocr.page_ranges.clone_from(&source_job.request_payload.original_page_ranges);
            }
            request.source.upload_id = source_job.request_payload.source.upload_id.clone();
            request.source.source_url = source_job.request_payload.source.source_url.clone();
            require_request_source(&request)?;
        }
        RetryStageKind::Translation => {
            require_artifact(
                artifacts.normalized_document_json.as_ref(),
                "normalized_document_json",
            )?;
            require_artifact(artifacts.source_pdf.as_ref(), "source_pdf")?;
            request.source.artifact_job_id = source_job.job_id.clone();
        }
        RetryStageKind::Render => {
            require_artifact(artifacts.translations_dir.as_ref(), "translations_dir")?;
            require_artifact(artifacts.source_pdf.as_ref(), "source_pdf")?;
            request.source.artifact_job_id = source_job.job_id.clone();
        }
    }
    request.runtime.job_id.clear();
    if request.workflow != WorkflowKind::Render
        && (!request.translation.glossary_inline_entries.is_empty()
            || request.translation.glossary_inline_entry_count == 0)
    {
        request.translation.glossary_entries = request.translation.glossary_inline_entries.clone();
    }
    if force_full_reprocess {
        request.ocr.no_cache = true;
        request
            .translation
            .options
            .insert("bypass_cache".to_string(), serde_json::Value::Bool(true));
    }
    Ok(request)
}

/// Deserialize as a new submission, so missing options, glossary metadata and
/// credential references never carry over from a different provider or endpoint.
pub(super) fn replace_current_settings(
    input: &mut CreateJobInput,
    overrides: &serde_json::Value,
) -> Result<(), AppError> {
    #[derive(serde::Deserialize)]
    #[serde(deny_unknown_fields)]
    struct CurrentSettings {
        ocr: crate::models::OcrInput,
        translation: crate::models::TranslationInput,
        render: crate::models::RenderInput,
    }
    let mut current: CurrentSettings = serde_json::from_value(overrides.clone())
        .map_err(|_| AppError::bad_request("invalid current OCR, translation or render settings"))?;
    current.ocr.page_ranges.clone_from(&input.ocr.page_ranges);
    current.translation.start_page = input.translation.start_page;
    current.translation.end_page = input.translation.end_page;
    input.ocr = current.ocr;
    input.translation = current.translation;
    input.render = current.render;
    Ok(())
}

fn require_request_source(request: &CreateJobInput) -> Result<(), AppError> {
    if !request.source.upload_id.trim().is_empty() || !request.source.source_url.trim().is_empty() {
        return Ok(());
    }
    Err(AppError::bad_request(
        "OCR retry requires the original upload_id or source_url",
    ))
}

fn require_artifact(value: Option<&String>, name: &str) -> Result<(), AppError> {
    if value.as_ref().is_some_and(|item| !item.trim().is_empty()) {
        return Ok(());
    }
    Err(AppError::bad_request(format!(
        "source job missing required artifact: {name}"
    )))
}

#[cfg(test)]
mod tests {
    use super::build_retry_request;
    use crate::models::api::RetryStageKind;
    use crate::models::domain::{CreateJobInput, JobSnapshot, WorkflowKind};

    #[test]
    fn current_settings_reset_stale_fields_but_keep_source_range() {
        let mut input = CreateJobInput::default();
        input.ocr.page_ranges = "5-7".into();
        input.ocr.paddle_token = "old".into();
        input.translation.glossary_inline_entry_count = 2;
        input.translation.glossary_id = "old".into();
        input.translation.url = "old".into();
        input.translation.api_key = "old".into();
        input.translation.temperature = Some(0.3);
        super::replace_current_settings(&mut input, &serde_json::json!({
            "ocr": {"provider": "mineru", "is_ocr": false},
            "translation": {"base_url": "http://localhost"},
            "render": {}
        })).unwrap();
        assert_eq!(input.ocr.page_ranges, "5-7");
        assert!(input.ocr.paddle_token.is_empty() && !input.ocr.is_ocr);
        assert!(input.translation.glossary_id.is_empty());
        assert_eq!(input.translation.glossary_inline_entry_count, 0);
        assert!(input.translation.api_key.is_empty() && input.translation.url.is_empty());
        assert_eq!(input.translation.temperature, None);
    }

    #[test]
    fn forced_ocr_retry_disables_ocr_and_translation_cache_reuse() {
        let mut input = CreateJobInput::default();
        input.workflow = WorkflowKind::Book;
        input.source.source_url = "https://example.test/source.pdf".to_string();
        input.ocr.page_ranges = "5,7-8".into();
        let mut source = JobSnapshot::new(
            "job-force-rerun-source".to_string(),
            input,
            vec!["noop".to_string()],
        );

        source.request_payload.ocr.page_ranges.clear();
        let request = build_retry_request(&source, &RetryStageKind::Ocr, true)
            .expect("forced OCR retry request");

        assert_eq!(request.workflow, WorkflowKind::Book);
        assert_eq!(request.source.source_url, "https://example.test/source.pdf");
        assert_eq!(request.ocr.page_ranges, "5,7-8");
        assert!(request.ocr.no_cache);
        assert_eq!(
            request.translation.options.get("bypass_cache"),
            Some(&serde_json::Value::Bool(true))
        );
    }

    #[test]
    fn normal_ocr_retry_resets_forced_no_cache_and_translation_bypass() {
        let mut input = CreateJobInput::default();
        input.workflow = WorkflowKind::Book;
        input.source.source_url = "https://example.test/source.pdf".into();
        input.ocr.no_cache = true;
        input
            .ocr
            .options
            .insert("force_full_reprocess".into(), serde_json::json!(true));
        input
            .translation
            .options
            .insert("bypass_cache".into(), serde_json::json!(true));
        let source = JobSnapshot::new("job-normal-rerun-source".into(), input, vec![]);
        let request = build_retry_request(&source, &RetryStageKind::Ocr, false).unwrap();
        assert!(!request.ocr.no_cache);
        assert!(!request.ocr.options.contains_key("force_full_reprocess"));
        assert!(!request.translation.options.contains_key("bypass_cache"));
    }
}
