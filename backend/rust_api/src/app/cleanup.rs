//! Background retention/cleanup for unbounded-growth DB state and orphaned
//! upload files.
//!
//! Independent retention sweeps:
//!
//! - `events` rows for jobs that have reached a terminal state
//!   (`succeeded` / `failed` / `canceled`) are deleted once older than
//!   `RUST_API_EVENTS_RETENTION_DAYS` (default 30). Jobs that are still
//!   `queued` or `running` are never touched by this, regardless of age.
//! - `uploads` rows (and their `uploads_dir/<upload_id>/` directory on disk)
//!   are deleted once older than `RUST_API_ORPHAN_UPLOAD_RETENTION_HOURS`
//!   (default 48) *and* no row in `jobs` references that `upload_id`.
//! - Duplicate MinerU unpack files, stale per-job bundle copies, and no-longer-needed
//!   previous PDFs are removed only from succeeded, unreferenced job directories.
//! - Render preparation caches in succeeded, unreferenced jobs expire after
//!   `RUST_API_DERIVED_CACHE_RETENTION_DAYS` (default 0, disabled).
//!
//! This module only knows about `Db` plus plain paths, not `AppState` — it
//! is wired up from `app::state` (one-shot sweep at startup) and
//! `app::server` (recurring sweep while the server is running).

use std::collections::BTreeSet;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::{Duration, SystemTime};

use anyhow::Result;
use tracing::{info, warn};

use crate::db::Db;
use crate::models::domain::JobStatusKind;
use crate::services::derived_artifacts::intermediates::{
    cleanup_protected_job_ids_snapshot, job_dirs_referenced_by, prune_succeeded_job_intermediates,
    try_lock_job_for_cleanup, IntermediatesPruned,
};
use crate::services::derived_artifacts::retention::prune_succeeded_job_render_cache;

/// How often the recurring sweep runs once the server is up. Deliberately
/// coarse: this is maintenance, not something latency-sensitive.
const CLEANUP_INTERVAL: Duration = Duration::from_secs(6 * 60 * 60);
/// Incoming multipart upload `.part` files older than this are abandoned and
/// safe to remove.
const STALE_INCOMING_PART_AGE: Duration = Duration::from_secs(2 * 60 * 60);

#[derive(Clone, Copy, Debug)]
pub struct RetentionSettings {
    pub events_retention_days: u64,
    pub orphan_upload_retention_hours: u64,
    pub derived_cache_retention_days: u64,
    pub paddle_chunk_cache_ttl_days: u64,
    pub paddle_chunk_cache_max_bytes: u64,
}

impl RetentionSettings {
    pub fn from_env() -> Self {
        Self {
            paddle_chunk_cache_ttl_days: env_u64_allow_zero("RUST_API_PADDLE_CHUNK_CACHE_TTL_DAYS", 7),
            paddle_chunk_cache_max_bytes: env_u64_allow_zero("RUST_API_PADDLE_CHUNK_CACHE_MAX_BYTES", 5368709120),
            events_retention_days: env_u64_allow_zero("RUST_API_EVENTS_RETENTION_DAYS", 30),
            orphan_upload_retention_hours: env_u64_allow_zero(
                "RUST_API_ORPHAN_UPLOAD_RETENTION_HOURS",
                48,
            ),
            derived_cache_retention_days: env_u64_allow_zero(
                "RUST_API_DERIVED_CACHE_RETENTION_DAYS",
                0,
            ),
        }
    }
}

/// Same shape as `config::env_vars::env_u64`, except `0` is a legitimate,
/// meaningful value here ("disable this cleanup") rather than "unset", so it
/// must not be filtered out in favor of the fallback.
fn env_u64_allow_zero(name: &str, fallback: u64) -> u64 {
    std::env::var(name)
        .ok()
        .and_then(|value| value.trim().parse::<u64>().ok())
        .unwrap_or(fallback)
}

