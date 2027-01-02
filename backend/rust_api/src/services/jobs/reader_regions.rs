use std::path::Path;

use serde_json::Value;

use crate::error::AppError;
use crate::models::api::{ReaderRegionBoxView, ReaderRegionItemView, ReaderRegionsView};
use crate::models::domain::JobSnapshot;

mod artifacts;
mod metadata;
mod value_extract;

use artifacts::{load_source_region_map, load_translation_manifest_pages};
pub(crate) use metadata::load_reader_metadata_view;
use value_extract::{
    bbox_from_value, canonical_item_id, markdown_from_item, region_type_from_item,
    source_text_from_item, translated_text_from_item, translation_status_from_item, value_string,
};

pub(crate) fn load_reader_regions_view(
    data_root: &Path,
    job: &JobSnapshot,
) -> Result<ReaderRegionsView, AppError> {
    let source_regions = load_source_region_map(data_root, job)?;
    let mut items = Vec::new();
    for (fallback_page_idx, page_items) in load_translation_manifest_pages(data_root, job)? {
        for item in page_items {
            let item_id = value_string(item.get("item_id"));
            if item_id.is_empty() {
                continue;
            }
            let translated_bbox = match bbox_from_value(item.get("bbox")) {
                Some(value) => value,
                None => continue,
            };
            let translated_page_idx = item
                .get("page_idx")
                .and_then(Value::as_i64)
                .unwrap_or(fallback_page_idx);
            let translated_text = translated_text_from_item(&item);
            let markdown = markdown_from_item(&item).or_else(|| translated_text.clone());
            let status = translation_status_from_item(&item);
            let source_region = source_regions
                .get(&item_id)
                .cloned()
                .or_else(|| source_regions.get(&canonical_item_id(&item_id)).cloned());
            let region_type = source_region
                .as_ref()
                .map(|region| region.region_type.clone())
                .filter(|value| !value.is_empty())
                .unwrap_or_else(|| region_type_from_item(&item));
            let source = source_region
                .map(|region| ReaderRegionBoxView {
                    page: region.page,
                    bbox: region.bbox,
                    unit: "pdf_point".to_string(),
                    origin: "top_left".to_string(),
                    text: region.text,
                })
                .unwrap_or_else(|| ReaderRegionBoxView {
                    page: translated_page_idx + 1,
                    bbox: translated_bbox.clone(),
                    unit: "pdf_point".to_string(),
                    origin: "top_left".to_string(),
                    text: source_text_from_item(&item),
                });
            items.push(ReaderRegionItemView {
                item_id,
                source,
                translated: ReaderRegionBoxView {
                    page: translated_page_idx + 1,
                    bbox: translated_bbox,
                    unit: "pdf_point".to_string(),
                    origin: "top_left".to_string(),
                    text: translated_text,
                },
                markdown,
                region_type,
                status,
            });
        }
    }
    Ok(ReaderRegionsView { items })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::models::domain::JobArtifacts;
    use crate::models::request::CreateJobInput;
    use serde_json::json;
    use std::time::Instant;

    #[test]
    fn reader_regions_handles_1169_pages_within_latency_and_size_budget() {
        let root = std::env::temp_dir().join(format!(
            "retainpdf-reader-regions-1169-{}",
            fastrand::u64(..)
        ));
        let job_root = root.join("jobs/job-1169");
        let ocr_dir = job_root.join("ocr/normalized");
        let trans_dir = job_root.join("translated");
        std::fs::create_dir_all(&ocr_dir).unwrap();
        std::fs::create_dir_all(&trans_dir).unwrap();

        let total_pages = 1169usize;
        let mut doc_pages = Vec::with_capacity(total_pages);
        let mut manifest_pages = Vec::with_capacity(total_pages);
        for page_idx in 0..total_pages {
            let page_no = page_idx + 1;
            let blocks = (0..10)
                .map(|block_idx| {
                    let block_id = format!("p{page_no:04}-b{block_idx:04}");
                    json!({
                        "block_id": block_id,
                        "bbox": [72.0, 72.0 + block_idx as f64 * 8.0, 520.0, 160.0 + block_idx as f64 * 8.0],
                        "text": format!("Source page {page_no} block {block_idx}"),
                        "type": "text"
                    })
                })
                .collect::<Vec<_>>();
            doc_pages.push(json!({
                "page_index": page_idx,
                "source_page_index": page_idx,
                "blocks": blocks
            }));
            let rel_name = format!("page-{page_no:03}-deepseek.json");
            let page_items = json!((0..10)
                .map(|block_idx| {
                    json!({
                        "item_id": format!("p{page_no:04}-b{block_idx:04}"),
                        "page_idx": page_idx,
                        "bbox": [72.0, 72.0 + block_idx as f64 * 8.0, 520.0, 160.0 + block_idx as f64 * 8.0],
                        "source_text": format!("Source page {page_no} block {block_idx}"),
                        "translated_text": format!("译文第 {page_no} 页块 {block_idx}"),
                        "status": "translated",
                        "type": "text"
                    })
                })
                .collect::<Vec<_>>());
            std::fs::write(
                trans_dir.join(&rel_name),
                serde_json::to_vec(&page_items).unwrap(),
            )
            .unwrap();
            manifest_pages.push(json!({
                "page_index": page_idx,
                "path": rel_name
            }));
        }
        std::fs::write(
            ocr_dir.join("document.v1.json"),
            serde_json::to_vec(&json!({ "pages": doc_pages })).unwrap(),
        )
        .unwrap();
        std::fs::write(
            trans_dir.join("translation-manifest.json"),
            serde_json::to_vec(&json!({ "pages": manifest_pages })).unwrap(),
        )
        .unwrap();

        let mut job = JobSnapshot::new("job-1169".into(), CreateJobInput::default(), vec![]);
        job.artifacts = Some(JobArtifacts {
            job_root: Some("jobs/job-1169".into()),
            normalized_document_json: Some("jobs/job-1169/ocr/normalized/document.v1.json".into()),
            translations_dir: Some("jobs/job-1169/translated".into()),
            ..JobArtifacts::default()
        });

        let started = Instant::now();
        let view = load_reader_regions_view(&root, &job).expect("load 1169 reader regions");
        let elapsed = started.elapsed();
        let serialized = serde_json::to_vec(&view).expect("serialize 1169 reader regions");
        eprintln!(
            "B5 reader_regions 1169-page benchmark: items={}, bytes={}, elapsed_ms={:.2}",
            view.items.len(),
            serialized.len(),
            elapsed.as_secs_f64() * 1000.0
        );

        assert_eq!(view.items.len(), total_pages * 10);
        assert_eq!(view.items[9980].item_id, "p0999-b0000");
        assert_eq!(view.items[9980].source.page, 999);
        assert_eq!(view.items[9990].item_id, "p1000-b0000");
        assert_eq!(view.items[9990].source.page, 1000);
        assert_eq!(view.items[11690 - 1].item_id, "p1169-b0009");
        assert_eq!(view.items[11690 - 1].translated.page, 1169);
        // Verify well within plan B5 threshold (<50 MiB response, <2s latency).
        assert!(
            serialized.len() < 50 * 1024 * 1024,
            "1169-page reader_regions JSON too large: {} bytes",
            serialized.len()
        );
        assert!(
            elapsed.as_secs_f64() < 2.0,
            "1169-page reader_regions took too long: {:?}",
            elapsed
        );

        let _ = std::fs::remove_dir_all(&root);
    }
}
