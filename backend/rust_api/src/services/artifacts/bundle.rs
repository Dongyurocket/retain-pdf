use std::io::BufReader;
use std::path::{Path, PathBuf};

use walkdir::WalkDir;
use zip::write::FileOptions;

use crate::db::Db;
use crate::error::AppError;
use crate::models::domain::{JobArtifactRecord, JobSnapshot};
use crate::storage_paths::{
    resolve_registered_artifact_path, ARTIFACT_KEY_MARKDOWN_BUNDLE_ZIP,
    ARTIFACT_KEY_MARKDOWN_IMAGES_DIR, ARTIFACT_KEY_MARKDOWN_RAW, ARTIFACT_KEY_TRANSLATED_PDF,
};

use super::registry::find_registry_artifact;

pub fn build_bundle_for_job(
    db: &Db,
    data_root: &Path,
    downloads_dir: &Path,
    job: &JobSnapshot,
) -> Result<PathBuf, AppError> {
    let zip_path = downloads_dir.join(format!("{}.zip", job.job_id));
    let pdf_path = find_registry_artifact(db, data_root, job, ARTIFACT_KEY_TRANSLATED_PDF)?
        .and_then(|item| resolve_registered_artifact_path(data_root, &item).ok());
    let markdown_path = find_registry_artifact(db, data_root, job, ARTIFACT_KEY_MARKDOWN_RAW)?
        .and_then(|item| resolve_registered_artifact_path(data_root, &item).ok());
    let markdown_images_dir =
        find_registry_artifact(db, data_root, job, ARTIFACT_KEY_MARKDOWN_IMAGES_DIR)?
            .and_then(|item| resolve_registered_artifact_path(data_root, &item).ok());
    let has_readable_pdf = pdf_path.as_deref().is_some_and(|p| p.is_file());
    let has_readable_markdown = markdown_path.as_deref().is_some_and(|p| p.is_file());
    let has_readable_images = markdown_images_dir.as_deref().is_some_and(|dir| {
        dir.is_dir()
            && WalkDir::new(dir)
                .into_iter()
                .filter_map(|e| e.ok())
                .any(|entry| entry.file_type().is_file())
    });
    if !has_readable_pdf && !has_readable_markdown && !has_readable_images {
        return Err(AppError::not_found(format!(
            "no readable bundle artifacts found for job: {}",
            job.job_id
        )));
    }
    build_zip(
        &zip_path,
        pdf_path.as_deref(),
        markdown_path.as_deref(),
        markdown_images_dir.as_deref(),
    )?;
    Ok(zip_path)
}

pub fn build_markdown_bundle_for_job(
    db: &Db,
    data_root: &Path,
    job: &JobSnapshot,
    include_job_dir: bool,
) -> Result<(JobArtifactRecord, PathBuf), AppError> {
    let markdown_item = find_registry_artifact(db, data_root, job, ARTIFACT_KEY_MARKDOWN_RAW)?
        .ok_or_else(|| AppError::not_found(format!("markdown not found: {}", job.job_id)))?;
    if !markdown_item.ready {
        return Err(AppError::not_found(format!(
            "markdown not ready: {}",
            job.job_id
        )));
    }
    let bundle_item = find_registry_artifact(db, data_root, job, ARTIFACT_KEY_MARKDOWN_BUNDLE_ZIP)?
        .ok_or_else(|| AppError::not_found(format!("markdown bundle not found: {}", job.job_id)))?;
    let base_zip_path = resolve_registered_artifact_path(data_root, &bundle_item)
        .map_err(|err| AppError::internal(err.to_string()))?;
    let zip_path = markdown_bundle_cache_path(&base_zip_path, include_job_dir);
    if let Some(parent) = zip_path.parent() {
        std::fs::create_dir_all(parent)?;
    }
    let markdown_path = resolve_registered_artifact_path(data_root, &markdown_item)
        .map_err(|err| AppError::internal(err.to_string()))?;
    if !markdown_path.is_file() {
        return Err(AppError::not_found(format!(
            "markdown file missing: {}",
            job.job_id
        )));
    }
    let markdown_images_dir =
        find_registry_artifact(db, data_root, job, ARTIFACT_KEY_MARKDOWN_IMAGES_DIR)?
            .and_then(|item| resolve_registered_artifact_path(data_root, &item).ok());
    build_markdown_zip(
        &zip_path,
        &markdown_path,
        markdown_images_dir.as_deref(),
        markdown_zip_root(job, include_job_dir),
    )?;
    Ok((bundle_item, zip_path))
}