pub fn log_startup_settings(settings: &RetentionSettings) {
    info!(
        "retention cleanup: events_retention_days={} ({}), orphan_upload_retention_hours={} ({}), derived_cache_retention_days={} ({}), sweep_interval_secs={}",
        settings.events_retention_days,
        if settings.events_retention_days == 0 {
            "disabled"
        } else {
            "enabled"
        },
        settings.orphan_upload_retention_hours,
        if settings.orphan_upload_retention_hours == 0 {
            "disabled"
        } else {
            "enabled"
        },
        settings.derived_cache_retention_days,
        if settings.derived_cache_retention_days == 0 {
            "disabled"
        } else {
            "enabled"
        },
        CLEANUP_INTERVAL.as_secs(),
    );
}

/// Runs one cleanup sweep (events, then orphaned uploads). Safe to call
/// repeatedly - each call re-evaluates retention windows against the
/// current time, and the underlying deletes are idempotent.
pub fn run_cleanup_once(settings: &RetentionSettings, db: &Db, data_root: &Path) -> Result<()> {
    crate::job_runner::cleanup_paddle_chunk_cache(data_root, settings.paddle_chunk_cache_ttl_days, settings.paddle_chunk_cache_max_bytes)?;
    let expired_idempotency_keys =
        db.delete_expired_idempotency_keys(chrono::Utc::now())?;
    if expired_idempotency_keys > 0 {
        info!("retention cleanup: deleted {expired_idempotency_keys} expired idempotency key(s)");
    }

    if settings.events_retention_days > 0 {
        let deleted = db.cleanup_expired_events(settings.events_retention_days)?;
        if deleted > 0 {
            info!(
                "retention cleanup: deleted {deleted} event row(s) older than {} day(s) for finished jobs",
                settings.events_retention_days
            );
        }
    }

    if settings.orphan_upload_retention_hours > 0 {
        let orphans = db.cleanup_orphaned_uploads(settings.orphan_upload_retention_hours)?;
        if !orphans.is_empty() {
            let mut removed_dirs = 0usize;
            for upload in &orphans {
                if remove_upload_dir(&upload.stored_path) {
                    removed_dirs += 1;
                }
            }
            info!(
                "retention cleanup: deleted {} orphaned upload record(s) older than {} hour(s), removed {removed_dirs} on-disk upload directory(ies)",
                orphans.len(),
                settings.orphan_upload_retention_hours
            );
        }
    }

    let removed_parts = cleanup_stale_incoming_parts(
        &data_root.join("uploads").join(".incoming"),
        STALE_INCOMING_PART_AGE,
    );
    if removed_parts > 0 {
        info!("retention cleanup: deleted {removed_parts} stale incoming upload .part file(s)");
    }

    let active_jobs = db.active_jobs_for_cleanup()?;
    let mut busy_job_dirs = BTreeSet::new();
    for job in &active_jobs {
        busy_job_dirs.extend(job_dirs_referenced_by(data_root, job));
    }
    busy_job_dirs.extend(cleanup_protected_job_ids_snapshot());
    let mut succeeded_jobs = db.succeeded_jobs_for_cleanup()?;
    let mut duplicate_pruned = IntermediatesPruned::default();
    let mut render_cache_pruned = IntermediatesPruned::default();
    let cache_cutoff = SystemTime::now()
        .checked_sub(Duration::from_secs(
            settings
                .derived_cache_retention_days
                .saturating_mul(24 * 3600),
        ))
        .unwrap_or(SystemTime::UNIX_EPOCH);
    for job in &mut succeeded_jobs {
        if busy_job_dirs.contains(&job.job_id) {
            continue;
        }
        // Acquire exclusive per-job cleanup guard so no concurrent in-place
        // rerun or derived job creation can race between DB re-check and disk
        // deletion. Non-blocking: skips immediately if this job is protected.
        let Some(_job_cleanup_guard) = try_lock_job_for_cleanup(&job.job_id) else {
            continue;
        };
        let Ok(Some(fresh)) = db.get_job_optional(&job.job_id) else {
            continue;
        };
        if fresh.status != JobStatusKind::Succeeded
            || fresh.execution_generation != job.execution_generation
        {
            continue;
        }
        if db.active_derived_job(&job.job_id)?.is_some() {
            continue;
        }
        let pruned = prune_succeeded_job_intermediates(data_root, job, &busy_job_dirs);
        if pruned.record_changed {
            let _ = db.save_job_guarded(job, true)?;
        }
        duplicate_pruned.add(pruned);
        if settings.derived_cache_retention_days > 0 {
            let Ok(Some(rechecked)) = db.get_job_optional(&job.job_id) else {
                continue;
            };
            if rechecked.status != JobStatusKind::Succeeded
                || rechecked.execution_generation != job.execution_generation
            {
                continue;
            }
            if db.active_derived_job(&job.job_id)?.is_some() {
                continue;
            }
            render_cache_pruned.add(prune_succeeded_job_render_cache(
                data_root,
                job,
                cache_cutoff,
            ));
        }
    }
    log_prune_result("duplicate intermediate", duplicate_pruned, "succeeded jobs");
    if settings.derived_cache_retention_days > 0 {
        log_prune_result("render cache", render_cache_pruned, "succeeded jobs");
    }

    Ok(())
}

