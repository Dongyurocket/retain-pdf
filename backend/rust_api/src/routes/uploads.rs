use axum::extract::{Multipart, State};
use axum::Json;

use crate::error::AppError;
use crate::models::api::ApiResponse;
use crate::models::domain::UploadRecord;
use crate::routes::common::{build_upload_route_deps, ok_json, UploadRouteDeps};
use crate::routes::job_requests::{
    read_bounded_multipart_text_field, spool_multipart_pdf_field, MAX_MULTIPART_TEXT_FIELD_BYTES,
    SpooledMultipartFile,
};
use crate::services::upload_api::{
    store_spooled_upload_view, store_upload as store_upload_service,
};
use crate::AppState;

pub async fn upload_pdf(
    State(state): State<AppState>,
    mut multipart: Multipart,
) -> Result<Json<ApiResponse<crate::models::UploadView>>, AppError> {
    let deps = build_upload_route_deps(&state);
    let spool_dir = deps.uploads_dir.join(".incoming");
    let mut spooled: Option<SpooledMultipartFile> = None;
    let mut developer_mode = false;

    while let Some(mut field) = multipart
        .next_field()
        .await
        .map_err(|e| AppError::bad_request(e.to_string()))?
    {
        let name = field.name().unwrap_or_default().to_string();
        if name == "file" {
            spooled =
                Some(spool_multipart_pdf_field(&mut field, &spool_dir, deps.upload_max_bytes).await?);
        } else if name == "developer_mode" {
            let value = read_bounded_multipart_text_field(
                &mut field,
                &name,
                MAX_MULTIPART_TEXT_FIELD_BYTES,
            )
            .await?;
            developer_mode = matches!(value.trim(), "1" | "true" | "True" | "TRUE");
        } else {
            // Drain unknown text fields under the same 1 MiB bound so oversized
            // unexpected fields cannot cause unbounded buffering.
            let _ = read_bounded_multipart_text_field(
                &mut field,
                &name,
                MAX_MULTIPART_TEXT_FIELD_BYTES,
            )
            .await?;
        }
    }

    let file = spooled.ok_or_else(|| AppError::bad_request("missing multipart field: file"))?;
    let (filename, temp_path, bytes, content_hash) = file.into_parts();
    Ok(ok_json(
        store_spooled_upload_view(
            deps.db,
            deps.uploads_dir,
            deps.upload_max_bytes,
            deps.upload_max_pages,
            deps.python_bin,
            filename,
            temp_path,
            bytes,
            content_hash,
            developer_mode,
        )
        .await?,
    ))
}

pub async fn store_upload(
    deps: &UploadRouteDeps<'_>,
    filename: String,
    bytes: Vec<u8>,
    developer_mode: bool,
) -> Result<UploadRecord, AppError> {
    store_upload_service(
        deps.db,
        deps.uploads_dir,
        deps.upload_max_bytes,
        deps.upload_max_pages,
        deps.python_bin,
        filename,
        bytes,
        developer_mode,
    )
    .await
}
