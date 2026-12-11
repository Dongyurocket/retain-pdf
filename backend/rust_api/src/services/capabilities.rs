//! Bounded, offline capability discovery using the worker's own runtime resolver.
use std::collections::BTreeMap;
use std::path::Path;
use std::time::Duration;

use serde::Serialize;
use serde_json::{json, Value};
use tokio::process::Command;

use crate::config::ProviderLimitsConfig;
use crate::ocr_provider::provider_public_definitions;
use crate::runtime_assets::{runtime_assets_status, RuntimeAssetsView};

#[derive(Debug, Serialize)]
pub struct CapabilitiesView {
    pub supports_desktop_credential_ref: bool,
    pub desktop_credentials: DesktopCredentialsView,
    pub render_engines: Value,
    pub ocr: Value,
    pub runtime_assets: RuntimeAssetsView,
}

#[derive(Debug, Serialize)]
pub struct DesktopCredentialsView {
    pub has_paddle_token: bool,
    pub has_mineru_token: bool,
    pub has_translation_api_key: bool,
    pub ocr_env_refs: BTreeMap<&'static str, &'static str>,
    pub translation_env_ref: &'static str,
}

fn desktop_credentials(env: impl Fn(&str) -> Option<String>) -> DesktopCredentialsView {
    let has = |name| env(name).is_some_and(|value| !value.trim().is_empty());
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

pub async fn capabilities(
    python_bin: &str,
    scripts_dir: &Path,
    data_root: &Path,
    project_root: &Path,
    limits: &ProviderLimitsConfig,
) -> CapabilitiesView {
    let mut command = probe_command(python_bin, scripts_dir, data_root);
    let probe = match tokio::time::timeout(Duration::from_secs(6), command.output()).await {
        Ok(Ok(output)) if output.status.success() => serde_json::from_slice(&output.stdout).ok(),
        _ => None,
    };
    build_view(
        probe,
        limits,
        runtime_assets_status(data_root, Some(project_root)),
    )
}

fn probe_command(python_bin: &str, scripts_dir: &Path, data_root: &Path) -> Command {
    // Run the exact resolver used by rendering, with no shell. kill_on_drop also
    // terminates it on timeout or when the requesting task is cancelled.
    let mut command = Command::new(python_bin);
    command
        .args(["-m", "services.rendering.output.runtime_capabilities"])
        .env("PYTHONPATH", scripts_dir)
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

fn build_view(
    probe: Option<Value>,
    limits: &ProviderLimitsConfig,
    runtime_assets: RuntimeAssetsView,
) -> CapabilitiesView {
    let probe = probe.unwrap_or_else(|| json!({}));
    let mut providers = BTreeMap::new();
    for definition in provider_public_definitions() {
        let (max_bytes, max_pages, chunking) = match definition.key.as_str() {
            "mineru" => (limits.mineru_max_bytes, limits.mineru_max_pages, false),
            "paddle" => (limits.paddle_max_bytes, limits.paddle_max_pages, true),
            _ => (0, 0, false),
        };
        providers.insert(
            definition.key,
            json!({
                "max_bytes": max_bytes, "max_pages": max_pages,
                "supports_auto_chunking": chunking,
            }),
        );
    }
    CapabilitiesView {
        supports_desktop_credential_ref: true,
        desktop_credentials: desktop_credentials(|name| std::env::var(name).ok()),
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
        let view = desktop_credentials(|name| match name {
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
    fn probe_command_receives_effective_data_root_and_cache_directory() {
        use std::ffi::OsStr;
        let root = std::env::temp_dir().join("retainpdf-custom-data-root");
        let scripts = root.join("scripts");
        let command = probe_command("python-custom", &scripts, &root);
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
        let view = build_view(None, &limits, assets.clone());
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
            RuntimeAssetsView {
                downloads_enabled: false,
                assets: vec![],
            },
        );
        assert_eq!(view.ocr["scan_ocr_installed"], false);
        assert_eq!(view.ocr["scan_ocr_reason"], "python_abi_mismatch");
    }
}
