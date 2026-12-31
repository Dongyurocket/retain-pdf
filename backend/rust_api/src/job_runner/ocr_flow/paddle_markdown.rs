use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::sync::OnceLock;

use anyhow::{anyhow, Context, Result};
use base64::engine::general_purpose::STANDARD;
use base64::Engine;
use regex::{Captures, Regex};
use reqwest::Client;
use serde_json::Value;

use crate::ocr_provider::paddle::PaddleProviderError;

static PADDLE_IMAGE_KEY_SRC_RE: OnceLock<Regex> = OnceLock::new();
static PADDLE_IMAGE_SRC_REWRITE_RE: OnceLock<Regex> = OnceLock::new();
static PADDLE_CENTERED_IMG_DIV_RE: OnceLock<Regex> = OnceLock::new();
static PADDLE_IMG_TAG_RE: OnceLock<Regex> = OnceLock::new();
static PADDLE_IMG_ATTR_RE: OnceLock<Regex> = OnceLock::new();

const PADDLE_BLOCK_ID_STRIDE_PER_PAGE: i64 = 1000;

pub(super) fn validate_paddle_payload_page_count(
    payload: &Value,
    expected_pages: usize,
    trace_id: Option<&str>,
) -> Result<()> {
    let returned = payload
        .get("layoutParsingResults")
        .and_then(Value::as_array)
        .map(Vec::len)
        .unwrap_or(0);
    if returned < expected_pages {
        return Err(anyhow::Error::new(PaddleProviderError::invalid_response(
            "download",
            format!("Paddle OCR returned {returned} page(s), expected {expected_pages}"),
            trace_id,
        )));
    }
    Ok(())
}

pub(super) fn merge_paddle_chunk_payloads(
    chunks: Vec<(u32, u32, serde_json::Value)>,
) -> Result<serde_json::Value> {
    let mut layout = Vec::new();
    let mut page_metadata = Vec::new();
    let mut chunk_metadata = Vec::new();
    let mut data_info = serde_json::Map::new();
    let mut expected_total_pages: usize = 0;
    let mut data_info_complete = true;

    for (start_page, end_page, mut payload) in chunks {
        let expected_pages = end_page.saturating_sub(start_page) as usize;
        expected_total_pages += expected_pages;
        if data_info.is_empty() {
            data_info = payload
                .get("dataInfo")
                .and_then(serde_json::Value::as_object)
                .cloned()
                .unwrap_or_default();
        }
        let chunk_pages = payload
            .get_mut("layoutParsingResults")
            .and_then(serde_json::Value::as_array_mut)
            .map(std::mem::take)
            .unwrap_or_default();
        if chunk_pages.len() < expected_pages {
            let trace_id = payload
                .get("_meta")
                .and_then(|meta| meta.get("traceId"))
                .and_then(Value::as_str)
                .filter(|value| !value.trim().is_empty());
            return Err(anyhow::Error::new(PaddleProviderError::invalid_response(
                "download",
                format!(
                    "Paddle OCR returned {} page(s) for requested pages {}-{} (expected {})",
                    chunk_pages.len(),
                    start_page + 1,
                    end_page,
                    expected_pages
                ),
                trace_id,
            )));
        }
        let returned_pages = chunk_pages.len();
        for (local_index, mut page) in chunk_pages.into_iter().enumerate() {
            let global_index = start_page as usize + local_index;
            if let Some(object) = page.as_object_mut() {
                for key in ["pageIndex", "page_index", "page_idx"] {
                    if object.contains_key(key) {
                        object.insert(key.to_string(), serde_json::json!(global_index));
                    }
                }
                for key in ["pageNo", "page_no", "pageNumber"] {
                    if object.contains_key(key) {
                        object.insert(key.to_string(), serde_json::json!(global_index + 1));
                    }
                }
                if let Some(blocks) = object
                    .get_mut("prunedResult")
                    .and_then(serde_json::Value::as_object_mut)
                    .and_then(|result| result.get_mut("parsing_res_list"))
                    .and_then(serde_json::Value::as_array_mut)
                {
                    let offset = i64::from(start_page) * PADDLE_BLOCK_ID_STRIDE_PER_PAGE;
                    for block in blocks {
                        if let Some(block) = block.as_object_mut() {
                            for key in ["global_block_id", "global_group_id"] {
                                if let Some(id) = block.get(key).and_then(serde_json::Value::as_i64)
                                {
                                    block.insert(key.to_string(), serde_json::json!(id + offset));
                                }
                            }
                        }
                    }
                }
            }
            layout.push(page);
        }
        let chunk_page_meta = payload
            .get("dataInfo")
            .and_then(|info| info.get("pages"))
            .and_then(serde_json::Value::as_array);
        match chunk_page_meta {
            Some(pages) if pages.len() >= returned_pages => {
                page_metadata.extend(pages.iter().take(returned_pages).cloned());
            }
            Some(pages) => {
                data_info_complete = false;
                page_metadata.extend(pages.iter().cloned());
                for _ in pages.len()..returned_pages {
                    page_metadata.push(Value::Object(Default::default()));
                }
            }
            None => {
                data_info_complete = false;
                for _ in 0..returned_pages {
                    page_metadata.push(Value::Object(Default::default()));
                }
            }
        }
        if let Some(meta) = payload.get("_meta").and_then(serde_json::Value::as_object) {
            chunk_metadata.push(serde_json::Value::Object(meta.clone()));
        }
    }
    data_info.remove("pages");
    data_info.insert(
        "numPages".to_string(),
        serde_json::json!(expected_total_pages.max(layout.len())),
    );
    data_info.insert("pages".to_string(), serde_json::Value::Array(page_metadata));
    let mut meta = BTreeMap::new();
    meta.insert("source".to_string(), serde_json::json!("paddle_jsonl"));
    meta.insert(
        "transport".to_string(),
        serde_json::json!("chunked_local_upload"),
    );
    meta.insert(
        "chunks".to_string(),
        serde_json::Value::Array(chunk_metadata),
    );
    meta.insert(
        "expectedPages".to_string(),
        serde_json::json!(expected_total_pages),
    );
    meta.insert(
        "dataInfoComplete".to_string(),
        serde_json::json!(
            data_info_complete
                && data_info
                    .get("pages")
                    .and_then(serde_json::Value::as_array)
                    .is_some_and(|pages| pages.len() == layout.len())
        ),
    );
    Ok(serde_json::json!({
        "layoutParsingResults": layout,
        "dataInfo": serde_json::Value::Object(data_info),
        "_meta": meta,
    }))
}

