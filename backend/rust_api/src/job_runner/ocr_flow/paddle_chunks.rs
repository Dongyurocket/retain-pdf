use super::paddle_cache::*;
use super::paddle_markdown::*;
use super::paddle_payload::build_paddle_optional_payload;
use super::paddle_retry::*;
use super::paddle_splitter::{split_paddle_chunks, SplitChunk};
use super::polling::should_stop_polling;
use super::super::cancel_registry::is_job_canceled;
use super::save_ocr_job;
use crate::job_runner::{
    job_artifacts_mut, ocr_provider_diagnostics_mut, register_job_retry, ProcessRuntimeDeps,
};
use crate::models::domain::{now_iso, JobRuntimeState};
use crate::ocr_provider::paddle::{PaddleClient, PaddleProviderError};
use anyhow::{anyhow, Result};
use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::sync::{
    atomic::{AtomicBool, Ordering},
    Arc, OnceLock,
};
use std::time::{Duration, Instant};
use tokio::sync::{mpsc, Semaphore};
use tokio_util::sync::CancellationToken;

pub(super) type ChunkResultRef = PaddleChunkMergeRef;
static GLOBAL_INFLIGHT: OnceLock<Arc<Semaphore>> = OnceLock::new();
pub(super) fn global_paddle_inflight_semaphore(max_inflight: usize) -> Arc<Semaphore> {
    GLOBAL_INFLIGHT
        .get_or_init(|| Arc::new(Semaphore::new(max_inflight.clamp(1, 8))))
        .clone()
}
pub(super) fn bypass_cache(job: &JobRuntimeState) -> bool {
    job.request_payload.ocr.no_cache
        || job
            .request_payload
            .ocr
            .options
            .get("force_full_reprocess")
            .and_then(Value::as_bool)
            .unwrap_or(false)
}

