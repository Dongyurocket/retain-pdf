use std::path::{Path, PathBuf};

use anyhow::{anyhow, Result};

use crate::config::ProviderLimitsConfig;
use crate::db::Db;
use crate::job_runner::ProcessRuntimeDeps;
use crate::models::domain::JobRuntimeState;
use crate::ocr_provider::paddle::{
    resolve_paddle_submission_policy_for_base_url, PaddleSubmissionPolicy,
};
use crate::ocr_provider::OcrProviderKind;
use crate::services::job_validation::validate_single_upload_limits;

use super::artifacts::{download_source_pdf, ensure_source_pdf_from_bundle};
use super::page_subset::{prepare_uploaded_source_pdf, PreparedSourcePdf};

pub(super) fn resolve_local_upload_path(db: &Db, job: &JobRuntimeState) -> Result<Option<PathBuf>> {
    let upload_id = job.request_payload.source.upload_id.trim();
    if upload_id.is_empty() {
        return Ok(None);
    }
    let upload = db.get_upload(upload_id)?;
    let upload_path = PathBuf::from(&upload.stored_path);
    if !upload_path.exists() {
        return Err(anyhow!("uploaded file missing: {}", upload_path.display()));
    }
    Ok(Some(upload_path))
}

pub(super) fn prepare_local_upload_source(
    deps: &ProcessRuntimeDeps,
    job: &mut JobRuntimeState,
    provider: &OcrProviderKind,
    source_dir: &Path,
) -> Result<Option<PathBuf>> {
    let Some(upload_path) = resolve_local_upload_path(deps.db.as_ref(), job)? else {
        return Ok(None);
    };
    let prepared_source = prepare_uploaded_source_pdf(
        &upload_path,
        source_dir,
        &job.request_payload.ocr.page_ranges,
    )?;
    if prepared_source.is_subset() {
        validate_prepared_subset_with_default_base_url(
            &prepared_source,
            job,
            provider,
            &deps.config.provider_limits,
            &deps.paddle_runtime().default_base_url,
        )?;
        std::fs::write(
            prepared_source.path.with_extension("source-pages.json"),
            serde_json::to_vec(&prepared_source.selected_pages)?,
        )?;
        job.append_log(&format!(
            "prepared subset source pdf: {} pages {:?}/{}",
            prepared_source.path.display(),
            prepared_source.selected_pages,
            prepared_source.total_pages
        ));
        job.request_payload.ocr.page_ranges = prepared_source.provider_page_ranges().to_string();
        job.append_log(
            "cleared provider page_ranges because uploaded source pdf was already subsetted",
        );
    }
    Ok(Some(prepared_source.path))
}

#[allow(dead_code)]
fn validate_prepared_subset(
    source: &PreparedSourcePdf,
    job: &JobRuntimeState,
    provider: &OcrProviderKind,
    limits: &ProviderLimitsConfig,
) -> Result<()> {
    validate_prepared_subset_with_default_base_url(
        source,
        job,
        provider,
        limits,
        crate::ocr_provider::paddle::OFFICIAL_PADDLE_API_URL,
    )
}

fn validate_prepared_subset_with_default_base_url(
    source: &PreparedSourcePdf,
    job: &JobRuntimeState,
    provider: &OcrProviderKind,
    limits: &ProviderLimitsConfig,
    default_base_url: &str,
) -> Result<()> {
    let request = &job.request_payload;
    match provider {
        OcrProviderKind::Paddle
            if resolve_paddle_submission_policy_for_base_url(
                &request.workflow,
                &request.source.source_url,
                &request.ocr.paddle_api_url,
                default_base_url,
                &request.ocr.options,
            ) == PaddleSubmissionPolicy::SingleUpload => {}
        OcrProviderKind::Mineru => {}
        _ => return Ok(()),
    }
    let pages = lopdf::Document::load(&source.path)?.get_pages().len();
    if pages != source.selected_pages.len() {
        return Err(anyhow!(
            "subset PDF has {pages} pages, expected {}",
            source.selected_pages.len()
        ));
    }
    let mut bytes = std::fs::metadata(&source.path)?.len();
    if *provider == OcrProviderKind::Paddle {
        bytes = super::paddle::paddle_upload_bytes(bytes, request.ocr.no_cache);
    }
    validate_single_upload_limits(provider, pages as u32, Some(bytes), limits)
        .map_err(|err| anyhow!("{err}"))
}

pub(super) async fn recover_remote_source_pdf(
    provider_kind: &OcrProviderKind,
    job: &JobRuntimeState,
    source_dir: &Path,
    provider_raw_dir: &Path,
) -> Result<PathBuf> {
    match provider_kind {
        OcrProviderKind::Mineru => ensure_source_pdf_from_bundle(provider_raw_dir, source_dir),
        OcrProviderKind::Paddle => {
            download_source_pdf(&job.request_payload.source.source_url, source_dir).await
        }
        OcrProviderKind::Local => Err(anyhow!(
            "local OCR provider requires a local source PDF handled by provider stage script"
        )),
        OcrProviderKind::Unknown => Err(anyhow!("unsupported OCR provider")),
    }
}

