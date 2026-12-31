use std::path::Path;

use crate::models::domain::{JobSnapshot, JobStatusKind};
use crate::storage_paths::{resolve_markdown_path, resolve_output_pdf};

pub(crate) fn job_readiness(job: &JobSnapshot, data_root: &Path) -> (bool, bool, bool) {
    let pdf_ready = resolve_output_pdf(job, data_root)
        .map(|path| path.is_file())
        .unwrap_or(false);
    let markdown_ready = resolve_markdown_path(job, data_root)
        .map(|path| path.is_file())
        .unwrap_or(false);
    let bundle_ready =
        matches!(job.status, JobStatusKind::Succeeded) && (pdf_ready || markdown_ready);
    (pdf_ready, markdown_ready, bundle_ready)
}

#[cfg(test)]
mod tests {
    use super::job_readiness;
    use crate::models::domain::{JobArtifacts, JobSnapshot, JobStatusKind};
    use crate::models::request::CreateJobInput;

    #[test]
    fn bundle_readiness_requires_actual_readable_artifacts() {
        let root = std::env::temp_dir().join(format!("retainpdf-readiness-{}", fastrand::u64(..)));
        std::fs::create_dir_all(&root).unwrap();
        let mut job = JobSnapshot::new("job-empty".into(), CreateJobInput::default(), Vec::new());
        job.status = JobStatusKind::Succeeded;
        job.artifacts = Some(JobArtifacts {
            job_root: Some(root.join("jobs/job-empty").to_string_lossy().into_owned()),
            output_pdf: Some(
                root.join("jobs/job-empty/rendered/out.pdf")
                    .to_string_lossy()
                    .into_owned(),
            ),
            ..JobArtifacts::default()
        });

        let (pdf, md, bundle) = job_readiness(&job, &root);
        assert!(!pdf);
        assert!(!md);
        assert!(!bundle, "succeeded job with missing files must not report bundle_ready=true");

        let rendered = root.join("jobs/job-empty/rendered");
        std::fs::create_dir_all(&rendered).unwrap();
        std::fs::write(rendered.join("out.pdf"), b"%PDF-1.7").unwrap();
        let (pdf, md, bundle) = job_readiness(&job, &root);
        assert!(pdf);
        assert!(!md);
        assert!(bundle);

        let _ = std::fs::remove_dir_all(&root);
    }
}
