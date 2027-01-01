//! Document CRUD and projection helpers.

use std::path::PathBuf;

use crate::db::documents::BeginDocumentDelete;
use crate::error::AppError;
use crate::models::api::{
    DocumentDeleteResultView, DocumentListView, DocumentRecord, ListDocumentsQuery,
    PatchDocumentInput,
};
use crate::models::domain::{JobSnapshot, JobStatusKind, UploadRecord, WorkflowKind};
use crate::services::jobs::JobsFacade;

use super::books::{ensure_deletable, remove_job_files_best_effort, remove_path_best_effort};
use super::LibraryDeps;

pub(crate) fn document_media_urls(
    base_url: &str,
    document_id: &str,
) -> (String, String, String) {
    let base = format!(
        "{}/api/v1/documents/{}",
        base_url.trim_end_matches('/'),
        document_id
    );
    (
        format!("{base}/source.pdf"),
        format!("{base}/cover"),
        format!("{base}/thumbnail"),
    )
}

pub(crate) fn with_document_media_urls(
    mut document: DocumentRecord,
    base_url: &str,
) -> DocumentRecord {
    let (source_pdf_url, cover_url, thumbnail_url) =
        document_media_urls(base_url, &document.document_id);
    document.source_pdf_url = source_pdf_url;
    document.cover_url = cover_url;
    document.thumbnail_url = thumbnail_url;
    document
}

/// Resolve document + its stored upload, ensuring the source PDF exists on disk.
pub(crate) fn require_document_upload(
    deps: &LibraryDeps<'_>,
    document_id: &str,
) -> Result<(DocumentRecord, UploadRecord), AppError> {
    let document = deps
        .db
        .get_document(document_id)
        .map_err(|_| AppError::not_found(format!("document not found: {document_id}")))?;
    let upload = deps
        .db
        .find_upload_for_document(document_id)?
        .ok_or_else(|| {
            AppError::not_found(format!(
                "no upload found for document: {document_id}; re-upload the PDF first"
            ))
        })?;
    let path = PathBuf::from(&upload.stored_path);
    if !path.exists() || !path.is_file() {
        return Err(AppError::not_found(format!(
            "source pdf missing on disk for document: {document_id}"
        )));
    }
    Ok((document, upload))
}

pub fn list_documents(
    deps: &LibraryDeps<'_>,
    query: &ListDocumentsQuery,
    base_url: &str,
) -> Result<DocumentListView, AppError> {
    if let Some(job_id) = query
        .job_id
        .as_deref()
        .map(str::trim)
        .filter(|id| !id.is_empty())
    {
        let documents: Vec<_> = deps
            .db
            .get_document_by_job_id(job_id)?
            .into_iter()
            .map(|doc| with_document_media_urls(doc, base_url))
            .collect();
        let total = documents.len() as i64;
        return Ok(DocumentListView { documents, total });
    }
    let documents = deps
        .db
        .list_documents(
            query.limit.clamp(1, 500),
            query.offset,
            query.reading_status.as_deref(),
            query.tag.as_deref(),
            query.collection_id.as_deref(),
        )?
        .into_iter()
        .map(|doc| with_document_media_urls(doc, base_url))
        .collect();
    let total = deps.db.count_documents(
        query.reading_status.as_deref(),
        query.tag.as_deref(),
        query.collection_id.as_deref(),
    )?;
    Ok(DocumentListView { documents, total })
}

pub fn get_document(
    deps: &LibraryDeps<'_>,
    document_id: &str,
    base_url: &str,
) -> Result<DocumentRecord, AppError> {
    let document = deps
        .db
        .get_document(document_id)
        .map_err(|_| AppError::not_found(format!("document not found: {document_id}")))?;
    Ok(with_document_media_urls(document, base_url))
}

fn is_document_owned_ocr_child(
    deps: &LibraryDeps<'_>,
    document: &DocumentRecord,
    parent: &JobSnapshot,
    candidate: &JobSnapshot,
    explicit_link: bool,
) -> Result<bool, AppError> {
    if !matches!(candidate.workflow, WorkflowKind::Ocr) {
        return Ok(false);
    }
    let candidate_doc_id = deps.db.get_document_id_for_job(&candidate.job_id)?;
    if let Some(ref c_doc) = candidate_doc_id {
        if c_doc != &document.document_id {
            return Ok(false);
        }
        return Ok(true);
    }
    if explicit_link {
        return Ok(true);
    }
    // Conventional `{job_id}-ocr` match without explicit `document_id` or
    // parent `artifacts.ocr_job_id` link applies only to workflows that can
    // derive OCR children and requires matching non-empty upload_id.
    if !matches!(parent.workflow, WorkflowKind::Book | WorkflowKind::Translate) {
        return Ok(false);
    }
    let parent_upload_id = parent
        .upload_id
        .as_deref()
        .map(str::trim)
        .filter(|value| !value.is_empty());
    let candidate_upload_id = candidate
        .upload_id
        .as_deref()
        .map(str::trim)
        .filter(|value| !value.is_empty());
    Ok(parent_upload_id.is_some() && parent_upload_id == candidate_upload_id)
}

