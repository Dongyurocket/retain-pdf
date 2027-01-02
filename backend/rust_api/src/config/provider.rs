use super::env_vars::{
    env_bool, env_string, env_u16, env_u32, env_u32_allow_zero, env_u64, env_u64_allow_zero,
    env_usize,
};

/// Shared escape hatch for self-hosted/local OCR & LLM endpoints (e.g. Ollama on
/// localhost). When unset, client-supplied provider `base_url` values pointing at
/// loopback/link-local/private-network hosts are rejected to prevent SSRF /
/// credential-exfiltration via a spoofed `base_url`.
const ALLOW_PRIVATE_PROVIDER_URLS_ENV: &str = "RUST_API_ALLOW_PRIVATE_PROVIDER_URLS";

#[derive(Clone, Debug)]
pub struct ProviderLimitsConfig {
    pub mineru_max_bytes: u64,
    pub mineru_max_pages: u32,
    pub paddle_max_bytes: u64,
    pub paddle_max_pages: u32,
}

#[derive(Clone, Debug)]
pub struct ProviderRuntimeConfig {
    pub mineru: MineruRuntimeConfig,
    pub paddle: PaddleRuntimeConfig,
    pub deepseek: DeepSeekRuntimeConfig,
}

#[derive(Clone, Debug)]
pub struct MineruRuntimeConfig {
    pub default_base_url: String,
    pub request_timeout_secs: u64,
    pub upload_timeout_secs: u64,
    pub download_timeout_secs: u64,
    pub poll_retry_limit: usize,
    pub poll_retry_base_delay_secs: u64,
    pub poll_retry_max_delay_secs: u64,
    pub bundle_download_retry_limit: usize,
    pub bundle_download_base_delay_secs: u64,
    pub bundle_ready_retry_limit: usize,
    pub bundle_ready_base_delay_secs: u64,
    pub bundle_ready_timeout_cap_secs: u64,
    pub bundle_retry_max_delay_secs: u64,
    pub waiting_file_grace_secs: u64,
    pub allow_private_urls: bool,
}

#[derive(Clone, Debug)]
pub struct PaddleRuntimeConfig {
    pub default_base_url: String,
    pub request_timeout_secs: u64,
    pub download_timeout_secs: u64,
    pub request_retry_attempts: usize,
    pub request_retry_base_delay_millis: u64,
    pub max_input_images: u16,
    pub over_999_chunking_enabled: bool,
    pub chunk_pages: u32,
    pub chunk_max_bytes: u64,
    pub chunk_workers: usize,
    pub global_max_inflight: usize,
    pub chunk_cache_ttl_days: u64,
    pub chunk_cache_max_bytes: u64,
    pub allow_private_urls: bool,
}

#[derive(Clone, Debug)]
pub struct DeepSeekRuntimeConfig {
    pub default_base_url: String,
    pub balance_url: String,
    pub probe_timeout_secs: u64,
    pub allow_private_urls: bool,
}

impl ProviderLimitsConfig {
    pub fn from_env() -> Self {
        Self {
            mineru_max_bytes: env_u64("RUST_API_MINERU_MAX_BYTES", 200 * 1024 * 1024),
            mineru_max_pages: env_u32("RUST_API_MINERU_MAX_PAGES", 600),
            paddle_max_bytes: env_u64("RUST_API_PADDLE_MAX_BYTES", 100 * 1024 * 1024),
            paddle_max_pages: env_u32_allow_zero("RUST_API_PADDLE_MAX_PAGES", 999),
        }
    }
}

impl Default for ProviderLimitsConfig {
    fn default() -> Self {
        Self::from_env()
    }
}

impl ProviderRuntimeConfig {
    pub fn from_env() -> Self {
        Self {
            mineru: MineruRuntimeConfig::from_env(),
            paddle: PaddleRuntimeConfig::from_env(),
            deepseek: DeepSeekRuntimeConfig::from_env(),
        }
    }
}

impl Default for ProviderRuntimeConfig {
    fn default() -> Self {
        Self::from_env()
    }
}