pub(super) enum ChunkEvent {
    CacheHit {
        chunk_index: usize,
        page_count: u32,
    },
    Submitted {
        chunk_index: usize,
        task_id: String,
        trace_id: Option<String>,
    },
    Progress {
        chunk_index: usize,
        extracted: u32,
        total: u32,
    },
    RetryScheduled {
        chunk_index: usize,
        scope: &'static str,
        attempt: usize,
        max_retries: usize,
        delay_secs: f64,
        reason: String,
        queue_full: bool,
    },
    Completed {
        chunk_index: usize,
        result: ChunkResultRef,
    },
    Failed {
        chunk_index: usize,
        error: anyhow::Error,
        fatal_stop_all: bool,
    },
}
#[derive(Clone, Copy)]
pub(super) enum ChunkProgressState {
    Pending,
    Cached(u32),
    Active { extracted: u32, total: u32 },
    Completed(u32),
}
impl ChunkProgressState {
    fn pages(self) -> u32 {
        match self {
            Self::Pending => 0,
            Self::Cached(n) | Self::Completed(n) => n,
            Self::Active { extracted, total } => extracted.min(total),
        }
    }
}
#[derive(Clone)]
struct Worker {
    client: PaddleClient,
    model: String,
    optional: Value,
    dir: PathBuf,
    chunk_path: PathBuf,
    chunk: SplitChunk,
    use_shared_cache: bool,
    bust_provider_cache: bool,
    max_chunk_bytes: u64,
    allow_private: bool,
    poll_timeout: u64,
    poll_interval: u64,
    publish_mode: super::paddle::PaddlePublishMode,
    inflight_semaphore: Arc<Semaphore>,
    events: mpsc::Sender<ChunkEvent>,
    cancel: CancellationToken,
    fatal_stop: Arc<AtomicBool>,
    image_http: Arc<reqwest::Client>,
}
impl Worker {
    async fn retry<T, F, Fut>(
        &self,
        scope: &'static str,
        default_max: usize,
        mut action: F,
    ) -> Result<T>
    where
        F: FnMut() -> Fut,
        Fut: std::future::Future<Output = Result<T>>,
    {
        let mut retries = 0;
        loop {
            let result = tokio::select! {biased;_=self.cancel.cancelled()=>return Err(anyhow!("Paddle chunk canceled")),r=action()=>r};
            match result {
                Ok(value) => return Ok(value),
                Err(error) => {
                    let max = max_retries_for_paddle_error(&error, default_max);
                    if !should_retry_paddle_error(&error) || retries >= max {
                        return Err(error);
                    }
                    retries += 1;
                    let delay = paddle_retry_delay(retries, &error);
                    let _ = self
                        .events
                        .send(ChunkEvent::RetryScheduled {
                            chunk_index: self.chunk.chunk_index,
                            scope,
                            attempt: retries,
                            max_retries: max,
                            delay_secs: delay.as_secs_f64(),
                            reason: error
                                .downcast_ref::<PaddleProviderError>()
                                .map(PaddleProviderError::stage_detail)
                                .unwrap_or_else(|| format!("{error:#}")),
                            queue_full: is_queue_full_error(&error),
                        })
                        .await;
                    tokio::select! {_=self.cancel.cancelled()=>return Err(anyhow!("Paddle chunk canceled")),_=tokio::time::sleep(delay)=>{}}
                }
            }
        }
    }
    async fn ocr(&self) -> Result<Value> {
        let _permit = self.inflight_semaphore.clone().acquire_owned().await?;
        let outcome = self.ocr_with_permit().await;
        if let Err(ref error) = outcome {
            if is_fatal_stop_all_error(error) {
                self.fatal_stop.store(true, Ordering::Release);
                self.cancel.cancel();
            }
        }
        drop(_permit);
        outcome
    }
    async fn ocr_with_permit(&self) -> Result<Value> {
        if self.fatal_stop.load(Ordering::Acquire) || self.cancel.is_cancelled() {
            return Err(anyhow!("Paddle chunk canceled"));
        }
        let mut execution_retries = 0;
        loop {
            if self.fatal_stop.load(Ordering::Acquire) || self.cancel.is_cancelled() {
                return Err(anyhow!("Paddle chunk canceled"));
            }
            let submit_path = if self.bust_provider_cache {
                super::paddle::build_cache_busted_upload_copy(&self.chunk_path)?
            } else {
                self.chunk_path.clone()
            };
            struct UploadGuard(Option<PathBuf>);
            impl Drop for UploadGuard {
                fn drop(&mut self) {
                    if let Some(p) = self.0.take() {
                        let _ = std::fs::remove_file(p);
                    }
                }
            }
            let _guard = UploadGuard(if self.bust_provider_cache {
                Some(submit_path.clone())
            } else {
                None
            });
            let actual_bytes = std::fs::metadata(&submit_path)?.len();
            if self.max_chunk_bytes > 0 && actual_bytes > self.max_chunk_bytes {
                return Err(anyhow!(
                    "Paddle chunk {} upload file is {} bytes, exceeding per-chunk limit {} bytes",
                    self.chunk.chunk_index + 1,
                    actual_bytes,
                    self.max_chunk_bytes
                ));
            }
            let created = self
                .retry("submit", 2, || async {
                    if self.fatal_stop.load(Ordering::Acquire) || self.cancel.is_cancelled() {
                        return Err(anyhow!("Paddle chunk canceled"));
                    }
                    self.client
                        .submit_local_file(&submit_path, &self.model, &self.optional)
                        .await
                })
                .await?;
            let _ = self
                .events
                .send(ChunkEvent::Submitted {
                    chunk_index: self.chunk.chunk_index,
                    task_id: created.data.clone(),
                    trace_id: created.trace_id.clone(),
                })
                .await;
            let started = Instant::now();
            let failure = loop {
                if started.elapsed() >= Duration::from_secs(self.poll_timeout) {
                    return Err(PaddleProviderError::poll_timeout(&created.data).into());
                }
                let task = self
                    .retry("poll", 3, || self.client.query_job(&created.data))
                    .await?;
                let item = task.data;
                let extracted = item
                    .extract_progress
                    .as_ref()
                    .and_then(|p| p.extracted_pages)
                    .unwrap_or(0)
                    .max(0) as u32;
                let _ = self
                    .events
                    .send(ChunkEvent::Progress {
                        chunk_index: self.chunk.chunk_index,
                        extracted,
                        total: self.chunk.page_count,
                    })
                    .await;
                if item.state == "done" {
                    let url = item
                        .result_url
                        .as_ref()
                        .map(|u| u.json_url.trim())
                        .filter(|s| !s.is_empty())
                        .ok_or_else(|| {
                            PaddleProviderError::invalid_response(
                                "poll",
                                "Paddle task missing result URL",
                                task.trace_id.as_deref(),
                            )
                        })?;
                    let mut result = self
                        .retry("download", 3, || self.client.download_jsonl_result(url))
                        .await?
                        .payload;
                    validate_paddle_payload_page_count(
                        &result,
                        self.chunk.page_count as usize,
                        task.trace_id.as_deref(),
                    )?;
                    result["_meta"]["taskId"] = json!(created.data);
                    result["_meta"]["traceId"] = json!(task.trace_id);
                    result["_meta"]["provider"] = json!("paddle");
                    return Ok(result);
                }
                if item.state == "failed" {
                    break anyhow::Error::new(PaddleProviderError::provider_failed(
                        &item.error_msg,
                        task.trace_id.as_deref(),
                    ));
                }
                tokio::time::sleep(if cfg!(test) {
                    Duration::from_millis(1)
                } else {
                    Duration::from_secs(self.poll_interval.max(1))
                })
                .await;
            };
            if !should_retry_paddle_error(&failure) || execution_retries >= 2 {
                return Err(failure);
            }
            execution_retries += 1;
            let delay = paddle_retry_delay(execution_retries, &failure);
            let _ = self
                .events
                .send(ChunkEvent::RetryScheduled {
                    chunk_index: self.chunk.chunk_index,
                    scope: "execution",
                    attempt: execution_retries,
                    max_retries: 2,
                    delay_secs: delay.as_secs_f64(),
                    reason: failure
                        .downcast_ref::<PaddleProviderError>()
                        .map(PaddleProviderError::stage_detail)
                        .unwrap_or_else(|| format!("{failure:#}")),
                    queue_full: is_queue_full_error(&failure),
                })
                .await;
            tokio::time::sleep(delay).await;
        }
    }
    async fn run(&self, digest: &str) -> Result<ChunkResultRef> {
        anyhow::ensure!(
            self.publish_mode == super::paddle::PaddlePublishMode::ChunkPrivateOnly,
            "chunk worker requires private publication"
        );
        let _flight = if !self.use_shared_cache {
            None
        } else {
            Some(acquire_chunk_singleflight(digest).await)
        };
        let mut recovery = false;
        let mut existing = None;
        if self.use_shared_cache {
            let cache_dir = self.dir.clone();
            let cache_pages = self.chunk.page_count;
            match tokio::task::spawn_blocking(move || lookup_cached_chunk(&cache_dir, cache_pages))
                .await??
            {
                CacheLookup::CompleteHit {
                    result_path,
                    assets_dir,
                    manifest,
                } => {
                    let _ = self
                        .events
                        .send(ChunkEvent::CacheHit {
                            chunk_index: self.chunk.chunk_index,
                            page_count: self.chunk.page_count,
                        })
                        .await;
                    return Ok(self.result(
                        result_path,
                        assets_dir,
                        ChunkAssetsOutcome {
                            image_manifest: manifest.image_manifest,
                            partial_failures: vec![],
                        },
                    ));
                }
                CacheLookup::OcrReadyNeedsAssets {
                    result_path,
                    assets_dir,
                    manifest,
                }
                | CacheLookup::OcrReadyAssetsPartial {
                    result_path,
                    assets_dir,
                    manifest,
                } => {
                    anyhow::ensure!(
                        assets_dir == self.dir.join("assets"),
                        "invalid cache assets directory"
                    );
                    recovery = true;
                    existing = Some((result_path, manifest));
                    let _ = self
                        .events
                        .send(ChunkEvent::CacheHit {
                            chunk_index: self.chunk.chunk_index,
                            page_count: self.chunk.page_count,
                        })
                        .await;
                }
                CacheLookup::Miss => {}
            }
        }
        let (payload, manifest) = if let Some((path, manifest)) = existing {
            (
                serde_json::from_reader(std::io::BufReader::new(std::fs::File::open(path)?))?,
                manifest,
            )
        } else {
            let payload = self.ocr().await?;
            let cache_dir = self.dir.clone();
            let cache_payload = payload.clone();
            let cache_pages = self.chunk.page_count;
            let manifest = tokio::task::spawn_blocking(move || {
                write_ocr_ready(&cache_dir, &cache_payload, cache_pages)
            })
            .await??;
            (payload, manifest)
        };
        let assets_dir = self.dir.join("assets");
        let mut assets = persist_chunk_markdown_assets_reusing_with_client(
            &payload,
            &assets_dir,
            self.allow_private,
            || self.cancel.is_cancelled(),
            &manifest.image_manifest,
            &self.image_http,
        )
        .await?;
        // A failed recovery preserves all previously verified images and the paid OCR result.
        for (key, entry) in &manifest.image_manifest {
            if let Ok(rel) = safe_asset_path(&entry.rel_path) {
                if sha256_file(&assets_dir.join(rel)).ok().as_deref() == Some(entry.sha256.as_str())
                {
                    assets
                        .image_manifest
                        .entry(key.clone())
                        .or_insert_with(|| entry.clone());
                }
            }
        }
        let manifest = write_assets_ready(&self.dir, manifest, &assets)?;
        if !assets.partial_failures.is_empty() && !recovery {
            anyhow::bail!(
                "Paddle fresh chunk image persistence failed; OCR saved for recovery: {:?}",
                assets.partial_failures
            );
        }
        let lookup = if recovery && !assets.partial_failures.is_empty() {
            CacheLookup::OcrReadyAssetsPartial {
                result_path: self.dir.join("result.json"),
                assets_dir,
                manifest,
            }
        } else {
            CacheLookup::CompleteHit {
                result_path: self.dir.join("result.json"),
                assets_dir,
                manifest,
            }
        };
        match lookup {
            CacheLookup::CompleteHit {
                result_path,
                assets_dir,
                manifest,
            }
            | CacheLookup::OcrReadyAssetsPartial {
                result_path,
                assets_dir,
                manifest,
            } => Ok(self.result(
                result_path,
                assets_dir,
                ChunkAssetsOutcome {
                    image_manifest: manifest.image_manifest,
                    partial_failures: manifest.partial_failures,
                },
            )),
            _ => unreachable!("persisted Paddle chunk"),
        }
    }
    fn result(
        &self,
        result_path: PathBuf,
        assets_dir: PathBuf,
        assets: ChunkAssetsOutcome,
    ) -> ChunkResultRef {
        ChunkResultRef {
            chunk_index: self.chunk.chunk_index,
            start_page: self.chunk.start_page,
            end_page: self.chunk.end_page,
            result_path,
            assets_dir,
            assets,
        }
    }
}

