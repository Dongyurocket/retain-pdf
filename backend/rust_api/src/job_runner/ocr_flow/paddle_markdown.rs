use std::collections::{BTreeMap, HashMap};
use std::path::{Path, PathBuf};
use std::sync::{atomic::{AtomicBool, Ordering}, OnceLock};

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
static PADDLE_MD_IMAGE_LINK_RE: OnceLock<Regex> = OnceLock::new();

#[derive(Debug, Clone, Default, serde::Serialize, serde::Deserialize)]
pub(super) struct ChunkImageAssetEntry {
    pub rel_path: String,
    pub sha256: String,
}

#[derive(Debug, Clone, Default, serde::Serialize, serde::Deserialize)]
pub(super) struct ChunkAssetsOutcome {
    pub image_manifest: BTreeMap<String, ChunkImageAssetEntry>,
    pub partial_failures: Vec<String>,
}

#[derive(Debug, Clone)]
pub(super) struct PaddleChunkMergeRef {
    pub chunk_index: usize,
    pub start_page: u32,
    pub end_page: u32,
    pub result_path: PathBuf,
    pub assets_dir: PathBuf,
    pub assets: ChunkAssetsOutcome,
}

pub(super) fn payload_layout_page_count(payload: &Value) -> usize {
    payload
        .get("layoutParsingResults")
        .and_then(Value::as_array)
        .map(Vec::len)
        .unwrap_or(0)
}

pub(super) fn validate_paddle_payload_page_count(
    payload: &Value,
    expected_pages: usize,
    trace_id: Option<&str>,
) -> Result<()> {
    let returned = payload_layout_page_count(payload);
    if returned != expected_pages {
        return Err(PaddleProviderError::invalid_response(
            "download",
            format!("Paddle OCR returned {returned} page(s), expected {expected_pages}"),
            trace_id,
        )
        .into());
    }
    Ok(())
}

#[derive(Default)]
struct MergeState {
    next_block: i64,
    next_group: i64,
    cursor: u32,
    count: usize,
    page_metadata: Vec<Value>,
    chunk_metadata: Vec<Value>,
    data_info: serde_json::Map<String, Value>,
    data_info_complete: bool,
    assets_partial: bool,
}

fn remap_ids(
    value: &mut Value,
    blocks: &mut std::collections::HashMap<String, i64>,
    groups: &mut std::collections::HashMap<String, i64>,
    next_block: &mut i64,
    next_group: &mut i64,
    page: usize,
) {
    match value {
        Value::Object(obj) => {
            for (key, v) in obj.iter_mut() {
                if ["global_block_id", "global_group_id"].contains(&key.as_str()) {
                    let n = v
                        .as_i64()
                        .or_else(|| v.as_str().and_then(|s| s.parse::<i64>().ok()));
                    if let Some(n) = n.filter(|n| *n >= 0) {
                        let (map, next) = if key == "global_block_id" {
                            (&mut *blocks, &mut *next_block)
                        } else {
                            (&mut *groups, &mut *next_group)
                        };
                        let id = *map.entry(n.to_string()).or_insert_with(|| {
                            *next += 1;
                            *next
                        });
                        *v = if v.is_string() {
                            Value::String(id.to_string())
                        } else {
                            serde_json::json!(id)
                        };
                    }
                } else if ["pageIndex", "page_index", "page_idx"].contains(&key.as_str()) {
                    *v = serde_json::json!(page);
                } else if ["pageNo", "page_no", "pageNumber"].contains(&key.as_str()) {
                    *v = serde_json::json!(page + 1);
                } else {
                    remap_ids(v, blocks, groups, next_block, next_group, page);
                }
            }
        }
        Value::Array(items) => {
            for v in items {
                remap_ids(v, blocks, groups, next_block, next_group, page);
            }
        }
        _ => {}
    }
}

impl MergeState {
    fn new() -> Self {
        Self {
            data_info_complete: true,
            ..Self::default()
        }
    }
    fn push(
        &mut self,
        start: u32,
        end: u32,
        mut payload: Value,
        mut emit: impl FnMut(Value) -> Result<()>,
    ) -> Result<()> {
        anyhow::ensure!(
            start == self.cursor && end > start,
            "Paddle chunks have a gap, overlap, duplicate or empty interval"
        );
        validate_paddle_payload_page_count(
            &payload,
            (end - start) as usize,
            payload
                .get("_meta")
                .and_then(|m| m.get("traceId"))
                .and_then(Value::as_str),
        )?;
        if self.count == 0 {
            self.data_info = payload
                .get("dataInfo")
                .and_then(Value::as_object)
                .cloned()
                .unwrap_or_default();
            self.data_info.remove("pages");
        }
        let mut blocks = std::collections::HashMap::new();
        let mut groups = std::collections::HashMap::new();
        let pages = payload
            .get_mut("layoutParsingResults")
            .and_then(Value::as_array_mut)
            .map(std::mem::take)
            .unwrap();
        let metadata = payload
            .get("dataInfo")
            .and_then(|v| v.get("pages"))
            .and_then(Value::as_array);
        for (local, mut page) in pages.into_iter().enumerate() {
            let global = start as usize + local;
            remap_ids(
                &mut page,
                &mut blocks,
                &mut groups,
                &mut self.next_block,
                &mut self.next_group,
                global,
            );
            emit(page)?;
            if let Some(meta) = metadata.and_then(|m| m.get(local)) {
                self.page_metadata.push(meta.clone());
            } else {
                self.data_info_complete = false;
                self.page_metadata.push(serde_json::json!({}));
            }
        }
        if let Some(meta) = payload.get("_meta") {
            self.assets_partial |= meta
                .get("markdownAssetsPartial")
                .and_then(Value::as_bool)
                .unwrap_or(false);
            self.chunk_metadata.push(meta.clone());
        }
        self.cursor = end;
        self.count += 1;
        Ok(())
    }
    fn finish(mut self, total: u32, planned: usize) -> Result<(Value, Value)> {
        anyhow::ensure!(
            planned > 0 && self.count == planned,
            "Paddle chunk count mismatch"
        );
        anyhow::ensure!(
            self.cursor == total && self.page_metadata.len() == total as usize,
            "Paddle merged page count mismatch or missing tail chunk"
        );
        self.data_info
            .insert("numPages".into(), serde_json::json!(total));
        self.data_info
            .insert("pages".into(), Value::Array(self.page_metadata));
        Ok((
            Value::Object(self.data_info),
            serde_json::json!({
                "source":"paddle_jsonl", "transport":"chunked_local_upload", "chunks": self.chunk_metadata,
                "expectedPages":total, "dataInfoComplete":self.data_info_complete,
                "markdownAssetsPartial":self.assets_partial
            }),
        ))
    }
}

