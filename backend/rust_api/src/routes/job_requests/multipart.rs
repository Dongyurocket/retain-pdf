use std::path::{Path, PathBuf};

use axum::extract::multipart::Field;
use axum::extract::Multipart;
use sha2::{Digest, Sha256};
use tokio::io::AsyncWriteExt;

use crate::error::AppError;
use crate::models::request::CreateJobInput;

use super::fields::apply_multipart_request_field;

/// Bounded streaming upload spooled to a temporary file on disk so large PDFs
/// are never buffered wholesale in memory. Automatically deletes the temp file
/// on drop if it was not persisted into final upload storage.
pub struct SpooledMultipartFile {
    pub filename: String,
    pub temp_path: PathBuf,
    pub bytes: u64,
    pub content_hash: String,
    cleanup: bool,
}

impl SpooledMultipartFile {
    pub fn into_parts(mut self) -> (String, PathBuf, u64, String) {
        self.cleanup = false;
        (
            std::mem::take(&mut self.filename),
            std::mem::take(&mut self.temp_path),
            self.bytes,
            std::mem::take(&mut self.content_hash),
        )
    }
}

impl Drop for SpooledMultipartFile {
    fn drop(&mut self) {
        if self.cleanup && !self.temp_path.as_os_str().is_empty() {
            let _ = std::fs::remove_file(&self.temp_path);
        }
    }
}

pub struct ParsedTranslateBundle {
    pub file: SpooledMultipartFile,
    pub developer_mode: bool,
    pub request: CreateJobInput,
}

pub struct ParsedOcrJob {
    pub file: Option<SpooledMultipartFile>,
    pub developer_mode: bool,
    pub request: CreateJobInput,
}

pub async fn spool_multipart_pdf_field(
    field: &mut Field<'_>,
    spool_dir: &Path,
    max_bytes: u64,
) -> Result<SpooledMultipartFile, AppError> {
    let filename = field
        .file_name()
        .map(|s| s.to_string())
        .unwrap_or_else(|| "upload.pdf".to_string());
    tokio::fs::create_dir_all(spool_dir).await?;
    let temp_path = spool_dir.join(format!(
        "incoming-{}-{}.part",
        std::process::id(),
        fastrand::u64(..)
    ));
    let mut spooled = SpooledMultipartFile {
        filename,
        temp_path: temp_path.clone(),
        bytes: 0,
        content_hash: String::new(),
        cleanup: true,
    };

    let mut file = tokio::fs::File::create(&temp_path).await?;
    let mut hasher = Sha256::new();
    let mut total_bytes: u64 = 0;

    while let Some(chunk) = field
        .chunk()
        .await
        .map_err(|e| AppError::bad_request(e.to_string()))?
    {
        total_bytes = total_bytes.saturating_add(chunk.len() as u64);
        if max_bytes > 0 && total_bytes > max_bytes {
            drop(file);
            return Err(AppError::bad_request(format!(
                "当前服务限制：PDF 文件大小必须不超过 {:.2}MB",
                max_bytes as f64 / 1024.0 / 1024.0
            )));
        }
        hasher.update(&chunk);
        file.write_all(&chunk).await?;
    }
    file.flush().await?;
    drop(file);

    if total_bytes == 0 {
        return Err(AppError::bad_request("empty upload"));
    }

    let digest = hasher.finalize();
    let mut hash_hex = String::with_capacity(digest.len() * 2);
    for byte in digest {
        use std::fmt::Write;
        let _ = write!(hash_hex, "{byte:02x}");
    }
    spooled.bytes = total_bytes;
    spooled.content_hash = hash_hex;
    Ok(spooled)
}

pub async fn parse_translate_bundle_request(
    multipart: &mut Multipart,
    spool_dir: &Path,
    max_bytes: u64,
) -> Result<ParsedTranslateBundle, AppError> {
    let mut file: Option<SpooledMultipartFile> = None;
    let mut developer_mode = false;
    let mut request = CreateJobInput::default();

    while let Some(mut field) = multipart
        .next_field()
        .await
        .map_err(|e| AppError::bad_request(e.to_string()))?
    {
        let name = field.name().unwrap_or_default().trim().to_string();
        if name.is_empty() {
            continue;
        }
        if name == "file" {
            file = Some(spool_multipart_pdf_field(&mut field, spool_dir, max_bytes).await?);
            continue;
        }

        let value = field
            .text()
            .await
            .map_err(|e| AppError::bad_request(e.to_string()))?;
        apply_multipart_request_field(&mut request, &mut developer_mode, &name, value.trim())?;
    }

    Ok(ParsedTranslateBundle {
        file: file.ok_or_else(|| AppError::bad_request("missing multipart field: file"))?,
        developer_mode,
        request,
    })
}

pub async fn parse_ocr_job_request(
    multipart: &mut Multipart,
    spool_dir: &Path,
    max_bytes: u64,
) -> Result<ParsedOcrJob, AppError> {
    let mut file: Option<SpooledMultipartFile> = None;
    let mut developer_mode = false;
    let mut request = CreateJobInput::default();

    while let Some(mut field) = multipart
        .next_field()
        .await
        .map_err(|e| AppError::bad_request(e.to_string()))?
    {
        let name = field.name().unwrap_or_default().trim().to_string();
        if name.is_empty() {
            continue;
        }
        if name == "file" {
            file = Some(spool_multipart_pdf_field(&mut field, spool_dir, max_bytes).await?);
            continue;
        }
        let value = field
            .text()
            .await
            .map_err(|e| AppError::bad_request(e.to_string()))?;
        apply_multipart_request_field(&mut request, &mut developer_mode, &name, value.trim())?;
    }

    Ok(ParsedOcrJob {
        file,
        developer_mode,
        request,
    })
}
