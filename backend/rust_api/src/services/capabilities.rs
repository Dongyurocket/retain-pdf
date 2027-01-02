//! Bounded, offline capability discovery using the worker's own runtime resolver.
use std::collections::BTreeMap;
use std::ffi::{OsStr, OsString};
use std::path::Path;
use std::time::Duration;

use serde::Serialize;
use serde_json::{json, Value};
use tokio::process::Command;

use crate::config::{PaddleRuntimeConfig, ProviderLimitsConfig};
use crate::ocr_provider::provider_public_definitions;
use crate::ocr_provider::paddle::is_default_or_empty_paddle_api_url;
use crate::runtime_assets::{runtime_assets_status, RuntimeAssetsView};

const DEFAULT_OCR_PROVIDER: &str = "paddle";
const DEFAULT_TRANSLATION_MODEL: &str = "deepseek-flash";
const DEFAULT_TRANSLATION_BASE_URL: &str = "https://api.deepseek.com/v1";
const DEFAULT_RENDER_ENGINE: &str = "typst";

#[derive(Debug, Serialize)]
pub struct CapabilitiesView {
    pub edition: &'static str,
    pub supports_desktop_credential_ref: bool,
    pub desktop_credentials: DesktopCredentialsView,
    pub defaults: DefaultsView,
    pub ai_service: AiServiceCapabilitiesView,
    pub render_engines: Value,
    pub ocr: Value,
    pub runtime_assets: RuntimeAssetsView,
}

#[derive(Debug, Serialize, PartialEq, Eq)]
pub struct DefaultsView {
    pub ocr_provider: String,
    pub translation_model: String,
    pub translation_base_url: String,
    pub render_engine: String,
}

#[derive(Debug, Serialize, PartialEq, Eq)]
pub struct AiServiceCapabilitiesView {
    pub configured: bool,
    pub has_llm_api_key: bool,
    pub retired: bool,
}

#[derive(Debug, Serialize)]
pub struct DesktopCredentialsView {
    pub has_paddle_token: bool,
    pub has_mineru_token: bool,
    pub has_translation_api_key: bool,
    pub ocr_env_refs: BTreeMap<&'static str, &'static str>,
    pub translation_env_ref: &'static str,
}

fn env_non_empty(env: &impl Fn(&str) -> Option<String>, name: &str) -> Option<String> {
    env(name)
        .map(|value| value.trim().to_string())
        .filter(|value| !value.is_empty())
}

fn desktop_credentials(env: &impl Fn(&str) -> Option<String>) -> DesktopCredentialsView {
    let has = |name| env_non_empty(env, name).is_some();
    DesktopCredentialsView {
        has_paddle_token: has("RETAIN_PADDLE_API_TOKEN"),
        has_mineru_token: has("RETAIN_MINERU_API_TOKEN"),
        has_translation_api_key: has("RETAIN_TRANSLATION_API_KEY"),
        ocr_env_refs: BTreeMap::from([
            ("paddle", "env:RETAIN_PADDLE_API_TOKEN"),
            ("mineru", "env:RETAIN_MINERU_API_TOKEN"),
        ]),
        translation_env_ref: "env:RETAIN_TRANSLATION_API_KEY",
    }
}

fn defaults_view(env: &impl Fn(&str) -> Option<String>) -> DefaultsView {
    let pick =
        |name, fallback: &str| env_non_empty(env, name).unwrap_or_else(|| fallback.to_string());
    DefaultsView {
        ocr_provider: pick("RETAIN_DEFAULT_OCR_PROVIDER", DEFAULT_OCR_PROVIDER),
        translation_model: pick(
            "RETAIN_DEFAULT_TRANSLATION_MODEL",
            DEFAULT_TRANSLATION_MODEL,
        ),
        translation_base_url: pick(
            "RETAIN_DEFAULT_TRANSLATION_BASE_URL",
            DEFAULT_TRANSLATION_BASE_URL,
        ),
        render_engine: pick("RETAIN_DEFAULT_RENDER_ENGINE", DEFAULT_RENDER_ENGINE),
    }
}