impl MineruRuntimeConfig {
    pub fn from_env() -> Self {
        Self {
            default_base_url: env_string("RUST_API_MINERU_BASE_URL", "https://mineru.net"),
            request_timeout_secs: env_u64("RUST_API_MINERU_REQUEST_TIMEOUT_SECS", 120),
            upload_timeout_secs: env_u64("RUST_API_MINERU_UPLOAD_TIMEOUT_SECS", 300),
            download_timeout_secs: env_u64("RUST_API_MINERU_DOWNLOAD_TIMEOUT_SECS", 300),
            poll_retry_limit: env_usize("RUST_API_MINERU_POLL_RETRY_LIMIT", 5),
            poll_retry_base_delay_secs: env_u64("RUST_API_MINERU_POLL_RETRY_BASE_DELAY_SECS", 2),
            poll_retry_max_delay_secs: env_u64("RUST_API_MINERU_POLL_RETRY_MAX_DELAY_SECS", 10),
            bundle_download_retry_limit: env_usize(
                "RUST_API_MINERU_BUNDLE_DOWNLOAD_RETRY_LIMIT",
                8,
            ),
            bundle_download_base_delay_secs: env_u64(
                "RUST_API_MINERU_BUNDLE_DOWNLOAD_BASE_DELAY_SECS",
                2,
            ),
            bundle_ready_retry_limit: env_usize("RUST_API_MINERU_BUNDLE_READY_RETRY_LIMIT", 8),
            bundle_ready_base_delay_secs: env_u64(
                "RUST_API_MINERU_BUNDLE_READY_BASE_DELAY_SECS",
                2,
            ),
            bundle_ready_timeout_cap_secs: env_u64(
                "RUST_API_MINERU_BUNDLE_READY_TIMEOUT_CAP_SECS",
                120,
            ),
            bundle_retry_max_delay_secs: env_u64("RUST_API_MINERU_BUNDLE_RETRY_MAX_DELAY_SECS", 12),
            waiting_file_grace_secs: env_u64("RUST_API_MINERU_WAITING_FILE_GRACE_SECS", 90),
            allow_private_urls: env_bool(ALLOW_PRIVATE_PROVIDER_URLS_ENV, false),
        }
    }
}

impl PaddleRuntimeConfig {
    pub fn effective_chunk_pages(&self, limits: &ProviderLimitsConfig) -> u32 {
        let pages = self
            .chunk_pages
            .max(1)
            .min(u32::from(self.max_input_images).max(1));
        if limits.paddle_max_pages > 0 {
            pages.min(limits.paddle_max_pages)
        } else {
            pages
        }
    }

    pub fn effective_chunk_max_bytes(&self, limits: &ProviderLimitsConfig) -> u64 {
        let bytes = self.chunk_max_bytes.max(1);
        if limits.paddle_max_bytes > 0 {
            bytes.min(limits.paddle_max_bytes)
        } else {
            bytes
        }
    }

    pub fn from_env() -> Self {
        Self {
            default_base_url: env_string(
                "RUST_API_PADDLE_BASE_URL",
                "https://paddleocr.aistudio-app.com",
            ),
            request_timeout_secs: env_u64("RUST_API_PADDLE_REQUEST_TIMEOUT_SECS", 120),
            download_timeout_secs: env_u64("RUST_API_PADDLE_DOWNLOAD_TIMEOUT_SECS", 300),
            request_retry_attempts: env_usize("RUST_API_PADDLE_REQUEST_RETRY_ATTEMPTS", 3),
            request_retry_base_delay_millis: env_u64(
                "RUST_API_PADDLE_REQUEST_RETRY_BASE_DELAY_MILLIS",
                500,
            ),
            max_input_images: env_u16("RUST_API_PADDLE_MAX_INPUT_IMAGES", 999),
            over_999_chunking_enabled: env_bool("RUST_API_PADDLE_OVER_999_CHUNKING_ENABLED", true),
            chunk_pages: env_u32_allow_zero("RUST_API_PADDLE_CHUNK_PAGES", 20).max(1),
            chunk_max_bytes: env_u64_allow_zero(
                "RUST_API_PADDLE_CHUNK_MAX_BYTES",
                50 * 1024 * 1024,
            )
            .max(1),
            chunk_workers: env_u32_allow_zero("RUST_API_PADDLE_CHUNK_WORKERS", 1).clamp(1, 4)
                as usize,
            global_max_inflight: env_u32_allow_zero("RUST_API_PADDLE_GLOBAL_MAX_INFLIGHT", 2)
                .clamp(1, 8) as usize,
            chunk_cache_ttl_days: env_u64_allow_zero("RUST_API_PADDLE_CHUNK_CACHE_TTL_DAYS", 7),
            chunk_cache_max_bytes: env_u64(
                "RUST_API_PADDLE_CHUNK_CACHE_MAX_BYTES",
                5 * 1024 * 1024 * 1024,
            ),
            allow_private_urls: env_bool(ALLOW_PRIVATE_PROVIDER_URLS_ENV, false),
        }
    }
}