#[cfg(test)]
pub(super) fn merge_paddle_chunk_payloads(
    mut chunks: Vec<(u32, u32, Value)>,
    effective_selected_page_count: u32,
    planned_chunk_count: usize,
) -> Result<Value> {
    chunks.sort_by_key(|c| c.0);
    let mut state = MergeState::new();
    let mut layout = Vec::new();
    for (start, end, payload) in chunks {
        state.push(start, end, payload, |p| {
            layout.push(p);
            Ok(())
        })?;
    }
    let (data, meta) = state.finish(effective_selected_page_count, planned_chunk_count)?;
    Ok(serde_json::json!({"layoutParsingResults":layout,"dataInfo":data,"_meta":meta}))
}

#[allow(dead_code)]
pub(super) fn merge_paddle_chunk_files_streaming(
    chunks: &[PaddleChunkMergeRef],
    effective_selected_page_count: u32,
    planned_chunk_count: usize,
    output: &Path,
) -> Result<()> {
    let canceled = AtomicBool::new(false);
    merge_paddle_chunk_files_streaming_with_cancel(
        chunks,
        effective_selected_page_count,
        planned_chunk_count,
        output,
        &canceled,
    )?;
    Ok(())
}

pub(super) fn merge_paddle_chunk_files_streaming_with_cancel(
    chunks: &[PaddleChunkMergeRef],
    effective_selected_page_count: u32,
    planned_chunk_count: usize,
    output: &Path,
    cancel_flag: &AtomicBool,
) -> Result<bool> {
    use std::io::{BufWriter, Write};
    let mut chunks = chunks.iter().collect::<Vec<_>>();
    chunks.sort_by_key(|c| c.chunk_index);
    anyhow::ensure!(
        chunks.iter().enumerate().all(|(i, c)| i == c.chunk_index),
        "Paddle chunk index mismatch"
    );
    std::fs::create_dir_all(
        output
            .parent()
            .ok_or_else(|| anyhow!("missing output parent"))?,
    )?;
    let tmp = output.with_extension("json.tmp");
    let result = (|| {
        let mut writer = BufWriter::new(std::fs::File::create(&tmp)?);
        writer.write_all(b"{\"layoutParsingResults\":[")?;
        let mut state = MergeState::new();
        let mut first = true;
        for c in chunks {
            if cancel_flag.load(Ordering::Acquire) {
                let _ = std::fs::remove_file(&tmp);
                return Ok(false);
            }
            let payload = serde_json::from_reader(std::io::BufReader::new(std::fs::File::open(
                &c.result_path,
            )?))?;
            state.assets_partial |= !c.assets.partial_failures.is_empty();
            state.push(c.start_page, c.end_page, payload, |page| {
                if !first {
                    writer.write_all(b",")?;
                }
                first = false;
                serde_json::to_writer(&mut writer, &page)?;
                Ok(())
            })?;
        }
        let (data, meta) = state.finish(effective_selected_page_count, planned_chunk_count)?;
        writer.write_all(b"],\"dataInfo\":")?;
        serde_json::to_writer(&mut writer, &data)?;
        writer.write_all(b",\"_meta\":")?;
        serde_json::to_writer(&mut writer, &meta)?;
        writer.write_all(b"}")?;
        writer.flush()?;
        writer.get_ref().sync_all()?;
        drop(writer);
        if cancel_flag.load(Ordering::Acquire) {
            let _ = std::fs::remove_file(&tmp);
            return Ok(false);
        }
        std::fs::rename(&tmp, output)?;
        Ok(true)
    })();
    if result.is_err() {
        let _ = std::fs::remove_file(tmp);
    }
    result
}