pub(crate) fn cleanup_stale_incoming_parts(incoming_dir: &Path, max_age: Duration) -> usize {
    let Ok(entries) = std::fs::read_dir(incoming_dir) else {
        return 0;
    };
    let now = SystemTime::now();
    let mut removed = 0usize;
    for entry in entries.flatten() {
        let path = entry.path();
        let is_part = path
            .extension()
            .and_then(|ext| ext.to_str())
            .is_some_and(|ext| ext.eq_ignore_ascii_case("part"));
        if !is_part {
            continue;
        }
        let Ok(meta) = path.symlink_metadata() else {
            continue;
        };
        if !meta.is_file() || meta.file_type().is_symlink() {
            continue;
        }
        let Ok(modified) = meta.modified() else {
            continue;
        };
        let age = now.duration_since(modified).unwrap_or(Duration::ZERO);
        if age >= max_age && std::fs::remove_file(&path).is_ok() {
            removed += 1;
        }
    }
    removed
}

fn log_prune_result(label: &str, pruned: IntermediatesPruned, scope: &str) {
    if pruned.files > 0 {
        info!(
            "retention cleanup: deleted {} {label} file(s) ({} bytes) from {scope}",
            pruned.files, pruned.bytes
        );
    }
    if pruned.failed > 0 {
        warn!(
            "retention cleanup: {} {label} file(s) could not be removed; retrying next sweep",
            pruned.failed
        );
    }
}

/// `stored_path` is `uploads_dir/<upload_id>/<filename>` (see
/// `services/jobs/creation/upload.rs::store_pdf_upload`), so its parent is
/// exactly the per-upload directory to remove.
fn remove_upload_dir(stored_path: &str) -> bool {
    let Some(dir) = Path::new(stored_path).parent() else {
        return false;
    };
    match std::fs::remove_dir_all(dir) {
        Ok(()) => true,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => false,
        Err(error) => {
            warn!(
                "retention cleanup: failed to remove orphaned upload dir {}: {error}",
                dir.display()
            );
            false
        }
    }
}