pub(super) async fn materialize_paddle_markdown_artifacts(
    payload: &Value,
    job_root: &Path,
) -> Result<Option<PathBuf>> {
    let Some(layout_results) = payload
        .get("layoutParsingResults")
        .and_then(Value::as_array)
    else {
        return Ok(None);
    };
    if layout_results.is_empty() {
        return Ok(None);
    }

    let markdown_dir = job_root.join("md");
    let images_root = markdown_dir.join("images");
    let http = Client::new();
    let mut page_texts = Vec::new();
    let mut wrote_anything = false;

    for (page_idx, page_payload) in layout_results.iter().enumerate() {
        let Some(markdown) = page_payload.get("markdown").and_then(Value::as_object) else {
            continue;
        };
        let text = markdown
            .get("text")
            .and_then(Value::as_str)
            .unwrap_or("")
            .trim()
            .to_string();
        let images = markdown.get("images").and_then(Value::as_object);
        if text.is_empty() && images.is_none() {
            continue;
        }

        let mut remapped_text = text;
        if let Some(images) = images {
            for (raw_rel_path, raw_payload) in images {
                let rel_path = raw_rel_path.trim().trim_start_matches('/');
                if rel_path.is_empty() {
                    continue;
                }
                // Preserve the provider-returned relative path shape under md/images.
                // The page prefix prevents multi-page jobs from colliding on identical image names.
                let target_rel = paddle_markdown_target_rel_path_for_image_key(
                    rel_path,
                    &remapped_text,
                    page_idx + 1,
                );
                let markdown_rel = PathBuf::from("images").join(&target_rel);
                let target_path = images_root.join(&target_rel);
                let image_bytes = decode_markdown_image_payload(&http, raw_payload).await?;
                if let Some(parent) = target_path.parent() {
                    tokio::fs::create_dir_all(parent).await?;
                }
                tokio::fs::write(&target_path, image_bytes)
                    .await
                    .with_context(|| format!("failed to write {}", target_path.display()))?;
                if !is_page_prefixed_alias(&target_rel.to_string_lossy(), rel_path) {
                    remapped_text =
                        remapped_text.replace(rel_path, &markdown_rel.to_string_lossy());
                }
                wrote_anything = true;
            }
        }
        remapped_text = normalize_paddle_markdown_images(&remapped_text, page_idx + 1);

        if !remapped_text.trim().is_empty() {
            page_texts.push(remapped_text.trim().to_string());
            wrote_anything = true;
        }
    }

    if !wrote_anything {
        return Ok(None);
    }

    tokio::fs::create_dir_all(&markdown_dir).await?;
    let full_md_path = markdown_dir.join("full.md");
    let mut content = page_texts.join("\n\n");
    if !content.ends_with('\n') {
        content.push('\n');
    }
    tokio::fs::write(&full_md_path, content)
        .await
        .with_context(|| format!("failed to write {}", full_md_path.display()))?;
    Ok(Some(full_md_path))
}

