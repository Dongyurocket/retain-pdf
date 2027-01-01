use anyhow::Result;
use rusqlite::{params, OptionalExtension, Transaction};

use crate::models::domain::JobStatusKind;

use super::Db;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum DerivedRunWrite {
    Started,
    SourceBusy { active_job_id: String },
    DocumentDeleting { document_id: String },
    JobIdConflict,
}

pub(crate) fn active_derived_job_in_transaction(
    tx: &Transaction<'_>,
    source_job_id: &str,
    except_job_id: &str,
) -> Result<Option<String>> {
    let queued = serde_json::to_string(&JobStatusKind::Queued)?;
    let running = serde_json::to_string(&JobStatusKind::Running)?;
    Ok(tx
        .query_row(
            "SELECT d.job_id FROM job_derivations d
             JOIN jobs j ON j.job_id = d.job_id
             WHERE d.source_job_id = ?1 AND d.job_id <> ?2 AND j.status_json IN (?3, ?4)
             ORDER BY d.created_at DESC, d.job_id DESC LIMIT 1",
            params![source_job_id, except_job_id, queued, running],
            |row| row.get(0),
        )
        .optional()?)
}

impl Db {
    pub fn active_derived_job(&self, source_job_id: &str) -> Result<Option<String>> {
        let conn = self.connect()?;
        let queued = serde_json::to_string(&JobStatusKind::Queued)?;
        let running = serde_json::to_string(&JobStatusKind::Running)?;
        Ok(conn
            .query_row(
                "SELECT d.job_id FROM job_derivations d
                 JOIN jobs j ON j.job_id = d.job_id
                 WHERE d.source_job_id = ?1 AND j.status_json IN (?2, ?3)
                 ORDER BY d.created_at DESC, d.job_id DESC LIMIT 1",
                params![source_job_id, queued, running],
                |row| row.get(0),
            )
            .optional()?)
    }

    pub fn derivation_source_of(&self, job_id: &str) -> Result<Option<String>> {
        let conn = self.connect()?;
        Ok(conn
            .query_row(
                "SELECT source_job_id FROM job_derivations WHERE job_id = ?1",
                params![job_id],
                |row| row.get(0),
            )
            .optional()?)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::models::domain::{CreateJobInput, JobSnapshot};

    fn setup() -> (Db, std::path::PathBuf) {
        let root = std::env::temp_dir().join(format!("retain-derivation-{}", fastrand::u64(..)));
        std::fs::create_dir_all(root.join("db")).expect("create db dir");
        let db = Db::new(root.join("db/jobs.db"), root.clone());
        db.init().expect("init");
        (db, root)
    }

    fn job(id: &str, status: JobStatusKind) -> JobSnapshot {
        let mut job = JobSnapshot::new(id.to_string(), CreateJobInput::default(), Vec::new());
        job.status = status;
        job
    }

    #[test]
    fn active_derived_job_conflicts_until_terminal_then_retry_is_allowed() {
        let (db, root) = setup();
        db.save_job(&job("source", JobStatusKind::Failed)).unwrap();
        assert_eq!(
            db.save_derived_job(&job("derived-1", JobStatusKind::Queued), "source")
                .unwrap(),
            DerivedRunWrite::Started
        );
        assert_eq!(
            db.active_derived_job("source").unwrap().as_deref(),
            Some("derived-1")
        );
        assert_eq!(
            db.save_derived_job(&job("derived-2", JobStatusKind::Queued), "source")
                .unwrap(),
            DerivedRunWrite::SourceBusy {
                active_job_id: "derived-1".to_string()
            }
        );
        assert!(db.get_job("derived-2").is_err());
        let mut terminal = db.get_job("derived-1").unwrap();
        terminal.status = JobStatusKind::Failed;
        db.save_job(&terminal).unwrap();
        assert_eq!(db.active_derived_job("source").unwrap(), None);
        assert_eq!(
            db.save_derived_job(&job("derived-2", JobStatusKind::Queued), "source")
                .unwrap(),
            DerivedRunWrite::Started
        );
        std::fs::remove_dir_all(root).ok();
    }
}