pub(super) fn safe_asset_path(raw: &str) -> Result<PathBuf> {
    let normalized = raw.replace('\\', "/");
    anyhow::ensure!(
        !normalized.is_empty() && !normalized.contains(':') && !normalized.starts_with('/'),
        "invalid Paddle asset path"
    );
    anyhow::ensure!(
        normalized
            .split('/')
            .all(|s| !s.is_empty() && s != ".." && s != "."),
        "invalid Paddle asset path"
    );
    let path = PathBuf::from(normalized);
    anyhow::ensure!(
        path.components()
            .all(|c| matches!(c, std::path::Component::Normal(_))),
        "invalid Paddle asset path"
    );
    Ok(path)
}

fn private_ip(ip: std::net::IpAddr) -> bool {
    match ip {
        std::net::IpAddr::V4(ip) => {
            ip.is_private()
                || ip.is_loopback()
                || ip.is_link_local()
                || ip.is_unspecified()
                || ip.is_broadcast()
                || ip.is_multicast()
                || ip.octets()[0] == 0
                || ip.octets()[0] >= 240
                || (ip.octets()[0] == 100 && (64..=127).contains(&ip.octets()[1]))
        }
        std::net::IpAddr::V6(ip) => ip
            .to_ipv4_mapped()
            .map(|v| private_ip(v.into()))
            .unwrap_or_else(|| {
                ip.is_loopback()
                    || ip.is_unspecified()
                    || ip.is_multicast()
                    || (ip.segments()[0] & 0xfe00) == 0xfc00
                    || (ip.segments()[0] & 0xffc0) == 0xfe80
            }),
    }
}

#[derive(Debug)]
struct PublicDns;
impl reqwest::dns::Resolve for PublicDns {
    fn resolve(&self, name: reqwest::dns::Name) -> reqwest::dns::Resolving {
        Box::pin(async move {
            let addresses = tokio::net::lookup_host((name.as_str(), 0))
                .await?
                .collect::<Vec<_>>();
            if addresses.is_empty() || addresses.iter().any(|a| private_ip(a.ip())) {
                return Err(std::io::Error::new(
                    std::io::ErrorKind::PermissionDenied,
                    "private Paddle image host",
                )
                .into());
            }
            Ok(Box::new(addresses.into_iter()) as reqwest::dns::Addrs)
        })
    }
}

pub(super) fn build_image_client(allow_private: bool) -> Result<Client> {
    let builder = Client::builder()
        .no_proxy()
        .timeout(std::time::Duration::from_secs(30))
        .redirect(reqwest::redirect::Policy::none());
    let builder = if allow_private || cfg!(test) {
        builder
    } else {
        builder.dns_resolver(std::sync::Arc::new(PublicDns))
    };
    Ok(builder.build()?)
}

fn image_client(allow_private: bool) -> Result<Client> {
    build_image_client(allow_private)
}

pub(super) async fn persist_chunk_markdown_assets(
    payload: &Value,
    assets_dir: &Path,
    allow_private_urls: bool,
    cancel_check: impl Fn() -> bool,
) -> Result<ChunkAssetsOutcome> {
    persist_chunk_markdown_assets_reusing(
        payload,
        assets_dir,
        allow_private_urls,
        cancel_check,
        &BTreeMap::new(),
    )
    .await
}

pub(super) async fn persist_chunk_markdown_assets_reusing(
    payload: &Value,
    assets_dir: &Path,
    allow_private_urls: bool,
    cancel_check: impl Fn() -> bool,
    existing: &BTreeMap<String, ChunkImageAssetEntry>,
) -> Result<ChunkAssetsOutcome> {
    let http = image_client(allow_private_urls)?;
    persist_chunk_markdown_assets_reusing_with_client(
        payload,
        assets_dir,
        allow_private_urls,
        cancel_check,
        existing,
        &http,
    )
    .await
}

pub(super) async fn persist_chunk_markdown_assets_reusing_with_client(
    payload: &Value,
    assets_dir: &Path,
    allow_private_urls: bool,
    cancel_check: impl Fn() -> bool,
    existing: &BTreeMap<String, ChunkImageAssetEntry>,
    http: &Client,
) -> Result<ChunkAssetsOutcome> {
    let mut outcome = ChunkAssetsOutcome::default();
    let Some(pages) = payload
        .get("layoutParsingResults")
        .and_then(Value::as_array)
    else {
        return Ok(outcome);
    };
    let mut tasks = tokio::task::JoinSet::new();
    for (index, page) in pages.iter().enumerate() {
        if let Some(images) = page
            .get("markdown")
            .and_then(|m| m.get("images"))
            .and_then(Value::as_object)
        {
            for (raw_key, raw_payload) in images {
                if cancel_check() {
                    anyhow::bail!("Paddle asset persistence canceled");
                }
                let key = format!("{index}:{raw_key}");
                if let Some(entry) = existing.get(&key) {
                    if let Ok(rel) = safe_asset_path(&entry.rel_path) {
                        if super::paddle_cache::sha256_file(&assets_dir.join(rel))
                            .ok()
                            .as_deref()
                            == Some(entry.sha256.as_str())
                        {
                            outcome.image_manifest.insert(key, entry.clone());
                            continue;
                        }
                    }
                }
                let path = match safe_asset_path(raw_key) {
                    Ok(p) => p,
                    Err(e) => {
                        outcome.partial_failures.push(format!("{key}: {e}"));
                        continue;
                    }
                };
                let rel = PathBuf::from(format!("p{index:04}")).join(path);
                let dest = assets_dir.join(&rel);
                let http = http.clone();
                let raw = raw_payload.clone();
                tasks.spawn(async move {
                    let result = async {
                        let bytes =
                            decode_markdown_image_payload(&http, &raw, allow_private_urls).await?;
                        tokio::fs::create_dir_all(dest.parent().unwrap()).await?;
                        let tmp = dest.with_extension(format!("tmp-{}", fastrand::u64(..)));
                        tokio::fs::write(&tmp, &bytes).await?;
                        tokio::fs::rename(&tmp, &dest).await?;
                        use sha2::Digest;
                        Ok::<_, anyhow::Error>(ChunkImageAssetEntry {
                            rel_path: rel.to_string_lossy().replace('\\', "/"),
                            sha256: super::paddle_cache::hex_digest(&sha2::Sha256::digest(&bytes)),
                        })
                    }
                    .await;
                    (key, result)
                });
                if tasks.len() >= 4 {
                    collect_asset_task(&mut tasks, &mut outcome, &cancel_check).await?;
                }
            }
        }
    }
    while !tasks.is_empty() {
        collect_asset_task(&mut tasks, &mut outcome, &cancel_check).await?;
    }
    Ok(outcome)
}

