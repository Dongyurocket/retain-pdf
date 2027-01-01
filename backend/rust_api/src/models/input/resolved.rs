use serde::{Deserialize, Serialize};

use crate::models::{
    build_job_id, CreateJobInput, OcrInput, RenderInput, ResolvedSourceSpec, RuntimeInput,
    TranslationInput, WorkflowKind,
};

pub const DEFAULT_DEEPSEEK_TRANSLATION_WORKERS: i64 = 64;
pub const DEFAULT_PUBLIC_RELAY_TRANSLATION_WORKERS: i64 = 16;
/// Loopback and RFC1918 / IPv6-ULA endpoints are commonly local gateways
/// (Ollama, one-api, LiteLLM). Fanning too many workers at them causes 499
/// storms and stalls the whole translation; keep those endpoints at a safe default.
pub const DEFAULT_LOCAL_TRANSLATION_WORKERS: i64 = 4;

#[derive(Debug, Serialize, Deserialize, Clone, Default)]
pub struct ResolvedJobSpec {
    pub workflow: WorkflowKind,
    pub job_id: String,
    pub source: ResolvedSourceSpec,
    #[serde(default)]
    pub ocr_defaults_version: u32,
    #[serde(default)]
    pub original_page_ranges: String,
    pub ocr: OcrInput,
    pub translation: TranslationInput,
    pub render: RenderInput,
    pub runtime: RuntimeInput,
}

impl ResolvedJobSpec {
    pub fn from_input(mut input: CreateJobInput) -> Self {
        input.ocr.resolve_cross_page_defaults(false);
        let job_id = if input.runtime.job_id.trim().is_empty() {
            build_job_id()
        } else {
            input.runtime.job_id.trim().to_string()
        };
        Self {
            workflow: input.workflow,
            job_id,
            source: ResolvedSourceSpec {
                upload_id: input.source.upload_id.trim().to_string(),
                source_url: input.source.source_url.trim().to_string(),
                artifact_job_id: input.source.artifact_job_id.trim().to_string(),
            },
            ocr_defaults_version: 1,
            original_page_ranges: input.ocr.page_ranges.clone(),
            ocr: input.ocr,
            translation: input.translation,
            render: input.render,
            runtime: input.runtime,
        }
    }

    pub fn has_explicit_job_id(&self) -> bool {
        !self.runtime.job_id.trim().is_empty()
    }

    pub fn validate_explicit_job_id(raw: &str) -> Result<Option<String>, String> {
        let trimmed = raw.trim();
        if trimmed.is_empty() {
            return Ok(None);
        }
        if trimmed.len() > 128
            || trimmed == "."
            || trimmed == ".."
            || trimmed.contains('/')
            || trimmed.contains('\\')
            || trimmed.contains('\0')
        {
            return Err("runtime.job_id must be a safe single path segment (max 128 chars)".into());
        }
        Ok(Some(trimmed.to_string()))
    }

    pub fn validate_explicit_job_id_for_workflow(
        raw: &str,
        _workflow: &WorkflowKind,
    ) -> Result<Option<String>, String> {
        let Some(job_id) = Self::validate_explicit_job_id(raw)? else {
            return Ok(None);
        };
        if job_id.to_ascii_lowercase().ends_with("-ocr") {
            return Err("runtime.job_id suffix '-ocr' is reserved".into());
        }
        Ok(Some(job_id))
    }

    pub fn resolved_workers(&self) -> i64 {
        if self.translation.workers > 0 {
            return self.translation.workers;
        }
        let endpoint = if !self.translation.base_url.trim().is_empty() {
            self.translation.base_url.as_str()
        } else {
            self.translation.url.as_str()
        };
        let Some(host) = base_url_host(endpoint) else {
            return DEFAULT_LOCAL_TRANSLATION_WORKERS;
        };
        if is_local_or_private_host(&host) {
            return DEFAULT_LOCAL_TRANSLATION_WORKERS;
        }
        if is_official_deepseek_host(&host) {
            DEFAULT_DEEPSEEK_TRANSLATION_WORKERS
        } else {
            DEFAULT_PUBLIC_RELAY_TRANSLATION_WORKERS
        }
    }
}

fn is_official_deepseek_host(host: &str) -> bool {
    let normalized = host
        .trim()
        .trim_end_matches('.')
        .trim_matches(&['[', ']'][..])
        .to_ascii_lowercase();
    normalized == "api.deepseek.com"
}

fn base_url_host(base_url: &str) -> Option<String> {
    let trimmed = base_url.trim();
    if trimmed.is_empty() {
        return None;
    }
    let normalized = if trimmed.contains("://") {
        trimmed.to_string()
    } else {
        format!("http://{trimmed}")
    };
    url::Url::parse(&normalized)
        .ok()
        .and_then(|url| url.host_str().map(ToOwned::to_owned))
}

fn is_local_or_private_host(host: &str) -> bool {
    let normalized = host
        .trim()
        .trim_end_matches('.')
        .trim_matches(&['[', ']'][..])
        .to_ascii_lowercase();
    if normalized == "localhost" || normalized.ends_with(".localhost") {
        return true;
    }
    match normalized.parse::<std::net::IpAddr>() {
        Ok(std::net::IpAddr::V4(ip)) => ip.is_loopback() || ip.is_private(),
        // IPv6 loopback (::1) and unique-local addresses (fc00::/7).
        Ok(std::net::IpAddr::V6(ip)) => ip.is_loopback() || (ip.segments()[0] & 0xfe00) == 0xfc00,
        Err(_) => false,
    }
}

impl From<CreateJobInput> for ResolvedJobSpec {
    fn from(value: CreateJobInput) -> Self {
        ResolvedJobSpec::from_input(value)
    }
}
