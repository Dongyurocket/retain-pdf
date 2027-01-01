use axum::extract::State;
use axum::Json;
use serde::Serialize;

use crate::app::instance_lock::{compute_instance_id, BACKEND_EDITION};
use crate::models::api::ApiResponse;
use crate::models::domain::{now_iso, JobStatusKind};
use crate::ocr_provider::supported_provider_keys;
use crate::routes::common::{build_health_route_deps, HealthRouteDeps};
use crate::AppState;

#[derive(Serialize)]
pub struct HealthView {
    pub status: &'static str,
    pub db: &'static str,
    pub queue_depth: i64,
    pub running_jobs: i64,
    pub counts_valid: bool,
    pub provider_backends: Vec<String>,
    pub time: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub edition: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub instance_id: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub data_root_id: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub runtime_id: Option<String>,
}

fn build_health_view(deps: HealthRouteDeps<'_>) -> HealthView {
    let db_ok = deps.db.ping().is_ok();
    let queued_result = deps.db.count_jobs_with_status(&JobStatusKind::Queued);
    let running_result = deps.db.count_jobs_with_status(&JobStatusKind::Running);
    let counts_valid = db_ok && queued_result.is_ok() && running_result.is_ok();
    let queued = queued_result.unwrap_or(0);
    let running = running_result.unwrap_or(0);
    let (instance_id, data_root_id) = compute_instance_id(deps.data_root);
    let runtime_id = {
        let trimmed = deps.runtime_id.trim();
        (!trimmed.is_empty()).then(|| trimmed.to_string())
    };
    HealthView {
        status: if counts_valid { "up" } else { "degraded" },
        db: if counts_valid { "ok" } else { "error" },
        queue_depth: queued,
        running_jobs: running,
        counts_valid,
        provider_backends: supported_provider_keys(),
        time: now_iso(),
        edition: Some(BACKEND_EDITION.to_string()),
        instance_id: Some(instance_id),
        data_root_id: Some(data_root_id),
        runtime_id,
    }
}

pub async fn health(State(state): State<AppState>) -> Json<ApiResponse<HealthView>> {
    Json(ApiResponse::ok(build_health_view(build_health_route_deps(
        &state,
    ))))
}

#[cfg(test)]
mod tests {
    use std::fs;

    use super::*;
    use crate::app::instance_lock::{compute_instance_id, generate_runtime_id};
    use crate::db::Db;

    #[test]
    fn build_health_view_includes_lite_edition_counts_valid_and_runtime_id() {
        let root = std::env::temp_dir().join(format!(
            "rust-api-health-unit-{}-{}",
            std::process::id(),
            fastrand::u64(..)
        ));
        let data_root = root.join("data");
        fs::create_dir_all(&data_root).expect("create data root");
        let db = Db::new(data_root.join("db").join("jobs.db"), data_root.clone());
        db.init().expect("init db");

        let (expected_instance_id, expected_data_root_id) = compute_instance_id(&data_root);
        let runtime_id = generate_runtime_id();
        let view = build_health_view(HealthRouteDeps {
            db: &db,
            data_root: &data_root,
            runtime_id: &runtime_id,
        });

        assert_eq!(view.status, "up");
        assert_eq!(view.db, "ok");
        assert!(view.counts_valid);
        assert_eq!(view.queue_depth, 0);
        assert_eq!(view.running_jobs, 0);
        assert_eq!(view.edition.as_deref(), Some("lite"));
        assert_eq!(
            view.instance_id.as_deref(),
            Some(expected_instance_id.as_str())
        );
        assert_eq!(
            view.data_root_id.as_deref(),
            Some(expected_data_root_id.as_str())
        );
        assert_eq!(view.runtime_id.as_deref(), Some(runtime_id.as_str()));

        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn build_health_view_marks_counts_invalid_and_degraded_when_db_queries_fail() {
        let root = std::env::temp_dir().join(format!(
            "rust-api-health-db-error-{}-{}",
            std::process::id(),
            fastrand::u64(..)
        ));
        let data_root = root.join("data");
        // Point db_path to an existing directory so SQLite open/query fails deterministically.
        let broken_db_path = data_root.join("db").join("jobs.db");
        fs::create_dir_all(&broken_db_path).expect("create blocking directory at db path");
        let db = Db::new(broken_db_path, data_root.clone());

        let runtime_id = generate_runtime_id();
        let view = build_health_view(HealthRouteDeps {
            db: &db,
            data_root: &data_root,
            runtime_id: &runtime_id,
        });

        assert_eq!(view.status, "degraded");
        assert_eq!(view.db, "error");
        assert!(!view.counts_valid);
        assert_eq!(view.queue_depth, 0);
        assert_eq!(view.running_jobs, 0);
        assert_eq!(view.runtime_id.as_deref(), Some(runtime_id.as_str()));

        let _ = fs::remove_dir_all(&root);
    }
}