fn markdown_bundle_cache_path(base_zip_path: &Path, include_job_dir: bool) -> PathBuf {
    let stem = base_zip_path
        .file_stem()
        .and_then(|value| value.to_str())
        .unwrap_or("markdown-bundle");
    let suffix = if include_job_dir {
        "with-job-dir"
    } else {
        "flat"
    };
    base_zip_path.with_file_name(format!("{stem}-{suffix}.zip"))
}

fn build_zip(
    zip_path: &Path,
    pdf_path: Option<&Path>,
    markdown_path: Option<&Path>,
    markdown_images_dir: Option<&Path>,
) -> Result<(), AppError> {
    if let Some(parent) = zip_path.parent() {
        std::fs::create_dir_all(parent)?;
    }
    let tmp_path = temp_zip_path(zip_path);
    let write_result = (|| -> Result<(), AppError> {
        let file = std::fs::File::create(&tmp_path)?;
        let mut zip = zip::ZipWriter::new(file);
        let options = FileOptions::default().compression_method(zip::CompressionMethod::Deflated);

        if let Some(pdf_path) = pdf_path {
            if pdf_path.exists() {
                add_file_to_zip(
                    &mut zip,
                    pdf_path,
                    pdf_path.file_name().unwrap().to_string_lossy().as_ref(),
                    options,
                )?;
            }
        }
        if let Some(markdown_path) = markdown_path {
            if markdown_path.exists() {
                add_file_to_zip(&mut zip, markdown_path, "markdown/full.md", options)?;
            }
        }
        if let Some(images_dir) = markdown_images_dir {
            if images_dir.exists() && images_dir.is_dir() {
                for entry in WalkDir::new(images_dir).into_iter().filter_map(|e| e.ok()) {
                    if !entry.file_type().is_file() {
                        continue;
                    }
                    let rel = entry
                        .path()
                        .strip_prefix(images_dir)
                        .unwrap()
                        .to_string_lossy()
                        .replace('\\', "/");
                    add_file_to_zip(
                        &mut zip,
                        entry.path(),
                        &format!("markdown/images/{rel}"),
                        options,
                    )?;
                }
            }
        }
        zip.finish()?;
        Ok(())
    })();
    if let Err(err) = write_result {
        let _ = std::fs::remove_file(&tmp_path);
        return Err(err);
    }
    replace_file(&tmp_path, zip_path)?;
    Ok(())
}

fn build_markdown_zip(
    zip_path: &Path,
    markdown_path: &Path,
    markdown_images_dir: Option<&Path>,
    archive_root: String,
) -> Result<(), AppError> {
    if let Some(parent) = zip_path.parent() {
        std::fs::create_dir_all(parent)?;
    }
    let tmp_path = temp_zip_path(zip_path);
    let write_result = (|| -> Result<(), AppError> {
        let file = std::fs::File::create(&tmp_path)?;
        let mut zip = zip::ZipWriter::new(file);
        let options = FileOptions::default().compression_method(zip::CompressionMethod::Deflated);
        if markdown_path.exists() {
            add_file_to_zip(
                &mut zip,
                markdown_path,
                &format!("{archive_root}/full.md"),
                options,
            )?;
        }
        if let Some(images_dir) = markdown_images_dir {
            if images_dir.exists() && images_dir.is_dir() {
                for entry in WalkDir::new(images_dir).into_iter().filter_map(|e| e.ok()) {
                    if !entry.file_type().is_file() {
                        continue;
                    }
                    let rel = entry
                        .path()
                        .strip_prefix(images_dir)
                        .unwrap()
                        .to_string_lossy()
                        .replace('\\', "/");
                    add_file_to_zip(
                        &mut zip,
                        entry.path(),
                        &format!("{archive_root}/images/{rel}"),
                        options,
                    )?;
                }
            }
        }
        zip.finish()?;
        Ok(())
    })();
    if let Err(err) = write_result {
        let _ = std::fs::remove_file(&tmp_path);
        return Err(err);
    }
    replace_file(&tmp_path, zip_path)?;
    Ok(())
}

