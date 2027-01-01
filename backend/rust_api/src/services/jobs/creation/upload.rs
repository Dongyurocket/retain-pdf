use std::path::{Path, PathBuf};
use std::sync::OnceLock;
use std::time::Duration;

use lopdf::Document;
use tokio::io::AsyncWriteExt;
use tokio::process::Command;
use tokio::sync::Semaphore;

use crate::db::Db;
use crate::error::AppError;
use crate::models::domain::{build_job_id, now_iso, UploadRecord};

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;
const PDF_REPAIR_TIMEOUT: Duration = Duration::from_secs(60);
const MAX_CONCURRENT_PDF_REPAIRS: usize = 4;

fn pdf_repair_semaphore() -> &'static Semaphore {
    static SEM: OnceLock<Semaphore> = OnceLock::new();
    SEM.get_or_init(|| Semaphore::new(MAX_CONCURRENT_PDF_REPAIRS))
}

#[derive(Debug)]
pub struct UploadedPdfInput {
    pub filename: String,
    pub bytes: Vec<u8>,
    pub developer_mode: bool,
}

#[derive(Debug)]
pub struct SpooledUploadedPdfInput {
    pub filename: String,
    pub temp_path: PathBuf,
    pub bytes: u64,
    pub content_hash: String,
    pub developer_mode: bool,
}

pub(super) fn load_upload_or_404(db: &Db, upload_id: &str) -> Result<UploadRecord, AppError> {
    db.get_upload(upload_id)
        .map_err(|_| AppError::not_found(format!("upload not found: {upload_id}")))
}

/// Reduces a client-supplied multipart filename to a bare file-name component
/// so it can never be used to escape the per-upload directory (e.g. via
/// `../../etc/x.pdf` or an absolute path like `/etc/x.pdf`).
///
/// Backslash handling is deliberately platform-independent: `Path::file_name`
/// treats `\` as a separator only on Windows, so checking the raw input keeps
/// `..\..\evil.pdf` rejected everywhere instead of being silently truncated to
/// `evil.pdf` on Windows.
fn sanitize_upload_filename(filename: &str) -> Result<PathBuf, AppError> {
    if filename.contains('\0') || filename.contains('\\') {
        return Err(AppError::bad_request("uploaded filename is invalid"));
    }
    let candidate = Path::new(filename)
        .file_name()
        .and_then(|name| name.to_str())
        .ok_or_else(|| AppError::bad_request("uploaded filename is invalid"))?;
    if candidate.is_empty()
        || candidate == "."
        || candidate == ".."
        || candidate.contains('/')
        || candidate.contains('\\')
    {
        return Err(AppError::bad_request("uploaded filename is invalid"));
    }
    Ok(PathBuf::from(candidate))
}

pub async fn store_pdf_upload(
    db: &Db,
    uploads_dir: &Path,
    upload_max_bytes: u64,
    upload_max_pages: u32,
    python_bin: &str,
    upload: UploadedPdfInput,
) -> Result<UploadRecord, AppError> {
    if !upload.filename.to_lowercase().ends_with(".pdf") {
        return Err(AppError::bad_request("uploaded file must be a PDF"));
    }
    let safe_filename = sanitize_upload_filename(&upload.filename)?;
    let byte_count = upload.bytes.len() as u64;
    if upload_max_bytes > 0 && byte_count > upload_max_bytes {
        return Err(AppError::bad_request(format!(
            "当前服务限制：PDF 文件大小必须不超过 {:.2}MB",
            upload_max_bytes as f64 / 1024.0 / 1024.0
        )));
    }

    let upload_id = build_job_id();
    let upload_dir = uploads_dir.join(&upload_id);
    tokio::fs::create_dir_all(&upload_dir).await?;
    let upload_path: PathBuf = upload_dir.join(&safe_filename);

    let result: Result<UploadRecord, AppError> = async {
        {
            let mut f = tokio::fs::File::create(&upload_path).await?;
            f.write_all(&upload.bytes).await?;
            f.flush().await?;
        }

        let page_count = load_pdf_page_count_or_repair(&upload_path, python_bin).await?;

        if upload_max_pages > 0 && page_count > upload_max_pages {
            return Err(AppError::bad_request(format!(
                "当前服务限制：PDF 页数必须不超过 {} 页",
                upload_max_pages
            )));
        }

        let content_hash = crate::db::documents::sha256_hex(&upload.bytes);
        let record = UploadRecord {
            upload_id,
            filename: upload.filename,
            stored_path: upload_path.to_string_lossy().to_string(),
            bytes: byte_count,
            page_count,
            uploaded_at: now_iso(),
            developer_mode: upload.developer_mode,
            content_hash,
        };
        db.save_upload(&record)?;
        // 内容哈希即文档身份:同一 PDF 重复上传归并到同一 document
        db.upsert_document_from_upload(&record)?;
        Ok(record)
    }
    .await;

    if result.is_err() {
        let _ = tokio::fs::remove_dir_all(&upload_dir).await;
    }
    result
}

