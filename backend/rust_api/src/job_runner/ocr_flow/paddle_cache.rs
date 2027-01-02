use super::paddle_markdown::{
    payload_layout_page_count, safe_asset_path, ChunkAssetsOutcome, ChunkImageAssetEntry,
};
use anyhow::{Context, Result};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, HashMap};
use std::io::Read;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex, OnceLock, Weak};

static SINGLEFLIGHTS: OnceLock<Mutex<HashMap<String, Weak<tokio::sync::Mutex<()>>>>> =
    OnceLock::new();
static LEASES: OnceLock<Mutex<HashMap<String, usize>>> = OnceLock::new();

pub(super) async fn acquire_chunk_singleflight(digest: &str) -> tokio::sync::OwnedMutexGuard<()> {
    let lock = {
        let mut map = SINGLEFLIGHTS
            .get_or_init(Default::default)
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        map.retain(|_, v| v.strong_count() > 0);
        match map.get(digest).and_then(Weak::upgrade) {
            Some(lock) => lock,
            None => {
                let lock = Arc::new(tokio::sync::Mutex::new(()));
                map.insert(digest.into(), Arc::downgrade(&lock));
                lock
            }
        }
    };
    lock.lock_owned().await
}

pub(super) struct ChunkCacheLeaseGuard {
    digests: Vec<String>,
}
pub(super) fn acquire_cache_leases(
    digests: impl IntoIterator<Item = String>,
) -> ChunkCacheLeaseGuard {
    let digests = digests.into_iter().collect::<Vec<_>>();
    let mut leases = LEASES
        .get_or_init(Default::default)
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    for digest in &digests {
        *leases.entry(digest.clone()).or_default() += 1;
    }
    ChunkCacheLeaseGuard { digests }
}
impl Drop for ChunkCacheLeaseGuard {
    fn drop(&mut self) {
        let mut map = LEASES
            .get_or_init(Default::default)
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        for digest in &self.digests {
            if let Some(n) = map.get_mut(digest) {
                *n -= 1;
                if *n == 0 {
                    map.remove(digest);
                }
            }
        }
    }
}

pub(super) fn sha256_file(path: &Path) -> Result<String> {
    let mut f = std::fs::File::open(path)?;
    let mut buf = [0u8; 64 * 1024];
    let mut digest = Sha256::new();
    loop {
        let n = f.read(&mut buf)?;
        if n == 0 {
            break;
        }
        digest.update(&buf[..n]);
    }
    Ok(hex_digest(&digest.finalize()))
}

fn sorted_json(value: &Value) -> Value {
    match value {
        Value::Object(map) => Value::Object(
            map.iter()
                .map(|(k, v)| (k.clone(), sorted_json(v)))
                .collect::<BTreeMap<_, _>>()
                .into_iter()
                .collect(),
        ),
        Value::Array(items) => Value::Array(items.iter().map(sorted_json).collect()),
        _ => value.clone(),
    }
}

pub(super) fn compute_chunk_cache_digest(
    scope: &str,
    chunk_pdf_sha256: &str,
    model: &str,
    base_url: &str,
    optional_payload: &Value,
) -> String {
    let base = base_url.trim().trim_end_matches('/');
    let base = url::Url::parse(base)
        .map(|u| u.to_string().trim_end_matches('/').to_string())
        .unwrap_or_else(|_| base.to_string());
    let value = serde_json::json!({"schema_version":1,"splitter_contract_version":1,"scope":scope,
        "chunk_pdf_sha256":chunk_pdf_sha256,"model":crate::ocr_provider::paddle::normalize_model_name(model),
        "base_url":base,"optional_payload":sorted_json(optional_payload)});
    hex_digest(&Sha256::digest(
        serde_json::to_vec(&sorted_json(&value)).expect("JSON digest"),
    ))
}

pub(super) fn cache_entry_dir(data_root: &Path, scope: &str, digest: &str) -> PathBuf {
    let scope_hash = hex_digest(&Sha256::digest(scope.as_bytes()));
    data_root
        .join("cache/paddle_ocr_chunks/v1")
        .join(&scope_hash[..16])
        .join(&digest[..2])
        .join(digest)
}