fn ai_service_capabilities(_env: &impl Fn(&str) -> Option<String>) -> AiServiceCapabilitiesView {
    // RetainPDF Lite retires the built-in AI Q&A service; never infer
    // ai_service.configured from translation credentials.
    AiServiceCapabilitiesView {
        configured: false,
        has_llm_api_key: false,
        retired: true,
    }
}

pub async fn capabilities(
    python_bin: &str,
    scripts_dir: &Path,
    data_root: &Path,
    project_root: &Path,
    limits: &ProviderLimitsConfig,
    paddle_runtime: &PaddleRuntimeConfig,
    supports_chunk_resume: bool,
) -> CapabilitiesView {
    let mut command = probe_command(python_bin, scripts_dir, data_root);
    let probe = match tokio::time::timeout(Duration::from_secs(6), command.output()).await {
        Ok(Ok(output)) if output.status.success() => serde_json::from_slice(&output.stdout).ok(),
        _ => None,
    };
    build_view_with_resume(
        probe,
        limits,
        paddle_runtime,
        supports_chunk_resume,
        runtime_assets_status(data_root, Some(project_root)),
    )
}

fn build_pythonpath_value(scripts_dir: &Path, existing: Option<&OsStr>) -> OsString {
    let mut paths = vec![scripts_dir.to_path_buf()];
    if let Some(raw) = existing {
        for entry in std::env::split_paths(raw) {
            if !entry.as_os_str().is_empty() && entry != scripts_dir {
                paths.push(entry);
            }
        }
    }
    std::env::join_paths(&paths).unwrap_or_else(|_| scripts_dir.as_os_str().to_os_string())
}

fn probe_command(python_bin: &str, scripts_dir: &Path, data_root: &Path) -> Command {
    probe_command_with_pythonpath(
        python_bin,
        scripts_dir,
        data_root,
        std::env::var_os("PYTHONPATH").as_deref(),
    )
}

fn probe_command_with_pythonpath(
    python_bin: &str,
    scripts_dir: &Path,
    data_root: &Path,
    existing_pythonpath: Option<&OsStr>,
) -> Command {
    // Run the exact resolver used by rendering, with no shell. kill_on_drop also
    // terminates it on timeout or when the requesting task is cancelled.
    let mut command = Command::new(python_bin);
    command
        .args(["-m", "services.rendering.output.runtime_capabilities"])
        .env(
            "PYTHONPATH",
            build_pythonpath_value(scripts_dir, existing_pythonpath),
        )
        .env("PYTHONUTF8", "1")
        .env("RUST_API_DATA_ROOT", data_root)
        .env(
            "RETAIN_PDF_RUNTIME_ASSETS_DIR",
            data_root.join("runtime-assets"),
        )
        .kill_on_drop(true);
    #[cfg(windows)]
    command.creation_flags(0x08000000);
    command
}

#[cfg(test)]
fn build_view(
    probe: Option<Value>,
    limits: &ProviderLimitsConfig,
    paddle_runtime: &PaddleRuntimeConfig,
    runtime_assets: RuntimeAssetsView,
) -> CapabilitiesView {
    build_view_with_resume(probe, limits, paddle_runtime, true, runtime_assets)
}

fn build_view_with_resume(
    probe: Option<Value>,
    limits: &ProviderLimitsConfig,
    paddle_runtime: &PaddleRuntimeConfig,
    supports_chunk_resume: bool,
    runtime_assets: RuntimeAssetsView,
) -> CapabilitiesView {
    build_view_with_env(
        probe,
        limits,
        paddle_runtime,
        supports_chunk_resume,
        runtime_assets,
        |name| std::env::var(name).ok(),
    )
}