async fn collect_asset_task(
    tasks: &mut tokio::task::JoinSet<(String, Result<ChunkImageAssetEntry>)>,
    outcome: &mut ChunkAssetsOutcome,
    cancel_check: &impl Fn() -> bool,
) -> Result<()> {
    loop {
        if cancel_check() {
            tasks.abort_all();
            anyhow::bail!("Paddle asset persistence canceled");
        }
        tokio::select! {
            value=tasks.join_next()=>{
                if let Some(value)=value {
                    let (key,result)=value?;
                    match result {Ok(entry)=>{outcome.image_manifest.insert(key,entry);},Err(error)=>outcome.partial_failures.push(format!("{key}: {error:#}"))}
                }
                return Ok(());
            },
            _=tokio::time::sleep(std::time::Duration::from_millis(50))=>{}
        }
    }
}

#[allow(dead_code)]
pub(super) fn publish_merged_markdown_from_chunks(
    chunks: &[PaddleChunkMergeRef],
    job_root: &Path,
) -> Result<Option<PathBuf>> {
    let canceled = AtomicBool::new(false);
    publish_merged_markdown_from_chunks_with_cancel(chunks, job_root, &canceled)
}

pub(super) fn publish_merged_markdown_from_chunks_with_cancel(
    chunks: &[PaddleChunkMergeRef],
    job_root: &Path,
    cancel_flag: &AtomicBool,
) -> Result<Option<PathBuf>> {
    publish_markdown_impl(chunks, job_root, false, Some(cancel_flag))
}

fn publish_markdown_impl(
    chunks: &[PaddleChunkMergeRef],
    job_root: &Path,
    preserve_page_alias: bool,
    cancel_flag: Option<&AtomicBool>,
) -> Result<Option<PathBuf>> {
    use std::io::{BufWriter, Write};
    let mut chunks = chunks.iter().collect::<Vec<_>>();
    chunks.sort_by_key(|c| c.chunk_index);
    let md = job_root.join("md");
    std::fs::create_dir_all(&md)?;
    let tmp = md.join("full.md.tmp");
    let result = (|| {
        let mut output = BufWriter::new(std::fs::File::create(&tmp)?);
        let mut wrote = false;
        for chunk in chunks {
            if cancel_flag.is_some_and(|flag| flag.load(Ordering::Acquire)) {
                let _ = std::fs::remove_file(&tmp);
                return Ok(None);
            }
            let payload: Value = serde_json::from_reader(std::io::BufReader::new(
                std::fs::File::open(&chunk.result_path)?,
            ))?;
            let Some(pages) = payload
                .get("layoutParsingResults")
                .and_then(Value::as_array)
            else {
                continue;
            };
            for (local, page) in pages.iter().enumerate() {
                if cancel_flag.is_some_and(|flag| flag.load(Ordering::Acquire)) {
                    let _ = std::fs::remove_file(&tmp);
                    return Ok(None);
                }
                let Some(markdown) = page.get("markdown") else {
                    continue;
                };
                let global = chunk.start_page as usize + local + 1;
                let mut text = markdown
                    .get("text")
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .trim()
                    .to_owned();
                if let Some(images) = markdown.get("images").and_then(Value::as_object) {
                    let mut key_to_target = HashMap::new();
                    for raw_key in images.keys() {
                        let key = format!("{local}:{raw_key}");
                        let Some(entry) = chunk.assets.image_manifest.get(&key) else {
                            continue;
                        };
                        let source = chunk.assets_dir.join(safe_asset_path(&entry.rel_path)?);
                        let alias =
                            paddle_markdown_target_rel_path_for_image_key(raw_key, &text, global);
                        let rel = if preserve_page_alias {
                            alias.clone()
                        } else {
                            let normalized = raw_key.replace('\\', "/");
                            let raw = normalized
                                .split_once('/')
                                .filter(|(p, _)| is_page_prefix(p))
                                .map(|(_, s)| s)
                                .unwrap_or(&normalized);
                            PathBuf::from(format!("page-{global}")).join(safe_asset_path(raw)?)
                        };
                        let rel = safe_asset_path(&rel.to_string_lossy())?;
                        let target = md.join("images").join(&rel);
                        std::fs::create_dir_all(target.parent().unwrap())?;
                        if !target.exists() {
                            if std::fs::hard_link(&source, &target).is_err() {
                                std::fs::copy(&source, &target)?;
                            }
                        }
                        let target_src =
                            format!("images/{}", rel.to_string_lossy().replace('\\', "/"));
                        key_to_target.insert(
                            raw_key.trim().trim_start_matches('/').replace('\\', "/"),
                            target_src.clone(),
                        );
                        key_to_target.insert(
                            alias.to_string_lossy().replace('\\', "/"),
                            target_src,
                        );
                    }
                    text = rewrite_structured_image_references(&text, &key_to_target);
                }
                let text = normalize_paddle_markdown_images(&text, global);
                if !text.is_empty() {
                    if wrote {
                        output.write_all(b"\n\n")?;
                    }
                    output.write_all(text.as_bytes())?;
                    wrote = true;
                }
            }
        }
        output.write_all(b"\n")?;
        output.flush()?;
        output.get_ref().sync_all()?;
        drop(output);
        if cancel_flag.is_some_and(|flag| flag.load(Ordering::Acquire)) {
            let _ = std::fs::remove_file(&tmp);
            return Ok(None);
        }
        if wrote {
            let dest = md.join("full.md");
            std::fs::rename(&tmp, &dest)?;
            Ok(Some(dest))
        } else {
            std::fs::remove_file(&tmp)?;
            Ok(None)
        }
    })();
    if result.is_err() {
        let _ = std::fs::remove_file(tmp);
    }
    result
}