fn collect_document_jobs(
    deps: &LibraryDeps<'_>,
    document: &DocumentRecord,
) -> Result<Vec<JobSnapshot>, AppError> {
    let mut job_ids = deps.db.job_ids_for_document(&document.document_id)?;
    if let Some(active) = document
        .active_job_id
        .as_deref()
        .map(str::trim)
        .filter(|id| !id.is_empty())
    {
        if !job_ids.iter().any(|id| id == active) {
            job_ids.push(active.to_string());
        }
    }

    let mut visited = Vec::new();
    let mut jobs = Vec::new();
    let mut index = 0usize;
    while index < job_ids.len() {
        let job_id = job_ids[index].clone();
        index += 1;
        if visited.contains(&job_id) {
            continue;
        }
        visited.push(job_id.clone());
        let Some(job) = deps.db.get_job_optional(&job_id)? else {
            continue;
        };
        if let Some(ocr_job_id) = job
            .artifacts
            .as_ref()
            .and_then(|artifacts| artifacts.ocr_job_id.as_deref())
            .map(str::trim)
            .filter(|id| !id.is_empty())
        {
            if !job_ids.iter().any(|id| id == ocr_job_id) {
                if let Some(candidate) = deps.db.get_job_optional(ocr_job_id)? {
                    if is_document_owned_ocr_child(deps, document, &job, &candidate, true)? {
                        job_ids.push(ocr_job_id.to_string());
                    }
                }
            }
        }
        let conventional_child = format!("{job_id}-ocr");
        if !job_ids.contains(&conventional_child) {
            if let Some(candidate) = deps.db.get_job_optional(&conventional_child)? {
                if is_document_owned_ocr_child(deps, document, &job, &candidate, false)? {
                    job_ids.push(conventional_child);
                }
            }
        }
        jobs.push(job);
    }
    Ok(jobs)
}

