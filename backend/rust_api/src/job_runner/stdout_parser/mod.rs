use crate::models::domain::JobSnapshot;

mod artifact_fields;
mod artifact_rules;
mod failure;
mod labels;
mod metric_rules;
mod stage_rules;
mod state;
mod upstream_wait;

pub use failure::attach_provider_failure;
pub use labels::{
    STDOUT_LABEL_EVENTS_JSONL, STDOUT_LABEL_JOB_ROOT, STDOUT_LABEL_LAYOUT_JSON,
    STDOUT_LABEL_NORMALIZATION_REPORT_JSON, STDOUT_LABEL_NORMALIZED_DOCUMENT_JSON,
    STDOUT_LABEL_OUTPUT_PDF, STDOUT_LABEL_PROVIDER_RAW_DIR, STDOUT_LABEL_PROVIDER_SUMMARY_JSON,
    STDOUT_LABEL_PROVIDER_ZIP, STDOUT_LABEL_SCHEMA_VERSION, STDOUT_LABEL_SOURCE_PDF,
    STDOUT_LABEL_SUMMARY, STDOUT_LABEL_TRANSLATIONS_DIR,
};
pub(crate) use state::{job_artifacts_mut, ocr_provider_diagnostics_mut, parse_labeled_value};

pub fn apply_line(job: &mut JobSnapshot, line: &str) {
    let stripped = line.trim();
    if stripped.is_empty() {
        return;
    }
    job.append_log(stripped);

    artifact_rules::apply_artifact_line(job, stripped);
    upstream_wait::apply_wait_line(job, stripped);
    metric_rules::apply_metric_line(job, stripped);
    stage_rules::apply_stage_line(job, stripped);
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::models::domain::{job_stage_str, JobStage};
    use crate::models::request::CreateJobInput;

    fn build_job() -> JobSnapshot {
        JobSnapshot::new(
            "job-test".to_string(),
            CreateJobInput::default(),
            vec!["python".to_string()],
        )
    }

    #[test]
    fn apply_line_extracts_pipeline_artifacts_from_stdout_contract() {
        let mut job = build_job();
        apply_line(&mut job, &format!("{STDOUT_LABEL_JOB_ROOT}: /tmp/job"));
        apply_line(
            &mut job,
            &format!("{STDOUT_LABEL_SOURCE_PDF}: /tmp/source.pdf"),
        );
        apply_line(
            &mut job,
            &format!("{STDOUT_LABEL_LAYOUT_JSON}: /tmp/layout.json"),
        );
        apply_line(
            &mut job,
            &format!("{STDOUT_LABEL_NORMALIZED_DOCUMENT_JSON}: /tmp/document.v1.json"),
        );
        apply_line(
            &mut job,
            &format!("{STDOUT_LABEL_NORMALIZATION_REPORT_JSON}: /tmp/document.v1.report.json"),
        );
        apply_line(
            &mut job,
            &format!("{STDOUT_LABEL_TRANSLATIONS_DIR}: /tmp/translated"),
        );
        apply_line(
            &mut job,
            &format!("{STDOUT_LABEL_OUTPUT_PDF}: /tmp/result.pdf"),
        );
        apply_line(
            &mut job,
            &format!("{STDOUT_LABEL_SUMMARY}: /tmp/pipeline_summary.json"),
        );
        apply_line(
            &mut job,
            &format!("{STDOUT_LABEL_EVENTS_JSONL}: /tmp/pipeline_events.jsonl"),
        );

        let artifacts = job.artifacts.as_ref().expect("artifacts");
        assert_eq!(artifacts.job_root.as_deref(), Some("/tmp/job"));
        assert_eq!(artifacts.source_pdf.as_deref(), Some("/tmp/source.pdf"));
        assert_eq!(artifacts.layout_json.as_deref(), Some("/tmp/layout.json"));
        assert_eq!(
            artifacts.normalized_document_json.as_deref(),
            Some("/tmp/document.v1.json")
        );
        assert_eq!(
            artifacts.normalization_report_json.as_deref(),
            Some("/tmp/document.v1.report.json")
        );
        assert_eq!(
            artifacts.translations_dir.as_deref(),
            Some("/tmp/translated")
        );
        assert_eq!(artifacts.output_pdf.as_deref(), Some("/tmp/result.pdf"));
        assert_eq!(
            artifacts.summary.as_deref(),
            Some("/tmp/pipeline_summary.json")
        );
        assert_eq!(
            artifacts.events_jsonl.as_deref(),
            Some("/tmp/pipeline_events.jsonl")
        );
    }

    #[test]
    fn apply_line_extracts_artifacts_from_structured_stdout_event() {
        let mut job = build_job();
        apply_line(
            &mut job,
            r#"{"event_type":"artifact_published","payload":{"artifact_key":"pipeline_summary_json","path":"/tmp/pipeline_summary.json"}}"#,
        );
        apply_line(
            &mut job,
            r#"{"event_type":"artifact_published","payload":{"artifact_key":"output_pdf","path":"/tmp/output.pdf"}}"#,
        );
        apply_line(
            &mut job,
            r#"{"event_type":"artifact_published","payload":{"artifact_key":"translations_dir","path":"/tmp/translated"}}"#,
        );

        let artifacts = job.artifacts.as_ref().expect("artifacts");
        assert_eq!(
            artifacts.summary.as_deref(),
            Some("/tmp/pipeline_summary.json")
        );
        assert_eq!(artifacts.output_pdf.as_deref(), Some("/tmp/output.pdf"));
        assert_eq!(
            artifacts.translations_dir.as_deref(),
            Some("/tmp/translated")
        );
    }

    #[test]
    fn apply_line_tracks_and_clears_structured_upstream_wait() {
        let mut job = build_job();
        apply_line(
            &mut job,
            r#"{"event_type":"stage_progress","payload":{"upstream_wait":{"provider":"deepseek","http_status":429,"reason":"rate_limited","retry_after_s":2.5,"attempt":1,"max_attempts":3,"started_at":"2026-12-08T00:00:00Z","until":"2026-12-08T00:00:02Z"}}}"#,
        );
        assert_eq!(
            job.runtime
                .as_ref()
                .and_then(|runtime| runtime.upstream_wait.as_ref())
                .map(|wait| wait.provider.as_str()),
            Some("deepseek")
        );

        apply_line(
            &mut job,
            r#"{"event_type":"stage_progress","payload":{"upstream_wait":null,"upstream_wait_transition":"ended"}}"#,
        );
        assert!(job
            .runtime
            .as_ref()
            .is_some_and(|runtime| runtime.upstream_wait.is_none()));
    }

    #[test]
    fn apply_line_moves_to_normalizing_on_normalization_report_marker() {
        let mut job = build_job();
        job.stage = Some(job_stage_str(JobStage::OcrProcessing).to_string());
        apply_line(
            &mut job,
            &format!("{STDOUT_LABEL_NORMALIZATION_REPORT_JSON}: /tmp/document.v1.report.json"),
        );
        assert_eq!(job.stage.as_deref(), Some("normalizing"));
    }

    #[test]
    fn apply_line_does_not_move_translation_back_to_normalizing_on_report_marker() {
        let mut job = build_job();
        job.stage = Some(job_stage_str(JobStage::Translating).to_string());
        job.stage_detail = Some("OCR 完成，开始翻译".to_string());
        apply_line(
            &mut job,
            &format!("{STDOUT_LABEL_NORMALIZATION_REPORT_JSON}: /tmp/document.v1.report.json"),
        );
        assert_eq!(job.stage.as_deref(), Some("translating"));
        assert_eq!(job.stage_detail.as_deref(), Some("OCR 完成，开始翻译"));
    }

    #[test]
    fn apply_line_keeps_upload_done_in_processing_stage() {
        let mut job = build_job();
        job.request_payload.ocr.provider = "mineru".to_string();
        apply_line(&mut job, "upload done: /tmp/source.pdf");
        assert_eq!(job.stage.as_deref(), Some("mineru_processing"));
        assert_eq!(
            job.stage_detail.as_deref(),
            Some("文件上传完成，等待 MinerU 处理")
        );
    }

    #[test]
    fn apply_line_updates_provider_diagnostics_for_batch_state() {
        let mut job = build_job();
        job.request_payload.ocr.provider = "mineru".to_string();
        apply_line(&mut job, "batch_id: batch-123");
        apply_line(&mut job, "batch batch-123: state=running");

        let diagnostics = job
            .artifacts
            .as_ref()
            .and_then(|a| a.ocr_provider_diagnostics.as_ref())
            .expect("diagnostics");
        assert_eq!(diagnostics.handle.batch_id.as_deref(), Some("batch-123"));
        assert_eq!(
            diagnostics
                .last_status
                .as_ref()
                .and_then(|s| s.stage.as_deref()),
            Some("mineru_processing")
        );
    }

    #[test]
    fn apply_line_ignores_mineru_heuristics_for_non_mineru_or_non_ocr_stages() {
        let mut paddle_job = build_job();
        paddle_job.request_payload.ocr.provider = "paddle".to_string();
        paddle_job.stage = Some(job_stage_str(JobStage::OcrProcessing).to_string());
        apply_line(&mut paddle_job, "upload done: /tmp/source.pdf");
        apply_line(&mut paddle_job, "batch batch-999: state=running");
        assert_eq!(paddle_job.stage.as_deref(), Some("ocr_processing"));
        assert!(paddle_job
            .artifacts
            .as_ref()
            .and_then(|a| a.ocr_provider_diagnostics.as_ref())
            .is_none());

        let mut translating_mineru = build_job();
        translating_mineru.request_payload.ocr.provider = "mineru".to_string();
        translating_mineru.stage = Some(job_stage_str(JobStage::Translating).to_string());
        apply_line(&mut translating_mineru, "upload done: /tmp/source.pdf");
        apply_line(&mut translating_mineru, "task task-1: state=running");
        assert_eq!(translating_mineru.stage.as_deref(), Some("translating"));
    }

    #[test]
    fn apply_line_no_longer_guesses_translation_stage_from_text_progress() {
        let mut job = build_job();
        apply_line(&mut job, "book: completed batch 2/10");
        assert_eq!(job.stage.as_deref(), Some("queued"));
        assert_eq!(
            job.stage_detail.as_deref(),
            Some("任务已创建，等待可用执行槽位")
        );
    }

    #[test]
    fn attach_provider_failure_surfaces_expired_token_detail() {
        let mut job = build_job();
        job.request_payload.ocr.provider = "mineru".to_string();
        job.stage = Some(job_stage_str(JobStage::MineruProcessing).to_string());
        attach_provider_failure(
            &mut job,
            r#"{"code":"A0211","msg":"token expired","trace_id":"trace-1"}"#,
        );
        assert!(job
            .stage_detail
            .as_deref()
            .unwrap_or_default()
            .contains("Token 已过期"));
    }

    #[test]
    fn attach_provider_failure_surfaces_invalid_token_detail() {
        let mut job = build_job();
        job.request_payload.ocr.provider = "mineru".to_string();
        job.stage = Some(job_stage_str(JobStage::MineruProcessing).to_string());
        attach_provider_failure(
            &mut job,
            r#"{"code":"A0202","msg":"invalid token","trace_id":"trace-1"}"#,
        );
        assert!(job
            .stage_detail
            .as_deref()
            .unwrap_or_default()
            .contains("Token 无效"));
    }

    #[test]
    fn attach_provider_failure_preserves_expired_token_detail_against_generic_fallback() {
        let mut job = build_job();
        job.request_payload.ocr.provider = "mineru".to_string();
        job.stage = Some(job_stage_str(JobStage::MineruProcessing).to_string());
        attach_provider_failure(
            &mut job,
            r#"MinerU task failed {"code":"A0211","msg":"token expired","trace_id":"trace-1"} HTTP 401 Unauthorized"#,
        );
        assert!(job
            .stage_detail
            .as_deref()
            .unwrap_or_default()
            .contains("Token 已过期"));
    }

    #[test]
    fn attach_provider_failure_preserves_invalid_token_detail_against_generic_fallback() {
        let mut job = build_job();
        job.request_payload.ocr.provider = "mineru".to_string();
        job.stage = Some(job_stage_str(JobStage::MineruProcessing).to_string());
        attach_provider_failure(
            &mut job,
            r#"MinerU task failed {"code":"A0202","msg":"invalid api key","trace_id":"trace-1"} HTTP 401 Unauthorized"#,
        );
        assert!(job
            .stage_detail
            .as_deref()
            .unwrap_or_default()
            .contains("Token 无效"));
    }

    #[test]
    fn attach_provider_failure_ignores_non_mineru_and_non_ocr_stages() {
        let mut paddle_job = build_job();
        paddle_job.request_payload.ocr.provider = "paddle".to_string();
        paddle_job.stage = Some(job_stage_str(JobStage::OcrProcessing).to_string());
        attach_provider_failure(
            &mut paddle_job,
            r#"MinerU {"code":"A0211","msg":"token expired","trace_id":"trace-1"}"#,
        );
        assert!(paddle_job
            .artifacts
            .as_ref()
            .and_then(|a| a.ocr_provider_diagnostics.as_ref())
            .is_none());

        let mut translating_job = build_job();
        translating_job.request_payload.ocr.provider = "mineru".to_string();
        translating_job.stage = Some(job_stage_str(JobStage::Translating).to_string());
        attach_provider_failure(
            &mut translating_job,
            r#"MinerU {"code":"A0211","msg":"token expired","trace_id":"trace-1"}"#,
        );
        assert!(translating_job
            .artifacts
            .as_ref()
            .and_then(|a| a.ocr_provider_diagnostics.as_ref())
            .is_none());
    }
}