#[cfg(test)]
pub(super) async fn materialize_paddle_markdown_artifacts(
    payload: &Value,
    job_root: &Path,
) -> Result<Option<PathBuf>> {
    materialize_paddle_markdown_artifacts_with_options(payload, job_root, false).await
}

pub(super) async fn materialize_paddle_markdown_artifacts_with_options(
    payload: &Value,
    job_root: &Path,
    allow_private_urls: bool,
) -> Result<Option<PathBuf>> {
    let private = job_root.join("paddle_single_assets");
    let _private_guard = TempDirGuard(private.clone());
    let outcome =
        persist_chunk_markdown_assets(payload, &private.join("assets"), allow_private_urls, || {
            false
        })
        .await?;
    anyhow::ensure!(
        outcome.partial_failures.is_empty(),
        "Paddle markdown asset failures: {:?}",
        outcome.partial_failures
    );
    tokio::fs::create_dir_all(&private).await?;
    let result_path = private.join("result.json");
    tokio::fs::write(&result_path, serde_json::to_vec(payload)?).await?;
    let result = publish_markdown_impl(
        &[PaddleChunkMergeRef {
            chunk_index: 0,
            start_page: 0,
            end_page: payload_layout_page_count(payload) as u32,
            result_path,
            assets_dir: private.join("assets"),
            assets: outcome,
        }],
        job_root,
        true,
            None,
    );
    result
}

struct TempDirGuard(PathBuf);