/// Spawns the recurring cleanup sweep on the current Tokio runtime. Intended
/// to be called once, right after the server starts listening; the returned
/// handle runs for the lifetime of the process (best-effort maintenance, not
/// joined on shutdown).
pub fn spawn_periodic_cleanup(
    settings: RetentionSettings,
    db: Arc<Db>,
    data_root: PathBuf,
) -> tokio::task::JoinHandle<()> {
    tokio::spawn(async move {
        let mut interval = tokio::time::interval(CLEANUP_INTERVAL);
        // The first tick fires immediately; skip it since a startup sweep
        // already ran in `app::state::build_state`.
        interval.tick().await;
        loop {
            interval.tick().await;
            let db_clone = db.clone();
            let root_clone = data_root.clone();
            match tokio::task::spawn_blocking(move || {
                run_cleanup_once(&settings, &db_clone, &root_clone)
            })
            .await
            {
                Ok(Ok(())) => {}
                Ok(Err(error)) => warn!("retention cleanup sweep failed: {error:#}"),
                Err(error) => warn!("retention cleanup blocking task panicked: {error:#}"),
            }
        }
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::models::domain::{JobArtifacts, JobSnapshot};
    use crate::models::request::CreateJobInput;
    use crate::services::derived_artifacts::intermediates::protect_job_from_cleanup;

    #[test]
    fn cleanup_stale_incoming_parts_removes_expired_part_files_only() {
        let root = std::env::temp_dir().join(format!(
            "rust-api-cleanup-parts-{}",
            fastrand::u64(..)
        ));
        let incoming = root.join("uploads/.incoming");
        std::fs::create_dir_all(&incoming).unwrap();
        let part_file = incoming.join("incoming-1-2.part");
        let keep_file = incoming.join("keep.pdf");
        std::fs::write(&part_file, b"partial").unwrap();
        std::fs::write(&keep_file, b"pdf").unwrap();

        // With max_age = 1 hour, fresh part file survives.
        assert_eq!(
            cleanup_stale_incoming_parts(&incoming, Duration::from_secs(3600)),
            0
        );
        assert!(part_file.exists());

        // With max_age = 0, part file is cleaned up while non-.part survives.
        assert_eq!(cleanup_stale_incoming_parts(&incoming, Duration::ZERO), 1);
        assert!(!part_file.exists());
        assert!(keep_file.exists());

        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn run_cleanup_once_skips_protected_in_place_job_without_global_lock() {
        let root = std::env::temp_dir().join(format!(
            "rust-api-cleanup-protected-{}",
            fastrand::u64(..)
        ));
        let data_root = root.join("data");
        let rendered = data_root.join("jobs/job-prot/rendered");
        std::fs::create_dir_all(&rendered).unwrap();
        let out_pdf = rendered.join("book.pdf");
        let prev_pdf = rendered.join("book.previous.pdf");
        std::fs::write(&out_pdf, b"new").unwrap();
        std::fs::write(&prev_pdf, b"prev").unwrap();

        let db = Db::new(data_root.join("db/jobs.db"), data_root.clone());
        db.init().unwrap();
        let mut job = JobSnapshot::new("job-prot".into(), CreateJobInput::default(), vec![]);
        job.status = JobStatusKind::Succeeded;
        job.artifacts = Some(JobArtifacts {
            job_root: Some("jobs/job-prot".into()),
            output_pdf: Some("jobs/job-prot/rendered/book.pdf".into()),
            previous_output_pdf: Some("jobs/job-prot/rendered/book.previous.pdf".into()),
            ..JobArtifacts::default()
        });
        db.save_job(&job).unwrap();

        let settings = RetentionSettings {
            events_retention_days: 0,
            orphan_upload_retention_hours: 0,
            derived_cache_retention_days: 0,
            paddle_chunk_cache_ttl_days: 0,
            paddle_chunk_cache_max_bytes: 0,
        };
        let guard = protect_job_from_cleanup("job-prot");
        run_cleanup_once(&settings, &db, &data_root).unwrap();
        assert!(
            prev_pdf.exists(),
            "protected in-place rerun job must not have its .previous.pdf pruned"
        );
        drop(guard);

        run_cleanup_once(&settings, &db, &data_root).unwrap();
        assert!(
            !prev_pdf.exists(),
            "once protection guard drops, obsolete .previous.pdf is pruned normally"
        );
        let _ = std::fs::remove_dir_all(&root);
    }
}
