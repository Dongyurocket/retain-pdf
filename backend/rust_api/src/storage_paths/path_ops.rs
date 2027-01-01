use std::path::{Component, Path, PathBuf};

use anyhow::{bail, Result};

use crate::models::domain::{JobArtifacts, JobSnapshot};

use super::constants::LEGACY_LAYOUT_DIR_NAMES;

pub fn data_path_is_absolute(raw: &str) -> bool {
    let clean = raw.replace('\\', "/");
    Path::new(&clean).is_absolute()
        || clean.starts_with("//")
        || (clean.as_bytes().get(1) == Some(&b':') && clean.as_bytes().get(2) == Some(&b'/'))
}

pub fn normalize_relative_data_path(path: &Path) -> Result<String> {
    let mut parts = Vec::new();
    for component in path.components() {
        match component {
            Component::CurDir => {}
            Component::Normal(part) => parts.push(part.to_string_lossy().to_string()),
            Component::ParentDir => {
                bail!("parent-relative paths are not allowed: {}", path.display())
            }
            Component::RootDir | Component::Prefix(_) => {
                bail!("absolute paths are not allowed: {}", path.display())
            }
        }
    }
    if parts.is_empty() {
        bail!("path is empty");
    }
    Ok(parts.join("/"))
}

pub fn to_relative_data_path(data_root: &Path, path: &Path) -> Result<String> {
    let clean_path = portable_path(path);
    let clean_root = portable_path(data_root);
    let path = clean_path.as_path();
    let data_root = clean_root.as_path();
    // path 可能是三种形态之一:
    //   (a) DATA_ROOT 下的绝对文件系统路径(如 /abs/data/jobs/x);
    //   (b) 由 data_root 拼出来、但本身仍是相对的路径——当 DATA_ROOT 配成相对
    //       值(如 dev 环境的 `../../data`)时, uploads_dir.join(...) 会得到
    //       `../../data/uploads/x` 这种带 `..` 的相对路径;
    //   (c) 已经是作业相对路径(如 jobs/x/source.pdf)。
    // 先无条件尝试剥掉 data_root 前缀:(a)(b) 都会因此收敛成作业相对形态。
    if let Ok(relative) = path.strip_prefix(data_root) {
        return normalize_relative_data_path(relative);
    }
    // Already a clean data-root-relative path (e.g. "jobs/x/source.pdf").
    if !data_path_is_absolute(&path.to_string_lossy())
        && !path
            .components()
            .any(|component| matches!(component, Component::ParentDir))
    {
        return normalize_relative_data_path(path);
    }
    // Fallback: absolutize both sides (cwd-relative DATA_ROOT / stored path)
    // then strip. Covers mismatched absolute-vs-relative pairs after restarts.
    let absolute_root = absolutize_for_compare(data_root);
    let absolute_path = absolutize_for_compare(path);
    if let Ok(relative) = absolute_path.strip_prefix(&absolute_root) {
        return normalize_relative_data_path(relative);
    }
    bail!(
        "path is outside DATA_ROOT: {} (root={})",
        path.display(),
        data_root.display()
    )
}

fn portable_path(path: &Path) -> PathBuf {
    let raw = path.to_string_lossy().replace('\\', "/");
    let raw = if let Some(tail) = raw.strip_prefix("//?/UNC/") {
        format!("//{tail}")
    } else {
        raw.strip_prefix("//?/").unwrap_or(&raw).to_string()
    };
    PathBuf::from(raw)
}
fn absolutize_for_compare(path: &Path) -> PathBuf {
    let path = portable_path(path);
    portable_path(&canonicalize_existing_prefix(&path).unwrap_or(path))
}
/// Repair optional metadata from older versions and moved directories.
pub fn repair_job_artifacts(
    data_root: &Path,
    job_id: &str,
    artifacts: &mut JobArtifacts,
) -> Result<()> {
    for slot in [
        &mut artifacts.events_jsonl,
        &mut artifacts.previous_output_pdf,
        &mut artifacts.render_config_json,
    ] {
        let Some(raw) = slot.as_ref() else { continue };
        if let Ok(relative) = to_relative_data_path(data_root, &portable_path(Path::new(raw))) {
            *slot = Some(relative);
            continue;
        }
        let clean = raw.replace('\\', "/");
        let marker = format!("jobs/{job_id}/");
        *slot = clean
            .match_indices(&marker)
            .filter(|(index, _)| *index == 0 || clean.as_bytes()[index - 1] == b'/')
            .find_map(|(index, _)| normalize_relative_data_path(Path::new(&clean[index..])).ok());
    }
    normalize_job_artifacts_for_storage(data_root, artifacts)
}