/// 彻底删除一篇文档:文档行 + 名下所有 job(含已校验归属的 -ocr 子 job)+
/// upload(s) + 磁盘文件 + 残余 favorites 行。
///
/// - 短事务在 `deleting_documents` 表登记删除资格，删除期间阻断该文档新建主任务、
///   派生任务、OCR 子任务与原地重跑（等待进程退出期间不持 SQLite 写事务）；
/// - 运行中/排队中 job 默认返回 409，需 `?force=true`；
/// - `force=true` 先经 `JobsFacade` 取消并等待子进程退出，超时存活直接中止删除；
/// - 最终删除前复核删除资格与子任务集合，所有 job 行经 `JobsFacade` 删除；
/// - RetainPDF Lite 已退役内置收藏，不再因历史 `favorites` 行返回 409，删除时
///   顺带清理残余行。
pub async fn delete_document(
    deps: &LibraryDeps<'_>,
    jobs_facade: &JobsFacade<'_>,
    document_id: &str,
    force: bool,
) -> Result<DocumentDeleteResultView, AppError> {
    let (delete_guard, document) = match deps.db.begin_document_delete(document_id)? {
        BeginDocumentDelete::Acquired(guard, doc) => (guard, doc),
        BeginDocumentDelete::NotFound => {
            return Err(AppError::not_found(format!(
                "document not found: {document_id}"
            )));
        }
        BeginDocumentDelete::AlreadyDeleting => {
            return Err(AppError::conflict_because_with(
                "document_delete_in_progress",
                format!("document is already being deleted: {document_id}"),
                serde_json::json!({ "document_id": document_id }),
            ));
        }
    };

    let mut jobs = collect_document_jobs(deps, &document)?;
    for job in &jobs {
        ensure_deletable(job, force)?;
    }
    if !force {
        for job in &jobs {
            if let Some(pid) = job.pid {
                if let Some(created_at) = job.pid_created_at {
                    crate::services::runtime_gateway::restore_runtime_process_creation_time(
                        pid, created_at,
                    );
                }
                if !crate::services::runtime_gateway::is_runtime_process_alive(pid) {
                    deps.db
                        .clear_job_pid_for_generation(&job.job_id, job.execution_generation)?;
                }
            }
        }
    }

    if force {
        for job in &jobs {
            if matches!(job.status, JobStatusKind::Queued | JobStatusKind::Running)
                || job.pid.is_some()
            {
                jobs_facade.cancel_and_wait_for_delete(&job.job_id).await?;
            }
        }
        // Re-verify deletion eligibility and rescan once in case a parent job
        // spawned an `-ocr` child right before the deleting lock / cancel took effect.
        if !deps.db.verify_document_delete_guard(&delete_guard)? {
            return Err(AppError::conflict_because(
                "document_delete_eligibility_lost",
                format!("document deletion eligibility lost for {document_id}"),
            ));
        }
        let refreshed_jobs = collect_document_jobs(deps, &document)?;
        for job in &refreshed_jobs {
            if !jobs.iter().any(|existing| existing.job_id == job.job_id) {
                if matches!(job.status, JobStatusKind::Queued | JobStatusKind::Running)
                    || job.pid.is_some()
                {
                    jobs_facade.cancel_and_wait_for_delete(&job.job_id).await?;
                }
                jobs.push(job.clone());
            }
        }
    }

    // Final eligibility and job-set recheck before committing irreversible deletes.
    if !deps.db.verify_document_delete_guard(&delete_guard)? {
        return Err(AppError::conflict_because(
            "document_delete_eligibility_lost",
            format!("document deletion eligibility lost for {document_id}"),
        ));
    }
    let final_jobs = collect_document_jobs(deps, &document)?;
    for job in &final_jobs {
        if !force {
            ensure_deletable(job, false)?;
        } else if matches!(job.status, JobStatusKind::Queued | JobStatusKind::Running)
            || job.pid.is_some()
        {
            jobs_facade.cancel_and_wait_for_delete(&job.job_id).await?;
        }
        if !jobs.iter().any(|existing| existing.job_id == job.job_id) {
            jobs.push(job.clone());
        }
    }

    let mut removed_jobs = Vec::new();
    let mut removed_paths = Vec::new();
    let mut unremoved_paths = Vec::new();
    for job in &jobs {
        // Delete DB row through JobsFacade first so any straggler runtime
        // progress writer sees row-missing and refuses to resurrect the job,
        // and clear the cancel flag before removing on-disk artifacts.
        jobs_facade.delete_job_after_stop(&job.job_id).await?;
        remove_job_files_best_effort(deps, &job.job_id, &mut removed_paths, &mut unremoved_paths);
        removed_jobs.push(job.job_id.clone());
    }

    // 删除 upload 记录与其磁盘目录(uploads/<upload_id>/...)
    for upload in deps.db.uploads_for_document(document_id)? {
        let stored = PathBuf::from(&upload.stored_path);
        if let Some(parent) = stored.parent() {
            remove_path_best_effort(parent.to_path_buf(), &mut removed_paths, &mut unremoved_paths);
        } else {
            remove_path_best_effort(stored, &mut removed_paths, &mut unremoved_paths);
        }
        deps.db.delete_upload(&upload.upload_id)?;
    }

    // 最后删残余 favorites + 文档行(FK 级联 tags/collection_documents;
    // ai_conversations 置 NULL)+ FTS
    let deleted = deps.db.delete_document(document_id)?;
    drop(delete_guard);

    Ok(DocumentDeleteResultView {
        deleted,
        document_id: document_id.to_string(),
        removed_jobs,
        removed_paths,
        unremoved_paths,
    })
}

pub fn patch_document(
    deps: &LibraryDeps<'_>,
    document_id: &str,
    payload: &PatchDocumentInput,
    base_url: &str,
) -> Result<DocumentRecord, AppError> {
    if let Some(status) = payload.reading_status.as_deref() {
        if !matches!(status, "unread" | "reading" | "done") {
            return Err(AppError::bad_request(
                "reading_status must be one of: unread, reading, done",
            ));
        }
    }
    let document = deps
        .db
        .update_document_fields(
            document_id,
            payload.title.as_deref(),
            payload.reading_status.as_deref(),
            payload.tags.as_deref(),
        )
        .map_err(|_| AppError::not_found(format!("document not found: {document_id}")))?;
    Ok(with_document_media_urls(document, base_url))
}
