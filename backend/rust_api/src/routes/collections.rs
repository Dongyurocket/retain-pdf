//! Collections endpoints retired in RetainPDF Lite (replaced by PaperQuay).

use axum::response::Response;

use crate::routes::common::feature_retired_response;

fn retired_collections() -> Response {
    feature_retired_response(
        "collections",
        "Collections endpoints (/api/v1/collections*) have been retired in RetainPDF Lite. Use PaperQuay categories/collections instead.",
    )
}

pub async fn create_collection_route() -> Response {
    retired_collections()
}

pub async fn list_collections_route() -> Response {
    retired_collections()
}

pub async fn patch_collection_route() -> Response {
    retired_collections()
}

pub async fn delete_collection_route() -> Response {
    retired_collections()
}

pub async fn add_collection_documents_route() -> Response {
    retired_collections()
}

pub async fn remove_collection_document_route() -> Response {
    retired_collections()
}
