use std::collections::HashSet;
use std::sync::Arc;

use anyhow::{anyhow, Result};
use tokio::sync::{OwnedSemaphorePermit, RwLock, Semaphore};

use crate::db::Db;
use crate::models::domain::JobStatusKind;

use super::cancel_registry::{
    clear_cancel_request_with_registry, is_cancel_requested_with_registry,
    register_cancel_notifier,
};

pub(super) async fn wait_for_execution_slot(
    db: &Db,
    canceled_jobs: &RwLock<HashSet<String>>,
    job_slots: &Arc<Semaphore>,
    job_id: &str,
) -> Result<Option<OwnedSemaphorePermit>> {
    let cancel_notify = register_cancel_notifier(job_id);
    if is_cancel_requested_with_registry(canceled_jobs, job_id).await
        || matches!(db.get_job(job_id)?.status, JobStatusKind::Canceled)
    {
        clear_cancel_request_with_registry(canceled_jobs, job_id).await;
        return Ok(None);
    }

    loop {
        // Register the notifier before checking cancel state so a concurrent
        // cancellation cannot slip between the check and `select!`.
        let cancel_fut = cancel_notify.notified();
        tokio::pin!(cancel_fut);
        cancel_fut.as_mut().enable();

        if is_cancel_requested_with_registry(canceled_jobs, job_id).await {
            clear_cancel_request_with_registry(canceled_jobs, job_id).await;
            return Ok(None);
        }

        tokio::select! {
            biased;
            _ = &mut cancel_fut => {
                if is_cancel_requested_with_registry(canceled_jobs, job_id).await
                    || matches!(db.get_job(job_id)?.status, JobStatusKind::Canceled)
                {
                    clear_cancel_request_with_registry(canceled_jobs, job_id).await;
                    return Ok(None);
                }
            }
            acquired = job_slots.clone().acquire_owned() => {
                let permit = acquired.map_err(|_| anyhow!("job execution slots are closed"))?;
                if is_cancel_requested_with_registry(canceled_jobs, job_id).await
                    || matches!(db.get_job(job_id)?.status, JobStatusKind::Canceled)
                {
                    drop(permit);
                    clear_cancel_request_with_registry(canceled_jobs, job_id).await;
                    return Ok(None);
                }
                return Ok(Some(permit));
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use std::collections::HashSet;
    use std::sync::Arc;
    use std::time::Duration;

    use tokio::sync::{RwLock, Semaphore};

    use super::wait_for_execution_slot;
    use crate::db::Db;
    use crate::job_runner::cancel_registry::request_cancel_with_registry;
    use crate::models::domain::JobSnapshot;
    use crate::models::request::CreateJobInput;

    #[tokio::test]
    async fn wait_for_execution_slot_wakes_immediately_on_cancel_without_polling() {
        let root = std::env::temp_dir().join(format!(
            "retainpdf-exec-queue-{}",
            fastrand::u64(..)
        ));
        let data_root = root.join("data");
        std::fs::create_dir_all(&data_root).unwrap();
        let db = Arc::new(Db::new(data_root.join("db/jobs.db"), data_root.clone()));
        db.init().unwrap();
        let job = JobSnapshot::new("job-q-cancel".into(), CreateJobInput::default(), Vec::new());
        db.save_job(&job).unwrap();

        let slots = Arc::new(Semaphore::new(1));
        let _held_permit = slots.clone().acquire_owned().await.unwrap();
        let canceled = Arc::new(RwLock::new(HashSet::new()));

        let db_clone = db.clone();
        let canceled_clone = canceled.clone();
        let slots_clone = slots.clone();
        let waiter = tokio::spawn(async move {
            wait_for_execution_slot(db_clone.as_ref(), canceled_clone.as_ref(), &slots_clone, "job-q-cancel")
                .await
        });

        tokio::task::yield_now().await;
        request_cancel_with_registry(canceled.as_ref(), "job-q-cancel").await;

        let result = tokio::time::timeout(Duration::from_secs(1), waiter)
            .await
            .expect("cancel notify must wake queued waiter immediately")
            .expect("join waiter")
            .expect("wait result");
        assert!(result.is_none());
        let _ = std::fs::remove_dir_all(&root);
    }
}