pub async fn store_spooled_pdf_upload(
    db: &Db,
    uploads_dir: &Path,
    upload_max_bytes: u64,
    upload_max_pages: u32,
    python_bin: &str,
    upload: SpooledUploadedPdfInput,
) -> Result<UploadRecord, AppError> {
    let SpooledUploadedPdfInput {
        filename,
        temp_path,
        bytes: byte_count,
        content_hash,
        developer_mode,
    } = upload;
    if !filename.to_lowercase().ends_with(".pdf") {
        let _ = tokio::fs::remove_file(&temp_path).await;
        return Err(AppError::bad_request("uploaded file must be a PDF"));
    }
    let safe_filename = match sanitize_upload_filename(&filename) {
        Ok(name) => name,
        Err(err) => {
            let _ = tokio::fs::remove_file(&temp_path).await;
            return Err(err);
        }
    };
    if byte_count == 0 {
        let _ = tokio::fs::remove_file(&temp_path).await;
        return Err(AppError::bad_request("empty upload"));
    }
    if upload_max_bytes > 0 && byte_count > upload_max_bytes {
        let _ = tokio::fs::remove_file(&temp_path).await;
        return Err(AppError::bad_request(format!(
            "当前服务限制：PDF 文件大小必须不超过 {:.2}MB",
            upload_max_bytes as f64 / 1024.0 / 1024.0
        )));
    }

    let upload_id = build_job_id();
    let upload_dir = uploads_dir.join(&upload_id);
    tokio::fs::create_dir_all(&upload_dir).await?;
    let upload_path: PathBuf = upload_dir.join(&safe_filename);

    let result: Result<UploadRecord, AppError> = async {
        if tokio::fs::rename(&temp_path, &upload_path).await.is_err() {
            tokio::fs::copy(&temp_path, &upload_path).await?;
            let _ = tokio::fs::remove_file(&temp_path).await;
        }

        let page_count = load_pdf_page_count_or_repair(&upload_path, python_bin).await?;

        if upload_max_pages > 0 && page_count > upload_max_pages {
            return Err(AppError::bad_request(format!(
                "当前服务限制：PDF 页数必须不超过 {} 页",
                upload_max_pages
            )));
        }

        let record = UploadRecord {
            upload_id,
            filename,
            stored_path: upload_path.to_string_lossy().to_string(),
            bytes: byte_count,
            page_count,
            uploaded_at: now_iso(),
            developer_mode,
            content_hash,
        };
        db.save_upload(&record)?;
        db.upsert_document_from_upload(&record)?;
        Ok(record)
    }
    .await;

    if result.is_err() {
        let _ = tokio::fs::remove_file(&temp_path).await;
        let _ = tokio::fs::remove_dir_all(&upload_dir).await;
    }
    result
}

