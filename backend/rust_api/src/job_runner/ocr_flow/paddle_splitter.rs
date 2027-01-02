use super::paddle_cache::{atomic_write, sha256_file};
use super::polling::should_stop_polling;
use crate::job_runner::ProcessRuntimeDeps;
use crate::models::domain::JobRuntimeState;
use crate::storage_paths::JobPaths;
use crate::worker_command::{build_worker_stage_command, WorkerStageCommand};
use anyhow::{anyhow, Result};
use serde::{Deserialize, Serialize};
use std::path::Path;
use std::process::Stdio;
use std::time::Duration;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub(super) struct SplitChunk {
    pub chunk_index: usize,
    pub start_page: u32,
    pub end_page: u32,
    pub page_count: u32,
    pub rel_path: String,
    pub bytes: u64,
    pub pdf_sha256: String,
}
#[derive(Debug, Clone, Serialize, Deserialize)]
pub(super) struct SplitManifest {
    pub splitter_contract_version: u32,
    pub source_total_pages: u32,
    pub source_pdf_sha256: String,
    pub pages_per_chunk: u32,
    pub max_chunk_bytes: u64,
    pub reserve_tail_bytes: u64,
    pub chunks: Vec<SplitChunk>,
    #[serde(default)]
    pub selected_pages: serde_json::Value,
}

#[allow(dead_code)]
pub(super) fn validate_manifest(
    manifest: &SplitManifest,
    root: &Path,
    expected: u32,
    max_bytes: u64,
    reserve: u64,
) -> Result<()> {
    validate_manifest_with_chunk_pages(
        manifest,
        root,
        expected,
        max_bytes,
        reserve,
        manifest.pages_per_chunk,
    )
}

fn validate_manifest_with_chunk_pages(
    manifest: &SplitManifest,
    root: &Path,
    expected: u32,
    max_bytes: u64,
    reserve: u64,
    effective_chunk_pages: u32,
) -> Result<()> {
    anyhow::ensure!(
        manifest.splitter_contract_version == 1
            && manifest.source_total_pages > 0
            && manifest.source_total_pages == expected
            && manifest.pages_per_chunk == effective_chunk_pages
            && manifest.max_chunk_bytes == max_bytes
            && !manifest.chunks.is_empty(),
        "invalid Paddle splitter contract/pages"
    );
    let mut cursor = 0;
    let mut rel_paths = std::collections::HashSet::new();
    let canonical_tmp = root.join("tmp").canonicalize()?;
    for (idx, c) in manifest.chunks.iter().enumerate() {
        anyhow::ensure!(
            c.chunk_index == idx
                && c.start_page == cursor
                && c.end_page > c.start_page
                && c.page_count == c.end_page - c.start_page,
            "invalid Paddle splitter chunk interval/index"
        );
        anyhow::ensure!(
            c.page_count <= effective_chunk_pages && c.bytes > 0,
            "invalid Paddle splitter chunk page count or empty file"
        );
        anyhow::ensure!(rel_paths.insert(c.rel_path.clone()), "duplicate Paddle splitter path");
        let rel = super::paddle_markdown::safe_asset_path(&c.rel_path)?;
        anyhow::ensure!(rel.starts_with("tmp"), "Paddle splitter path outside tmp");
        let path = root.join(rel);
        let canonical = path.canonicalize()?;
        anyhow::ensure!(
            canonical.starts_with(&canonical_tmp),
            "Paddle splitter symlink outside tmp"
        );
        let meta = std::fs::metadata(&path)?;
        anyhow::ensure!(
            meta.is_file()
                && meta.len() == c.bytes
                && meta
                    .len()
                    .checked_add(reserve)
                    .is_some_and(|n| n <= max_bytes),
            "Paddle splitter chunk exceeds byte limit"
        );
        anyhow::ensure!(
            sha256_file(&path)? == c.pdf_sha256,
            "Paddle splitter chunk digest mismatch"
        );
        cursor = c.end_page;
    }
    anyhow::ensure!(
        cursor == manifest.source_total_pages,
        "Paddle splitter missing tail"
    );
    Ok(())
}

