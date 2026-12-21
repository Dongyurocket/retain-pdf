use std::path::{Path, PathBuf};

use crate::error::AppError;
use crate::models::domain::JobSnapshot;

use super::{
    cached_output_is_fresh, job_artifacts_dir, path_lock, replace_file_atomically,
    DerivedArtifactDeps,
};

const SIDE_BY_SIDE_SCRIPT: &str = "services/rendering/tools/side_by_side_pdf.py";

pub(crate) async fn ensure_side_by_side_pdf(
    deps: DerivedArtifactDeps<'_>,
    data_root: &Path,
    job: &JobSnapshot,
    source_pdf: &Path,
    translated_pdf: &Path,
) -> Result<PathBuf, AppError> {
    let output_dir = job_artifacts_dir(data_root, job)?;
    let output_pdf = output_dir.join(format!("{}-side-by-side.pdf", job.job_id));
    let lock = path_lock(&output_pdf);
    let _guard = lock.lock().await;
    let scripts_dir = deps.scripts_dir.to_path_buf();
    let python_bin = deps.python_bin.to_string();
    let source_pdf = source_pdf.to_path_buf();
    let translated_pdf = translated_pdf.to_path_buf();
    let output_owned = output_pdf.clone();
    tokio::task::spawn_blocking(move || -> Result<PathBuf, AppError> {
        if !cached_output_is_fresh(&output_owned, &[&source_pdf, &translated_pdf])? {
            build_side_by_side_pdf(
                &scripts_dir,
                &python_bin,
                &source_pdf,
                &translated_pdf,
                &output_owned,
            )?;
        }
        Ok(output_owned)
    })
    .await
    .map_err(|error| AppError::internal(format!("side-by-side pdf task panicked: {error}")))?
}

fn build_side_by_side_pdf(
    scripts_dir: &Path,
    python_bin: &str,
    source_pdf: &Path,
    translated_pdf: &Path,
    output_pdf: &Path,
) -> Result<(), AppError> {
    let script = scripts_dir.join(SIDE_BY_SIDE_SCRIPT);
    let file_name = output_pdf
        .file_name()
        .and_then(|value| value.to_str())
        .unwrap_or("side-by-side.pdf");
    let tmp_pdf = output_pdf.with_file_name(format!(
        ".{file_name}.tmp-{}-{}",
        std::process::id(),
        fastrand::u64(..)
    ));
    let _ = std::fs::remove_file(&tmp_pdf);
    let status = std::process::Command::new(python_bin)
        .arg(&script)
        .arg("--source-pdf")
        .arg(source_pdf)
        .arg("--translated-pdf")
        .arg(translated_pdf)
        .arg("--output-pdf")
        .arg(&tmp_pdf)
        .status()
        .map_err(|error| {
            let _ = std::fs::remove_file(&tmp_pdf);
            AppError::internal(format!("failed to build side-by-side pdf: {error}"))
        })?;
    if !status.success() || !tmp_pdf.exists() {
        let _ = std::fs::remove_file(&tmp_pdf);
        return Err(AppError::internal(
            "failed to build side-by-side pdf from source and translated pdf",
        ));
    }
    replace_file_atomically(&tmp_pdf, output_pdf)?;
    Ok(())
}