fn add_file_to_zip(
    zip: &mut zip::ZipWriter<std::fs::File>,
    path: &Path,
    archive_name: &str,
    options: FileOptions,
) -> Result<(), AppError> {
    let mut reader = BufReader::new(std::fs::File::open(path)?);
    zip.start_file(archive_name, options)?;
    std::io::copy(&mut reader, zip)?;
    Ok(())
}

fn temp_zip_path(zip_path: &Path) -> PathBuf {
    let file_name = zip_path
        .file_name()
        .and_then(|name| name.to_str())
        .unwrap_or("bundle.zip");
    zip_path.with_file_name(format!(
        ".{file_name}.tmp-{}-{}",
        std::process::id(),
        fastrand::u64(..)
    ))
}

fn replace_file(tmp_path: &Path, target_path: &Path) -> Result<(), AppError> {
    if std::fs::rename(tmp_path, target_path).is_ok() {
        return Ok(());
    }
    // On Windows, `rename` fails when the target already exists.
    if target_path.exists() {
        let _ = std::fs::remove_file(target_path);
    }
    if let Err(err) = std::fs::rename(tmp_path, target_path) {
        let _ = std::fs::remove_file(tmp_path);
        return Err(err.into());
    }
    Ok(())
}

fn markdown_zip_root(job: &JobSnapshot, include_job_dir: bool) -> String {
    if include_job_dir {
        format!("{}-markdown", job.job_id)
    } else {
        "markdown".to_string()
    }
}

#[cfg(test)]
mod tests {
    use super::build_bundle_for_job;
    use crate::db::Db;
    use crate::models::domain::{JobArtifacts, JobSnapshot, JobStatusKind};
    use crate::models::request::CreateJobInput;

    #[test]
    fn build_bundle_writes_only_downloads_zip_without_rendered_duplicate() {
        let root = std::env::temp_dir().join(format!(
            "retainpdf-bundle-nodup-{}",
            fastrand::u64(..)
        ));
        let data_root = root.join("data");
        let downloads_dir = data_root.join("downloads");
        let rendered_dir = data_root.join("jobs/job-b1/rendered");
        let markdown_dir = data_root.join("jobs/job-b1/md");
        std::fs::create_dir_all(&downloads_dir).unwrap();
        std::fs::create_dir_all(&rendered_dir).unwrap();
        std::fs::create_dir_all(&markdown_dir).unwrap();
        let pdf_path = rendered_dir.join("out.pdf");
        let md_path = markdown_dir.join("full.md");
        std::fs::write(&pdf_path, b"%PDF-1.7 sample-content").unwrap();
        std::fs::write(&md_path, b"# Title\nBody").unwrap();

        let db = Db::new(data_root.join("db/jobs.db"), data_root.clone());
        db.init().unwrap();
        let mut job = JobSnapshot::new("job-b1".into(), CreateJobInput::default(), Vec::new());
        job.status = JobStatusKind::Succeeded;
        job.artifacts = Some(JobArtifacts {
            job_root: Some(data_root.join("jobs/job-b1").to_string_lossy().into_owned()),
            output_pdf: Some(pdf_path.to_string_lossy().into_owned()),
            ..JobArtifacts::default()
        });
        db.save_job(&job).unwrap();

        let zip_path = build_bundle_for_job(&db, &data_root, &downloads_dir, &job)
            .expect("build bundle zip");
        assert_eq!(zip_path, downloads_dir.join("job-b1.zip"));
        assert!(zip_path.is_file());
        assert!(
            !rendered_dir.join("job-b1.zip").exists(),
            "rendered/<job_id>.zip duplicate must not be created"
        );

        let reader = std::fs::File::open(&zip_path).unwrap();
        let mut archive = zip::ZipArchive::new(reader).unwrap();
        assert_eq!(archive.len(), 2);
        assert!(archive.by_name("out.pdf").is_ok());
        assert!(archive.by_name("markdown/full.md").is_ok());

        let _ = std::fs::remove_dir_all(&root);
    }
}