fn server_scope(deps: &ProcessRuntimeDeps) -> String {
    if deps.config.api_keys.is_empty() {
        return "local".into();
    }
    if deps.config.api_keys.len() == 1 {
        return "single_tenant".into();
    }
    "job_private".into()
}

pub(super) async fn run_local_paddle_chunks(
    deps: &ProcessRuntimeDeps,
    job: &mut JobRuntimeState,
    client: &PaddleClient,
    source_pdf: &Path,
    model_name: &str,
    provider_result_json_path: &Path,
    job_root: &Path,
    parent_job_id: Option<&str>,
) -> Result<()> {
    let inflight = global_paddle_inflight_semaphore(deps.paddle_runtime().global_max_inflight);
    run_local_paddle_chunks_with_semaphore(
        deps,
        job,
        client,
        source_pdf,
        model_name,
        provider_result_json_path,
        job_root,
        parent_job_id,
        inflight,
    )
    .await
}

pub(super) async fn run_local_paddle_chunks_with_semaphore(
    deps: &ProcessRuntimeDeps,
    job: &mut JobRuntimeState,
    client: &PaddleClient,
    source_pdf: &Path,
    model_name: &str,
    provider_result_json_path: &Path,
    job_root: &Path,
    parent_job_id: Option<&str>,
    inflight_semaphore: Arc<Semaphore>,
) -> Result<()> {
    let dir = job_root.join("paddle_chunks");
    let _tmp_guard = TempDirGuard(dir.join("tmp"));
    let result = run_coordinator(
        deps,
        job,
        client,
        source_pdf,
        model_name,
        provider_result_json_path,
        job_root,
        parent_job_id,
        inflight_semaphore,
    )
    .await;
    let _ = tokio::fs::remove_dir_all(dir.join("tmp")).await;
    result
}