fn build_view_with_env(
    probe: Option<Value>,
    limits: &ProviderLimitsConfig,
    paddle_runtime: &PaddleRuntimeConfig,
    supports_chunk_resume: bool,
    runtime_assets: RuntimeAssetsView,
    env: impl Fn(&str) -> Option<String>,
) -> CapabilitiesView {
    let probe = probe.unwrap_or_else(|| json!({}));
    let mut providers = BTreeMap::new();
    for definition in provider_public_definitions() {
        let (max_bytes, max_pages, chunking) = match definition.key.as_str() {
            "mineru" => (limits.mineru_max_bytes, limits.mineru_max_pages, false),
            "paddle" => (
                limits.paddle_max_bytes,
                limits.paddle_max_pages,
                is_default_or_empty_paddle_api_url(&paddle_runtime.default_base_url),
            ),
            _ => (0, 0, false),
        };
        let mut provider = json!({
            "max_bytes": max_bytes, "max_pages": max_pages,
            "supports_auto_chunking": chunking,
        });
        if chunking {
            provider["auto_chunking"] = json!({
                "version": 1,
                "local_upload_only": true,
                "official_endpoint_only": true,
                "workflows": ["book", "translate", "ocr"],
                "supports_page_ranges": true,
                "bypasses_max_bytes": true,
                "bypasses_max_pages": paddle_runtime.over_999_chunking_enabled,
                "chunk_pages": paddle_runtime.effective_chunk_pages(limits),
                "chunk_max_bytes": paddle_runtime.effective_chunk_max_bytes(limits),
                "supports_resume": supports_chunk_resume,
            });
        }
        providers.insert(definition.key, provider);
    }
    CapabilitiesView {
        edition: "lite",
        supports_desktop_credential_ref: true,
        desktop_credentials: desktop_credentials(&env),
        defaults: defaults_view(&env),
        ai_service: ai_service_capabilities(&env),
        render_engines: probe.get("render_engines").cloned().unwrap_or_else(|| json!({
            "rpr_fit": {"available": false, "code": "probe_failed", "reason": "运行环境探测失败或超时，请检查本地 Python、Node ≥22.8 与 rendering-engine。"}
        })),
        ocr: json!({
            "scan_ocr_installed": probe.get("scan_ocr_installed").and_then(Value::as_bool).unwrap_or(false),
            "scan_ocr_reason": probe
                .get("scan_ocr_reason")
                .and_then(Value::as_str)
                .unwrap_or_default(),
            "providers": providers,
        }),
        runtime_assets,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn desktop_credential_summary_never_contains_values() {
        let view = desktop_credentials(&|name| match name {
            "RETAIN_PADDLE_API_TOKEN" => Some("secret-paddle".into()),
            "RETAIN_MINERU_API_TOKEN" => Some("  ".into()),
            "RETAIN_TRANSLATION_API_KEY" => Some("secret-model".into()),
            _ => None,
        });
        let json = serde_json::to_value(view).unwrap();
        assert_eq!(json["has_paddle_token"], true);
        assert_eq!(json["has_mineru_token"], false);
        assert_eq!(json["has_translation_api_key"], true);
        assert!(!json.to_string().contains("secret-"));
    }

    #[test]
    fn capabilities_defaults_and_ai_service_use_fallbacks_and_never_leak_secrets() {
        let assets = RuntimeAssetsView {
            downloads_enabled: false,
            assets: vec![],
        };

        let empty_view = build_view_with_env(
            None,
            &ProviderLimitsConfig::default(),
            &PaddleRuntimeConfig::from_env(),
            true,
            assets.clone(),
            |_| None,
        );
        assert_eq!(empty_view.edition, "lite");
        assert_eq!(
            empty_view.defaults,
            DefaultsView {
                ocr_provider: "paddle".into(),
                translation_model: "deepseek-flash".into(),
                translation_base_url: "https://api.deepseek.com/v1".into(),
                render_engine: "typst".into(),
            }
        );
        assert_eq!(
            empty_view.ai_service,
            AiServiceCapabilitiesView {
                configured: false,
                has_llm_api_key: false,
                retired: true,
            }
        );

        let populated = build_view_with_env(
            None,
            &ProviderLimitsConfig::default(),
            &PaddleRuntimeConfig::from_env(),
            true,
            assets.clone(),
            |name| match name {
                "RETAIN_PADDLE_API_TOKEN" => Some("secret-paddle-token".into()),
                "RETAIN_MINERU_API_TOKEN" => Some("secret-mineru-token".into()),
                "RETAIN_TRANSLATION_API_KEY" => Some("secret-translation-key".into()),
                "RETAIN_AI_LLM_API_KEY" => Some("secret-ai-llm-key".into()),
                "RUST_API_AI_SERVICE_BASE" => Some("http://127.0.0.1:41100".into()),
                "RETAIN_DEFAULT_OCR_PROVIDER" => Some("mineru".into()),
                "RETAIN_DEFAULT_TRANSLATION_MODEL" => Some("deepseek-chat".into()),
                "RETAIN_DEFAULT_TRANSLATION_BASE_URL" => Some("https://proxy.example/v1".into()),
                "RETAIN_DEFAULT_RENDER_ENGINE" => Some("rpr_fit".into()),
                _ => None,
            },
        );
        let serialized = serde_json::to_value(&populated).unwrap();
        assert_eq!(serialized["edition"], "lite");
        assert_eq!(serialized["defaults"]["ocr_provider"], "mineru");
        assert_eq!(serialized["defaults"]["translation_model"], "deepseek-chat");
        assert_eq!(
            serialized["defaults"]["translation_base_url"],
            "https://proxy.example/v1"
        );
        assert_eq!(serialized["defaults"]["render_engine"], "rpr_fit");
        assert_eq!(serialized["ai_service"]["configured"], false);
        assert_eq!(serialized["ai_service"]["has_llm_api_key"], false);
        assert_eq!(serialized["ai_service"]["retired"], true);
        let raw_json = serialized.to_string();
        for forbidden in [
            "secret-paddle-token",
            "secret-mineru-token",
            "secret-translation-key",
            "secret-ai-llm-key",
        ] {
            assert!(
                !raw_json.contains(forbidden),
                "capabilities JSON must never leak secret {forbidden}"
            );
        }

        let translation_only = ai_service_capabilities(&|name| match name {
            "RETAIN_AI_LLM_API_KEY" => Some("   ".into()),
            "RETAIN_TRANSLATION_API_KEY" => Some("secret-translation-only".into()),
            _ => None,
        });
        assert_eq!(
            translation_only,
            AiServiceCapabilitiesView {
                configured: false,
                has_llm_api_key: false,
                retired: true,
            }
        );

        let ai_only = ai_service_capabilities(&|name| match name {
            "RETAIN_AI_LLM_API_KEY" => Some("secret-ai-only".into()),
            _ => None,
        });
        assert_eq!(
            ai_only,
            AiServiceCapabilitiesView {
                configured: false,
                has_llm_api_key: false,
                retired: true,
            }
        );

        let base_without_key = ai_service_capabilities(&|name| match name {
            "RUST_API_AI_SERVICE_BASE" => Some("http://127.0.0.1:41100".into()),
            _ => None,
        });
        assert_eq!(
            base_without_key,
            AiServiceCapabilitiesView {
                configured: false,
                has_llm_api_key: false,
                retired: true,
            }
        );
    }

    #[test]
    fn probe_command_receives_effective_data_root_and_prepends_pythonpath() {
        let root = std::env::temp_dir().join("retainpdf-custom-data-root");
        let scripts = root.join("scripts");
        let existing_extra = root.join("extra-site-packages");
        let command = probe_command_with_pythonpath("python-custom", &scripts, &root, None);
        let env: BTreeMap<_, _> = command.as_std().get_envs().collect();
        assert_eq!(
            env[OsStr::new("RUST_API_DATA_ROOT")],
            Some(root.as_os_str())
        );
        assert_eq!(
            env[OsStr::new("RETAIN_PDF_RUNTIME_ASSETS_DIR")],
            Some(root.join("runtime-assets").as_os_str())
        );
        assert_eq!(env[OsStr::new("PYTHONPATH")], Some(scripts.as_os_str()));

        let existing = std::env::join_paths([&existing_extra]).unwrap();
        let prepended_cmd = probe_command_with_pythonpath(
            "python-custom",
            &scripts,
            &root,
            Some(existing.as_os_str()),
        );
        let prepended_env: BTreeMap<_, _> = prepended_cmd.as_std().get_envs().collect();
        let paths: Vec<_> =
            std::env::split_paths(prepended_env[OsStr::new("PYTHONPATH")].unwrap()).collect();
        assert_eq!(paths, vec![scripts, existing_extra]);
    }

    #[test]
    fn failed_probe_is_explicit_and_limits_use_effective_configuration() {
        let limits = ProviderLimitsConfig {
            mineru_max_bytes: 1234,
            mineru_max_pages: 23,
            paddle_max_bytes: 5678,
            paddle_max_pages: 45,
        };
        let assets = RuntimeAssetsView {
            downloads_enabled: false,
            assets: vec![],
        };
        let view = build_view(
            None,
            &limits,
            &PaddleRuntimeConfig::from_env(),
            assets.clone(),
        );
        assert_eq!(view.render_engines["rpr_fit"]["available"], false);
        assert_eq!(view.render_engines["rpr_fit"]["code"], "probe_failed");
        assert!(view.render_engines["rpr_fit"]["reason"]
            .as_str()
            .unwrap()
            .contains("Node"));
        assert_eq!(view.ocr["providers"]["paddle"]["max_pages"], 45);
        assert_eq!(view.ocr["providers"]["mineru"]["max_bytes"], 1234);
        assert_eq!(
            view.ocr["providers"]["paddle"]["supports_auto_chunking"],
            true
        );
        assert_eq!(view.ocr["scan_ocr_installed"], false);
        assert_eq!(view.ocr["scan_ocr_reason"], "");
        assert_eq!(view.runtime_assets, assets);
    }

    #[test]
    fn successful_probe_preserves_node_version_and_optional_scan_status() {
        let probe = json!({
            "render_engines": {"rpr_fit": {"available": true, "node_version": "22.8.0"}},
            "scan_ocr_installed": true
        });
        let view = build_view(
            Some(probe),
            &ProviderLimitsConfig::default(),
            &PaddleRuntimeConfig::from_env(),
            RuntimeAssetsView {
                downloads_enabled: false,
                assets: vec![],
            },
        );
        assert_eq!(view.render_engines["rpr_fit"]["node_version"], "22.8.0");
        assert_eq!(view.ocr["scan_ocr_installed"], true);
        assert_eq!(view.ocr["scan_ocr_reason"], "");
    }

    #[test]
    fn successful_probe_passes_through_scan_ocr_diagnostic_reason() {
        let probe = json!({
            "render_engines": {"rpr_fit": {"available": true, "node_version": "22.8.0"}},
            "scan_ocr_installed": false,
            "scan_ocr_reason": "python_abi_mismatch"
        });
        let view = build_view(
            Some(probe),
            &ProviderLimitsConfig::default(),
            &PaddleRuntimeConfig::from_env(),
            RuntimeAssetsView {
                downloads_enabled: false,
                assets: vec![],
            },
        );
        assert_eq!(view.ocr["scan_ocr_installed"], false);
        assert_eq!(view.ocr["scan_ocr_reason"], "python_abi_mismatch");
    }

    #[test]
    fn paddle_auto_chunking_reflects_runtime_without_altering_single_upload_limits() {
        let limits = ProviderLimitsConfig {
            paddle_max_bytes: 4096,
            paddle_max_pages: 8,
            ..ProviderLimitsConfig::default()
        };
        for enabled in [false, true] {
            let runtime = PaddleRuntimeConfig {
                over_999_chunking_enabled: enabled,
                chunk_pages: 20,
                chunk_max_bytes: 8192,
                max_input_images: 999,
                ..PaddleRuntimeConfig::from_env()
            };
            let view = build_view(
                None,
                &limits,
                &runtime,
                RuntimeAssetsView {
                    downloads_enabled: false,
                    assets: vec![],
                },
            );
            assert_eq!(
                view.ocr["providers"]["paddle"],
                json!({
                    "max_pages": 8, "max_bytes": 4096, "supports_auto_chunking": true,
                    "auto_chunking": {
                        "version": 1, "local_upload_only": true, "official_endpoint_only": true,
                        "workflows": ["book", "translate", "ocr"], "supports_page_ranges": true,
                        "bypasses_max_bytes": true, "bypasses_max_pages": enabled,
                        "chunk_pages": 8, "chunk_max_bytes": 4096, "supports_resume": true
                    }
                })
            );
            assert!(view.ocr["providers"]["mineru"]
                .get("auto_chunking")
                .is_none());
        }
        let multi_key_view = build_view_with_resume(
            None,
            &limits,
            &PaddleRuntimeConfig::from_env(),
            false,
            RuntimeAssetsView {
                downloads_enabled: false,
                assets: vec![],
            },
        );
        assert_eq!(
            multi_key_view.ocr["providers"]["paddle"]["auto_chunking"]["supports_resume"],
            false
        );
    }
}
