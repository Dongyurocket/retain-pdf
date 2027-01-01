use axum::extract::DefaultBodyLimit;
use axum::middleware;
use axum::routing::{get, post};
use axum::Router;
use tower_http::cors::CorsLayer;
use tower_http::trace::TraceLayer;

use crate::app::idempotency;
use crate::app::AppState;
use crate::auth;
use crate::routes::ai_proxy;
use crate::routes::capabilities;
use crate::routes::collections;
use crate::routes::glossaries;
use crate::routes::health;
use crate::routes::jobs;
use crate::routes::library;
use crate::routes::library_data;
use crate::routes::library_extras;
use crate::routes::providers;
use crate::routes::runtime_assets;
use crate::routes::uploads;

pub fn build_app(state: AppState) -> Router {
    let api_routes = Router::new()
        .route("/api/v1/capabilities", get(capabilities::get_capabilities))
        .route(
            "/api/v1/ocr/jobs",
            post(jobs::create_ocr_job)
                .get(jobs::list_ocr_jobs)
                .layer(DefaultBodyLimit::disable()),
        )
        .route("/api/v1/ocr/jobs/:job_id", get(jobs::get_ocr_job))
        .route(
            "/api/v1/ocr/jobs/:job_id/events",
            get(jobs::get_ocr_job_events),
        )
        .route(
            "/api/v1/ocr/jobs/:job_id/artifacts",
            get(jobs::get_ocr_job_artifacts),
        )
        .route(
            "/api/v1/ocr/jobs/:job_id/artifacts-manifest",
            get(jobs::get_ocr_job_artifacts_manifest),
        )
        .route(
            "/api/v1/ocr/jobs/:job_id/artifacts/:artifact_key",
            get(jobs::download_ocr_artifact_by_key),
        )
        .route(
            "/api/v1/ocr/jobs/:job_id/normalized-document",
            get(jobs::download_ocr_normalized_document),
        )
        .route(
            "/api/v1/ocr/jobs/:job_id/normalization-report",
            get(jobs::download_ocr_normalization_report),
        )
        .route(
            "/api/v1/ocr/jobs/:job_id/cancel",
            post(jobs::cancel_ocr_job),
        )
        .route(
            "/api/v1/uploads",
            post(uploads::upload_pdf).layer(DefaultBodyLimit::disable()),
        )
        .route(
            "/api/v1/glossaries/parse-csv",
            post(glossaries::parse_glossary_csv_route),
        )
        .route(
            "/api/v1/glossaries/parse-xlsx",
            post(glossaries::parse_glossary_xlsx_route),
        )
        .route(
            "/api/v1/glossaries/import",
            post(glossaries::import_glossary_route),
        )
        .route(
            "/api/v1/glossaries",
            post(glossaries::create_glossary_route).get(glossaries::list_glossaries_route),
        )
        .route(
            "/api/v1/glossaries/:glossary_id",
            get(glossaries::get_glossary_route)
                .put(glossaries::update_glossary_route)
                .delete(glossaries::delete_glossary_route),
        )
        .route(
            "/api/v1/glossaries/:glossary_id/export.csv",
            get(glossaries::export_glossary_csv_route),
        )
        .route(
            "/api/v1/categories",
            get(library_data::categories_route).post(library_data::create_category_route),
        )
        .route(
            "/api/v1/categories/:category_id",
            axum::routing::patch(library_data::patch_category_route)
                .delete(library_data::delete_category_route),
        )
        .route(
            "/api/v1/documents/batch",
            post(library_data::batch_documents_route),
        )
        .route(
            "/api/v1/documents/:document_id/favorite",
            axum::routing::patch(library_data::document_favorite_route),
        )
        .route(
            "/api/v1/documents/:document_id/categories",
            axum::routing::put(library_data::document_categories_route),
        )
        .route(
            "/api/v1/documents/:document_id/categories/:category_id",
            post(library_data::add_document_category_route)
                .delete(library_data::remove_document_category_route),
        )
        .route("/api/v1/documents", get(library_data::list_documents_route))
        .route(
            "/api/v1/documents/:document_id",
            get(library_data::get_document_route)
                .patch(library_data::patch_document_route)
                .delete(library_data::delete_document_route),
        )
        .route(
            "/api/v1/documents/:document_id/source.pdf",
            get(library_data::download_document_source_pdf_route),
        )
        .route(
            "/api/v1/documents/:document_id/cover",
            get(library_data::download_document_cover_route),
        )
        .route(
            "/api/v1/documents/:document_id/thumbnail",
            get(library_data::download_document_thumbnail_route),
        )
        .route(
            "/api/v1/documents/:document_id/translate",
            post(library_data::translate_document_route),
        )
        .route(
            "/api/v1/favorites",
            post(library_data::create_favorite_route).get(library_data::list_favorites_route),
        )
        .route(
            "/api/v1/favorites/:favorite_id",
            axum::routing::patch(library_data::patch_favorite_route)
                .delete(library_data::delete_favorite_route),
        )
        .route("/api/v1/search", get(library_data::search_blocks_route))
        .route("/api/v1/ai/ask", post(ai_proxy::ask_proxy))
        .route(
            "/api/v1/assets",
            post(library_extras::upload_asset_route).layer(DefaultBodyLimit::disable()),
        )
        .route(
            "/api/v1/assets/:asset_id",
            get(library_extras::download_asset_route),
        )
        .route(
            "/api/v1/ai/conversations",
            post(library_extras::create_conversation_route)
                .get(library_extras::list_conversations_route),
        )
        .route(
            "/api/v1/ai/conversations/:conversation_id",
            get(library_extras::get_conversation_route)
                .patch(library_extras::patch_conversation_route)
                .delete(library_extras::delete_conversation_route),
        )
        .route(
            "/api/v1/ai/conversations/:conversation_id/messages",
            post(library_extras::append_message_route),
        )
        .route(
            "/api/v1/collections",
            post(collections::create_collection_route).get(collections::list_collections_route),
        )
        .route(
            "/api/v1/collections/:collection_id",
            axum::routing::patch(collections::patch_collection_route)
                .delete(collections::delete_collection_route),
        )
        .route(
            "/api/v1/collections/:collection_id/documents",
            post(collections::add_collection_documents_route),
        )
        .route(
            "/api/v1/collections/:collection_id/documents/:document_id",
            axum::routing::delete(collections::remove_collection_document_route),
        )
        .route("/api/v1/library/books", get(library::list_books))
        .route("/api/v1/library/books/delete", post(library::delete_books))
        .route(
            "/api/v1/library/books/:job_id",
            get(library::get_book).delete(library::delete_book),
        )
        .route(
            "/api/v1/library/books/:job_id/cover",
            get(library::download_book_cover),
        )
        .route(
            "/api/v1/library/books/:job_id/thumbnail",
            get(library::download_book_thumbnail),
        )
        .route("/api/v1/jobs", post(jobs::create_job).get(jobs::list_jobs))
        .route("/api/v1/jobs/:job_id", get(jobs::get_job))
        .route("/api/v1/jobs/:job_id/events", get(jobs::get_job_events))
        .route(
            "/api/v1/jobs/:job_id/reader/regions",
            get(jobs::get_reader_regions),
        )
        .route(
            "/api/v1/jobs/:job_id/reader/metadata",
            get(jobs::get_reader_metadata),
        )
        .route(
            "/api/v1/jobs/:job_id/reader/ai/chat",
            post(jobs::reader_ai_chat),
        )
        .route(
            "/api/v1/jobs/:job_id/diagnostics",
            get(jobs::get_job_diagnostics),
        )
        .route(
            "/api/v1/jobs/:job_id/resume-plan",
            get(jobs::get_resume_plan),
        )
        .route(
            "/api/v1/jobs/:job_id/stage-actions",
            get(jobs::get_stage_actions),
        )
        .route("/api/v1/jobs/:job_id/resume", post(jobs::resume_job))
        .route("/api/v1/jobs/:job_id/retry-stage", post(jobs::retry_stage))
        .route(
            "/api/v1/jobs/:job_id/translation/diagnostics",
            get(jobs::get_translation_diagnostics),
        )
        .route(
            "/api/v1/jobs/:job_id/translation/items",
            get(jobs::list_translation_items),
        )
        .route(
            "/api/v1/jobs/:job_id/translation/items/:item_id",
            get(jobs::get_translation_item),
        )
        .route(
            "/api/v1/jobs/:job_id/translation/items/:item_id/replay",
            post(jobs::replay_translation_item_route),
        )
        .route(
            "/api/v1/jobs/:job_id/artifacts",
            get(jobs::get_job_artifacts),
        )
        .route(
            "/api/v1/jobs/:job_id/artifacts-manifest",
            get(jobs::get_job_artifacts_manifest),
        )
        .route(
            "/api/v1/jobs/:job_id/artifacts/:artifact_key",
            get(jobs::download_artifact_by_key),
        )
        .route("/api/v1/jobs/:job_id/pdf", get(jobs::download_pdf))
        .route(
            "/api/v1/jobs/:job_id/pdf/side-by-side",
            get(jobs::download_side_by_side_pdf),
        )
        .route("/api/v1/jobs/:job_id/cover", get(jobs::download_cover))
        .route(
            "/api/v1/jobs/:job_id/thumbnail",
            get(jobs::download_thumbnail),
        )
        .route(
            "/api/v1/jobs/:job_id/preview/pages/:page",
            get(jobs::download_page_preview),
        )
        .route(
            "/api/v1/jobs/:job_id/normalized-document",
            get(jobs::download_normalized_document),
        )
        .route(
            "/api/v1/jobs/:job_id/normalization-report",
            get(jobs::download_normalization_report),
        )
        .route(
            "/api/v1/jobs/:job_id/markdown",
            get(jobs::download_markdown),
        )
        .route(
            "/api/v1/jobs/:job_id/markdown/document",
            get(jobs::get_markdown_document),
        )
        .route(
            "/api/v1/jobs/:job_id/markdown/images/*path",
            get(jobs::download_markdown_image),
        )
        .route("/api/v1/jobs/:job_id/download", get(jobs::download_bundle))
        .route("/api/v1/jobs/:job_id/cancel", post(jobs::cancel_job))
        .route("/api/v1/jobs/:job_id/rerun", post(jobs::rerun_job))
        .route("/api/v1/providers/ocr", get(providers::list_ocr_providers))
        .route(
            "/api/v1/runtime-assets",
            get(runtime_assets::get_runtime_assets),
        )
        .route(
            "/api/v1/runtime-assets/download",
            post(runtime_assets::download_runtime_assets),
        )
        .route(
            "/api/v1/providers/mineru/validate-token",
            post(providers::validate_mineru_token),
        )
        .route(
            "/api/v1/providers/paddle/validate-token",
            post(providers::validate_paddle_token),
        )
        .route(
            "/api/v1/providers/deepseek/validate-token",
            post(providers::validate_deepseek_token),
        )
        .route(
            "/api/v1/providers/deepseek/balance",
            post(providers::query_deepseek_balance),
        )
        .route_layer(middleware::from_fn_with_state(
            state.clone(),
            idempotency::guard,
        ))
        .route_layer(middleware::from_fn_with_state(
            state.clone(),
            auth::require_api_key,
        ));

    Router::new()
        .route("/health", get(health::health))
        .merge(api_routes)
        .layer(CorsLayer::permissive())
        .layer(TraceLayer::new_for_http())
        .with_state(state)
}