impl DeepSeekRuntimeConfig {
    pub fn from_env() -> Self {
        Self {
            default_base_url: env_string(
                "RUST_API_DEEPSEEK_BASE_URL",
                "https://api.deepseek.com/v1",
            ),
            balance_url: env_string(
                "RUST_API_DEEPSEEK_BALANCE_URL",
                "https://api.deepseek.com/user/balance",
            ),
            probe_timeout_secs: env_u64("RUST_API_DEEPSEEK_PROBE_TIMEOUT_SECS", 20),
            allow_private_urls: env_bool(ALLOW_PRIVATE_PROVIDER_URLS_ENV, false),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn effective_chunks_respect_provider_and_model_bounds() {
        let mut runtime = PaddleRuntimeConfig::from_env();
        runtime.chunk_pages = 20;
        runtime.chunk_max_bytes = 50 * 1024 * 1024;
        runtime.max_input_images = 12;
        let mut limits = ProviderLimitsConfig::from_env();
        limits.paddle_max_pages = 8;
        limits.paddle_max_bytes = 1024;
        assert_eq!(runtime.effective_chunk_pages(&limits), 8);
        assert_eq!(runtime.effective_chunk_max_bytes(&limits), 1024);
        limits.paddle_max_pages = 0;
        limits.paddle_max_bytes = 0;
        assert_eq!(runtime.effective_chunk_pages(&limits), 12);
        assert_eq!(runtime.effective_chunk_max_bytes(&limits), 50 * 1024 * 1024);
        runtime.chunk_pages = 0;
        runtime.chunk_max_bytes = 0;
        runtime.max_input_images = 0;
        assert_eq!(runtime.effective_chunk_pages(&limits), 1);
        assert_eq!(runtime.effective_chunk_max_bytes(&limits), 1);
    }

    #[test]
    fn paddle_environment_supports_zero_and_bounds() {
        const MARKER: &str = "RETAIN_PDF_TEST_PADDLE_ENV";
        const VARIABLES: &[&str] = &[
            "RUST_API_PADDLE_MAX_PAGES",
            "RUST_API_PADDLE_MAX_INPUT_IMAGES",
            "RUST_API_PADDLE_OVER_999_CHUNKING_ENABLED",
            "RUST_API_PADDLE_CHUNK_PAGES",
            "RUST_API_PADDLE_CHUNK_MAX_BYTES",
            "RUST_API_PADDLE_CHUNK_WORKERS",
            "RUST_API_PADDLE_GLOBAL_MAX_INFLIGHT",
            "RUST_API_PADDLE_CHUNK_CACHE_TTL_DAYS",
            "RUST_API_PADDLE_CHUNK_CACHE_MAX_BYTES",
        ];
        if let Ok(case) = std::env::var(MARKER) {
            let runtime = PaddleRuntimeConfig::from_env();
            let limits = ProviderLimitsConfig::from_env();
            match case.as_str() {
                "zero" => {
                    assert_eq!(limits.paddle_max_pages, 0);
                    assert!(!runtime.over_999_chunking_enabled);
                    assert_eq!(runtime.chunk_pages, 1);
                    assert_eq!(runtime.chunk_max_bytes, 1);
                    assert_eq!(runtime.chunk_workers, 1);
                    assert_eq!(runtime.global_max_inflight, 1);
                    assert_eq!(runtime.chunk_cache_ttl_days, 0);
                }
                "disabled" => {
                    assert!(!runtime.over_999_chunking_enabled);
                }
                "high" => {
                    assert_eq!(limits.paddle_max_pages, 8);
                    assert!(runtime.over_999_chunking_enabled);
                    assert_eq!(runtime.chunk_workers, 4);
                    assert_eq!(runtime.global_max_inflight, 8);
                    assert_eq!(runtime.effective_chunk_pages(&limits), 8);
                }
                _ => {
                    assert_eq!(limits.paddle_max_pages, 999);
                    assert!(runtime.over_999_chunking_enabled);
                    assert_eq!(runtime.chunk_pages, 20);
                    assert_eq!(runtime.chunk_max_bytes, 50 * 1024 * 1024);
                    assert_eq!(runtime.chunk_workers, 1);
                    assert_eq!(runtime.global_max_inflight, 2);
                    assert_eq!(runtime.chunk_cache_ttl_days, 7);
                    assert_eq!(runtime.chunk_cache_max_bytes, 5 * 1024 * 1024 * 1024);
                }
            }
            return;
        }
        // Child processes isolate environment changes from parallel Rust tests.
        for case in ["default", "zero", "disabled", "high", "invalid"] {
            let mut command = std::process::Command::new(std::env::current_exe().unwrap());
            command
                .args([
                    "--exact",
                    "config::provider::tests::paddle_environment_supports_zero_and_bounds",
                    "--nocapture",
                ])
                .env(MARKER, case);
            for name in VARIABLES {
                command.env_remove(name);
            }
            if case == "zero" || case == "invalid" {
                for name in VARIABLES {
                    command.env(name, if case == "zero" { "0" } else { "invalid" });
                }
            } else if case == "disabled" {
                command.env("RUST_API_PADDLE_OVER_999_CHUNKING_ENABLED", "false");
            } else if case == "high" {
                command
                    .env("RUST_API_PADDLE_MAX_PAGES", "8")
                    .env("RUST_API_PADDLE_OVER_999_CHUNKING_ENABLED", "true")
                    .env("RUST_API_PADDLE_CHUNK_WORKERS", "99")
                    .env("RUST_API_PADDLE_GLOBAL_MAX_INFLIGHT", "99");
            }
            let output = command.output().unwrap();
            assert!(
                output.status.success(),
                "{case}: {} {}",
                String::from_utf8_lossy(&output.stdout),
                String::from_utf8_lossy(&output.stderr)
            );
        }
    }
}
