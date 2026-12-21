use std::path::{Path, PathBuf};

use crate::error::AppError;
use crate::models::domain::JobSnapshot;

use super::{job_artifacts_dir, path_lock, replace_file_atomically};

pub(crate) async fn linearized_pdf_or_original(
    data_root: &Path,
    job: &JobSnapshot,
    input_pdf: &Path,
    label: &str,
) -> Result<PathBuf, AppError> {
    let output_dir = job_artifacts_dir(data_root, job)?;
    let safe_label = label.replace('/', "_");
    let output_pdf = output_dir.join(format!("{safe_label}.linearized.pdf"));
    let lock = path_lock(&output_pdf);
    let _guard = lock.lock().await;
    let input_owned = input_pdf.to_path_buf();
    let output_owned = output_pdf.clone();
    tokio::task::spawn_blocking(move || {
        linearized_pdf_or_original_blocking(&input_owned, &output_owned)
    })
    .await
    .map_err(|error| AppError::internal(format!("pdf linearize task panicked: {error}")))?
}

fn linearized_pdf_or_original_blocking(
    input_pdf: &Path,
    output_pdf: &Path,
) -> Result<PathBuf, AppError> {
    if !input_pdf.exists() || !input_pdf.is_file() {
        return Ok(input_pdf.to_path_buf());
    }
    let input_meta = std::fs::metadata(input_pdf)?;
    if output_pdf.exists() && output_pdf.is_file() {
        let output_meta = std::fs::metadata(output_pdf)?;
        if output_meta.modified().ok() >= input_meta.modified().ok() {
            return Ok(output_pdf.to_path_buf());
        }
    }
    let file_name = output_pdf
        .file_name()
        .and_then(|value| value.to_str())
        .unwrap_or("output.linearized.pdf");
    let tmp_pdf = output_pdf.with_file_name(format!(
        ".{file_name}.tmp-{}-{}",
        std::process::id(),
        fastrand::u64(..)
    ));
    let _ = std::fs::remove_file(&tmp_pdf);
    let linearized = linearize_pdf_with_qpdf(input_pdf, &tmp_pdf)?;
    if !linearized || !tmp_pdf.exists() {
        let _ = std::fs::remove_file(&tmp_pdf);
        return Ok(input_pdf.to_path_buf());
    }
    replace_file_atomically(&tmp_pdf, output_pdf)?;
    Ok(output_pdf.to_path_buf())
}

fn linearize_pdf_with_qpdf(input_pdf: &Path, output_pdf: &Path) -> Result<bool, AppError> {
    let Some(qpdf) = find_tool("qpdf") else {
        return Ok(false);
    };
    let status = std::process::Command::new(qpdf)
        .arg("--linearize")
        .arg(input_pdf)
        .arg(output_pdf)
        .status()
        .map_err(|error| AppError::internal(format!("failed to run qpdf: {error}")))?;
    Ok(status.success() && output_pdf.exists())
}

fn find_tool(name: &str) -> Option<PathBuf> {
    let path = std::env::var_os("PATH")?;
    find_tool_in_dirs(name, std::env::split_paths(&path), cfg!(windows))
}

fn find_tool_in_dirs(
    name: &str,
    dirs: impl IntoIterator<Item = PathBuf>,
    windows_exe_fallback: bool,
) -> Option<PathBuf> {
    let has_extension = Path::new(name).extension().is_some();
    for dir in dirs {
        let direct = dir.join(name);
        if direct.exists() && direct.is_file() {
            return Some(direct);
        }
        if windows_exe_fallback && !has_extension {
            for ext in ["exe", "cmd", "bat"] {
                let candidate = dir.join(format!("{name}.{ext}"));
                if candidate.exists() && candidate.is_file() {
                    return Some(candidate);
                }
            }
        }
    }
    None
}

#[cfg(test)]
mod tests {
    use super::find_tool_in_dirs;

    #[test]
    fn find_tool_in_dirs_resolves_windows_qpdf_exe() {
        let dir = std::env::temp_dir().join(format!("retainpdf-qpdf-tool-{}", fastrand::u64(..)));
        std::fs::create_dir_all(&dir).unwrap();
        let exe = dir.join("qpdf.exe");
        std::fs::write(&exe, b"stub").unwrap();

        assert_eq!(find_tool_in_dirs("qpdf", [dir.clone()], true), Some(exe));
        assert_eq!(find_tool_in_dirs("qpdf", [dir.clone()], false), None);

        let _ = std::fs::remove_dir_all(&dir);
    }
}