pub(super) fn atomic_write(path: &Path, bytes: &[u8]) -> Result<()> {
    let parent = path.parent().context("missing atomic write parent")?;
    std::fs::create_dir_all(parent)?;
    let tmp = parent.join(format!(".tmp-{}-{}", std::process::id(), fastrand::u64(..)));
    let result = (|| {
        use std::io::Write;
        let mut f = std::fs::File::create(&tmp)?;
        f.write_all(bytes)?;
        f.sync_all()?;
        drop(f);
        std::fs::rename(&tmp, path)?;
        Ok(())
    })();
    if result.is_err() {
        let _ = std::fs::remove_file(tmp);
    }
    result
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub(super) struct ChunkCacheManifest {
    pub schema_version: u32,
    pub state: String,
    pub result_sha256: String,
    pub page_count: u32,
    pub created_at: String,
    pub last_accessed_at: String,
    #[serde(default)]
    pub image_manifest: BTreeMap<String, ChunkImageAssetEntry>,
    #[serde(default)]
    pub partial_failures: Vec<String>,
}

pub(super) enum CacheLookup {
    Miss,
    CompleteHit {
        result_path: PathBuf,
        assets_dir: PathBuf,
        manifest: ChunkCacheManifest,
    },
    OcrReadyNeedsAssets {
        result_path: PathBuf,
        assets_dir: PathBuf,
        manifest: ChunkCacheManifest,
    },
    OcrReadyAssetsPartial {
        result_path: PathBuf,
        assets_dir: PathBuf,
        manifest: ChunkCacheManifest,
    },
}

pub(super) fn write_ocr_ready(
    dir: &Path,
    payload: &Value,
    page_count: u32,
) -> Result<ChunkCacheManifest> {
    super::paddle_markdown::validate_paddle_payload_page_count(payload, page_count as usize, None)?;
    let bytes = serde_json::to_vec(payload)?;
    atomic_write(&dir.join("result.json"), &bytes)?;
    let now = crate::models::domain::now_iso();
    let manifest = ChunkCacheManifest {
        schema_version: 1,
        state: "ocr_ready".into(),
        result_sha256: hex_digest(&Sha256::digest(&bytes)),
        page_count,
        created_at: now.clone(),
        last_accessed_at: now,
        image_manifest: BTreeMap::new(),
        partial_failures: vec![],
    };
    let _ = std::fs::remove_file(dir.join("complete"));
    atomic_write(&dir.join("manifest.json"), &serde_json::to_vec(&manifest)?)?;
    Ok(manifest)
}

pub(super) fn write_assets_ready(
    dir: &Path,
    mut manifest: ChunkCacheManifest,
    outcome: &ChunkAssetsOutcome,
) -> Result<ChunkCacheManifest> {
    manifest.image_manifest = outcome.image_manifest.clone();
    manifest.partial_failures = outcome.partial_failures.clone();
    manifest.state = if outcome.partial_failures.is_empty() {
        "assets_ready"
    } else {
        "ocr_ready"
    }
    .into();
    manifest.last_accessed_at = crate::models::domain::now_iso();
    atomic_write(&dir.join("manifest.json"), &serde_json::to_vec(&manifest)?)?;
    if outcome.partial_failures.is_empty() {
        atomic_write(&dir.join("complete"), b"1\n")?;
    } else {
        let _ = std::fs::remove_file(dir.join("complete"));
    }
    Ok(manifest)
}

pub(super) fn lookup_cached_chunk(dir: &Path, expected_pages: u32) -> Result<CacheLookup> {
    let lookup = (|| -> Result<CacheLookup> {
        let mut manifest: ChunkCacheManifest =
            serde_json::from_slice(&std::fs::read(dir.join("manifest.json"))?)?;
        anyhow::ensure!(
            manifest.schema_version == 1 && manifest.page_count == expected_pages,
            "cache schema/page mismatch"
        );
        let path = dir.join("result.json");
        anyhow::ensure!(
            sha256_file(&path)? == manifest.result_sha256,
            "cache digest mismatch"
        );
        let payload: Value =
            serde_json::from_reader(std::io::BufReader::new(std::fs::File::open(&path)?))?;
        anyhow::ensure!(
            payload_layout_page_count(&payload) == expected_pages as usize,
            "cache page mismatch"
        );
        let assets_dir = dir.join("assets");
        let mut valid = true;
        for entry in manifest.image_manifest.values() {
            let Ok(rel) = safe_asset_path(&entry.rel_path) else {
                valid = false;
                continue;
            };
            let file = assets_dir.join(rel);
            if sha256_file(&file).ok().as_deref() != Some(entry.sha256.as_str()) {
                valid = false;
            }
        }
        let required = super::paddle_markdown::payload_image_keys(&payload);
        valid &= required
            .iter()
            .all(|key| manifest.image_manifest.contains_key(key));
        if dir.join("complete").is_file() && manifest.state == "assets_ready" && valid {
            manifest.last_accessed_at = crate::models::domain::now_iso();
            // An access-time update cannot invalidate already verified, paid OCR.
            let _ = atomic_write(&dir.join("manifest.json"), &serde_json::to_vec(&manifest)?);
            return Ok(CacheLookup::CompleteHit {
                result_path: path,
                assets_dir,
                manifest,
            });
        }
        Ok(CacheLookup::OcrReadyNeedsAssets {
            result_path: path,
            assets_dir,
            manifest,
        })
    })();
    Ok(lookup.unwrap_or(CacheLookup::Miss))
}

#[derive(Debug, Default)]
pub(crate) struct PaddleCacheCleanupStats {
    pub entries_removed: usize,
    pub bytes_removed: u64,
    pub leased_entries: usize,
}

pub(crate) fn cleanup_paddle_chunk_cache(
    data_root: &Path,
    ttl_days: u64,
    max_bytes: u64,
) -> Result<PaddleCacheCleanupStats> {
    let root = data_root.join("cache/paddle_ocr_chunks/v1");
    let mut entries = Vec::new();
    let mut stats = PaddleCacheCleanupStats::default();
    if !root.exists() {
        return Ok(stats);
    }
    let leased_snapshot = LEASES
        .get_or_init(Default::default)
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .clone();
    for scope in std::fs::read_dir(&root)?.flatten() {
        if !scope.file_type()?.is_dir() {
            continue;
        }
        for prefix in std::fs::read_dir(scope.path())?.flatten() {
            if !prefix.file_type()?.is_dir() {
                continue;
            }
            for entry in std::fs::read_dir(prefix.path())?.flatten() {
                let digest = entry.file_name().to_string_lossy().into_owned();
                if digest.starts_with(".tmp-") || !entry.file_type()?.is_dir() {
                    continue;
                }
                let dir = entry.path();
                let mut bytes = 0;
                for f in walkdir::WalkDir::new(&dir)
                    .follow_links(false)
                    .into_iter()
                    .flatten()
                {
                    if f.file_name().to_string_lossy().starts_with(".tmp-") {
                        continue;
                    }
                    if f.file_type().is_file() {
                        bytes += f.metadata()?.len();
                    }
                }
                let accessed = std::fs::read(dir.join("manifest.json"))
                    .ok()
                    .and_then(|b| serde_json::from_slice::<Value>(&b).ok())
                    .and_then(|v| {
                        v.get("last_accessed_at")
                            .and_then(Value::as_str)
                            .map(str::to_string)
                    })
                    .and_then(|s| chrono::DateTime::parse_from_rfc3339(&s).ok())
                    .map(std::time::SystemTime::from)
                    .or_else(|| entry.metadata().ok().and_then(|m| m.modified().ok()))
                    .unwrap_or(std::time::SystemTime::UNIX_EPOCH);
                let leased = leased_snapshot.get(&digest).copied().unwrap_or(0) > 0;
                if leased {
                    stats.leased_entries += 1;
                }
                entries.push((accessed, dir, bytes, leased));
            }
        }
    }
    entries.sort_by_key(|e| e.0);
    let mut total = entries.iter().map(|e| e.2).sum::<u64>();
    for (accessed, dir, bytes, leased) in entries {
        if leased {
            continue;
        }
        let expired = ttl_days > 0
            && accessed.elapsed().unwrap_or_default().as_secs() >= ttl_days.saturating_mul(86400);
        if expired || (max_bytes > 0 && total > max_bytes) {
            let still_leased = LEASES
                .get_or_init(Default::default)
                .lock()
                .unwrap_or_else(|e| e.into_inner())
                .get(&dir.file_name().unwrap().to_string_lossy().to_string())
                .copied()
                .unwrap_or(0)
                > 0;
            if still_leased {
                stats.leased_entries += 1;
                continue;
            }
            std::fs::remove_dir_all(&dir)?;
            total = total.saturating_sub(bytes);
            stats.entries_removed += 1;
            stats.bytes_removed += bytes;
        }
    }
    Ok(stats)
}

pub(super) fn hex_digest(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    fn root() -> PathBuf {
        std::env::temp_dir().join(format!("paddle-cache-test-{}", fastrand::u64(..)))
    }
    #[test]
    fn canonical_digest_is_stable_recursive_and_sensitive_to_model_payload_scope_and_endpoint_path()
    {
        let a = json!({"nested":{"z":2,"a":1},"x":[{"y":2,"b":3}]});
        let b = json!({"x":[{"b":3,"y":2}],"nested":{"a":1,"z":2}});
        let key =
            compute_chunk_cache_digest("local", "pdf", "VL-1.6", "https://EXAMPLE.com/api/", &a);
        assert_eq!(
            key,
            compute_chunk_cache_digest("local", "pdf", "VL-1.6", "https://example.com/api", &b)
        );
        for other in [
            compute_chunk_cache_digest("other", "pdf", "VL-1.6", "https://example.com/api", &a),
            compute_chunk_cache_digest("local", "pdf", "VL-1.8", "https://example.com/api", &a),
            compute_chunk_cache_digest("local", "pdf", "VL-1.6", "https://example.com/other", &a),
            compute_chunk_cache_digest(
                "local",
                "pdf",
                "VL-1.6",
                "https://example.com/api",
                &json!({}),
            ),
        ] {
            assert_ne!(key, other);
        }
    }
    #[test]
    fn two_phase_checks_hash_page_count_assets_and_completeness() {
        let root = root();
        let dir = cache_entry_dir(&root, "local", &"a".repeat(64));
        let payload = super::super::paddle_markdown::test_paddle_payload(vec![
            json!({"markdown":{"images":{"imgs/0.png":"YQ=="}}}),
        ]);
        let manifest = write_ocr_ready(&dir, &payload, 1).unwrap();
        assert!(matches!(
            lookup_cached_chunk(&dir, 1).unwrap(),
            CacheLookup::OcrReadyNeedsAssets { .. }
        ));
        let image = dir.join("assets/p0000/imgs/0.png");
        std::fs::create_dir_all(image.parent().unwrap()).unwrap();
        std::fs::write(&image, b"a").unwrap();
        let outcome = ChunkAssetsOutcome {
            image_manifest: BTreeMap::from([(
                "0:imgs/0.png".into(),
                ChunkImageAssetEntry {
                    rel_path: "p0000/imgs/0.png".into(),
                    sha256: sha256_file(&image).unwrap(),
                },
            )]),
            partial_failures: vec![],
        };
        write_assets_ready(&dir, manifest, &outcome).unwrap();
        assert!(matches!(
            lookup_cached_chunk(&dir, 1).unwrap(),
            CacheLookup::CompleteHit { .. }
        ));
        assert!(matches!(
            lookup_cached_chunk(&dir, 2).unwrap(),
            CacheLookup::Miss
        ));
        std::fs::write(&image, b"bad").unwrap();
        assert!(matches!(
            lookup_cached_chunk(&dir, 1).unwrap(),
            CacheLookup::OcrReadyNeedsAssets { .. }
        ));
        std::fs::write(dir.join("result.json"), b"bad").unwrap();
        assert!(matches!(
            lookup_cached_chunk(&dir, 1).unwrap(),
            CacheLookup::Miss
        ));
        std::fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn cleanup_honors_refcounted_leases_ttl_and_lru() {
        let root = root();
        let payload = super::super::paddle_markdown::test_paddle_payload(vec![json!({})]);
        let keys = ["a".repeat(64), "b".repeat(64), "c".repeat(64)];
        let dirs = keys
            .iter()
            .map(|k| cache_entry_dir(&root, "local", k))
            .collect::<Vec<_>>();
        for (i, dir) in dirs.iter().enumerate() {
            let mut m = write_ocr_ready(dir, &payload, 1).unwrap();
            m.last_accessed_at = format!("2000-01-0{}T00:00:00Z", i + 1);
            atomic_write(&dir.join("manifest.json"), &serde_json::to_vec(&m).unwrap()).unwrap();
        }
        let lease = acquire_cache_leases(vec![keys[0].clone()]);
        let lease2 = acquire_cache_leases(vec![keys[0].clone()]);
        drop(lease2);
        let stats = cleanup_paddle_chunk_cache(&root, 7, 0).unwrap();
        assert_eq!(stats.entries_removed, 2);
        assert_eq!(stats.leased_entries, 1);
        assert!(dirs[0].exists());
        drop(lease);
        let stats = cleanup_paddle_chunk_cache(&root, 0, 1).unwrap();
        assert_eq!(stats.entries_removed, 1);
        std::fs::remove_dir_all(root).unwrap();
    }
    #[tokio::test]
    async fn singleflight_waiters_share_lock_and_unused_entries_are_weak() {
        let key = format!("test-{}", fastrand::u64(..));
        let guard = acquire_chunk_singleflight(&key).await;
        assert!(tokio::time::timeout(
            std::time::Duration::from_millis(10),
            acquire_chunk_singleflight(&key)
        )
        .await
        .is_err());
        drop(guard);
        let guard = acquire_chunk_singleflight(&key).await;
        drop(guard);
        let _other = acquire_chunk_singleflight("sweep-unused").await;
        assert!(!SINGLEFLIGHTS
            .get()
            .unwrap()
            .lock()
            .unwrap()
            .contains_key(&key));
    }
}

#[cfg(test)]
mod lru_tests {
    use super::*;
    #[test]
    fn capacity_evicts_oldest_first_and_preserves_temporary_entries() {
        let root = std::env::temp_dir().join(format!("paddle-cache-lru-{}", fastrand::u64(..)));
        let payload =
            super::super::paddle_markdown::test_paddle_payload(vec![serde_json::json!({})]);
        let old = cache_entry_dir(&root, "local", &"a".repeat(64));
        let new = cache_entry_dir(&root, "local", &"b".repeat(64));
        let mut manifest = write_ocr_ready(&old, &payload, 1).unwrap();
        manifest.last_accessed_at = "2000-01-01T00:00:00Z".into();
        atomic_write(
            &old.join("manifest.json"),
            &serde_json::to_vec(&manifest).unwrap(),
        )
        .unwrap();
        write_ocr_ready(&new, &payload, 1).unwrap();
        let tmp = old.parent().unwrap().join(".tmp-inflight");
        std::fs::create_dir_all(&tmp).unwrap();
        std::fs::write(tmp.join("partial"), b"keep").unwrap();
        let size = walkdir::WalkDir::new(&new)
            .into_iter()
            .flatten()
            .filter(|e| e.file_type().is_file())
            .map(|e| e.metadata().unwrap().len())
            .sum::<u64>();
        let stats = cleanup_paddle_chunk_cache(&root, 0, size).unwrap();
        assert_eq!(stats.entries_removed, 1);
        assert!(!old.exists());
        assert!(new.exists());
        assert!(tmp.join("partial").exists());
        std::fs::remove_dir_all(root).unwrap();
    }
}

#[cfg(test)]
mod recovery_edge_tests {
    use super::*;
    #[test]
    fn invalid_asset_paths_keep_verified_ocr_and_readonly_access_timestamp_does_not_rebill() {
        let root = std::env::temp_dir().join(format!("paddle-cache-edge-{}", fastrand::u64(..)));
        let payload =
            super::super::paddle_markdown::test_paddle_payload(vec![serde_json::json!({})]);
        let manifest = write_ocr_ready(&root, &payload, 1).unwrap();
        write_assets_ready(&root, manifest, &ChunkAssetsOutcome::default()).unwrap();
        let path = root.join("manifest.json");
        let mut permissions = std::fs::metadata(&path).unwrap().permissions();
        permissions.set_readonly(true);
        std::fs::set_permissions(&path, permissions).unwrap();
        assert!(matches!(
            lookup_cached_chunk(&root, 1).unwrap(),
            CacheLookup::CompleteHit { .. }
        ));
        let mut permissions = std::fs::metadata(&path).unwrap().permissions();
        permissions.set_readonly(false);
        std::fs::set_permissions(&path, permissions).unwrap();
        let mut manifest: ChunkCacheManifest =
            serde_json::from_slice(&std::fs::read(&path).unwrap()).unwrap();
        manifest.image_manifest.insert(
            "bad".into(),
            ChunkImageAssetEntry {
                rel_path: "../escape.png".into(),
                sha256: "bad".into(),
            },
        );
        atomic_write(&path, &serde_json::to_vec(&manifest).unwrap()).unwrap();
        assert!(matches!(
            lookup_cached_chunk(&root, 1).unwrap(),
            CacheLookup::OcrReadyNeedsAssets { .. }
        ));
        std::fs::remove_dir_all(root).unwrap();
    }
}
