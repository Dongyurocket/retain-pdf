use std::collections::HashSet;
use std::path::Path;

use axum::http::{header, HeaderMap, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::Json;
use serde_json::json;

use crate::app::{build_jobs_facade_from_state, AppState};
use crate::config::{DeepSeekRuntimeConfig, MineruRuntimeConfig, PaddleRuntimeConfig};
use crate::db::Db;
use crate::models::api::ApiResponse;
use crate::services::jobs::JobsFacade;
use crate::services::library::LibraryDeps;

pub fn ok_json<T>(value: T) -> Json<ApiResponse<T>> {
    Json(ApiResponse::ok(value))
}

/// Structured HTTP 410 Gone response for knowledge-base / Q&A endpoints retired
/// in RetainPDF Lite in favor of PaperQuay.
///
/// Preserves existing top-level fields (`code`, `message`, `data`) while
/// adding the standard `error` envelope so MCP and frontend `http.ts` can
/// identify `feature_retired` uniformly.
pub fn feature_retired_response(feature: &'static str, message: &'static str) -> Response {
    (
        StatusCode::GONE,
        Json(json!({
            "code": "feature_retired",
            "message": message,
            "data": {
                "feature": feature,
                "replacement": "PaperQuay",
            },
            "error": {
                "code": "feature_retired",
                "details": {
                    "feature": feature,
                    "replacement": "PaperQuay",
                }
            }
        })),
    )
        .into_response()
}

pub struct JobsRouteDeps<'a> {
    pub jobs: JobsFacade<'a>,
    pub default_port: u16,
    pub simple_port: u16,
    pub uploads_dir: &'a Path,
    pub upload_max_bytes: u64,
}

pub fn build_jobs_route_deps(state: &AppState) -> JobsRouteDeps<'_> {
    JobsRouteDeps {
        jobs: build_jobs_facade_from_state(state),
        default_port: state.config.port,
        simple_port: state.config.simple_port,
        uploads_dir: &state.config.uploads_dir,
        upload_max_bytes: state.config.upload_max_bytes,
    }
}

pub fn jobs_facade(deps: JobsRouteDeps<'_>) -> JobsFacade<'_> {
    deps.jobs
}

pub fn request_base_url(headers: &HeaderMap, default_port: u16) -> String {
    let scheme = forwarded_header(headers, "x-forwarded-proto")
        .or_else(|| forwarded_header(headers, "x-scheme"))
        .unwrap_or_else(|| "http".to_string());
    let host = forwarded_header(headers, "x-forwarded-host")
        .or_else(|| forwarded_header(headers, header::HOST.as_str()))
        .unwrap_or_else(|| format!("127.0.0.1:{default_port}"));
    let forwarded_port =
        forwarded_header(headers, "x-forwarded-port").filter(|value| !value.is_empty());
    let (hostname, host_port) = split_host_port(&host);
    let candidate_port = host_port.or(forwarded_port);
    let normalized_host = match candidate_port {
        Some(port) if should_omit_port_for_scheme(&scheme, &port) => hostname,
        Some(port) => format!("{hostname}:{port}"),
        None => hostname,
    };
    let prefix = forwarded_prefix(headers);
    format!("{scheme}://{normalized_host}{prefix}")
}

/// Resolves a full-API-reachable base URL for endpoints served on the simple
/// submission port (`simple_port`), rewriting direct `simple_port` Host headers
/// to `full_api_port` while preserving reverse-proxy hosts and prefixes.
pub fn full_api_base_url(headers: &HeaderMap, full_api_port: u16, simple_port: u16) -> String {
    if let Ok(explicit) = std::env::var("RUST_API_PUBLIC_BASE_URL") {
        let trimmed = explicit.trim().trim_end_matches('/');
        if !trimmed.is_empty() {
            return trimmed.to_string();
        }
    }
    let has_proxy_host = forwarded_header(headers, "x-forwarded-host").is_some();
    if has_proxy_host {
        return request_base_url(headers, full_api_port);
    }
    let scheme = forwarded_header(headers, "x-forwarded-proto")
        .or_else(|| forwarded_header(headers, "x-scheme"))
        .unwrap_or_else(|| "http".to_string());
    let host = forwarded_header(headers, header::HOST.as_str())
        .unwrap_or_else(|| format!("127.0.0.1:{full_api_port}"));
    let (hostname, host_port) = split_host_port(&host);
    let simple_port_str = simple_port.to_string();
    let effective_port = match host_port {
        Some(ref port) if simple_port != full_api_port && port == &simple_port_str => {
            Some(full_api_port.to_string())
        }
        other => other.or_else(|| {
            forwarded_header(headers, "x-forwarded-port").filter(|value| !value.is_empty())
        }),
    };
    let normalized_host = match effective_port {
        Some(port) if should_omit_port_for_scheme(&scheme, &port) => hostname,
        Some(port) => format!("{hostname}:{port}"),
        None => hostname,
    };
    let prefix = forwarded_prefix(headers);
    format!("{scheme}://{normalized_host}{prefix}")
}

fn forwarded_prefix(headers: &HeaderMap) -> String {
    let Some(raw) = forwarded_header(headers, "x-forwarded-prefix") else {
        return String::new();
    };
    let trimmed = raw.trim().trim_end_matches('/');
    if trimmed.is_empty() {
        return String::new();
    }
    if trimmed.starts_with('/') {
        trimmed.to_string()
    } else {
        format!("/{trimmed}")
    }
}

fn forwarded_header(headers: &HeaderMap, name: &str) -> Option<String> {
    headers
        .get(name)
        .and_then(|v| v.to_str().ok())
        .map(|v| v.split(',').next().unwrap_or(v).trim().to_string())
        .filter(|v| !v.is_empty())
}

fn split_host_port(host: &str) -> (String, Option<String>) {
    let trimmed = host.trim();
    if trimmed.is_empty() {
        return (String::new(), None);
    }
    if trimmed.starts_with('[') {
        return (trimmed.to_string(), None);
    }
    if let Some((name, port)) = trimmed.rsplit_once(':') {
        if !name.is_empty() && !port.is_empty() && port.chars().all(|ch| ch.is_ascii_digit()) {
            return (name.to_string(), Some(port.to_string()));
        }
    }
    (trimmed.to_string(), None)
}

fn should_omit_port_for_scheme(scheme: &str, port: &str) -> bool {
    match scheme {
        "https" => port == "443",
        "http" => port == "80",
        _ => false,
    }
}

pub struct UploadRouteDeps<'a> {
    pub db: &'a Db,
    pub uploads_dir: &'a Path,
    pub upload_max_bytes: u64,
    pub upload_max_pages: u32,
    pub python_bin: &'a str,
}