impl Drop for TempDirGuard {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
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

fn rewrite_structured_image_references(text: &str, key_to_target: &HashMap<String, String>) -> String {
    let html = PADDLE_IMAGE_SRC_REWRITE_RE.get_or_init(|| {
        Regex::new(r#"(?i)(<img\b[^>]*\bsrc=[\"'])([^\"']+)([\"'])"#)
            .expect("valid img src regex")
    });
    let rewritten = html
        .replace_all(text, |captures: &Captures<'_>| {
            let source = captures[2].trim().trim_start_matches('/').replace('\\', "/");
            let target = key_to_target.get(&source).cloned().unwrap_or(source);
            format!("{}{}{}", &captures[1], target, &captures[3])
        })
        .into_owned();
    let markdown = PADDLE_MD_IMAGE_LINK_RE.get_or_init(|| {
        Regex::new(r#"(!\[[^\]]*\]\(\s*)(<[^>]+>|[^\s)]+)((?:\s+[\"'][^)]*[\"'])?\s*\))"#)
            .expect("valid markdown image regex")
    });
    markdown
        .replace_all(&rewritten, |captures: &Captures<'_>| {
            let raw_destination = captures[2].trim();
            let bracketed = raw_destination.starts_with('<') && raw_destination.ends_with('>');
            let source = raw_destination
                .trim_start_matches('<')
                .trim_end_matches('>')
                .trim_start_matches('/')
                .replace('\\', "/");
            let Some(target) = key_to_target.get(&source) else {
                return captures[0].to_string();
            };
            let destination = if bracketed {
                format!("<{target}>")
            } else {
                target.clone()
            };
            format!("{}{}{}", &captures[1], destination, &captures[3])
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

#[allow(dead_code)]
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

async fn decode_markdown_image_payload(
    http: &Client,
    raw_payload: &Value,
    allow_private: bool,
) -> Result<Vec<u8>> {
    const CAP: usize = 50 * 1024 * 1024;
    let payload = raw_payload
        .as_str()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .ok_or_else(|| anyhow!("empty Paddle image payload"))?;
    let bytes = if payload.starts_with("http://") || payload.starts_with("https://") {
        let url = reqwest::Url::parse(payload)?;
        anyhow::ensure!(
            url.username().is_empty() && url.password().is_none(),
            "image URL credentials rejected"
        );
        if !allow_private && !cfg!(test) {
            if let Some(host) = url.host_str() {
                anyhow::ensure!(
                    !host.eq_ignore_ascii_case("localhost"),
                    "private Paddle image host"
                );
                if let Ok(ip) = host.trim_matches(['[', ']']).parse::<std::net::IpAddr>() {
                    anyhow::ensure!(!private_ip(ip), "private Paddle image host");
                }
            }
        }
        let mut response = http.get(url).send().await?.error_for_status()?;
        anyhow::ensure!(
            !response.status().is_redirection(),
            "Paddle image redirect rejected"
        );
        anyhow::ensure!(
            response.content_length().unwrap_or(0) <= CAP as u64,
            "Paddle image exceeds byte limit"
        );
        let mut data = Vec::new();
        while let Some(chunk) = response.chunk().await? {
            anyhow::ensure!(
                data.len().saturating_add(chunk.len()) <= CAP,
                "Paddle image exceeds byte limit"
            );
            data.extend_from_slice(&chunk);
        }
        data
    } else {
        let encoded = if payload.starts_with("data:") {
            payload
                .split_once(',')
                .ok_or_else(|| anyhow!("invalid image data URL"))?
                .1
        } else {
            payload
        };
        anyhow::ensure!(
            encoded.len() <= CAP.div_ceil(3) * 4,
            "Paddle image exceeds byte limit"
        );
        STANDARD
            .decode(encoded)
            .context("invalid Paddle base64 image")?
    };
    anyhow::ensure!(bytes.len() <= CAP, "Paddle image exceeds byte limit");
    Ok(bytes)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn structured_image_rewrite_does_not_change_plain_prose_or_similar_names() {
        let text = "See imgs/0.png in text <img src=\"imgs/0.png\"> ![a](imgs/0.png) ![b](imgs/0.png.bak) ![c](imgs/1.png)";
        let map = HashMap::from([
            ("imgs/0.png".to_string(), "images/page-1/imgs/0.png".to_string()),
            ("imgs/1.png".to_string(), "images/page-1/imgs/1.png".to_string()),
        ]);
        let rewritten = rewrite_structured_image_references(text, &map);
        assert!(rewritten.contains("See imgs/0.png in text"));
        assert!(rewritten.contains("<img src=\"images/page-1/imgs/0.png\">"));
        assert!(rewritten.contains("![a](images/page-1/imgs/0.png)"));
        assert!(rewritten.contains("![b](imgs/0.png.bak)"));
        assert!(rewritten.contains("![c](images/page-1/imgs/1.png)"));
        assert!(!rewritten.contains("images/images/"));
    }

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
        let err = merge_paddle_chunk_payloads(
            vec![(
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
            )],
            10,
            1,
        )
        .expect_err("short chunk must fail");
        let provider_err = err
            .downcast_ref::<PaddleProviderError>()
            .expect("structured paddle provider error");
        assert_eq!(
            provider_err.info().category,
            crate::ocr_provider::types::OcrErrorCategory::InvalidProviderResponse
        );
        assert!(err.to_string().contains("expected 10"));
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
        ], 3, 2)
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
            2
        );
    }
}

pub(super) fn payload_image_keys(payload: &Value) -> Vec<String> {
    payload
        .get("layoutParsingResults")
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
        .enumerate()
        .flat_map(|(i, p)| {
            p.get("markdown")
                .and_then(|m| m.get("images"))
                .and_then(Value::as_object)
                .into_iter()
                .flat_map(move |images| images.keys().map(move |k| format!("{i}:{k}")))
        })
        .collect()
}

