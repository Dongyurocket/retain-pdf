#[path = "input/ocr.rs"]
mod ocr;
#[path = "input/render.rs"]
mod render;
#[path = "input/request.rs"]
mod request;
#[path = "input/resolved.rs"]
mod resolved;
#[path = "input/runtime.rs"]
mod runtime;
#[path = "input/source.rs"]
mod source;
#[cfg(test)]
mod tests {
    use crate::models::{CreateJobInput, ResolvedJobSpec, WorkflowKind};
    use serde_json::json;

    #[test]
    fn create_job_input_from_api_value_supports_grouped_payload() {
        let input = CreateJobInput::from_api_value(json!({
            "workflow": "book",
            "source": { "upload_id": "upload-1" },
            "ocr": { "mineru_token": "mineru-token" },
            "translation": {
                "model": "deepseek-v4-flash",
                "base_url": "https://api.deepseek.com/v1",
                "api_key": "sk-test",
                "context_mode": "all",
                "glossary_mode": "all",
                "memory_mode": "broad"
            },
            "render": { "render_mode": "typst" },
            "runtime": { "job_id": "job-1", "timeout_seconds": 1200 }
        }))
        .expect("parse grouped payload");

        assert_eq!(input.workflow, WorkflowKind::Book);
        assert_eq!(input.source.upload_id, "upload-1");
        assert_eq!(input.ocr.mineru_token, "mineru-token");
        assert_eq!(input.translation.model, "deepseek-v4-flash");
        assert_eq!(input.translation.base_url, "https://api.deepseek.com/v1");
        assert_eq!(input.translation.api_key, "sk-test");
        assert_eq!(input.translation.context_mode, "all");
        assert_eq!(input.translation.glossary_mode, "all");
        assert_eq!(input.translation.memory_mode, "broad");
        assert_eq!(input.render.render_mode, "typst");
        assert_eq!(input.runtime.job_id, "job-1");
        assert_eq!(input.runtime.timeout_seconds, 1200);
    }

    #[test]
    fn create_job_input_from_api_value_rejects_legacy_flat_payload() {
        let err = CreateJobInput::from_api_value(json!({
            "workflow": "book",
            "upload_id": "upload-legacy",
            "model": "deepseek-v4-flash",
            "base_url": "https://api.deepseek.com/v1",
            "api_key": "sk-legacy",
            "mineru_token": "mineru-legacy",
            "render_mode": "typst",
            "job_id": "job-legacy"
        }))
        .expect_err("legacy payload should be rejected");

        let message = err.to_string();
        assert!(message.contains("unknown field") || message.contains("upload_id"));
    }

    #[test]
    fn create_job_input_accepts_artifact_job_id() {
        let input = CreateJobInput::from_api_value(json!({
            "workflow": "render",
            "source": { "artifact_job_id": "job-prev" },
            "render": { "render_mode": "typst" }
        }))
        .expect("parse render payload");

        assert_eq!(input.workflow, WorkflowKind::Render);
        assert_eq!(input.source.artifact_job_id, "job-prev");
    }

    #[test]
    fn create_job_input_accepts_translate_workflow() {
        let input = CreateJobInput::from_api_value(json!({
            "workflow": "translate",
            "source": { "upload_id": "upload-translate" },
            "translation": {
                "model": "deepseek-v4-flash",
                "base_url": "https://api.deepseek.com/v1",
                "api_key": "sk-test"
            }
        }))
        .expect("parse translate payload");

        assert_eq!(input.workflow, WorkflowKind::Translate);
        assert_eq!(input.source.upload_id, "upload-translate");
        assert_eq!(input.translation.model, "deepseek-v4-flash");
    }

    #[test]
    fn create_job_input_accepts_all_canonical_workflows() {
        let mineru = CreateJobInput::from_api_value(json!({
            "workflow": "book",
            "source": { "upload_id": "upload-book" },
            "ocr": { "mineru_token": "mineru-token" },
            "translation": {
                "model": "deepseek-v4-flash",
                "base_url": "https://api.deepseek.com/v1",
                "api_key": "sk-test"
            }
        }))
        .expect("parse book payload");
        assert_eq!(mineru.workflow, WorkflowKind::Book);

        let ocr = CreateJobInput::from_api_value(json!({
            "workflow": "ocr",
            "source": { "source_url": "https://example.com/paper.pdf" },
            "ocr": { "provider": "mineru", "mineru_token": "mineru-token" }
        }))
        .expect("parse ocr payload");
        assert_eq!(ocr.workflow, WorkflowKind::Ocr);

        let translate = CreateJobInput::from_api_value(json!({
            "workflow": "translate",
            "source": { "upload_id": "upload-translate" },
            "translation": {
                "model": "deepseek-v4-flash",
                "base_url": "https://api.deepseek.com/v1",
                "api_key": "sk-test"
            }
        }))
        .expect("parse translate payload");
        assert_eq!(translate.workflow, WorkflowKind::Translate);

        let render = CreateJobInput::from_api_value(json!({
            "workflow": "render",
            "source": { "artifact_job_id": "job-prev" },
            "render": { "render_mode": "typst" }
        }))
        .expect("parse render payload");
        assert_eq!(render.workflow, WorkflowKind::Render);
    }