pub fn build_upload_route_deps(state: &AppState) -> UploadRouteDeps<'_> {
    UploadRouteDeps {
        db: state.db.as_ref(),
        uploads_dir: &state.config.uploads_dir,
        upload_max_bytes: state.config.upload_max_bytes,
        upload_max_pages: state.config.upload_max_pages,
        python_bin: &state.config.python_bin,
    }
}

pub struct GlossaryRouteDeps<'a> {
    pub db: &'a Db,
}

pub fn build_glossary_route_deps(state: &AppState) -> GlossaryRouteDeps<'_> {
    GlossaryRouteDeps {
        db: state.db.as_ref(),
    }
}

pub struct RuntimeAssetsRouteDeps<'a> {
    pub data_root: &'a Path,
    pub project_root: &'a Path,
}

pub struct CapabilitiesRouteDeps<'a> {
    pub python_bin: &'a str,
    pub scripts_dir: &'a Path,
    pub data_root: &'a Path,
    pub project_root: &'a Path,
    pub limits: &'a crate::config::ProviderLimitsConfig,
    pub paddle_runtime: &'a PaddleRuntimeConfig,
    pub supports_chunk_resume: bool,
}

pub fn build_capabilities_route_deps(state: &AppState) -> CapabilitiesRouteDeps<'_> {
    CapabilitiesRouteDeps {
        python_bin: &state.config.python_bin,
        scripts_dir: &state.config.scripts_dir,
        data_root: &state.config.data_root,
        project_root: &state.config.project_root,
        limits: &state.config.provider_limits,
        paddle_runtime: &state.config.provider_runtime.paddle,
        supports_chunk_resume: state.config.api_keys.len() <= 1,
    }
}

pub fn build_runtime_assets_route_deps(state: &AppState) -> RuntimeAssetsRouteDeps<'_> {
    RuntimeAssetsRouteDeps {
        data_root: &state.config.data_root,
        project_root: &state.config.project_root,
    }
}

pub struct LibraryRouteDeps<'a> {
    pub library: LibraryDeps<'a>,
    /// Jobs creation path for document translate-from-library (and future library→job flows).
    pub jobs: JobsFacade<'a>,
    pub default_port: u16,
}

pub fn build_library_route_deps(state: &AppState) -> LibraryRouteDeps<'_> {
    LibraryRouteDeps {
        library: LibraryDeps {
            db: state.db.as_ref(),
            data_root: &state.config.data_root,
            output_root: &state.config.output_root,
            downloads_dir: &state.config.downloads_dir,
            scripts_dir: &state.config.scripts_dir,
            python_bin: &state.config.python_bin,
        },
        jobs: build_jobs_facade_from_state(state),
        default_port: state.config.port,
    }
}

pub struct HealthRouteDeps<'a> {
    pub db: &'a Db,
    pub data_root: &'a Path,
    pub runtime_id: &'a str,
}

pub fn build_health_route_deps(state: &AppState) -> HealthRouteDeps<'_> {
    HealthRouteDeps {
        db: state.db.as_ref(),
        data_root: &state.config.data_root,
        runtime_id: &state.runtime_id,
    }
}

pub struct AuthRouteDeps<'a> {
    pub api_keys: &'a HashSet<String>,
}