#[cfg(test)]
mod chunk_contract_tests {
    use super::*;
    use serde_json::json;
    fn payload(n: usize) -> Value {
        json!({"layoutParsingResults":(0..n).map(|i|json!({"pageIndex":i})).collect::<Vec<_>>()})
    }
    #[test]
    fn strict_merge_rejects_extra_short_missing_tail_gap_overlap_duplicate_and_empty() {
        assert!(validate_paddle_payload_page_count(&payload(2), 1, None).is_err());
        assert!(validate_paddle_payload_page_count(&payload(0), 1, None).is_err());
        let cases = vec![
            (vec![], 0, 0),
            (vec![(0, 1, payload(1))], 2, 2),
            (vec![(0, 1, payload(1))], 2, 1),
            (vec![(1, 2, payload(1))], 2, 1),
            (vec![(0, 1, payload(1)), (2, 3, payload(1))], 3, 2),
            (vec![(0, 2, payload(2)), (1, 3, payload(2))], 3, 2),
            (vec![(0, 1, payload(1)), (0, 1, payload(1))], 2, 2),
            (vec![(0, 1, payload(2))], 1, 1),
            (vec![(0, 2, payload(1))], 2, 1),
        ];
        for (chunks, total, planned) in cases {
            assert!(merge_paddle_chunk_payloads(chunks, total, planned).is_err());
        }
    }
    #[test]
    fn dual_namespaces_preserve_sparse_ids_shared_groups_strings_and_sentinels() {
        let mut blocks = (0..1101)
            .map(|i| json!({"global_block_id":i*10000,"global_group_id":99999}))
            .collect::<Vec<_>>();
        blocks.extend([
            json!({"global_block_id":null,"global_group_id":-1}),
            json!({"global_block_id":-1,"global_group_id":null}),
        ]);
        let first = json!({"layoutParsingResults":[{"prunedResult":{"parsing_res_list":blocks}},
            {"prunedResult":{"parsing_res_list":[{"global_block_id":"11010000","global_group_id":"99999"}]}}]});
        let second = json!({"layoutParsingResults":[{"prunedResult":{"parsing_res_list":[{"global_block_id":0,"global_group_id":99999}]}}]});
        let merged =
            merge_paddle_chunk_payloads(vec![(2, 3, second), (0, 2, first)], 3, 2).unwrap();
        let pages = &merged["layoutParsingResults"];
        let a = &pages[0]["prunedResult"]["parsing_res_list"];
        assert_eq!(a[1100]["global_block_id"], 1101);
        assert_eq!(a[1101]["global_block_id"], Value::Null);
        assert_eq!(a[1101]["global_group_id"], -1);
        assert_eq!(a[1102]["global_block_id"], -1);
        let b = &pages[1]["prunedResult"]["parsing_res_list"][0];
        assert_eq!(b["global_block_id"], "1102");
        assert_eq!(b["global_group_id"], "1");
        let c = &pages[2]["prunedResult"]["parsing_res_list"][0];
        assert_eq!(c["global_block_id"], 1103);
        assert_eq!(c["global_group_id"], 2);
        let again = merge_paddle_chunk_payloads(vec![(0, 3, merged.clone())], 3, 1).unwrap();
        assert_eq!(
            again["layoutParsingResults"],
            merged["layoutParsingResults"]
        );
    }
    #[tokio::test]
    async fn images_with_identical_keys_on_distinct_pages_never_overwrite_and_publish_offline() {
        let root = std::env::temp_dir().join(format!("paddle-asset-test-{}", fastrand::u64(..)));
        let payload = json!({"layoutParsingResults":[
            {"markdown":{"text":"![first](imgs/0.png)","images":{"imgs/0.png":"Zmlyc3Q="}}},
            {"markdown":{"text":"<img src=\"page-1/imgs/0.png\"/>","images":{"imgs/0.png":"c2Vjb25k"}}}
        ]});
        let dir = root.join("chunk");
        let outcome = persist_chunk_markdown_assets(&payload, &dir.join("assets"), false, || false)
            .await
            .unwrap();
        assert!(outcome.partial_failures.is_empty());
        assert_eq!(outcome.image_manifest.len(), 2);
        assert_eq!(
            std::fs::read(dir.join("assets/p0000/imgs/0.png")).unwrap(),
            b"first"
        );
        assert_eq!(
            std::fs::read(dir.join("assets/p0001/imgs/0.png")).unwrap(),
            b"second"
        );
        let path = dir.join("result.json");
        std::fs::write(&path, serde_json::to_vec(&payload).unwrap()).unwrap();
        let refs = [PaddleChunkMergeRef {
            chunk_index: 0,
            start_page: 998,
            end_page: 1000,
            result_path: path,
            assets_dir: dir.join("assets"),
            assets: outcome,
        }];
        let md = publish_merged_markdown_from_chunks(&refs, &root)
            .unwrap()
            .unwrap();
        let text = std::fs::read_to_string(md).unwrap();
        assert!(text.contains("images/page-999/imgs/0.png"));
        assert!(text.contains("images/page-1000/imgs/0.png"));
        assert_eq!(
            std::fs::read(root.join("md/images/page-1000/imgs/0.png")).unwrap(),
            b"second"
        );
        std::fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn streaming_merge_matches_memory_merge_and_does_not_publish_invalid_result() {
        let root = std::env::temp_dir().join(format!("paddle-stream-test-{}", fastrand::u64(..)));
        std::fs::create_dir_all(&root).unwrap();
        let mut refs = Vec::new();
        for i in 0..2 {
            let path = root.join(format!("{i}.json"));
            std::fs::write(&path, serde_json::to_vec(&payload(1)).unwrap()).unwrap();
            refs.push(PaddleChunkMergeRef {
                chunk_index: i,
                start_page: i as u32,
                end_page: i as u32 + 1,
                result_path: path,
                assets_dir: root.clone(),
                assets: ChunkAssetsOutcome::default(),
            });
        }
        refs.reverse();
        let out = root.join("result.json");
        merge_paddle_chunk_files_streaming(&refs, 2, 2, &out).unwrap();
        let parsed: Value = serde_json::from_slice(&std::fs::read(&out).unwrap()).unwrap();
        assert_eq!(
            parsed,
            merge_paddle_chunk_payloads(vec![(0, 1, payload(1)), (1, 2, payload(1))], 2, 2)
                .unwrap()
        );
        std::fs::remove_file(&out).unwrap();
        assert!(merge_paddle_chunk_files_streaming(&refs[1..], 2, 2, &out).is_err());
        assert!(!out.exists());
        std::fs::write(&refs[0].result_path, b"corrupt").unwrap();
        assert!(merge_paddle_chunk_files_streaming(&refs, 2, 2, &out).is_err());
        assert!(!out.exists());
        std::fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn rejects_unsafe_paths_and_private_hosts() {
        for raw in [
            "../bad",
            "/abs",
            "C:/bad",
            "a/../../b",
            "\\\\server\\file",
            "a\\..\\b",
            "a/./b",
        ] {
            assert!(safe_asset_path(raw).is_err(), "{raw}");
        }
        for ip in [
            "127.0.0.1",
            "10.1.2.3",
            "192.168.1.1",
            "169.254.169.254",
            "::1",
            "fc00::1",
            "::ffff:127.0.0.1",
        ] {
            assert!(private_ip(ip.parse().unwrap()));
        }
        assert!(!private_ip("8.8.8.8".parse().unwrap()));
    }
}

#[cfg(test)]
pub(super) fn test_paddle_payload(pages: Vec<Value>) -> Value {
    serde_json::json!({"layoutParsingResults":pages})
}

#[cfg(test)]
mod download_limits_tests {
    use super::*;
    use axum::{extract::State, routing::get, Router};
    use std::sync::{
        atomic::{AtomicUsize, Ordering},
        Arc,
    };
    #[tokio::test]
    async fn image_downloads_are_concurrent_bounded_and_content_length_is_capped() {
        let active = Arc::new((AtomicUsize::new(0), AtomicUsize::new(0)));
        async fn image(State(state): State<Arc<(AtomicUsize, AtomicUsize)>>) -> &'static str {
            let n = state.0.fetch_add(1, Ordering::SeqCst) + 1;
            state.1.fetch_max(n, Ordering::SeqCst);
            tokio::time::sleep(std::time::Duration::from_millis(20)).await;
            state.0.fetch_sub(1, Ordering::SeqCst);
            "image"
        }
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let base = format!("http://{}", listener.local_addr().unwrap());
        let app = Router::new()
            .route("/img", get(image))
            .route(
                "/huge",
                get(|| async { ([("Content-Length", "52428801")], "") }),
            )
            .with_state(active.clone());
        let handle = tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
        let root = std::env::temp_dir().join(format!("paddle-image-bounds-{}", fastrand::u64(..)));
        let pages = (0..12)
            .map(
                |_| serde_json::json!({"markdown":{"images":{"imgs/0.png":format!("{base}/img")}}}),
            )
            .collect();
        let result =
            persist_chunk_markdown_assets(&test_paddle_payload(pages), &root, true, || false)
                .await
                .unwrap();
        assert!(result.partial_failures.is_empty());
        assert_eq!(result.image_manifest.len(), 12);
        assert!((2..=4).contains(&active.1.load(Ordering::SeqCst)));
        let huge_listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let huge_url = format!("http://{}/huge", huge_listener.local_addr().unwrap());
        let huge_server = tokio::spawn(async move {
            use tokio::io::{AsyncReadExt, AsyncWriteExt};
            let (mut socket, _) = huge_listener.accept().await.unwrap();
            let mut request = [0; 4096];
            let _ = socket.read(&mut request).await;
            socket
                .write_all(
                    b"HTTP/1.1 200 OK\r\nContent-Length: 52428801\r\nConnection: close\r\n\r\n",
                )
                .await
                .unwrap();
        });
        let capped = persist_chunk_markdown_assets(
            &test_paddle_payload(vec![
                serde_json::json!({"markdown":{"images":{"huge.png":huge_url}}}),
            ]),
            &root,
            true,
            || false,
        )
        .await
        .unwrap();
        huge_server.await.unwrap();
        assert_eq!(capped.partial_failures.len(), 1);
        assert!(capped.partial_failures[0].contains("byte limit"));
        assert!(capped.image_manifest.is_empty());
        handle.abort();
        std::fs::remove_dir_all(root).unwrap();
    }
}

#[cfg(test)]
mod thousand_page_boundary_tests {
    use super::*;
    #[test]
    fn tables_continuation_groups_and_text_survive_pages_999_1000_1001() {
        let chunks=(0..1001u32).step_by(20).map(|start|{
            let end=(start+20).min(1001);
            let pages=(start..end).map(|global|serde_json::json!({
                "pageIndex":global-start,
                "prunedResult":{"parsing_res_list":[{"global_block_id":global-start,"global_group_id":7,
                    "block_label":"table","block_content":format!("<table><tr><td>page-{}</td></tr></table>",global+1),
                    "continuation":global>=998}]},
                "markdown":{"text":format!("正文第{}页，续接表格",global+1)}
            })).collect();
            (start,end,test_paddle_payload(pages))
        }).collect();
        let result = merge_paddle_chunk_payloads(chunks, 1001, 51).unwrap();
        let pages = &result["layoutParsingResults"];
        for index in [998, 999, 1000] {
            assert_eq!(pages[index]["pageIndex"], index);
            assert_eq!(
                pages[index]["prunedResult"]["parsing_res_list"][0]["block_label"],
                "table"
            );
            assert_eq!(
                pages[index]["prunedResult"]["parsing_res_list"][0]["block_content"],
                format!("<table><tr><td>page-{}</td></tr></table>", index + 1)
            );
            assert_eq!(
                pages[index]["prunedResult"]["parsing_res_list"][0]["continuation"],
                true
            );
            assert!(pages[index]["markdown"]["text"]
                .as_str()
                .unwrap()
                .contains("续接表格"));
        }
        let group = |index: usize| {
            pages[index]["prunedResult"]["parsing_res_list"][0]["global_group_id"].clone()
        };
        assert_eq!(group(998), group(999));
        assert_ne!(group(999), group(1000));
    }
}
