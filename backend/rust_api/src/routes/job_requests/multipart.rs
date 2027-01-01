use std::path::{Path, PathBuf};

use axum::extract::multipart::Field;
use axum::extract::Multipart;
use sha2::{Digest, Sha256};
use tokio::io::AsyncWriteExt;

use crate::error::AppError;
use crate::models::request::CreateJobInput;

use super::fields::apply_multipart_request_field;

/// Maximum size for any non-file multipart text field (1 MiB) to prevent OOM
/// from unbounded `field.text()` buffering.
pub const MAX_MULTIPART_TEXT_FIELD_BYTES: usize = 1024 * 1024;

pub async fn read_bounded_multipart_text_field(
    field: &mut Field<'_>,
    field_name: &str,
    max_bytes: usize,
) -> Result<String, AppError> {
    let mut buf = Vec::new();
    while let Some(chunk) = field
        .chunk()
        .await
        .map_err(|e| AppError::bad_request(e.to_string()))?
    {
        if buf.len().saturating_add(chunk.len()) > max_bytes {
            return Err(AppError::bad_request(format!(
                "multipart text field '{field_name}' exceeds maximum size of {} bytes",
                max_bytes
            )));
        }
        buf.extend_from_slice(&chunk);
    }
    String::from_utf8(buf)
        .map_err(|_| AppError::bad_request(format!("multipart text field '{field_name}' must be valid UTF-8")))
}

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

        let value = read_bounded_multipart_text_field(
            &mut field,
            &name,
            MAX_MULTIPART_TEXT_FIELD_BYTES,
        )
        .await?;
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
        let value = read_bounded_multipart_text_field(
            &mut field,
            &name,
            MAX_MULTIPART_TEXT_FIELD_BYTES,
        )
        .await?;
        apply_multipart_request_field(&mut request, &mut developer_mode, &name, value.trim())?;
    }

    Ok(ParsedOcrJob {
        file,
        developer_mode,
        request,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::body::Body;
    use axum::extract::FromRequest;
    use axum::http::{header, Request};

    async fn multipart_from_field(name: &str, body_bytes: &[u8]) -> Multipart {
        let boundary = "----RetainPdfTestBoundary";
        let mut payload = Vec::new();
        payload.extend_from_slice(
            format!("--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n")
                .as_bytes(),
        );
        payload.extend_from_slice(body_bytes);
        payload.extend_from_slice(format!("\r\n--{boundary}--\r\n").as_bytes());
        let req = Request::builder()
            .header(
                header::CONTENT_TYPE,
                format!("multipart/form-data; boundary={boundary}"),
            )
            .body(Body::from(payload))
            .expect("build request");
        Multipart::from_request(req, &())
            .await
            .expect("extract multipart")
    }

    #[tokio::test]
    async fn bounded_text_field_accepts_within_limit_and_rejects_oversized() {
        let mut ok_mp = multipart_from_field("developer_mode", b"true").await;
        let mut field = ok_mp.next_field().await.unwrap().unwrap();
        let value = read_bounded_multipart_text_field(&mut field, "developer_mode", 16)
            .await
            .expect("within limit");
        assert_eq!(value, "true");

        let oversized = vec![b'a'; 32];
        let mut bad_mp = multipart_from_field("custom_rules_text", &oversized).await;
        let mut field = bad_mp.next_field().await.unwrap().unwrap();
        let err = read_bounded_multipart_text_field(&mut field, "custom_rules_text", 16)
            .await
            .expect_err("oversized field must be rejected");
        assert!(err.to_string().contains("exceeds maximum size"));
    }
}
