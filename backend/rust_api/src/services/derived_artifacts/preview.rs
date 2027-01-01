use std::path::{Path, PathBuf};

use crate::error::AppError;
use crate::models::domain::JobSnapshot;

use super::{job_artifacts_dir, path_lock, replace_file_atomically, DerivedArtifactDeps};

#[derive(Clone, Copy)]
pub(crate) enum BookImageKind {
    Cover,
    Thumbnail,
}

impl BookImageKind {
    pub(crate) fn file_name(self) -> &'static str {
        match self {
            Self::Cover => "cover.jpg",
            Self::Thumbnail => "thumbnail.jpg",
        }
    }

    pub(crate) fn width_px(self) -> u32 {
        match self {
            Self::Cover => 900,
            Self::Thumbnail => 360,
        }
    }
}

pub(crate) async fn ensure_book_image(
    deps: DerivedArtifactDeps<'_>,
    data_root: &Path,
    job: &JobSnapshot,
    source_pdf: &Path,
    kind: BookImageKind,
) -> Result<PathBuf, AppError> {
    let output_dir = job_artifacts_dir(data_root, job)?;
    let output_path = output_dir.join(kind.file_name());
    ensure_book_image_at_path(deps, source_pdf, &output_path, kind).await
}

/// 文档级封面/缩略图：从源 PDF 首页渲染，缓存到 documents/<id>/。
pub(crate) async fn ensure_document_book_image(
    deps: DerivedArtifactDeps<'_>,
    data_root: &Path,
    document_id: &str,
    source_pdf: &Path,
    kind: BookImageKind,
) -> Result<PathBuf, AppError> {
    let output_dir = super::document_artifacts_dir(data_root, document_id)?;
    let output_path = output_dir.join(kind.file_name());
    ensure_book_image_at_path(deps, source_pdf, &output_path, kind).await
}

async fn ensure_book_image_at_path(
    deps: DerivedArtifactDeps<'_>,
    source_pdf: &Path,
    output_path: &Path,
    kind: BookImageKind,
) -> Result<PathBuf, AppError> {
    if file_ready(output_path).await {
        return Ok(output_path.to_path_buf());
    }
    let lock = path_lock(output_path);
    let _guard = lock.lock().await;
    if file_ready(output_path).await {
        return Ok(output_path.to_path_buf());
    }
    let python_bin = deps.python_bin.to_string();
    let source_pdf = source_pdf.to_path_buf();
    let output_owned = output_path.to_path_buf();
    let width_px = kind.width_px();
    tokio::task::spawn_blocking(move || {
        render_book_image(&python_bin, &source_pdf, &output_owned, width_px)
    })
    .await
    .map_err(|error| AppError::internal(format!("book image task panicked: {error}")))??;
    Ok(output_path.to_path_buf())
}

pub(crate) async fn ensure_page_preview(
    deps: DerivedArtifactDeps<'_>,
    output_path: &Path,
    source_pdf: &Path,
    page_index: u32,
    width_px: u32,
    dpi: u32,
) -> Result<PathBuf, AppError> {
    if file_ready(output_path).await {
        return Ok(output_path.to_path_buf());
    }
    let lock = path_lock(output_path);
    let _guard = lock.lock().await;
    if file_ready(output_path).await {
        return Ok(output_path.to_path_buf());
    }
    let python_bin = deps.python_bin.to_string();
    let source_pdf = source_pdf.to_path_buf();
    let output_owned = output_path.to_path_buf();
    tokio::task::spawn_blocking(move || {
        render_pdf_page_preview(
            &python_bin,
            &source_pdf,
            &output_owned,
            page_index,
            width_px,
            dpi,
        )
    })
    .await
    .map_err(|error| AppError::internal(format!("page preview task panicked: {error}")))??;
    Ok(output_path.to_path_buf())
}

async fn file_ready(path: &Path) -> bool {
    tokio::fs::metadata(path)
        .await
        .is_ok_and(|meta| meta.is_file())
}