pub fn resolve_data_path(data_root: &Path, raw: &str) -> Result<PathBuf> {
    let path = PathBuf::from(raw);
    if path.is_absolute() {
        ensure_inside_data_root(data_root, &path)?;
        return Ok(path);
    }
    let resolved = data_root.join(normalize_relative_data_path(&path)?);
    ensure_inside_data_root(data_root, &resolved)?;
    Ok(resolved)
}

fn ensure_inside_data_root(data_root: &Path, path: &Path) -> Result<()> {
    let root = canonicalize_existing_prefix(data_root)?;
    let candidate = canonicalize_existing_prefix(path)?;
    if !candidate.starts_with(&root) {
        bail!(
            "path is outside DATA_ROOT: {} (root={})",
            path.display(),
            data_root.display()
        );
    }
    Ok(())
}

fn canonicalize_existing_prefix(path: &Path) -> Result<PathBuf> {
    let absolute = if path.is_absolute() {
        path.to_path_buf()
    } else {
        std::env::current_dir()?.join(path)
    };
    let mut existing = absolute.as_path();
    let mut suffix = Vec::new();
    while existing.symlink_metadata().is_err() {
        let name = existing
            .file_name()
            .ok_or_else(|| anyhow::anyhow!("cannot resolve path {}", path.display()))?;
        suffix.push(name.to_os_string());
        existing = existing
            .parent()
            .ok_or_else(|| anyhow::anyhow!("cannot resolve path {}", path.display()))?;
    }
    let mut resolved = existing.canonicalize()?;
    for part in suffix.into_iter().rev() {
        resolved.push(part);
    }
    Ok(resolved)
}

pub fn normalize_job_paths_for_storage(data_root: &Path, job: &mut JobSnapshot) -> Result<()> {
    let Some(artifacts) = job.artifacts.as_mut() else {
        return Ok(());
    };
    normalize_job_artifacts_for_storage(data_root, artifacts)
}

pub fn normalize_job_artifacts_for_storage(
    data_root: &Path,
    artifacts: &mut JobArtifacts,
) -> Result<()> {
    normalize_optional_path(data_root, &mut artifacts.job_root)?;
    normalize_optional_path(data_root, &mut artifacts.source_pdf)?;
    normalize_optional_path(data_root, &mut artifacts.layout_json)?;
    normalize_optional_path(data_root, &mut artifacts.normalized_document_json)?;
    normalize_optional_path(data_root, &mut artifacts.normalization_report_json)?;
    normalize_optional_path(data_root, &mut artifacts.provider_raw_dir)?;
    normalize_optional_path(data_root, &mut artifacts.provider_zip)?;
    normalize_optional_path(data_root, &mut artifacts.provider_summary_json)?;
    normalize_optional_path(data_root, &mut artifacts.translations_dir)?;
    normalize_optional_path(data_root, &mut artifacts.output_pdf)?;
    normalize_optional_path(data_root, &mut artifacts.previous_output_pdf)?;
    normalize_optional_path(data_root, &mut artifacts.cover_image_path)?;
    normalize_optional_path(data_root, &mut artifacts.thumbnail_image_path)?;
    normalize_optional_path(data_root, &mut artifacts.summary)?;
    normalize_optional_path(data_root, &mut artifacts.render_config_json)?;
    normalize_optional_path(data_root, &mut artifacts.events_jsonl)?;
    if let Some(diagnostics) = artifacts.ocr_provider_diagnostics.as_mut() {
        normalize_optional_path(data_root, &mut diagnostics.artifacts.provider_result_json)?;
        normalize_optional_path(data_root, &mut diagnostics.artifacts.provider_bundle_zip)?;
        normalize_optional_path(data_root, &mut diagnostics.artifacts.layout_json)?;
        normalize_optional_path(
            data_root,
            &mut diagnostics.artifacts.normalized_document_json,
        )?;
        normalize_optional_path(
            data_root,
            &mut diagnostics.artifacts.normalization_report_json,
        )?;
    }
    Ok(())
}

pub fn job_uses_legacy_output_layout(job: &JobSnapshot, data_root: &Path) -> bool {
    let Some(job_root) = job
        .artifacts
        .as_ref()
        .and_then(|artifacts| artifacts.job_root.as_ref())
    else {
        return false;
    };
    let Ok(root) = resolve_data_path(data_root, job_root) else {
        return false;
    };
    LEGACY_LAYOUT_DIR_NAMES
        .iter()
        .any(|name| root.join(name).exists())
}

