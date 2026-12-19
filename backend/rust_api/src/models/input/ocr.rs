use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::BTreeMap;

use crate::models::defaults::*;

#[derive(Debug, Serialize, Deserialize, Clone)]
#[serde(deny_unknown_fields)]
pub struct OcrInput {
    #[serde(default = "default_ocr_provider")]
    pub provider: String,
    #[serde(default)]
    pub mineru_token: String,
    #[serde(default = "default_model_version")]
    pub model_version: String,
    #[serde(default)]
    pub paddle_token: String,
    /// Server-resolved credential reference persisted instead of the token.
    ///
    /// `job_writes` replaces the plaintext OCR token with this reference before
    /// writing `request_json`; `rows` resolves it back from the process
    /// environment when a job is retried/continued after a restart.
    #[serde(default)]
    pub credential_ref: String,
    #[serde(default)]
    pub paddle_api_url: String,
    #[serde(default = "default_paddle_model")]
    pub paddle_model: String,
    #[serde(default)]
    pub is_ocr: bool,
    #[serde(default)]
    pub disable_formula: bool,
    #[serde(default)]
    pub disable_table: bool,
    #[serde(default = "default_language")]
    pub language: String,
    #[serde(default)]
    pub page_ranges: String,
    #[serde(default)]
    pub data_id: String,
    #[serde(default)]
    pub no_cache: bool,
    #[serde(default = "default_cache_tolerance")]
    pub cache_tolerance: i64,
    #[serde(default)]
    pub extra_formats: String,
    #[serde(default = "default_poll_interval")]
    pub poll_interval: i64,
    #[serde(default = "default_poll_timeout")]
    pub poll_timeout: i64,
    #[serde(default)]
    pub options: BTreeMap<String, Value>,
}

impl OcrInput {
    pub(crate) fn resolve_cross_page_defaults(&mut self, legacy: bool) {
        if !self.provider.eq_ignore_ascii_case("paddle") {
            return;
        }
        self.options.remove("paddle_model");
        if crate::ocr_provider::is_paddle_vl_18_model(&self.paddle_model) {
            for key in ["restructure_pages", "merge_tables", "relevel_titles"] {
                self.options.entry(key.to_owned()).or_insert(Value::Bool(legacy));
            }
        }
    }
}

impl Default for OcrInput {
    fn default() -> Self {
        Self {
            provider: default_ocr_provider(),
            mineru_token: String::new(),
            model_version: default_model_version(),
            paddle_token: String::new(),
            credential_ref: String::new(),
            paddle_api_url: String::new(),
            paddle_model: default_paddle_model(),
            is_ocr: false,
            disable_formula: false,
            disable_table: false,
            language: default_language(),
            page_ranges: String::new(),
            data_id: String::new(),
            no_cache: false,
            cache_tolerance: default_cache_tolerance(),
            extra_formats: String::new(),
            poll_interval: default_poll_interval(),
            poll_timeout: default_poll_timeout(),
            options: BTreeMap::new(),
        }
    }
}
