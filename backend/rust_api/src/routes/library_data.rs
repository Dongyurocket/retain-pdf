//! 图书馆数据层的最小 API:documents / favorites / 全文检索。
//! 前端图书馆改版前,现有 /api/v1/library/books 投影接口保持不动。
//!
//! All handlers go through library_api (PR2–PR4).

use axum::extract::Query;
use axum::extract::{Path as AxumPath, State};
use axum::http::HeaderMap;
use axum::response::Response;
use axum::Json;

use crate::error::AppError;
use crate::models::api::{
    ApiResponse, DocumentDeleteResultView, DocumentListView, DocumentRecord, JobSubmissionView,
    LibraryDeleteQuery, ListDocumentsQuery, PatchDocumentInput,
};
use crate::models::request::CreateJobInput;
use crate::routes::common::{
    build_library_route_deps, feature_retired_response, ok_json, request_base_url,
};
use crate::routes::job_helpers::stream_file;
use crate::services::library_api::{
    delete_document_view, document_cover_download, document_source_pdf_download,
    document_thumbnail_download, get_document_view, list_documents_view, patch_document_view,
    translate_document_view,
};
use crate::AppState;

// --- documents ---

pub async fn list_documents_route(
    State(state): State<AppState>,
    headers: HeaderMap,
    Query(query): Query<ListDocumentsQuery>,
) -> Result<Json<ApiResponse<DocumentListView>>, AppError> {
    let deps = build_library_route_deps(&state);
    let base_url = request_base_url(&headers, deps.default_port);
    Ok(ok_json(list_documents_view(
        &deps.library,
        &query,
        &base_url,
    )?))
}

pub async fn get_document_route(
    State(state): State<AppState>,
    headers: HeaderMap,
    AxumPath(document_id): AxumPath<String>,
) -> Result<Json<ApiResponse<DocumentRecord>>, AppError> {
    let deps = build_library_route_deps(&state);
    let base_url = request_base_url(&headers, deps.default_port);
    Ok(ok_json(get_document_view(
        &deps.library,
        &document_id,
        &base_url,
    )?))
}

/// GET /api/v1/documents/:id/source.pdf — 无翻译 job 也能读源文件。
pub async fn download_document_source_pdf_route(
    State(state): State<AppState>,
    headers: HeaderMap,
    AxumPath(document_id): AxumPath<String>,
) -> Result<Response, AppError> {
    let deps = build_library_route_deps(&state);
    let file = document_source_pdf_download(&deps.library, &document_id)?;
    stream_file(
        file.path,
        file.content_type,
        file.download_name,
        Some(&headers),
    )
    .await
}

/// GET /api/v1/documents/:id/cover
pub async fn download_document_cover_route(
    State(state): State<AppState>,
    headers: HeaderMap,
    AxumPath(document_id): AxumPath<String>,
) -> Result<Response, AppError> {
    let deps = build_library_route_deps(&state);
    let file = document_cover_download(&deps.library, &document_id).await?;
    stream_file(
        file.path,
        file.content_type,
        file.download_name,
        Some(&headers),
    )
    .await
}

/// GET /api/v1/documents/:id/thumbnail
pub async fn download_document_thumbnail_route(
    State(state): State<AppState>,
    headers: HeaderMap,
    AxumPath(document_id): AxumPath<String>,
) -> Result<Response, AppError> {
    let deps = build_library_route_deps(&state);
    let file = document_thumbnail_download(&deps.library, &document_id).await?;
    stream_file(
        file.path,
        file.content_type,
        file.download_name,
        Some(&headers),
    )
    .await
}

pub async fn patch_document_route(
    State(state): State<AppState>,
    headers: HeaderMap,
    AxumPath(document_id): AxumPath<String>,
    Json(payload): Json<PatchDocumentInput>,
) -> Result<Json<ApiResponse<DocumentRecord>>, AppError> {
    let deps = build_library_route_deps(&state);
    let base_url = request_base_url(&headers, deps.default_port);
    Ok(ok_json(patch_document_view(
        &deps.library,
        &document_id,
        &payload,
        &base_url,
    )?))
}

/// DELETE /api/v1/documents/:id —— 彻底删除文档(行 + jobs + uploads + 文件)。
/// 运行中 job 需 ?force=true；Lite 下自动清理残余 favorites 行。
pub async fn delete_document_route(
    State(state): State<AppState>,
    AxumPath(document_id): AxumPath<String>,
    Query(query): Query<LibraryDeleteQuery>,
) -> Result<Json<ApiResponse<DocumentDeleteResultView>>, AppError> {
    let deps = build_library_route_deps(&state);
    Ok(ok_json(
        delete_document_view(&deps.library, &deps.jobs, &document_id, query.force).await?,
    ))
}

// --- translate ---

/// POST /api/v1/documents/:id/translate
/// 复用馆藏文档已存的源 PDF 发起 book 翻译流水线，完成后 lifecycle 会回填 active_job_id。
pub async fn translate_document_route(
    State(state): State<AppState>,
    headers: HeaderMap,
    AxumPath(document_id): AxumPath<String>,
    Json(request): Json<CreateJobInput>,
) -> Result<Json<ApiResponse<JobSubmissionView>>, AppError> {
    let deps = build_library_route_deps(&state);
    let base_url = request_base_url(&headers, deps.default_port);
    Ok(ok_json(translate_document_view(
        &deps.library,
        &deps.jobs,
        &document_id,
        request,
        &base_url,
    )?))
}

