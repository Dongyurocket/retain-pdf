use std::collections::BTreeSet;
use std::path::{Path, PathBuf};
use std::time::UNIX_EPOCH;

use serde_json::Value;
use sha2::{Digest, Sha256};

use crate::error::AppError;
use crate::models::domain::JobSnapshot;
use crate::storage_paths::{resolve_normalized_document, resolve_translation_manifest};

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
    let page_map = resolve_side_by_side_page_map(data_root, job, source_pdf, translated_pdf);
    let cache_tag = compute_side_by_side_cache_tag(
        job,
        source_pdf,
        translated_pdf,
        page_map.as_deref(),
    );
    let output_pdf = output_dir.join(format!("{}-side-by-side-{cache_tag}.pdf", job.job_id));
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
                page_map.as_deref(),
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
    page_map: Option<&[usize]>,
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
    let args = build_side_by_side_command_args(source_pdf, translated_pdf, &tmp_pdf, page_map);
    let status = std::process::Command::new(python_bin)
        .arg(&script)
        .args(&args)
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

fn build_side_by_side_command_args(
    source_pdf: &Path,
    translated_pdf: &Path,
    output_pdf: &Path,
    page_map: Option<&[usize]>,
) -> Vec<String> {
    let mut args = vec![
        "--source-pdf".to_string(),
        source_pdf.to_string_lossy().into_owned(),
        "--translated-pdf".to_string(),
        translated_pdf.to_string_lossy().into_owned(),
        "--output-pdf".to_string(),
        output_pdf.to_string_lossy().into_owned(),
    ];
    if let Some(map) = page_map.filter(|items| !items.is_empty()) {
        if let Ok(encoded) = serde_json::to_string(map) {
            args.push("--page-map".to_string());
            args.push(encoded);
        }
    }
    args
}

fn compute_side_by_side_cache_tag(
    job: &JobSnapshot,
    source_pdf: &Path,
    translated_pdf: &Path,
    page_map: Option<&[usize]>,
) -> String {
    let mut hasher = Sha256::new();
    hasher.update(job.job_id.as_bytes());
    hasher.update(b"\0");
    hasher.update(job.execution_generation.to_le_bytes());
    hasher.update(b"\0");
    for path in [source_pdf, translated_pdf] {
        if let Ok(meta) = std::fs::metadata(path) {
            hasher.update(meta.len().to_le_bytes());
            if let Ok(modified) = meta.modified() {
                if let Ok(duration) = modified.duration_since(UNIX_EPOCH) {
                    hasher.update(duration.as_nanos().to_le_bytes());
                }
            }
        }
        hasher.update(b"\0");
    }
    if let Some(map) = page_map {
        for idx in map {
            hasher.update((*idx as u64).to_le_bytes());
        }
    }
    let digest = hasher.finalize();
    let mut hex = String::with_capacity(12);
    for byte in &digest[..6] {
        use std::fmt::Write;
        let _ = write!(hex, "{byte:02x}");
    }
    hex
}

/// Resolves an explicit 0-based `source_page_index` list aligned to each page
/// of `translated_pdf`. Returns `None` when the source and translated PDFs are
/// already 1:1 (including when `source_pdf` was pre-extracted to the selected
/// subset) so no double-mapping can happen.
pub(crate) fn resolve_side_by_side_page_map(
    data_root: &Path,
    job: &JobSnapshot,
    source_pdf: &Path,
    translated_pdf: &Path,
) -> Option<Vec<usize>> {
    let source_pages = pdf_page_count(source_pdf)?;
    let translated_pages = pdf_page_count(translated_pdf)?;
    if source_pages == 0 || translated_pages == 0 {
        return None;
    }
    // If source_pdf was already subset-extracted to match translated_pdf's page count,
    // physical indices are already 1:1; do not apply original page ranges a second time.
    if source_pages == translated_pages {
        return None;
    }
    if let Some(manifest_path) = resolve_translation_manifest(job, data_root) {
        if let Some(map) = extract_page_map_from_json(&manifest_path, source_pages, translated_pages)
        {
            return Some(map);
        }
    }
    if let Some(normalized_path) = resolve_normalized_document(job, data_root) {
        if let Some(map) =
            extract_page_map_from_json(&normalized_path, source_pages, translated_pages)
        {
            return Some(map);
        }
    }
    let raw_ranges = if !job.request_payload.original_page_ranges.trim().is_empty() {
        job.request_payload.original_page_ranges.as_str()
    } else {
        job.request_payload.ocr.page_ranges.as_str()
    };
    if let Some(map) = parse_zero_based_page_ranges(raw_ranges, source_pages) {
        if map.len() == translated_pages {
            return Some(map);
        }
    }
    let start = job.request_payload.translation.start_page;
    let end = job.request_payload.translation.end_page;
    if start >= 1 && end >= start && (end as usize) <= source_pages {
        let map: Vec<usize> = ((start as usize - 1)..(end as usize)).collect();
        if map.len() == translated_pages {
            return Some(map);
        }
    }
    None
}

fn pdf_page_count(path: &Path) -> Option<usize> {
    lopdf::Document::load(path)
        .ok()
        .map(|doc| doc.get_pages().len())
}