pub(super) fn resolve_prior_chunk_plan(
    deps: &ProcessRuntimeDeps,
    job: &JobRuntimeState,
    parent_job_id: Option<&str>,
    source_hash: &str,
    selected: &serde_json::Value,
) -> Result<Option<Vec<(u32, u32)>>> {
    let current = parent_job_id.unwrap_or(&job.job_id);
    let mut paths = vec![deps
        .persist
        .output_root
        .join(&job.job_id)
        .join("paddle_chunks/plan.json")];
    if let Some(source_id) = deps.db.derivation_source_of(current)? {
        if let Some(source) = deps.db.get_job_optional(&source_id)? {
            if let Some(ocr_id) = source
                .artifacts
                .as_ref()
                .and_then(|a| a.ocr_job_id.as_ref())
            {
                paths.push(
                    deps.persist
                        .output_root
                        .join(ocr_id)
                        .join("paddle_chunks/plan.json"),
                );
            }
            if let Some(root) =
                crate::storage_paths::resolve_job_root(&source, &deps.persist.data_root)
            {
                paths.push(root.join("paddle_chunks/plan.json"));
            }
            paths.push(
                deps.persist
                    .output_root
                    .join(&source_id)
                    .join("paddle_chunks/plan.json"),
            );
        }
    }
    for path in paths {
        let Ok(bytes) = std::fs::read(path) else {
            continue;
        };
        let Ok(plan) = serde_json::from_slice::<SplitManifest>(&bytes) else {
            continue;
        };
        if plan.splitter_contract_version != 1
            || plan.source_pdf_sha256 != source_hash
            || &plan.selected_pages != selected
            || plan.chunks.is_empty()
        {
            continue;
        }
        let mut cursor = 0;
        if !plan.chunks.iter().enumerate().all(|(i, c)| {
            let valid = c.chunk_index == i
                && c.start_page == cursor
                && c.end_page > cursor
                && c.page_count == c.end_page - c.start_page;
            cursor = c.end_page;
            valid
        }) || cursor != plan.source_total_pages
        {
            continue;
        }
        return Ok(Some(
            plan.chunks
                .iter()
                .map(|c| (c.start_page, c.end_page))
                .collect(),
        ));
    }
    Ok(None)
}

pub(super) async fn split_paddle_chunks(
    deps: &ProcessRuntimeDeps,
    job: &JobRuntimeState,
    source: &Path,
    root: &Path,
    total_pages: u32,
    parent: Option<&str>,
) -> Result<Option<SplitManifest>> {
    let dir = root.join("paddle_chunks");
    std::fs::create_dir_all(&dir)?;
    let source_owned = source.to_owned();
    let hash = tokio::task::spawn_blocking(move || sha256_file(&source_owned)).await??;
    let selected = std::fs::read(source.with_extension("source-pages.json"))
        .ok()
        .and_then(|b| serde_json::from_slice(&b).ok())
        .unwrap_or_else(|| serde_json::json!({"page_ranges":job.request_payload.ocr.page_ranges}));
    let user_no_cache = super::paddle_chunks::bypass_cache(job);
    let multi_key_private = deps.config.api_keys.len() > 1;
    let reuse = if user_no_cache || multi_key_private {
        None
    } else {
        resolve_prior_chunk_plan(deps, job, parent, &hash, &selected)?
    };
    let manifest_path = dir.join("chunks.manifest.json");
    let max_bytes = deps
        .paddle_runtime()
        .effective_chunk_max_bytes(&deps.config.provider_limits);
    let reserve = if user_no_cache {
        super::paddle::paddle_upload_bytes(0, true).max(128)
    } else {
        0
    };
    let mut paths = JobPaths::for_job(&deps.persist.output_root, &job.job_id);
    paths.specs_dir = root.join("specs");
    let cmd = build_worker_stage_command(
        &deps.worker_command_runtime(),
        &job.request_payload,
        &paths,
        WorkerStageCommand::SplitPaddleChunks {
            source_pdf_path: source,
            output_dir: &dir,
            manifest_path: &manifest_path,
            pages_per_chunk: deps
                .paddle_runtime()
                .effective_chunk_pages(&deps.config.provider_limits),
            max_chunk_bytes: max_bytes,
            reserve_tail_bytes: reserve,
            reuse_intervals: reuse.as_deref(),
        },
    )?;
    let mut command = tokio::process::Command::new(&cmd[0]);
    command
        .args(&cmd[1..])
        .kill_on_drop(true)
        .env("PYTHONUTF8", "1")
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    let mut pythonpath = vec![deps.config.scripts_dir.clone()];
    if let Some(existing) = std::env::var_os("PYTHONPATH") {
        pythonpath.extend(std::env::split_paths(&existing));
    }
    command.env("PYTHONPATH", std::env::join_paths(pythonpath)?);
    #[cfg(windows)]
    command.creation_flags(0x0800_0000);
    let mut child = command.spawn()?;
    let stdout = child.stdout.take().unwrap();
    let stderr = child.stderr.take().unwrap();
    let out_task = tokio::spawn(read_bounded(stdout));
    let err_task = tokio::spawn(read_bounded(stderr));
    let waited = tokio::select! {
        result=tokio::time::timeout(Duration::from_secs((total_pages as u64).clamp(120,900)),child.wait())=>Some(result),
        _=async {loop{if should_stop_polling(deps,&job.job_id,parent).await{break;}tokio::time::sleep(Duration::from_millis(50)).await;}}=>None,
    };
    let success = matches!(&waited,Some(Ok(Ok(status))) if status.success());
    if !success {
        let _ = child.kill().await;
        let _ = child.wait().await;
    }
    let _ = out_task.await;
    let stderr = err_task.await??;
    if !success {
        let _ = std::fs::remove_dir_all(dir.join("tmp"));
        if waited.is_none() {
            return Ok(None);
        }
        return Err(anyhow!(
            "Paddle splitter failed or timed out: {}",
            String::from_utf8_lossy(&stderr)
        ));
    }
    let mut manifest: SplitManifest = serde_json::from_slice(&std::fs::read(&manifest_path)?)?;
    manifest.selected_pages = selected;
    let validate_manifest_copy = manifest.clone();
    let validate_dir = dir.clone();
    let validate_pages = deps
        .paddle_runtime()
        .effective_chunk_pages(&deps.config.provider_limits);
    tokio::task::spawn_blocking(move || {
        validate_manifest_with_chunk_pages(
            &validate_manifest_copy,
            &validate_dir,
            total_pages,
            max_bytes,
            reserve,
            validate_pages,
        )
    })
    .await??;
    anyhow::ensure!(
        manifest.source_pdf_sha256 == hash,
        "Paddle splitter source digest changed"
    );
    atomic_write(
        &dir.join("plan.json"),
        &serde_json::to_vec_pretty(&manifest)?,
    )?;
    Ok(Some(manifest))
}