// --- favorites (retired in RetainPDF Lite) ---

fn retired_favorites() -> Response {
    feature_retired_response(
        "favorites",
        "Favorites endpoints (/api/v1/favorites*) have been retired in RetainPDF Lite. Use PaperQuay notes and annotations instead.",
    )
}

pub async fn create_favorite_route() -> Response {
    retired_favorites()
}

pub async fn list_favorites_route() -> Response {
    retired_favorites()
}

pub async fn patch_favorite_route() -> Response {
    retired_favorites()
}

pub async fn delete_favorite_route() -> Response {
    retired_favorites()
}

// --- search (retired in RetainPDF Lite) ---

pub async fn search_blocks_route() -> Response {
    feature_retired_response(
        "library_search",
        "Full-text library search (/api/v1/search) has been retired in RetainPDF Lite. Use PaperQuay for cross-paper search.",
    )
}

// Lite workspace organization.
pub async fn categories_route(
    State(state): State<AppState>,
) -> Result<Json<ApiResponse<CategoryListView>>, AppError> {
    let deps = build_library_route_deps(&state);
    Ok(ok_json(categories_view(&deps.library)?))
}
pub async fn create_category_route(
    State(state): State<AppState>,
    Json(input): Json<CreateCategoryInput>,
) -> Result<Json<ApiResponse<CategoryRecord>>, AppError> {
    let deps = build_library_route_deps(&state);
    Ok(ok_json(create_category_view(&deps.library, &input)?))
}
pub async fn patch_category_route(
    State(state): State<AppState>,
    AxumPath(id): AxumPath<String>,
    Json(input): Json<PatchCategoryInput>,
) -> Result<Json<ApiResponse<CategoryRecord>>, AppError> {
    let deps = build_library_route_deps(&state);
    Ok(ok_json(patch_category_view(&deps.library, &id, &input)?))
}
pub async fn delete_category_route(
    State(state): State<AppState>,
    AxumPath(id): AxumPath<String>,
) -> Result<Json<ApiResponse<CategoryDeleteView>>, AppError> {
    let deps = build_library_route_deps(&state);
    Ok(ok_json(delete_category_view(&deps.library, &id)?))
}
pub async fn batch_documents_route(
    State(state): State<AppState>,
    Json(input): Json<DocumentBatchInput>,
) -> Result<Json<ApiResponse<DocumentBatchView>>, AppError> {
    let deps = build_library_route_deps(&state);
    Ok(ok_json(batch_documents_view(&deps.library, &input)?))
}
pub async fn document_favorite_route(
    State(state): State<AppState>,
    headers: HeaderMap,
    AxumPath(id): AxumPath<String>,
    Json(input): Json<DocumentFavoriteInput>,
) -> Result<Json<ApiResponse<DocumentRecord>>, AppError> {
    let deps = build_library_route_deps(&state);
    let base = request_base_url(&headers, deps.default_port);
    Ok(ok_json(document_favorite_view(
        &deps.library,
        &id,
        &input,
        &base,
    )?))
}
pub async fn document_categories_route(
    State(state): State<AppState>,
    headers: HeaderMap,
    AxumPath(id): AxumPath<String>,
    Json(input): Json<DocumentCategoriesInput>,
) -> Result<Json<ApiResponse<DocumentRecord>>, AppError> {
    let deps = build_library_route_deps(&state);
    let base = request_base_url(&headers, deps.default_port);
    Ok(ok_json(document_categories_view(
        &deps.library,
        &id,
        &input,
        &base,
    )?))
}
pub async fn add_document_category_route(
    State(state): State<AppState>,
    headers: HeaderMap,
    AxumPath((id, category)): AxumPath<(String, String)>,
) -> Result<Json<ApiResponse<DocumentRecord>>, AppError> {
    let deps = build_library_route_deps(&state);
    let base = request_base_url(&headers, deps.default_port);
    Ok(ok_json(document_category_view(
        &deps.library,
        &id,
        &category,
        true,
        &base,
    )?))
}
pub async fn remove_document_category_route(
    State(state): State<AppState>,
    headers: HeaderMap,
    AxumPath((id, category)): AxumPath<(String, String)>,
) -> Result<Json<ApiResponse<DocumentRecord>>, AppError> {
    let deps = build_library_route_deps(&state);
    let base = request_base_url(&headers, deps.default_port);
    Ok(ok_json(document_category_view(
        &deps.library,
        &id,
        &category,
        false,
        &base,
    )?))
}
use crate::models::api::{
    CategoryDeleteView, CategoryListView, CategoryRecord, CreateCategoryInput, DocumentBatchInput,
    DocumentBatchView, DocumentCategoriesInput, DocumentFavoriteInput, PatchCategoryInput,
};
use crate::services::library_api::{
    batch_documents_view, categories_view, create_category_view, delete_category_view,
    document_categories_view, document_category_view, document_favorite_view, patch_category_view,
};