async fn load_pdf_page_count_or_repair(path: &Path, python_bin: &str) -> Result<u32, AppError> {
    match load_pdf_page_count_async(path).await {
        Ok(page_count) => Ok(page_count),
        Err(original_error) => {
            repair_pdf_with_pymupdf(path, python_bin)
                .await
                .map_err(|repair_error| {
                    AppError::bad_request(format!(
                        "invalid pdf: {original_error}; repair failed: {repair_error}"
                    ))
                })?;
            load_pdf_page_count_async(path)
                .await
                .map_err(|e| AppError::bad_request(format!("invalid pdf after repair: {e}")))
        }
    }
}

async fn load_pdf_page_count_async(path: &Path) -> Result<u32, String> {
    let owned = path.to_path_buf();
    tokio::task::spawn_blocking(move || load_pdf_page_count(&owned).map_err(|e| e.to_string()))
        .await
        .map_err(|e| format!("pdf inspection task failed: {e}"))?
}

fn load_pdf_page_count(path: &Path) -> Result<u32, lopdf::Error> {
    Document::load(path).map(|doc| doc.get_pages().len() as u32)
}

async fn repair_pdf_with_pymupdf(path: &Path, python_bin: &str) -> Result<(), String> {
    repair_pdf_with_pymupdf_timeout(path, python_bin, PDF_REPAIR_TIMEOUT).await
}

async fn repair_pdf_with_pymupdf_timeout(
    path: &Path,
    python_bin: &str,
    timeout_duration: Duration,
) -> Result<(), String> {
    let _permit = pdf_repair_semaphore()
        .acquire()
        .await
        .map_err(|_| "pdf repair concurrency limiter closed".to_string())?;
    let repaired_path = path.with_extension("repairing.pdf");
    let _ = tokio::fs::remove_file(&repaired_path).await;
    let script = r#"
import pathlib
import sys

import fitz

source = pathlib.Path(sys.argv[1])
target = pathlib.Path(sys.argv[2])
doc = fitz.open(source)
doc.save(target, garbage=4, deflate=True)
doc.close()
"#;
    let mut command = Command::new(python_bin);
    command
        .arg("-c")
        .arg(script)
        .arg(path)
        .arg(&repaired_path)
        .kill_on_drop(true);
    #[cfg(windows)]
    command.creation_flags(CREATE_NO_WINDOW);
    let output = match tokio::time::timeout(timeout_duration, command.output()).await {
        Ok(Ok(output)) => output,
        Ok(Err(err)) => {
            let _ = tokio::fs::remove_file(&repaired_path).await;
            return Err(err.to_string());
        }
        Err(_) => {
            let _ = tokio::fs::remove_file(&repaired_path).await;
            return Err(format!(
                "python repair timed out after {}s",
                timeout_duration.as_secs()
            ));
        }
    };
    if !output.status.success() {
        let stdout = String::from_utf8_lossy(&output.stdout).trim().to_string();
        let stderr = String::from_utf8_lossy(&output.stderr).trim().to_string();
        let detail = [stdout, stderr]
            .into_iter()
            .filter(|part| !part.is_empty())
            .collect::<Vec<_>>()
            .join("\n");
        let _ = tokio::fs::remove_file(&repaired_path).await;
        return Err(if detail.is_empty() {
            format!("python repair exited with {}", output.status)
        } else {
            detail
        });
    }
    tokio::fs::rename(&repaired_path, path)
        .await
        .map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn repair_pdf_command_times_out_and_cleans_temp_file() {
        let root = std::env::temp_dir().join(format!(
            "rust-api-upload-repair-timeout-{}",
            fastrand::u64(..)
        ));
        std::fs::create_dir_all(&root).expect("create temp root");
        let source = root.join("broken.pdf");
        std::fs::write(&source, b"not a pdf").expect("write source");
        let python_bin = if cfg!(windows) { "python" } else { "python3" };

        let err = repair_pdf_with_pymupdf_timeout(&source, python_bin, Duration::from_millis(1))
            .await
            .expect_err("1ms timeout must fail");
        assert!(
            err.contains("timed out") || err.contains("fitz") || err.contains("python repair"),
            "unexpected error: {err}"
        );
        assert!(!source.with_extension("repairing.pdf").exists());
        let _ = std::fs::remove_dir_all(&root);
    }
}