pub fn build_simple_app(state: AppState) -> Router {
    let api_routes = Router::new()
        .route(
            "/api/v1/translate/bundle",
            post(jobs::translate_bundle).layer(DefaultBodyLimit::disable()),
        )
        .route_layer(middleware::from_fn_with_state(
            state.clone(),
            auth::require_api_key,
        ));

    Router::new()
        .route("/health", get(health::health))
        .merge(api_routes)
        .layer(CorsLayer::permissive())
        .layer(TraceLayer::new_for_http())
        .with_state(state)
}

#[cfg(test)]
mod tests {
    use std::collections::HashSet;
    use std::sync::Arc;

    use axum::body::Body;
    use axum::http::{Request, StatusCode};
    use tokio::sync::{Mutex, RwLock, Semaphore};
    use tower::ServiceExt;

    use super::*;
    use crate::config::AppConfig;
    use crate::db::Db;

    #[tokio::test]
    async fn simple_app_health_is_auth_exempt_while_bundle_requires_api_key() {
        let root =
            std::env::temp_dir().join(format!("rust-api-simple-router-{}", fastrand::u64(..)));
        let data_root = root.join("data");
        std::fs::create_dir_all(data_root.join("db")).unwrap();
        let config = Arc::new(AppConfig {
            project_root: root.clone(),
            rust_api_root: root.join("rust_api"),
            data_root: data_root.clone(),
            scripts_dir: root.join("scripts"),
            run_provider_case_script: root.join("scripts/run_provider_case.py"),
            run_provider_ocr_script: root.join("scripts/run_provider_ocr.py"),
            run_normalize_ocr_script: root.join("scripts/run_normalize_ocr.py"),
            run_translate_from_ocr_script: root.join("scripts/run_translate_from_ocr.py"),
            run_translate_only_script: root.join("scripts/run_translate_only.py"),
            run_render_only_script: root.join("scripts/run_render_only.py"),
            run_failure_ai_diagnosis_script: root.join("scripts/diagnose_failure_with_ai.py"),
            uploads_dir: data_root.join("uploads"),
            downloads_dir: data_root.join("downloads"),
            jobs_db_path: data_root.join("db/jobs.db"),
            output_root: data_root.join("jobs"),
            python_bin: "python".into(),
            python_entrypoint_mode: crate::config::PythonWorkerEntrypointMode::Script,
            bind_host: "127.0.0.1".into(),
            port: 41000,
            simple_port: 42000,
            upload_max_bytes: 0,
            upload_max_pages: 0,
            api_keys: HashSet::from(["secret-key".to_string()]),
            max_running_jobs: 1,
            provider_limits: crate::config::ProviderLimitsConfig::default(),
            provider_runtime: crate::config::ProviderRuntimeConfig::default(),
            job_runner: crate::config::JobRunnerConfig::default(),
        });
        let db = Arc::new(Db::new(
            config.jobs_db_path.clone(),
            config.data_root.clone(),
        ));
        db.init().unwrap();
        let state = AppState {
            config,
            db,
            downloads_lock: Arc::new(Mutex::new(())),
            canceled_jobs: Arc::new(RwLock::new(HashSet::new())),
            job_slots: Arc::new(Semaphore::new(1)),
            runtime_id: crate::app::instance_lock::generate_runtime_id(),
        };

        let app = build_simple_app(state);

        let health_resp = app
            .clone()
            .oneshot(
                Request::builder()
                    .uri("/health")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(health_resp.status(), StatusCode::OK);

        let bundle_resp = app
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/v1/translate/bundle")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(bundle_resp.status(), StatusCode::UNAUTHORIZED);

        let _ = std::fs::remove_dir_all(&root);
    }
}
