//! Built-in AI Q&A proxy retired in RetainPDF Lite (replaced by PaperQuay).

use axum::response::Response;

use crate::routes::common::feature_retired_response;

pub async fn ask_proxy() -> Response {
    feature_retired_response(
        "ai_ask",
        "Built-in knowledge-base AI Q&A (/api/v1/ai/ask) has been retired in RetainPDF Lite. Use PaperQuay for cross-paper search and research Q&A.",
    )
}