fn extract_page_map_from_json(
    path: &Path,
    source_pages: usize,
    translated_pages: usize,
) -> Option<Vec<usize>> {
    let text = std::fs::read_to_string(path).ok()?;
    let payload: Value = serde_json::from_str(&text).ok()?;
    if let Some(explicit) = payload.get("source_page_map").and_then(Value::as_array) {
        let map: Option<Vec<usize>> = explicit
            .iter()
            .map(|value| value.as_u64().map(|v| v as usize))
            .collect();
        if let Some(map) = map {
            if map.len() == translated_pages && map.iter().all(|&idx| idx < source_pages) {
                return Some(map);
            }
        }
    }
    let pages = payload.get("pages").and_then(Value::as_array)?;
    if pages.len() != translated_pages {
        return None;
    }
    let mut map = Vec::with_capacity(pages.len());
    for page in pages {
        let source_idx = page
            .get("source_page_index")
            .and_then(Value::as_u64)
            .or_else(|| {
                page.get("source_page_number")
                    .and_then(Value::as_u64)
                    .and_then(|v| v.checked_sub(1))
            })
            .or_else(|| page.get("page_index").and_then(Value::as_u64))?;
        let idx = source_idx as usize;
        if idx >= source_pages {
            return None;
        }
        map.push(idx);
    }
    Some(map)
}

fn parse_zero_based_page_ranges(spec: &str, total_pages: usize) -> Option<Vec<usize>> {
    let trimmed = spec.trim();
    if trimmed.is_empty() || total_pages == 0 {
        return None;
    }
    let mut pages = BTreeSet::new();
    for raw_part in trimmed.split(',') {
        let part = raw_part.trim();
        if part.is_empty() {
            continue;
        }
        if let Some((start_raw, end_raw)) = part.split_once('-') {
            let start: usize = start_raw.trim().parse().ok()?;
            let end: usize = end_raw.trim().parse().ok()?;
            if start == 0 || end < start || end > total_pages {
                return None;
            }
            for page in start..=end {
                pages.insert(page - 1);
            }
        } else {
            let page: usize = part.parse().ok()?;
            if page == 0 || page > total_pages {
                return None;
            }
            pages.insert(page - 1);
        }
    }
    if pages.is_empty() {
        None
    } else {
        Some(pages.into_iter().collect())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::models::domain::JobArtifacts;
    use crate::models::request::CreateJobInput;
    use lopdf::{dictionary, Document};

    fn write_blank_pdf(path: &Path, page_count: usize) {
        let mut doc = Document::with_version("1.5");
        let pages_id = doc.new_object_id();
        let mut kids = Vec::new();
        for _ in 0..page_count {
            let page_id = doc.add_object(dictionary! {
                "Type" => "Page",
                "Parent" => pages_id,
                "MediaBox" => vec![0.into(), 0.into(), 595.into(), 842.into()],
            });
            kids.push(page_id.into());
        }
        doc.objects.insert(
            pages_id,
            lopdf::Object::Dictionary(dictionary! {
                "Type" => "Pages",
                "Kids" => kids,
                "Count" => page_count as i64,
            }),
        );
        let catalog_id = doc.add_object(dictionary! {
            "Type" => "Catalog",
            "Pages" => pages_id,
        });
        doc.trailer.set("Root", catalog_id);
        if let Some(parent) = path.parent() {
            std::fs::create_dir_all(parent).unwrap();
        }
        doc.save(path).unwrap();
    }

    #[test]
    fn resolves_partial_page_map_from_ranges_and_avoids_double_mapping_subset_source() {
        let root = std::env::temp_dir().join(format!("retainpdf-sbs-map-{}", fastrand::u64(..)));
        let source_5 = root.join("source5.pdf");
        let source_2 = root.join("source2.pdf");
        let translated_2 = root.join("translated2.pdf");
        write_blank_pdf(&source_5, 5);
        write_blank_pdf(&source_2, 2);
        write_blank_pdf(&translated_2, 2);

        let mut input = CreateJobInput::default();
        input.ocr.page_ranges = "2,5".to_string();
        let job = JobSnapshot::new("job-sbs".into(), input, Vec::new());

        let map = resolve_side_by_side_page_map(&root, &job, &source_5, &translated_2);
        assert_eq!(map, Some(vec![1, 4]));

        let args = build_side_by_side_command_args(
            &source_5,
            &translated_2,
            &root.join("out.pdf"),
            map.as_deref(),
        );
        assert!(args.windows(2).any(|pair| pair[0] == "--page-map" && pair[1] == "[1,4]"));

        // Pre-extracted source with same page count as translated PDF must NOT double-map.
        assert_eq!(
            resolve_side_by_side_page_map(&root, &job, &source_2, &translated_2),
            None
        );

        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn cache_tag_changes_with_page_map_and_execution_generation() {
        let root = std::env::temp_dir().join(format!("retainpdf-sbs-tag-{}", fastrand::u64(..)));
        let source = root.join("source.pdf");
        let translated = root.join("translated.pdf");
        write_blank_pdf(&source, 5);
        write_blank_pdf(&translated, 2);

        let mut job = JobSnapshot::new("job-sbs-tag".into(), CreateJobInput::default(), Vec::new());
        job.artifacts = Some(JobArtifacts::default());
        let tag_a = compute_side_by_side_cache_tag(&job, &source, &translated, Some(&[1, 4]));
        let tag_b = compute_side_by_side_cache_tag(&job, &source, &translated, Some(&[0, 2]));
        assert_ne!(tag_a, tag_b);

        job.execution_generation += 1;
        let tag_c = compute_side_by_side_cache_tag(&job, &source, &translated, Some(&[1, 4]));
        assert_ne!(tag_a, tag_c);

        let _ = std::fs::remove_dir_all(&root);
    }
}