#[cfg(test)]
mod tests {
    use super::super::failure_regression_tests::test_deps;
    use super::super::page_subset::tests::build_test_pdf;
    use super::*;
    use crate::models::domain::{now_iso, JobSnapshot, UploadRecord};
    use crate::models::request::CreateJobInput;

    #[test]
    fn subset_submission_uses_actual_pdf_page_count_bytes_and_provider_boundaries() {
        let deps = test_deps("subset-submission-limits");
        let path = deps.persist.data_root.join("two-pages.pdf");
        build_test_pdf(&path, 2);
        let source = PreparedSourcePdf {
            path: path.clone(),
            selected_pages: vec![500, 501],
            total_pages: 1169,
        };
        let bytes = std::fs::metadata(&path).unwrap().len();
        let mut limits = deps.config.provider_limits.clone();
        limits.mineru_max_pages = 2;
        limits.paddle_max_pages = 2;
        let mut request = CreateJobInput::default();
        request.ocr.paddle_api_url = "https://custom.invalid".into();
        let mut job = JobSnapshot::new("subset".into(), request, vec![]).into_runtime();
        for (provider, inclusive) in [
            (OcrProviderKind::Mineru, false),
            (OcrProviderKind::Paddle, true),
        ] {
            for max in [bytes - 1, bytes, bytes + 1] {
                limits.mineru_max_bytes = max;
                limits.paddle_max_bytes = max;
                assert_eq!(
                    validate_prepared_subset(&source, &job, &provider, &limits).is_ok(),
                    bytes < max || (inclusive && bytes == max)
                );
            }
        }
        limits.mineru_max_bytes = 0;
        limits.paddle_max_bytes = bytes;
        job.request_payload.ocr.no_cache = true;
        assert!(
            validate_prepared_subset(&source, &job, &OcrProviderKind::Paddle, &limits).is_err()
        );
        limits.paddle_max_bytes = super::super::paddle::paddle_upload_bytes(bytes, true);
        assert!(validate_prepared_subset(&source, &job, &OcrProviderKind::Paddle, &limits).is_ok());
        limits.paddle_max_pages = 1;
        limits.mineru_max_pages = 1;
        assert!(
            validate_prepared_subset(&source, &job, &OcrProviderKind::Mineru, &limits).is_err()
        );
        assert!(
            validate_prepared_subset(&source, &job, &OcrProviderKind::Paddle, &limits).is_err()
        );
        job.request_payload.ocr.paddle_api_url.clear();
        assert!(validate_prepared_subset(&source, &job, &OcrProviderKind::Paddle, &limits).is_ok());
    }

    #[test]
    fn oversized_subset_is_rejected_before_provider_ranges_are_cleared() {
        let mut deps = test_deps("subset-before-upload");
        let config = std::sync::Arc::get_mut(&mut deps.config).unwrap();
        config.provider_limits.paddle_max_bytes = 1;
        let path = deps.persist.data_root.join("book.pdf");
        build_test_pdf(&path, 3);
        let upload = UploadRecord {
            upload_id: "book".into(),
            filename: "book.pdf".into(),
            stored_path: path.to_string_lossy().into(),
            bytes: std::fs::metadata(&path).unwrap().len(),
            page_count: 3,
            uploaded_at: now_iso(),
            content_hash: String::new(),
            developer_mode: false,
        };
        deps.db.save_upload(&upload).unwrap();
        let mut input = CreateJobInput::default();
        input.source.upload_id = upload.upload_id.clone();
        input.ocr.page_ranges = "2-3".into();
        input.ocr.paddle_api_url = "https://custom.invalid".into();
        let mut job = JobSnapshot::new("job".into(), input, vec![]).into_runtime();
        let dir = deps.persist.data_root.join("selected");
        assert!(
            prepare_local_upload_source(&deps, &mut job, &OcrProviderKind::Paddle, &dir).is_err()
        );
        assert_eq!(job.request_payload.ocr.page_ranges, "2-3");
        std::sync::Arc::get_mut(&mut deps.config)
            .unwrap()
            .provider_limits
            .paddle_max_bytes = 0;
        let selected = prepare_local_upload_source(&deps, &mut job, &OcrProviderKind::Paddle, &dir)
            .unwrap()
            .unwrap();
        assert_eq!(job.request_payload.ocr.page_ranges, "");
        assert_eq!(job.request_payload.original_page_ranges, "2-3");
        let pages: Vec<u32> = serde_json::from_slice(
            &std::fs::read(selected.with_extension("source-pages.json")).unwrap(),
        )
        .unwrap();
        assert_eq!(pages, vec![2, 3]);
    }
}