async fn read_bounded(mut stream: impl tokio::io::AsyncRead + Unpin) -> std::io::Result<Vec<u8>> {
    use tokio::io::AsyncReadExt;
    let mut buf = [0; 8192];
    let mut out = Vec::new();
    loop {
        let n = stream.read(&mut buf).await?;
        if n == 0 {
            break;
        }
        let keep = n.min(65536usize.saturating_sub(out.len()));
        out.extend_from_slice(&buf[..keep]);
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn manifest_rejects_bad_contract_counts_intervals_paths_size_and_digest() {
        let root = std::env::temp_dir().join(format!("paddle-manifest-{}", fastrand::u64(..)));
        std::fs::create_dir_all(root.join("tmp")).unwrap();
        let path = root.join("tmp/chunk.pdf");
        std::fs::write(&path, b"pdf").unwrap();
        let valid = SplitManifest {
            splitter_contract_version: 1,
            source_total_pages: 1,
            source_pdf_sha256: "source".into(),
            pages_per_chunk: 20,
            max_chunk_bytes: 10,
            reserve_tail_bytes: 0,
            selected_pages: serde_json::Value::Null,
            chunks: vec![SplitChunk {
                chunk_index: 0,
                start_page: 0,
                end_page: 1,
                page_count: 1,
                rel_path: "tmp/chunk.pdf".into(),
                bytes: 3,
                pdf_sha256: sha256_file(&path).unwrap(),
            }],
        };
        validate_manifest(&valid, &root, 1, 10, 7).unwrap();
        assert!(validate_manifest(&valid, &root, 1, 10, 8).is_err());
        for case in 0..9 {
            let mut m = valid.clone();
            match case {
                0 => m.splitter_contract_version = 2,
                1 => m.source_total_pages = 0,
                2 => m.chunks.clear(),
                3 => m.chunks[0].start_page = 1,
                4 => m.chunks[0].chunk_index = 1,
                5 => m.chunks[0].page_count = 2,
                6 => m.chunks[0].rel_path = "tmp/../chunk.pdf".into(),
                7 => m.chunks[0].rel_path = "/tmp/chunk.pdf".into(),
                _ => m.chunks[0].pdf_sha256 = "bad".into(),
            }
            assert!(
                validate_manifest(&m, &root, 1, 10, 0).is_err(),
                "case {case}"
            );
        }
        std::fs::remove_dir_all(root).unwrap();
    }
}