struct TempDirGuard(PathBuf);

impl Drop for TempDirGuard {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

#[cfg(test)]
mod scope_tests {
    use super::server_scope;
    use crate::job_runner::ocr_flow::failure_regression_tests::test_deps;

    #[test]
    fn cache_scope_has_local_single_tenant_and_job_private_modes() {
        let mut deps = test_deps("cache-scope");
        std::sync::Arc::get_mut(&mut deps.config)
            .unwrap()
            .api_keys
            .clear();
        assert_eq!(server_scope(&deps), "local");
        std::sync::Arc::get_mut(&mut deps.config)
            .unwrap()
            .api_keys
            .insert("one".into());
        assert_eq!(server_scope(&deps), "single_tenant");
        std::sync::Arc::get_mut(&mut deps.config)
            .unwrap()
            .api_keys
            .insert("two".into());
        assert_eq!(server_scope(&deps), "job_private");
    }
}

async fn run_coordinator(
    deps: &ProcessRuntimeDeps,
    job: &mut JobRuntimeState,
    client: &PaddleClient,
    source_pdf: &Path,
    model_name: &str,
    output: &Path,
    root: &Path,
    parent: Option<&str>,
    inflight_semaphore: Arc<Semaphore>,
) -> Result<()> {
    let source = source_pdf.to_owned();
    let total = tokio::task::spawn_blocking(move || {
        lopdf::Document::load(&source).map(|d| d.get_pages().len() as u32)
    })
    .await??;
    let Some(plan) = split_paddle_chunks(deps, job, source_pdf, root, total, parent).await? else {
        return Ok(());
    };
    job.stage = Some("ocr_processing".into());
    job.progress_current = Some(0);
    job.progress_total = Some(total as i64);
    let user_no_cache = bypass_cache(job);
    let multi_key_private = deps.config.api_keys.len() > 1;
    let use_shared_cache = !user_no_cache && !multi_key_private;
    if multi_key_private {
        job.append_log("Paddle chunk cache disabled because multiple API keys are configured without per-user principal isolation");
    }
    let effective_max_chunk_bytes = deps
        .paddle_runtime()
        .effective_chunk_max_bytes(&deps.config.provider_limits);
    let scope = server_scope(deps);
    let optional = build_paddle_optional_payload(
        model_name,
        deps.paddle_runtime().max_input_images,
        &job.request_payload.ocr.options,
    );
    let digests = plan
        .chunks
        .iter()
        .map(|c| {
            compute_chunk_cache_digest(
                &scope,
                &c.pdf_sha256,
                model_name,
                &client.base_url,
                &optional,
            )
        })
        .collect::<Vec<_>>();
    let _leases = if !use_shared_cache {
        None
    } else {
        Some(acquire_cache_leases(digests.clone()))
    };
    let cancel = CancellationToken::new();
    struct CancelOnDrop(CancellationToken);
    impl Drop for CancelOnDrop {
        fn drop(&mut self) {
            self.0.cancel();
        }
    }
    let _cancel_guard = CancelOnDrop(cancel.clone());
    let cancel_flag = Arc::new(AtomicBool::new(false));
    let watcher_cancel = cancel.clone();
    let watcher_flag = cancel_flag.clone();
    let watcher_db = deps.db.clone();
    let watcher_registry = deps.canceled_jobs.clone();
    let watcher_job_id = job.job_id.clone();
    let watcher_parent = parent.map(str::to_string);
    let cancel_watcher = tokio::spawn(async move {
        loop {
            let extra = watcher_parent.clone().into_iter().collect::<Vec<_>>();
            if is_job_canceled(
                watcher_db.as_ref(),
                watcher_registry.as_ref(),
                &watcher_job_id,
                &extra,
            )
            .await
            {
                watcher_flag.store(true, Ordering::Release);
                watcher_cancel.cancel();
                break;
            }
            tokio::time::sleep(Duration::from_millis(50)).await;
        }
    });
    struct AbortOnDrop(tokio::task::JoinHandle<()>);
    impl Drop for AbortOnDrop {
        fn drop(&mut self) {
            self.0.abort();
        }
    }
    let _cancel_watcher_guard = AbortOnDrop(cancel_watcher);
    let fatal_stop = Arc::new(AtomicBool::new(false));
    let image_http = Arc::new(super::paddle_markdown::build_image_client(
        deps.paddle_runtime().allow_private_urls,
    )?);
    let (tx, mut rx) = mpsc::channel::<ChunkEvent>(64);
    let mut workers = tokio::task::JoinSet::new();
    let mut next = 0;
    let mut active = 0;
    let mut done = 0;
    let count = plan.chunks.len();
    let mut progress = vec![ChunkProgressState::Pending; count];
    let mut results: Vec<Option<ChunkResultRef>> = vec![None; count];
    let mut attempts = vec![json!({"submits":0,"retries":0}); count];
    let mut cached_pages = 0u32;
    let mut completed_pages = 0u32;
    let mut active_pages = 0u32;
    let mut display_high_water = 0u32;
    let mut throttled_until = Instant::now();
    let mut last_progress_flush = Instant::now() - Duration::from_secs(1);
    let dir = root.join("paddle_chunks");
    let mut failure = None;
    while done < count {
        if should_stop_polling(deps, &job.job_id, parent).await {
            cancel_flag.store(true, Ordering::Release);
            cancel.cancel();
            break;
        }
        let limit = if Instant::now() < throttled_until {
            1
        } else {
            deps.paddle_runtime().chunk_workers.clamp(1, 4)
        };
        while active < limit && next < count {
            if fatal_stop.load(Ordering::Acquire) {
                cancel.cancel();
                break;
            }
            let c = plan.chunks[next].clone();
            let digest = digests[next].clone();
            let worker = Worker {
                client: client.without_transport_retries(),
                model: model_name.into(),
                optional: optional.clone(),
                dir: if !use_shared_cache {
                    dir.join(format!("tmp/results/chunk-{next:04}"))
                } else {
                    cache_entry_dir(&deps.persist.data_root, &scope, &digest)
                },
                chunk_path: dir.join(&c.rel_path),
                chunk: c,
                use_shared_cache,
                bust_provider_cache: user_no_cache,
                max_chunk_bytes: effective_max_chunk_bytes,
                allow_private: deps.paddle_runtime().allow_private_urls,
                poll_timeout: job.request_payload.ocr.poll_timeout.max(1) as u64,
                poll_interval: job.request_payload.ocr.poll_interval.max(1) as u64,
                publish_mode: super::paddle::PaddlePublishMode::ChunkPrivateOnly,
                inflight_semaphore: inflight_semaphore.clone(),
                events: tx.clone(),
                cancel: cancel.clone(),
                fatal_stop: fatal_stop.clone(),
                image_http: image_http.clone(),
            };
            attempts[next]["dispatch_concurrency"] = json!(limit);
            let index = next;
            workers.spawn(async move {
                let result=tokio::select!{biased;_=worker.cancel.cancelled()=>return, r=worker.run(&digest)=>r};
                let event=match result {Ok(result)=>ChunkEvent::Completed{chunk_index:index,result},Err(error)=>{
                    let fatal_stop_all=is_fatal_stop_all_error(&error);
                    if fatal_stop_all {
                        worker.fatal_stop.store(true, Ordering::Release);
                        worker.cancel.cancel();
                    }
                    ChunkEvent::Failed{chunk_index:index,error,fatal_stop_all}
                }};
                let _=worker.events.send(event).await;
            });
            active += 1;
            next += 1;
        }
        let event = tokio::select! {
            e=rx.recv()=>e,
            joined=workers.join_next(),if !workers.is_empty()=>{
                if let Some(Err(error))=joined{failure=Some(anyhow!("Paddle chunk worker failed: {error}"));cancel.cancel();break;}
                continue;
            },
            _=tokio::time::sleep(Duration::from_millis(50))=>continue,
        };
        let Some(event) = event else {
            failure = Some(anyhow!("Paddle chunk event channel closed"));
            break;
        };
        let index = match event {
            ChunkEvent::CacheHit {
                chunk_index,
                page_count,
            } => {
                cached_pages += page_count;
                progress[chunk_index] = ChunkProgressState::Cached(page_count);
                chunk_index
            }
            ChunkEvent::Submitted {
                chunk_index,
                task_id,
                trace_id,
            } => {
                let old = progress[chunk_index].pages();
                progress[chunk_index] = ChunkProgressState::Active {
                    extracted: old,
                    total: plan.chunks[chunk_index].page_count,
                };
                active_pages = progress
                    .iter()
                    .map(|state| match state {
                        ChunkProgressState::Active { extracted, .. } => *extracted,
                        _ => 0,
                    })
                    .sum();
                let submits = attempts[chunk_index]["submits"].as_u64().unwrap_or(0) + 1;
                attempts[chunk_index]["submits"] = json!(submits);
                attempts[chunk_index]["task_id"] = json!(&task_id);
                ocr_provider_diagnostics_mut(job).handle.task_id = Some(task_id);
                super::status::record_provider_trace(job, trace_id);
                chunk_index
            }
            ChunkEvent::Progress {
                chunk_index,
                extracted,
                total,
            } => {
                let extracted = extracted.max(progress[chunk_index].pages());
                progress[chunk_index] = ChunkProgressState::Active { extracted, total };
                active_pages = progress
                    .iter()
                    .map(|state| match state {
                        ChunkProgressState::Active { extracted, .. } => *extracted,
                        _ => 0,
                    })
                    .sum();
                chunk_index
            }
            ChunkEvent::RetryScheduled {
                chunk_index,
                scope,
                attempt,
                max_retries,
                delay_secs,
                reason,
                queue_full,
            } => {
                if queue_full {
                    throttled_until = Instant::now() + Duration::from_secs(30);
                }
                attempts[chunk_index]["retries"] =
                    json!(attempts[chunk_index]["retries"].as_u64().unwrap_or(0) + 1);
                progress[chunk_index] = ChunkProgressState::Active {
                    extracted: 0,
                    total: plan.chunks[chunk_index].page_count,
                };
                active_pages = progress
                    .iter()
                    .map(|state| match state {
                        ChunkProgressState::Active { extracted, .. } => *extracted,
                        _ => 0,
                    })
                    .sum();
                register_job_retry(job);
                crate::job_events::record_custom_runtime_event_with_resources(
                    deps.db.as_ref(),
                    &deps.persist.data_root,
                    &deps.persist.output_root,
                    &job.snapshot(),
                    "warn",
                    "retry_scheduled",
                    "Paddle 短暂异常，准备重试",
                    Some(
                        json!({"scope":format!("paddle_{scope}"),"chunk_index":chunk_index,
                    "attempt":attempt,"max_attempts":max_retries+1,"delay_seconds":delay_secs,"reason":reason,"queue_full":queue_full}),
                    ),
                );
                chunk_index
            }
            ChunkEvent::Completed {
                chunk_index,
                result,
            } => {
                if !result.assets.partial_failures.is_empty() {
                    crate::job_events::record_custom_runtime_event_with_resources(
                        deps.db.as_ref(),
                        &deps.persist.data_root,
                        &deps.persist.output_root,
                        &job.snapshot(),
                        "warn",
                        "markdown_assets_partial",
                        "已保留识别结果，部分 Markdown 图片无法恢复",
                        Some(
                            json!({"chunk_index":chunk_index,"failures":result.assets.partial_failures}),
                        ),
                    );
                }
                let was_cached = matches!(progress[chunk_index], ChunkProgressState::Cached(_));
                progress[chunk_index] =
                    ChunkProgressState::Completed(plan.chunks[chunk_index].page_count);
                if was_cached {
                    cached_pages = cached_pages.saturating_sub(plan.chunks[chunk_index].page_count);
                    cached_pages += plan.chunks[chunk_index].page_count;
                } else {
                    completed_pages += plan.chunks[chunk_index].page_count;
                }
                active_pages = progress
                    .iter()
                    .map(|state| match state {
                        ChunkProgressState::Active { extracted, .. } => *extracted,
                        _ => 0,
                    })
                    .sum();
                attempts[chunk_index]["state"] = json!("completed");
                results[chunk_index] = Some(result);
                done += 1;
                active -= 1;
                chunk_index
            }
            ChunkEvent::Failed {
                chunk_index,
                error,
                fatal_stop_all,
            } => {
                attempts[chunk_index]["state"] = json!("failed");
                attempts[chunk_index]["fatal_stop_all"] = json!(fatal_stop_all);
                let error = super::paddle_errors::attach_paddle_runtime_error(job, error, "chunk");
                let recoverable_pages = if !use_shared_cache {
                    0
                } else {
                    cached_pages + completed_pages
                };
                if is_quota_exceeded_error(&error) {
                    job.stage_detail = Some(if user_no_cache {
                        format!("今日 PaddleOCR 额度已用尽（当前为忽略缓存强制重跑模式，本次已识别的 {completed_pages}/{total} 页临时结果不会用于后续恢复）。")
                    } else if multi_key_private {
                        format!("今日 PaddleOCR 额度已用尽（当前多 API Key 服务端未启用跨任务共享分片缓存，本次已识别的 {completed_pages}/{total} 页临时结果不会用于后续恢复）。")
                    } else if recoverable_pages > 0 {
                        format!("今日 PaddleOCR 额度已用尽。已保存 {recoverable_pages}/{total} 页识别结果，额度恢复后点击「重试 OCR」可继续处理剩余分片。")
                    } else {
                        "今日 PaddleOCR 额度已用尽，尚未保存可恢复的分片结果，额度恢复后可重新提交。".to_string()
                    });
                } else {
                    job.stage_detail = Some(format!(
                        "Paddle 分片 {} 失败，已保存 {recoverable_pages}/{total} 页识别结果",
                        chunk_index + 1
                    ));
                }
                job.append_log(
                    job.stage_detail
                        .clone()
                        .as_deref()
                        .unwrap_or("Paddle chunk failed"),
                );
                failure = Some(error);
                cancel.cancel();
                atomic_write(&dir.join("attempts.json"), &serde_json::to_vec(&attempts)?)?;
                save_ocr_job(deps, job, parent).await?;
                break;
            }
        };
        display_high_water = display_high_water
            .max(cached_pages + completed_pages + active_pages)
            .min(total);
        let cached = cached_pages;
        job.progress_current = Some(display_high_water as i64);
        job.progress_total = Some(total as i64);
        job.stage = Some("ocr_processing".into());
        job.stage_detail = Some(if cached > 0 && display_high_water < total {
                format!(
                    "已复用 {cached} 页历史识别结果，正在继续处理剩余 {} 页",
                    total - (cached + completed_pages).min(total)
            )
        } else {
            format!(
                "Paddle 分片解析中（第 {}/{count} 片，已完成 {display_high_water}/{total} 页）",
                index + 1
            )
        });
        job.updated_at = now_iso();
        let terminal = matches!(progress[index], ChunkProgressState::Completed(_)
            | ChunkProgressState::Cached(_));
        atomic_write(&dir.join("attempts.json"), &serde_json::to_vec(&attempts)?)?;
        if cfg!(test) || terminal || last_progress_flush.elapsed() >= Duration::from_millis(500) {
            atomic_write(
                &dir.join("progress.json"),
                &serde_json::to_vec(
                &json!({"completed_pages":display_high_water,"total_pages":total,"completed_chunks":done}),
                )?,
            )?;
            save_ocr_job(deps, job, parent).await?;
            last_progress_flush = Instant::now();
        }
    }
    cancel.cancel();
    while let Some(result) = workers.join_next().await {
        if let Err(e) = result {
            if failure.is_none() {
                failure = Some(anyhow!("Paddle worker shutdown failed: {e}"));
            }
        }
    }
    if let Some(error) = failure {
        return Err(error);
    }
    if done < count {
        return Ok(());
    }
    let results = results
        .into_iter()
        .collect::<Option<Vec<_>>>()
        .ok_or_else(|| anyhow!("missing Paddle chunks"))?;
    let merge_results = results.clone();
    let merge_output = output.to_owned();
    let merge_cancel = cancel_flag.clone();
    let merged = tokio::task::spawn_blocking(move || {
        super::paddle_markdown::merge_paddle_chunk_files_streaming_with_cancel(
            &merge_results,
            total,
            count,
            &merge_output,
            &merge_cancel,
        )
    })
    .await??;
    if !merged {
        return Ok(());
    }
    job_artifacts_mut(job).provider_summary_json = Some(output.to_string_lossy().into_owned());
    ocr_provider_diagnostics_mut(job)
        .artifacts
        .provider_result_json = Some(output.to_string_lossy().into_owned());
    let root = root.to_owned();
    let publish_cancel = cancel_flag.clone();
    if let Some(path) =
        tokio::task::spawn_blocking(move || {
            super::paddle_markdown::publish_merged_markdown_from_chunks_with_cancel(
                &results,
                &root,
                &publish_cancel,
            )
        })
            .await??
    {
        job.append_log(&format!("published markdown: {}", path.display()));
    }
    ocr_provider_diagnostics_mut(job).last_error = None;
    Ok(())
}
