use anyhow::{Context, Result};
use rusqlite::{params, OptionalExtension};

use crate::models::domain::{
    JobFailureInfo, JobRuntimeInfo, JobSnapshot, JobStatusKind, WorkflowKind,
};

use super::rows::{row_to_job_snapshot, JOB_SELECT_SQL};
use super::{Db, JobProcessRecord};

impl Db {
    pub fn get_job(&self, job_id: &str) -> Result<JobSnapshot> {
        self.get_job_optional(job_id)?
            .with_context(|| format!("job not found: {job_id}"))
    }

    pub fn get_job_optional(&self, job_id: &str) -> Result<Option<JobSnapshot>> {
        let conn = self.connect()?;
        let job = conn
            .query_row(
                &format!("{JOB_SELECT_SQL} WHERE jobs.job_id = ?1"),
                params![job_id],
                row_to_job_snapshot,
            )
            .optional()?;
        Ok(job)
    }

    pub fn list_jobs_with_filters(
        &self,
        limit: u32,
        offset: u32,
        status: Option<&JobStatusKind>,
        workflow: Option<&WorkflowKind>,
        provider: Option<&str>,
        q: Option<&str>,
        job_ids: &[String],
    ) -> Result<Vec<JobSnapshot>> {
        let conn = self.connect()?;
        let mut clauses: Vec<String> = Vec::new();
        let mut args: Vec<Box<dyn rusqlite::types::ToSql>> = Vec::new();

        if let Some(status) = status {
            clauses.push("jobs.status_json = ?".to_string());
            args.push(Box::new(serde_json::to_string(status)?));
        }
        if let Some(workflow) = workflow {
            clauses.push("jobs.workflow = ?".to_string());
            args.push(Box::new(serde_json::to_string(workflow)?));
        }
        if !job_ids.is_empty() {
            let placeholders = vec!["?"; job_ids.len()].join(", ");
            clauses.push(format!("jobs.job_id IN ({placeholders})"));
            for job_id in job_ids {
                args.push(Box::new(job_id.clone()));
            }
        }
        if let Some(provider) = provider.map(str::trim).filter(|value| !value.is_empty()) {
            clauses.push(
                "LOWER(COALESCE(
                    json_extract(artifacts.artifacts_json, '$.ocr_provider_diagnostics.provider'),
                    json_extract(jobs.request_json, '$.ocr.provider'),
                    ''
                )) = LOWER(?)"
                    .to_string(),
            );
            args.push(Box::new(provider.to_string()));
        }
        if let Some(needle) = q.map(str::trim).filter(|value| !value.is_empty()) {
            let escaped = needle
                .to_lowercase()
                .replace('\\', "\\\\")
                .replace('%', "\\%")
                .replace('_', "\\_");
            let pattern = format!("%{escaped}%");
            clauses.push(
                "(LOWER(jobs.job_id) LIKE ? ESCAPE '\\'
                  OR LOWER(COALESCE(uploads.filename, '')) LIKE ? ESCAPE '\\'
                  OR LOWER(COALESCE(jobs.stage, '')) LIKE ? ESCAPE '\\'
                  OR LOWER(COALESCE(jobs.stage_detail, '')) LIKE ? ESCAPE '\\'
                  OR LOWER(COALESCE(jobs.error, '')) LIKE ? ESCAPE '\\'
                  OR LOWER(COALESCE(json_extract(jobs.request_json, '$.source.source_url'), '')) LIKE ? ESCAPE '\\'
                  OR LOWER(COALESCE(json_extract(jobs.request_json, '$.render.translated_pdf_name'), '')) LIKE ? ESCAPE '\\')"
                    .to_string(),
            );
            for _ in 0..7 {
                args.push(Box::new(pattern.clone()));
            }
        }

        let mut query = format!(
            "{JOB_SELECT_SQL} LEFT JOIN uploads ON uploads.upload_id = jobs.upload_id"
        );
        if !clauses.is_empty() {
            query.push_str(" WHERE ");
            query.push_str(&clauses.join(" AND "));
        }
        query.push_str(
            " ORDER BY jobs.updated_at DESC, jobs.created_at DESC, jobs.job_id DESC LIMIT ? OFFSET ?",
        );
        args.push(Box::new(limit as i64));
        args.push(Box::new(offset as i64));

        let mut stmt = conn.prepare(&query)?;
        let rows = stmt.query_map(
            rusqlite::params_from_iter(args.iter().map(|value| value.as_ref())),
            row_to_job_snapshot,
        )?;
        let mut jobs = Vec::new();
        for row in rows {
            match row {
                Ok(job) => jobs.push(job),
                Err(error) => {
                    eprintln!(
                        "[db] skipping malformed job row during list_jobs_with_filters: {error}"
                    );
                }
            }
        }
        Ok(jobs)
    }

    pub fn list_jobs(
        &self,
        limit: u32,
        offset: u32,
        status: Option<&JobStatusKind>,
        workflow: Option<&WorkflowKind>,
    ) -> Result<Vec<JobSnapshot>> {
        let conn = self.connect()?;
        let status_json = status.map(serde_json::to_string).transpose()?;
        let workflow_json = workflow.map(serde_json::to_string).transpose()?;
        let base_sql = JOB_SELECT_SQL;
        let query = match (status_json.as_ref(), workflow_json.as_ref()) {
            (Some(_), Some(_)) => format!("{base_sql} WHERE jobs.status_json = ?1 AND jobs.workflow = ?2 ORDER BY jobs.updated_at DESC LIMIT ?3 OFFSET ?4"),
            (Some(_), None) => format!("{base_sql} WHERE jobs.status_json = ?1 ORDER BY jobs.updated_at DESC LIMIT ?2 OFFSET ?3"),
            (None, Some(_)) => format!("{base_sql} WHERE jobs.workflow = ?1 ORDER BY jobs.updated_at DESC LIMIT ?2 OFFSET ?3"),
            (None, None) => format!("{base_sql} ORDER BY jobs.updated_at DESC LIMIT ?1 OFFSET ?2"),
        };
        let mut stmt = conn.prepare(&query)?;
        let rows = match (status_json.as_ref(), workflow_json.as_ref()) {
            (Some(status_json), Some(workflow_json)) => stmt.query_map(
                params![status_json, workflow_json, limit as i64, offset as i64],
                row_to_job_snapshot,
            )?,
            (Some(status_json), None) => stmt.query_map(
                params![status_json, limit as i64, offset as i64],
                row_to_job_snapshot,
            )?,
            (None, Some(workflow_json)) => stmt.query_map(
                params![workflow_json, limit as i64, offset as i64],
                row_to_job_snapshot,
            )?,
            (None, None) => {
                stmt.query_map(params![limit as i64, offset as i64], row_to_job_snapshot)?
            }
        };
        let mut jobs = Vec::new();
        for row in rows {
            match row {
                Ok(job) => jobs.push(job),
                Err(error) => {
                    eprintln!("[db] skipping malformed job row during list_jobs: {error}");
                }
            }
        }
        Ok(jobs)
    }

    pub fn list_jobs_with_status(&self, status: &JobStatusKind) -> Result<Vec<JobSnapshot>> {
        let conn = self.connect()?;
        let status_json = serde_json::to_string(status)?;
        let query =
            format!("{JOB_SELECT_SQL} WHERE jobs.status_json = ?1 ORDER BY jobs.updated_at DESC");
        let mut stmt = conn.prepare(&query)?;
        let rows = stmt.query_map(params![status_json], row_to_job_snapshot)?;
        let mut jobs = Vec::new();
        for row in rows {
            match row {
                Ok(job) => jobs.push(job),
                Err(error) => {
                    eprintln!(
                        "[db] skipping malformed job row during list_jobs_with_status: {error}"
                    );
                }
            }
        }
        Ok(jobs)
    }

    pub fn delete_job(&self, job_id: &str) -> Result<bool> {
        let conn = self.connect()?;
        conn.execute("DELETE FROM events WHERE job_id = ?1", params![job_id])?;
        let changed = conn.execute("DELETE FROM jobs WHERE job_id = ?1", params![job_id])?;
        super::job_writes::forget_session_ocr_secrets(job_id);
        Ok(changed > 0)
    }

    pub fn list_job_process_records_with_status(
        &self,
        status: &JobStatusKind,
    ) -> Result<Vec<JobProcessRecord>> {
        let conn = self.connect()?;
        let status_json = serde_json::to_string(status)?;
        let mut stmt = conn.prepare(
            r#"
            SELECT job_id, pid, pid_created_at, stage, updated_at
            FROM jobs
            WHERE status_json = ?1
            ORDER BY updated_at DESC
            "#,
        )?;
        let rows = stmt.query_map(params![status_json], |row| {
            Ok(JobProcessRecord {
                job_id: row.get(0)?,
                pid: row.get::<_, Option<i64>>(1)?.map(|value| value as u32),
                pid_created_at: row.get::<_, Option<i64>>(2)?.map(|value| value as u64),
                stage: row.get(3)?,
                updated_at: row.get(4)?,
            })
        })?;
        let mut jobs = Vec::new();
        for row in rows {
            jobs.push(row?);
        }
        Ok(jobs)
    }

    /// Clears `pid` and `pid_created_at` only if the job row is still at
    /// `execution_generation`, preventing a completed termination wait from
    /// clearing a newer generation's worker PID.
    pub fn clear_job_pid_for_generation(
        &self,
        job_id: &str,
        execution_generation: i64,
    ) -> Result<bool> {
        let conn = self.connect()?;
        let changed = conn.execute(
            r#"
            UPDATE jobs
            SET pid = NULL, pid_created_at = NULL
            WHERE job_id = ?1 AND execution_generation = ?2
            "#,
            params![job_id, execution_generation],
        )?;
        Ok(changed > 0)
    }

    pub fn recover_stale_running_job(
        &self,
        job_id: &str,
        detail: &str,
        timestamp: &str,
    ) -> Result<()> {
        let conn = self.connect()?;
        let failed_status_json = serde_json::to_string(&JobStatusKind::Failed)?;
        let failure = JobFailureInfo {
            stage: "startup_recovery".to_string(),
            category: "worker_process_missing".to_string(),
            code: None,
            failed_stage: Some("startup_recovery".to_string()),
            failure_code: Some("worker_process_missing".to_string()),
            failure_category: Some("internal".to_string()),
            provider_stage: None,
            provider_code: None,
            summary: "后端启动时回收了遗留 running 任务".to_string(),
            root_cause: Some(detail.to_string()),
            retryable: true,
            upstream_host: None,
            provider: None,
            suggestion: Some("该任务对应的 worker 已不在运行；请重新提交或手动重试".to_string()),
            last_log_line: Some(detail.to_string()),
            raw_excerpt: Some(detail.to_string()),
            raw_error_excerpt: Some(detail.to_string()),
            raw_diagnostic: None,
            ai_diagnostic: None,
        };
        let runtime = JobRuntimeInfo {
            current_stage: Some("failed".to_string()),
            stage_started_at: Some(timestamp.to_string()),
            last_stage_transition_at: Some(timestamp.to_string()),
            terminal_reason: Some("failed".to_string()),
            last_error_at: Some(timestamp.to_string()),
            final_failure_category: Some(failure.category.clone()),
            final_failure_summary: Some(failure.summary.clone()),
            ..JobRuntimeInfo::default()
        };
        conn.execute(
            r#"
            UPDATE jobs
            SET status_json = ?1,
                updated_at = ?2,
                finished_at = ?3,
                pid = NULL,
                pid_created_at = NULL,
                error = ?4,
                stage = 'failed',
                stage_detail = 'startup stale running job recovered',
                runtime_json = ?5,
                failure_json = ?6
            WHERE job_id = ?7
            "#,
            params![
                failed_status_json,
                timestamp,
                timestamp,
                detail,
                serde_json::to_string(&runtime)?,
                serde_json::to_string(&failure)?,
                job_id,
            ],
        )?;
        Ok(())
    }

    pub fn count_jobs_with_status(&self, status: &JobStatusKind) -> Result<i64> {
        let conn = self.connect()?;
        let status_json = serde_json::to_string(status)?;
        let count = conn.query_row(
            "SELECT COUNT(*) FROM jobs WHERE status_json = ?1",
            params![status_json],
            |row| row.get::<_, i64>(0),
        )?;
        Ok(count)
    }
}