fn paddle_markdown_target_rel_path(rel_path: &str, page_index: usize) -> PathBuf {
    let normalized = rel_path.trim().trim_start_matches('/').replace('\\', "/");
    if normalized
        .split_once('/')
        .map(|(prefix, _)| is_page_prefix(prefix))
        .unwrap_or_else(|| is_page_prefix(&normalized))
    {
        return PathBuf::from(normalized);
    }
    PathBuf::from(format!("page-{page_index}")).join(normalized)
}

fn paddle_markdown_target_rel_path_for_image_key(
    rel_path: &str,
    markdown_text: &str,
    page_index: usize,
) -> PathBuf {
    let normalized = rel_path.trim().trim_start_matches('/').replace('\\', "/");
    if normalized
        .split_once('/')
        .map(|(prefix, _)| is_page_prefix(prefix))
        .unwrap_or_else(|| is_page_prefix(&normalized))
    {
        return PathBuf::from(normalized);
    }
    let re = PADDLE_IMAGE_KEY_SRC_RE.get_or_init(|| {
        Regex::new(r#"(?i)<img\b[^>]*\bsrc=["']([^"']+)["']"#).expect("valid img src regex")
    });
    for captures in re.captures_iter(markdown_text) {
        let src = captures[1]
            .trim()
            .trim_start_matches('/')
            .replace('\\', "/");
        if src.ends_with(&normalized)
            && src
                .split_once('/')
                .map(|(prefix, _)| is_page_prefix(prefix))
                .unwrap_or_else(|| is_page_prefix(&src))
        {
            return PathBuf::from(src);
        }
    }
    paddle_markdown_target_rel_path(&normalized, page_index)
}

fn paddle_markdown_rel_src_path(src: &str, page_index: usize) -> String {
    let normalized = src.trim().trim_start_matches('/').replace('\\', "/");
    if normalized.is_empty()
        || normalized.starts_with("http://")
        || normalized.starts_with("https://")
        || normalized.starts_with("data:")
    {
        return normalized;
    }
    if normalized.starts_with("images/") {
        return normalized;
    }
    PathBuf::from("images")
        .join(paddle_markdown_target_rel_path(&normalized, page_index))
        .to_string_lossy()
        .replace('\\', "/")
}

fn rewrite_paddle_markdown_image_srcs(text: &str, page_index: usize) -> String {
    let re = PADDLE_IMAGE_SRC_REWRITE_RE.get_or_init(|| {
        Regex::new(r#"(?i)(<img\b[^>]*\bsrc=["'])([^"']+)(["'])"#).expect("valid img src regex")
    });
    re.replace_all(text, |captures: &Captures<'_>| {
        format!(
            "{}{}{}",
            &captures[1],
            paddle_markdown_rel_src_path(&captures[2], page_index),
            &captures[3]
        )
    })
    .into_owned()
}

fn normalize_paddle_markdown_images(text: &str, page_index: usize) -> String {
    let rewritten = rewrite_paddle_markdown_image_srcs(text, page_index);
    let centered_div_re = PADDLE_CENTERED_IMG_DIV_RE.get_or_init(|| {
        Regex::new(
            r#"(?i)<div\s+style=["']text-align:\s*center;?["']\s*>\s*(<img\b[^>]*>)\s*</div>"#,
        )
        .expect("valid centered img div regex")
    });
    let without_center_div = centered_div_re.replace_all(&rewritten, |captures: &Captures<'_>| {
        markdown_image_from_img_tag(&captures[1])
    });
    let img_re = PADDLE_IMG_TAG_RE
        .get_or_init(|| Regex::new(r#"(?i)<img\b([^>]*)>"#).expect("valid img tag regex"));
    img_re
        .replace_all(&without_center_div, |captures: &Captures<'_>| {
            markdown_image_from_attrs(&captures[1])
        })
        .into_owned()
}

fn markdown_image_from_img_tag(img_tag: &str) -> String {
    let img_re = PADDLE_IMG_TAG_RE
        .get_or_init(|| Regex::new(r#"(?i)<img\b([^>]*)>"#).expect("valid img tag regex"));
    let Some(captures) = img_re.captures(img_tag) else {
        return img_tag.to_string();
    };
    markdown_image_from_attrs(&captures[1])
}

fn markdown_image_from_attrs(attrs_text: &str) -> String {
    let attr_re = PADDLE_IMG_ATTR_RE.get_or_init(|| {
        Regex::new(r#"([A-Za-z_:][-A-Za-z0-9_:.]*)\s*=\s*["']([^"']*)["']"#)
            .expect("valid html attr regex")
    });
    let mut src = String::new();
    let mut alt = String::from("Image");
    for captures in attr_re.captures_iter(attrs_text) {
        let key = captures[1].to_ascii_lowercase();
        if key == "src" {
            src = captures[2].trim().to_string();
        } else if key == "alt" {
            let value = captures[2].trim();
            if !value.is_empty() {
                alt = value.to_string();
            }
        }
    }
    if src.is_empty() {
        return format!("<img{attrs_text}>");
    }
    let escaped_alt = alt.replace('[', r"\[").replace(']', r"\]");
    format!("![{escaped_alt}]({src})")
}

fn is_page_prefixed_alias(target_rel_path: &str, source_rel_path: &str) -> bool {
    let target = target_rel_path
        .trim()
        .trim_start_matches('/')
        .replace('\\', "/");
    let source = source_rel_path
        .trim()
        .trim_start_matches('/')
        .replace('\\', "/");
    target != source
        && target.ends_with(&source)
        && target
            .split_once('/')
            .map(|(prefix, _)| is_page_prefix(prefix))
            .unwrap_or_else(|| is_page_prefix(&target))
}

fn is_page_prefix(value: &str) -> bool {
    let Some(number) = value.strip_prefix("page-") else {
        return false;
    };
    !number.is_empty() && number.chars().all(|ch| ch.is_ascii_digit())
}

async fn decode_markdown_image_payload(http: &Client, raw_payload: &Value) -> Result<Vec<u8>> {
    let payload = raw_payload
        .as_str()
        .map(str::trim)
        .filter(|value| !value.is_empty())
        .ok_or_else(|| anyhow!("empty paddle markdown image payload"))?;

    if payload.starts_with("http://") || payload.starts_with("https://") {
        let response = http
            .get(payload)
            .send()
            .await
            .with_context(|| format!("failed to download markdown image {payload}"))?
            .error_for_status()
            .with_context(|| format!("markdown image returned error status: {payload}"))?;
        let bytes = response.bytes().await?;
        return Ok(bytes.to_vec());
    }

    if payload.starts_with("data:") {
        let (_, encoded) = payload
            .split_once(',')
            .ok_or_else(|| anyhow!("invalid data-url markdown image payload"))?;
        return STANDARD
            .decode(encoded)
            .context("failed to decode data-url markdown image payload");
    }

    STANDARD
        .decode(payload)
        .context("failed to decode base64 markdown image payload")
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[tokio::test]
    async fn materialize_paddle_markdown_artifacts_writes_full_md_and_images() {
        let root = std::env::temp_dir().join(format!("rust-api-paddle-md-{}", fastrand::u64(..)));
        let payload = json!({
            "layoutParsingResults": [
                {
                    "markdown": {
                        "text": "<div style=\"text-align: center;\"><img src=\"imgs/a.png\" alt=\"Image\" width=\"48%\" /></div>",
                        "images": {
                            "imgs/a.png": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aD3sAAAAASUVORK5CYII="
                        }
                    }
                }
            ]
        });

        let full_md = materialize_paddle_markdown_artifacts(&payload, &root)
            .await
            .expect("materialize")
            .expect("markdown path");
        let content = tokio::fs::read_to_string(&full_md)
            .await
            .expect("read markdown");
        assert!(content.contains("![Image](images/page-1/imgs/a.png)"));
        assert!(!content.contains("<img"));
        assert!(root.join("md/images/page-1/imgs/a.png").exists());

        let _ = std::fs::remove_dir_all(root);
    }

    #[tokio::test]
    async fn materialize_paddle_markdown_artifacts_rewrites_page_prefixed_src_with_unprefixed_key()
    {
        let root = std::env::temp_dir().join(format!("rust-api-paddle-md-{}", fastrand::u64(..)));
        let payload = json!({
            "layoutParsingResults": [
                {
                    "markdown": {
                        "text": "<div><img src=\"page-5/imgs/a.png\" alt=\"Image\" /></div>",
                        "images": {
                            "imgs/a.png": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aD3sAAAAASUVORK5CYII="
                        }
                    }
                }
            ]
        });

        let full_md = materialize_paddle_markdown_artifacts(&payload, &root)
            .await
            .expect("materialize")
            .expect("markdown path");
        let content = tokio::fs::read_to_string(&full_md)
            .await
            .expect("read markdown");
        assert!(content.contains("![Image](images/page-5/imgs/a.png)"));
        assert!(!content.contains("<img"));
        assert!(root.join("md/images/page-5/imgs/a.png").exists());

        let _ = std::fs::remove_dir_all(root);
    }

    #[test]
    fn merge_paddle_chunk_payloads_fails_structured_error_on_missing_pages() {
        let err = merge_paddle_chunk_payloads(vec![(
            0,
            10,
            json!({
                "layoutParsingResults": [
                    {"pageIndex": 0}, {"pageIndex": 1}, {"pageIndex": 2},
                    {"pageIndex": 3}, {"pageIndex": 4}, {"pageIndex": 5},
                    {"pageIndex": 6}, {"pageIndex": 7}, {"pageIndex": 8}
                ],
                "dataInfo": {"pages": []},
                "_meta": {"traceId": "trace-short"}
            }),
        )])
        .expect_err("short chunk must fail");
        let provider_err = err
            .downcast_ref::<PaddleProviderError>()
            .expect("structured paddle provider error");
        assert_eq!(
            provider_err.info().category,
            crate::ocr_provider::types::OcrErrorCategory::InvalidProviderResponse
        );
        assert!(err.to_string().contains("pages 1-10"));
    }

    #[test]
    fn merge_paddle_chunk_payloads_preserves_blank_pages_and_aligned_mixed_dimensions() {
        let merged = merge_paddle_chunk_payloads(vec![
            (
                0,
                2,
                json!({
                    "layoutParsingResults": [
                        {"pageIndex": 0, "prunedResult": {"parsing_res_list": []}},
                        {"pageIndex": 1, "prunedResult": {"parsing_res_list": [{"global_block_id": 1}]}}
                    ]
                }),
            ),
            (
                2,
                3,
                json!({
                    "layoutParsingResults": [
                        {"pageIndex": 0, "prunedResult": {"parsing_res_list": [{"global_block_id": 2}]}}
                    ],
                    "dataInfo": {"pages": [{"width": 842, "height": 595}]}
                }),
            ),
        ])
        .expect("merged");

        let layouts = merged["layoutParsingResults"].as_array().unwrap();
        let pages = merged["dataInfo"]["pages"].as_array().unwrap();
        assert_eq!(layouts.len(), 3);
        assert_eq!(merged["dataInfo"]["numPages"], 3);
        assert_eq!(pages.len(), 3);
        assert_eq!(pages[0], json!({}));
        assert_eq!(pages[1], json!({}));
        assert_eq!(pages[2]["width"], 842);
        assert_eq!(pages[2]["height"], 595);
        assert_eq!(merged["_meta"]["dataInfoComplete"], false);
        assert_eq!(layouts[2]["pageIndex"], 2);
        assert_eq!(
            layouts[2]["prunedResult"]["parsing_res_list"][0]["global_block_id"],
            2002
        );
    }
}
