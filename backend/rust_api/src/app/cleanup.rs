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
use crate::services::derived_artifacts::intermediates::{
    job_dirs_referenced_by, prune_succeeded_job_intermediates, IntermediatesPruned,
};
use crate::services::derived_artifacts::retention::prune_succeeded_job_render_cache;

/// How often the recurring sweep runs once the server is up. Deliberately
/// coarse: this is maintenance, not something latency-sensitive.
const CLEANUP_INTERVAL: Duration = Duration::from_secs(6 * 60 * 60);

#[derive(Clone, Copy, Debug)]
pub struct RetentionSettings {
    pub events_retention_days: u64,
    pub orphan_upload_retention_hours: u64,
    pub derived_cache_retention_days: u64,
}

impl RetentionSettings {
    pub fn from_env() -> Self {
        Self {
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

    let active_jobs = db.active_jobs_for_cleanup()?;
    let mut busy_job_dirs = BTreeSet::new();
    for job in &active_jobs {
        busy_job_dirs.extend(job_dirs_referenced_by(data_root, job));
    }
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
        let pruned = prune_succeeded_job_intermediates(data_root, job, &busy_job_dirs);
        if pruned.record_changed {
            db.save_job(job)?;
        }
        duplicate_pruned.add(pruned);
        if settings.derived_cache_retention_days > 0 {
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
            if let Err(error) = run_cleanup_once(&settings, &db, &data_root) {
                warn!("retention cleanup sweep failed: {error:#}");
            }
        }
    })
}
