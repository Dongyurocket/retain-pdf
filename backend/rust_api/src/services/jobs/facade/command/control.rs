use crate::error::AppError;
use crate::models::api::JobSubmissionView;

use super::super::super::control::{
    cancel_job as cancel_job_service, cancel_job_and_wait_for_exit, clear_cancel_request,
};
use super::super::super::query::load_job_or_404;
use super::super::super::query::load_ocr_job_or_404;
use super::super::super::support::ensure_cancelable;
use super::super::JobsFacade;

impl<'a> JobsFacade<'a> {
    pub async fn cancel_submission(
        &self,
        base_url: &str,
        job_id: &str,
        ocr_only: bool,
    ) -> Result<JobSubmissionView, AppError> {
        let job = if ocr_only {
            load_ocr_job_or_404(self.command.db, job_id)?
        } else {
            load_job_or_404(self.command.db, job_id)?
        };
        ensure_cancelable(&job)?;
        let job = cancel_job_service(&self.command.control, job_id, ocr_only).await?;
        let status = job.status.clone();
        Ok(self.build_submission_view(base_url, &job, status, job.workflow.clone()))
    }

    pub async fn cancel_and_wait_for_delete(&self, job_id: &str) -> Result<(), AppError> {
        cancel_job_and_wait_for_exit(&self.command.control, job_id).await
    }

    pub async fn clear_cancel_flag(&self, job_id: &str) {
        clear_cancel_request(&self.command.control, job_id).await;
    }

    /// Coordinated job row removal used by library document deletion after
    /// verifying / terminating active workers. Keeps DB deletion behind
    /// `JobsFacade` so callers never bypass lifecycle control.
    pub async fn delete_job_after_stop(&self, job_id: &str) -> Result<bool, AppError> {
        let deleted = self.command.db.delete_job(job_id)?;
        clear_cancel_request(&self.command.control, job_id).await;
        Ok(deleted)
    }
}