fn temp_image_path(output_path: &Path) -> PathBuf {
    let stem = output_path
        .file_stem()
        .and_then(|value| value.to_str())
        .unwrap_or("preview");
    let ext = output_path
        .extension()
        .and_then(|value| value.to_str())
        .unwrap_or("jpg");
    output_path.with_file_name(format!(
        ".{stem}.tmp-{}-{}.{ext}",
        std::process::id(),
        fastrand::u64(..)
    ))
}

fn render_book_image(
    python_bin: &str,
    source_pdf: &Path,
    output_path: &Path,
    width_px: u32,
) -> Result<(), AppError> {
    let script = r#"
import sys
from pathlib import Path
import pymupdf as fitz

source = Path(sys.argv[1])
output = Path(sys.argv[2])
width_px = int(sys.argv[3])

with fitz.open(source) as doc:
    if doc.page_count < 1:
        raise RuntimeError("source pdf has no pages")
    page = doc[0]
    scale = width_px / max(float(page.rect.width), 1.0)
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
    output.parent.mkdir(parents=True, exist_ok=True)
    pix.save(output)
"#;
    let tmp_path = temp_image_path(output_path);
    let _ = std::fs::remove_file(&tmp_path);
    let status = std::process::Command::new(python_bin)
        .arg("-c")
        .arg(script)
        .arg(source_pdf)
        .arg(&tmp_path)
        .arg(width_px.to_string())
        .status()
        .map_err(|error| {
            let _ = std::fs::remove_file(&tmp_path);
            AppError::internal(format!("failed to render book image: {error}"))
        })?;
    if !status.success() || !tmp_path.exists() {
        let _ = std::fs::remove_file(&tmp_path);
        return Err(AppError::internal("failed to render book image"));
    }
    replace_file_atomically(&tmp_path, output_path)?;
    Ok(())
}

fn render_pdf_page_preview(
    python_bin: &str,
    source_pdf: &Path,
    output_path: &Path,
    page_index: u32,
    width_px: u32,
    dpi: u32,
) -> Result<(), AppError> {
    let script = r#"
import sys
from pathlib import Path
import pymupdf as fitz

source = Path(sys.argv[1])
output = Path(sys.argv[2])
page_index = int(sys.argv[3])
width_px = int(sys.argv[4])
dpi = int(sys.argv[5])

with fitz.open(source) as doc:
    if page_index < 0 or page_index >= doc.page_count:
        raise RuntimeError(f"page out of range: {page_index + 1}/{doc.page_count}")
    page = doc[page_index]
    if dpi > 0:
        scale = dpi / 72.0
    else:
        scale = width_px / max(float(page.rect.width), 1.0)
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
    output.parent.mkdir(parents=True, exist_ok=True)
    pix.save(output, jpg_quality=82)
"#;
    let tmp_path = temp_image_path(output_path);
    let _ = std::fs::remove_file(&tmp_path);
    let status = std::process::Command::new(python_bin)
        .arg("-c")
        .arg(script)
        .arg(source_pdf)
        .arg(&tmp_path)
        .arg(page_index.to_string())
        .arg(width_px.to_string())
        .arg(dpi.to_string())
        .status()
        .map_err(|error| {
            let _ = std::fs::remove_file(&tmp_path);
            AppError::internal(format!("failed to render page preview: {error}"))
        })?;
    if !status.success() || !tmp_path.exists() {
        let _ = std::fs::remove_file(&tmp_path);
        return Err(AppError::internal("failed to render page preview"));
    }
    replace_file_atomically(&tmp_path, output_path)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use std::path::Path;
    use std::sync::Arc;

    use super::{path_lock, temp_image_path};

    #[test]
    fn temp_image_path_keeps_extension_and_path_locks_deduplicate_per_target() {
        let target = Path::new("/tmp/preview-source-p0001-w1200-d0.jpg");
        let first = temp_image_path(target);
        let second = temp_image_path(target);
        assert_ne!(first, second);
        assert_eq!(first.extension().and_then(|e| e.to_str()), Some("jpg"));
        assert_eq!(first.parent(), target.parent());

        let lock_a = path_lock(target);
        let lock_b = path_lock(target);
        let other = path_lock(Path::new("/tmp/preview-source-p0002-w1200-d0.jpg"));
        assert!(Arc::ptr_eq(&lock_a, &lock_b));
        assert!(!Arc::ptr_eq(&lock_a, &other));
    }
}