pub fn build_auth_route_deps(state: &AppState) -> AuthRouteDeps<'_> {
    AuthRouteDeps {
        api_keys: &state.config.api_keys,
    }
}

pub struct ProviderRouteDeps {
    pub mineru_runtime: MineruRuntimeConfig,
    pub paddle_runtime: PaddleRuntimeConfig,
    pub deepseek_runtime: DeepSeekRuntimeConfig,
}

pub fn build_provider_route_deps(state: &AppState) -> ProviderRouteDeps {
    ProviderRouteDeps {
        mineru_runtime: state.config.provider_runtime.mineru.clone(),
        paddle_runtime: state.config.provider_runtime.paddle.clone(),
        deepseek_runtime: state.config.provider_runtime.deepseek.clone(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::http::HeaderValue;

    #[test]
    fn request_base_url_prefers_forwarded_headers() {
        let mut headers = HeaderMap::new();
        headers.insert("x-forwarded-proto", HeaderValue::from_static("https"));
        headers.insert("x-forwarded-host", HeaderValue::from_static("example.com"));
        headers.insert("x-forwarded-port", HeaderValue::from_static("8443"));

        let base_url = request_base_url(&headers, 41000);
        assert_eq!(base_url, "https://example.com:8443");
    }

    #[test]
    fn request_base_url_prefers_port_embedded_in_forwarded_host() {
        let mut headers = HeaderMap::new();
        headers.insert("x-forwarded-proto", HeaderValue::from_static("http"));
        headers.insert("x-forwarded-host", HeaderValue::from_static("qzlab:40001"));
        headers.insert("x-forwarded-port", HeaderValue::from_static("80"));

        let base_url = request_base_url(&headers, 41000);
        assert_eq!(base_url, "http://qzlab:40001");
    }

    #[test]
    fn request_base_url_omits_default_https_port() {
        let mut headers = HeaderMap::new();
        headers.insert("x-forwarded-proto", HeaderValue::from_static("https"));
        headers.insert("x-forwarded-host", HeaderValue::from_static("example.com"));
        headers.insert("x-forwarded-port", HeaderValue::from_static("443"));

        let base_url = request_base_url(&headers, 41000);
        assert_eq!(base_url, "https://example.com");
    }

    #[test]
    fn request_base_url_omits_default_http_port() {
        let mut headers = HeaderMap::new();
        headers.insert("x-forwarded-proto", HeaderValue::from_static("http"));
        headers.insert("x-forwarded-host", HeaderValue::from_static("example.com"));
        headers.insert("x-forwarded-port", HeaderValue::from_static("80"));

        let base_url = request_base_url(&headers, 41000);
        assert_eq!(base_url, "http://example.com");
    }

    #[test]
    fn request_base_url_omits_default_port_embedded_in_forwarded_host() {
        let mut headers = HeaderMap::new();
        headers.insert("x-forwarded-proto", HeaderValue::from_static("https"));
        headers.insert(
            "x-forwarded-host",
            HeaderValue::from_static("example.com:443"),
        );

        let base_url = request_base_url(&headers, 41000);
        assert_eq!(base_url, "https://example.com");
    }

    #[test]
    fn request_base_url_keeps_non_default_https_port() {
        let mut headers = HeaderMap::new();
        headers.insert("x-forwarded-proto", HeaderValue::from_static("https"));
        headers.insert("x-forwarded-host", HeaderValue::from_static("example.com"));
        headers.insert("x-forwarded-port", HeaderValue::from_static("80"));

        let base_url = request_base_url(&headers, 41000);
        assert_eq!(base_url, "https://example.com:80");
    }

    #[test]
    fn request_base_url_keeps_non_default_http_port() {
        let mut headers = HeaderMap::new();
        headers.insert("x-forwarded-proto", HeaderValue::from_static("http"));
        headers.insert("x-forwarded-host", HeaderValue::from_static("example.com"));
        headers.insert("x-forwarded-port", HeaderValue::from_static("443"));

        let base_url = request_base_url(&headers, 41000);
        assert_eq!(base_url, "http://example.com:443");
    }

    #[tokio::test]
    async fn feature_retired_response_preserves_top_level_and_includes_error_envelope() {
        let resp = feature_retired_response("ai_ask", "AI Q&A retired");
        assert_eq!(resp.status(), StatusCode::GONE);
        let bytes = axum::body::to_bytes(resp.into_body(), 64 * 1024)
            .await
            .expect("read body");
        let payload: serde_json::Value = serde_json::from_slice(&bytes).expect("json");
        assert_eq!(payload["code"], "feature_retired");
        assert_eq!(payload["message"], "AI Q&A retired");
        assert_eq!(payload["data"]["feature"], "ai_ask");
        assert_eq!(payload["data"]["replacement"], "PaperQuay");
        assert_eq!(payload["error"]["code"], "feature_retired");
        assert_eq!(payload["error"]["details"]["feature"], "ai_ask");
        assert_eq!(payload["error"]["details"]["replacement"], "PaperQuay");
    }
}
