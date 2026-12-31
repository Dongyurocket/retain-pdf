//! Assets and AI conversation endpoints retired in RetainPDF Lite (replaced by PaperQuay).

use axum::response::Response;

use crate::routes::common::feature_retired_response;

fn retired_assets() -> Response {
    feature_retired_response(
        "assets",
        "Knowledge-base asset endpoints (/api/v1/assets*) have been retired in RetainPDF Lite. Use PaperQuay for excerpts and attachments.",
    )
}

fn retired_conversations() -> Response {
    feature_retired_response(
        "ai_conversations",
        "AI conversation endpoints (/api/v1/ai/conversations*) have been retired in RetainPDF Lite. Use PaperQuay for research Q&A sessions.",
    )
}

pub async fn upload_asset_route() -> Response {
    retired_assets()
}

pub async fn download_asset_route() -> Response {
    retired_assets()
}

pub async fn create_conversation_route() -> Response {
    retired_conversations()
}

pub async fn list_conversations_route() -> Response {
    retired_conversations()
}

pub async fn get_conversation_route() -> Response {
    retired_conversations()
}

pub async fn delete_conversation_route() -> Response {
    retired_conversations()
}

pub async fn patch_conversation_route() -> Response {
    retired_conversations()
}

pub async fn append_message_route() -> Response {
    retired_conversations()
}
