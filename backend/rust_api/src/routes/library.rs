//! Legacy library books endpoints retired in RetainPDF Lite (replaced by PaperQuay).

use axum::response::Response;

use crate::routes::common::feature_retired_response;

fn retired_library_books() -> Response {
    feature_retired_response(
        "library_books",
        "Library books endpoints (/api/v1/library/books*) have been retired in RetainPDF Lite. Use /api/v1/jobs for translation jobs and PaperQuay for library management.",
    )
}

pub async fn list_books() -> Response {
    retired_library_books()
}

pub async fn get_book() -> Response {
    retired_library_books()
}

pub async fn delete_book() -> Response {
    retired_library_books()
}

pub async fn delete_books() -> Response {
    retired_library_books()
}

pub async fn download_book_cover() -> Response {
    retired_library_books()
}

pub async fn download_book_thumbnail() -> Response {
    retired_library_books()
}