    #[test]
    fn create_job_input_defaults_match_canonical_source_of_truth() {
        let input = CreateJobInput::default();
        assert_eq!(input.ocr.provider, "paddle");
        assert_eq!(input.render.render_mode, "auto");
        assert_eq!(input.translation.batch_size, 1);
        assert_eq!(input.render.body_font_size_factor, 0.95);
        assert_eq!(input.render.body_leading_factor, 1.08);
        assert_eq!(input.translation.mode, "sci");
    }

    #[test]
    fn resolved_job_spec_from_input_derives_job_id_and_workers() {
        let mut input = CreateJobInput::default();
        input.source.upload_id = "upload-1".to_string();
        input.translation.model = "deepseek-v4-flash".to_string();
        input.translation.base_url = "https://api.deepseek.com/v1".to_string();
        input.translation.api_key = "sk-test".to_string();
        input.ocr.paddle_token = "paddle-token".to_string();

        let spec = ResolvedJobSpec::from_input(input);

        assert!(!spec.job_id.trim().is_empty());
        assert_eq!(spec.source.upload_id, "upload-1");
        assert_eq!(spec.resolved_workers(), 64);
    }

    fn spec_with_endpoint(model: &str, base_url: &str, workers: i64) -> ResolvedJobSpec {
        let mut input = CreateJobInput::default();
        input.translation.model = model.to_string();
        input.translation.base_url = base_url.to_string();
        input.translation.workers = workers;
        ResolvedJobSpec::from_input(input)
    }

    #[test]
    fn resolved_workers_uses_four_for_loopback_and_private_endpoints() {
        for base_url in [
            "http://127.0.0.1:3425/v1",
            "127.0.0.1:3425/v1",
            "http://localhost:11434/v1",
            "localhost:11434/v1",
            "http://10.0.0.5:8000/v1",
            "http://172.16.31.7/v1",
            "http://192.168.1.20:8080/v1",
            "http://[::1]:8000/v1",
            "http://[fd12:3456:789a::1]:8000/v1",
            "",
        ] {
            let spec = spec_with_endpoint("deepseek-flash", base_url, 0);
            assert_eq!(spec.resolved_workers(), 4, "endpoint: {base_url}");
        }
    }

    #[test]
    fn resolved_workers_caps_official_deepseek_and_public_relays() {
        let deepseek = spec_with_endpoint("deepseek-flash", "https://api.deepseek.com/v1", 0);
        assert_eq!(deepseek.resolved_workers(), 64);

        for relay in [
            "https://openrouter.ai/api/v1",
            "https://api.siliconflow.cn/v1",
            "https://api.deepseek.com.relay.example/v1",
            "https://dashscope.aliyuncs.com/v1",
        ] {
            let relay_spec = spec_with_endpoint("deepseek-chat", relay, 0);
            assert_eq!(relay_spec.resolved_workers(), 16, "relay: {relay}");
        }

        let generic = spec_with_endpoint("qwen-plus", "https://dashscope.aliyuncs.com/v1", 0);
        assert_eq!(generic.resolved_workers(), 16);

        let mut url_only = CreateJobInput::default();
        url_only.translation.url = "https://api.deepseek.com/v1/chat/completions".to_string();
        assert_eq!(ResolvedJobSpec::from_input(url_only).resolved_workers(), 64);
    }

    #[test]
    fn resolved_workers_prefers_explicit_worker_count() {
        for workers in [1, 8, 32] {
            let local =
                spec_with_endpoint("deepseek-v4-flash", "http://127.0.0.1:3425/v1", workers);
            assert_eq!(local.resolved_workers(), workers);
            let public =
                spec_with_endpoint("deepseek-v4-flash", "https://api.deepseek.com/v1", workers);
            assert_eq!(public.resolved_workers(), workers);
        }
    }
}
#[path = "input/translation.rs"]
mod translation;

pub use ocr::OcrInput;
pub use render::{RenderInput, DEFAULT_RENDER_ENGINE, DEFAULT_SOURCE_CLEANUP_STRATEGY, SOURCE_CLEANUP_STRATEGIES};
pub use request::CreateJobInput;
pub use resolved::ResolvedJobSpec;
pub use runtime::RuntimeInput;
pub use source::{JobSourceInput, ResolvedSourceSpec};
pub use translation::{GlossaryEntryInput, TranslationInput};
