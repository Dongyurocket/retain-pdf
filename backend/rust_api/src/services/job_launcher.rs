use std::path::Path;

use crate::db::{Db, DerivedRunWrite, ReserveJobOutcome};
use crate::error::AppError;
use crate::job_events::{
    persist_derived_job_with_resources, persist_job_with_resources_guarded,
};
use crate::models::domain::JobSnapshot;
use crate::services::job_snapshot_factory::materialize_job_snapshot_files;
use crate::storage_paths::JobPaths;

use super::runtime_gateway::JobRuntimeLauncher;

#[derive(Clone)]
pub struct JobLaunchDeps<'a> {
    pub db: &'a Db,
    pub data_root: &'a Path,
    pub output_root: &'a Path,
    pub runtime: JobRuntimeLauncher,
}

impl<'a> JobLaunchDeps<'a> {
    pub fn new(
        db: &'a Db,
        data_root: &'a Path,
        output_root: &'a Path,
        runtime: JobRuntimeLauncher,
    ) -> Self {
        Self {
            db,
            data_root,
            output_root,
            runtime,
        }
    }
}

/// Atomically reserves `job.job_id` before creating any job directories or
/// writing `render_config.json`. Colliding on an existing `job_id` returns a
/// structured 409 `job_id_conflict` without touching the existing job's files
/// or database state.
pub fn start_new_job_execution(
    deps: &JobLaunchDeps<'_>,
    mut job: JobSnapshot,
    job_paths: &JobPaths,
) -> Result<JobSnapshot, AppError> {
    match deps.db.reserve_new_job_checked(&job)? {
        ReserveJobOutcome::Reserved => {}
        ReserveJobOutcome::JobIdConflict => {
            return Err(AppError::conflict_because_with(
                "job_id_conflict",
                format!("job_id already exists: {}", job.job_id),
                serde_json::json!({ "job_id": job.job_id }),
            ));
        }
        ReserveJobOutcome::DocumentDeleting { document_id } => {
            return Err(AppError::conflict_because_with(
                "document_deleting",
                format!("document is currently being deleted: {document_id}"),
                serde_json::json!({ "document_id": document_id }),
            ));
        }
    }
    if let Err(err) = materialize_job_snapshot_files(&mut job, job_paths) {
        let _ = deps.db.delete_job(&job.job_id);
        return Err(err);
    }
    start_job_execution(deps, job)
}

pub fn start_job_execution(
    deps: &JobLaunchDeps<'_>,
    job: JobSnapshot,
) -> Result<JobSnapshot, AppError> {
    let applied =
        persist_job_with_resources_guarded(deps.db, deps.data_root, deps.output_root, &job)?;
    if !applied {
        if let Ok(Some(document_id)) = deps.db.is_document_deleting_for_job(&job.job_id) {
            return Err(AppError::conflict_because_with(
                "document_deleting",
                format!("document is currently being deleted: {document_id}"),
                serde_json::json!({ "document_id": document_id }),
            ));
        }
        return Err(AppError::conflict_because_with(
            "job_state_conflict",
            format!("job could not be started in current state: {}", job.job_id),
            serde_json::json!({ "job_id": job.job_id }),
        ));
    }
    // 提交即链文档：主页卡片靠 documents.active_job_id 找运行中任务。
    // 以前只在终态回填，运行中刷新主页就丢转圈。这里尽力而为，失败只记日志，
    // 绝不影响提交；终态 lifecycle 会再次对账（成功覆盖、删除时 reconcile）。
    if let Some(upload_id) = job.upload_id.as_deref().filter(|id| !id.is_empty()) {
        match deps.db.link_job_to_document(&job.job_id, upload_id) {
            Ok(Some(document_id)) => {
                if let Err(error) =
                    deps.db.set_document_active_job(&document_id, &job.job_id, None)
                {
                    tracing::warn!(
                        "library: set active job for {document_id} at submit failed: {error}"
                    );
                }
            }
            Ok(None) => {}
            Err(error) => {
                tracing::warn!(
                    "library: link job {} to document at submit failed: {error}",
                    job.job_id
                );
            }
        }
    }
    deps.runtime.launch(job.job_id.clone());
    Ok(job)
}

pub fn start_derived_job_execution(
    deps: &JobLaunchDeps<'_>,
    job: JobSnapshot,
    source_job_id: &str,
) -> Result<JobSnapshot, AppError> {
    match persist_derived_job_with_resources(
        deps.db,
        deps.data_root,
        deps.output_root,
        &job,
        source_job_id,
    )? {
        DerivedRunWrite::Started => {}
        DerivedRunWrite::SourceBusy { active_job_id } => {
            return Err(AppError::conflict_because_with(
                "derived_job_active",
                "this source job already has an active derived job",
                serde_json::json!({ "active_job_id": active_job_id }),
            ));
        }
        DerivedRunWrite::DocumentDeleting { document_id } => {
            return Err(AppError::conflict_because_with(
                "document_deleting",
                format!("document is currently being deleted: {document_id}"),
                serde_json::json!({ "document_id": document_id }),
            ));
        }
        DerivedRunWrite::JobIdConflict => {
            return Err(AppError::conflict_because_with(
                "job_id_conflict",
                format!("job_id already exists: {}", job.job_id),
                serde_json::json!({ "job_id": job.job_id }),
            ));
        }
    }
    deps.runtime.launch(job.job_id.clone());
    Ok(job)
}