pub fn job_uses_legacy_path_storage(job: &JobSnapshot) -> bool {
    let Some(artifacts) = job.artifacts.as_ref() else {
        return false;
    };
    let top_level_paths = [
        artifacts.job_root.as_deref(),
        artifacts.source_pdf.as_deref(),
        artifacts.layout_json.as_deref(),
        artifacts.normalized_document_json.as_deref(),
        artifacts.normalization_report_json.as_deref(),
        artifacts.provider_raw_dir.as_deref(),
        artifacts.provider_zip.as_deref(),
        artifacts.provider_summary_json.as_deref(),
        artifacts.translations_dir.as_deref(),
        artifacts.output_pdf.as_deref(),
        artifacts.previous_output_pdf.as_deref(),
        artifacts.cover_image_path.as_deref(),
        artifacts.thumbnail_image_path.as_deref(),
        artifacts.summary.as_deref(),
        artifacts.render_config_json.as_deref(),
        artifacts.events_jsonl.as_deref(),
    ];
    if top_level_paths
        .into_iter()
        .flatten()
        .any(data_path_is_absolute)
    {
        return true;
    }
    artifacts
        .ocr_provider_diagnostics
        .as_ref()
        .map(|diagnostics| {
            [
                diagnostics.artifacts.provider_result_json.as_deref(),
                diagnostics.artifacts.provider_bundle_zip.as_deref(),
                diagnostics.artifacts.layout_json.as_deref(),
                diagnostics.artifacts.normalized_document_json.as_deref(),
                diagnostics.artifacts.normalization_report_json.as_deref(),
            ]
            .into_iter()
            .flatten()
            .any(data_path_is_absolute)
        })
        .unwrap_or(false)
}

fn normalize_optional_path(data_root: &Path, slot: &mut Option<String>) -> Result<()> {
    let Some(value) = slot
        .as_ref()
        .map(|item| item.trim())
        .filter(|item| !item.is_empty())
    else {
        return Ok(());
    };
    let relative = to_relative_data_path(data_root, Path::new(value))?;
    resolve_data_path(data_root, &relative)?;
    *slot = Some(relative);
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn normalize_job_artifacts_includes_events_jsonl() {
        let root =
            std::env::temp_dir().join(format!("rust-api-path-ops-events-{}", fastrand::u64(..)));
        let data_root = root.join("data");
        std::fs::create_dir_all(&data_root).unwrap();
        let abs_events = data_root.join("jobs/job-1/logs/pipeline_events.jsonl");

        let mut artifacts = JobArtifacts {
            events_jsonl: Some(abs_events.to_string_lossy().to_string()),
            ..JobArtifacts::default()
        };
        normalize_job_artifacts_for_storage(&data_root, &mut artifacts).expect("normalize");
        assert_eq!(
            artifacts.events_jsonl.as_deref(),
            Some("jobs/job-1/logs/pipeline_events.jsonl")
        );

        let _ = std::fs::remove_dir_all(&root);
    }
}

#[cfg(test)]
mod compatibility_tests {
    use super::*;

    #[test]
    fn strips_verbatim_drive_unc_and_mixed_separators() {
        assert_eq!(
            portable_path(Path::new(r"\\?\C:\data/jobs\one")),
            PathBuf::from("C:/data/jobs/one")
        );
        assert_eq!(
            portable_path(Path::new(r"\\?\UNC\server\share/data\jobs\one")),
            PathBuf::from("//server/share/data/jobs/one")
        );
    }

    #[test]
    fn repairs_only_exact_job_suffixes_without_parent_traversal() {
        let root = std::env::temp_dir().join(format!("artifact-repair-{}", fastrand::u64(..)));
        std::fs::create_dir_all(&root).unwrap();
        for raw in [
            "/old/jobs/another/logs/events.jsonl",
            "/old/notjobs/job/logs/events.jsonl",
            "/old/jobs/job/../../escape",
        ] {
            let mut artifacts = JobArtifacts {
                events_jsonl: Some(raw.to_string()),
                ..Default::default()
            };
            repair_job_artifacts(&root, "job", &mut artifacts).unwrap();
            assert!(artifacts.events_jsonl.is_none(), "{raw}");
        }
        let mut artifacts = JobArtifacts {
            output_pdf: Some("/old/jobs/job/rendered/out.pdf".to_string()),
            ..Default::default()
        };
        assert!(repair_job_artifacts(&root, "job", &mut artifacts).is_err());
        let _ = std::fs::remove_dir_all(root);
    }

    #[test]
    fn canonical_existing_prefix_handles_missing_leaf_and_verbatim_root() {
        let root =
            std::env::temp_dir().join(format!("artifact-missing-leaf-{}", fastrand::u64(..)));
        std::fs::create_dir_all(&root).unwrap();
        let canonical = root.canonicalize().unwrap();
        assert_eq!(
            to_relative_data_path(&canonical, &root.join("jobs/job/missing/out.pdf")).unwrap(),
            "jobs/job/missing/out.pdf"
        );
        let _ = std::fs::remove_dir_all(root);
    }
}
