use std::sync::OnceLock;

use crate::error::AppError;
use crate::models::api::{to_absolute_url, MarkdownDocumentView, MarkdownImageView};
use crate::models::domain::JobSnapshot;
use crate::storage_paths::{resolve_markdown_images_dir, resolve_markdown_path};

use super::super::query::load_supported_job;
use super::paths::safe_markdown_image_path;
use super::{FileDownload, MarkdownDownload, QueryJobsDeps};

// 匹配 ![alt](images/...)，alt 支持反斜杠转义（如 Fig \[A\]），路径内可含空格；
// 可选 "title"/'title'、尖括号、./ 前缀。
// path 用贪婪 [^)>\n]+；title 必须带引号，避免把 `chart a.png` 的空格误当 title 分隔
const MARKDOWN_IMAGE_LINK_RE: &str = r#"!\[((?:\\[^\n]|[^\]\\\n])*)\]\(\s*<?((?:\./)?images/[^)>\n]+)>?(?:[ \t]+(?:"[^"]*"|'[^']*'))?\s*\)"#;
// HTML: 分单/双引号（regex crate 不支持 backref）
const HTML_IMAGE_SRC_DQ_RE: &str =
    r#"(?i)(<img\b[^>]*?\bsrc\s*=\s*")((?:\./)?images/[^"]+)(")"#;
const HTML_IMAGE_SRC_SQ_RE: &str =
    r#"(?i)(<img\b[^>]*?\bsrc\s*=\s*')((?:\./)?images/[^']+)(')"#;

static MARKDOWN_IMAGE_LINK: OnceLock<regex::Regex> = OnceLock::new();
static HTML_IMAGE_SRC_DQ: OnceLock<regex::Regex> = OnceLock::new();
static HTML_IMAGE_SRC_SQ: OnceLock<regex::Regex> = OnceLock::new();

pub(crate) async fn markdown_download(
    deps: &QueryJobsDeps<'_>,
    job_id: String,
) -> Result<MarkdownDownload, AppError> {
    let job = load_supported_job(deps.db, deps.data_root, &job_id)?;
    let markdown_path = resolve_markdown_path(&job, deps.data_root)
        .ok_or_else(|| AppError::not_found(format!("markdown not found: {job_id}")))?;
    let content = tokio::fs::read_to_string(&markdown_path).await?;
    Ok(MarkdownDownload {
        job_id: job.job_id.clone(),
        content,
    })
}

pub(crate) async fn markdown_document_view(
    deps: &QueryJobsDeps<'_>,
    job_id: &str,
    base_url: &str,
) -> Result<MarkdownDocumentView, AppError> {
    let job = load_supported_job(deps.db, deps.data_root, job_id)?;
    let markdown_path = resolve_markdown_path(&job, deps.data_root)
        .ok_or_else(|| AppError::not_found(format!("markdown not found: {job_id}")))?;
    let content = tokio::fs::read_to_string(&markdown_path).await?;
    let raw_path = format!("/api/v1/jobs/{}/markdown?raw=true", job.job_id);
    let markdown_path_url = format!("/api/v1/jobs/{}/markdown/document", job.job_id);
    let images_base_path = format!("/api/v1/jobs/{}/markdown/images/", job.job_id);
    let images = markdown_images_view(deps, &job, base_url)?;
    let content_with_absolute_image_urls =
        rewrite_markdown_image_links_to_absolute_urls(&content, &job.job_id, base_url);
    Ok(MarkdownDocumentView {
        job_id: job.job_id.clone(),
        ready: true,
        content,
        content_with_absolute_image_urls,
        markdown_path: markdown_path_url.clone(),
        markdown_url: to_absolute_url(base_url, &markdown_path_url),
        raw_path: raw_path.clone(),
        raw_url: to_absolute_url(base_url, &raw_path),
        images_base_path: images_base_path.clone(),
        images_base_url: to_absolute_url(base_url, &images_base_path),
        images,
    })
}

pub(crate) fn markdown_image_download(
    deps: &QueryJobsDeps<'_>,
    job_id: &str,
    path: &str,
) -> Result<FileDownload, AppError> {
    let job = load_supported_job(deps.db, deps.data_root, job_id)?;
    let images_dir = resolve_markdown_images_dir(&job, deps.data_root)
        .ok_or_else(|| AppError::not_found(format!("markdown images not found: {job_id}")))?;
    let relative_path = safe_markdown_image_path(path)?;
    let canonical_images_dir = images_dir.canonicalize().map_err(|_| {
        AppError::not_found(format!("markdown images not found: {job_id}"))
    })?;
    let file_path = images_dir.join(relative_path);
    let canonical_file_path = file_path.canonicalize().map_err(|_| {
        AppError::not_found(format!("markdown image not found: {path}"))
    })?;
    if !canonical_file_path.starts_with(&canonical_images_dir) || !canonical_file_path.is_file() {
        return Err(AppError::bad_request("invalid markdown image path"));
    }
    let mime = mime_guess::from_path(&canonical_file_path).first_or_octet_stream();
    Ok(FileDownload::new(canonical_file_path, mime.as_ref(), None))
}

fn markdown_images_view(
    deps: &QueryJobsDeps<'_>,
    job: &JobSnapshot,
    base_url: &str,
) -> Result<Vec<MarkdownImageView>, AppError> {
    let Some(images_dir) = resolve_markdown_images_dir(job, deps.data_root) else {
        return Ok(Vec::new());
    };
    let Ok(canonical_images_dir) = images_dir.canonicalize() else {
        return Ok(Vec::new());
    };
    let mut images = Vec::new();
    for entry in walkdir::WalkDir::new(&images_dir)
        .into_iter()
        .filter_map(std::result::Result::ok)
        .filter(|entry| entry.file_type().is_file())
    {
        let path = entry.path();
        let Ok(canonical_path) = path.canonicalize() else {
            continue;
        };
        if !canonical_path.starts_with(&canonical_images_dir) {
            continue;
        }
        let Ok(relative) = path.strip_prefix(&images_dir) else {
            continue;
        };
        let relative_path = relative.to_string_lossy().replace('\\', "/");
        let resource_path = format!(
            "/api/v1/jobs/{}/markdown/images/{}",
            job.job_id,
            url_path_escape(&relative_path)
        );
        let metadata = path.metadata().ok();
        // path 与 markdown 原文引用一致：images/<rel>
        // 注意：拼 images_base_url 时前端必须去掉 images/ 前缀，见 normalize_markdown_image_rel
        images.push(MarkdownImageView {
            path: format!("images/{relative_path}"),
            url: to_absolute_url(base_url, &resource_path),
            content_type: mime_guess::from_path(path)
                .first_or_octet_stream()
                .to_string(),
            size_bytes: metadata.map(|item| item.len()),
        });
    }
    images.sort_by(|left, right| left.path.cmp(&right.path));
    Ok(images)
}

/// 把 markdown/html 里的相对图片引用改成可直连的 API 绝对 URL。
/// 同时修掉「images_base + images/...」双重 images 的前端拼法隐患：
/// 绝对 URL 直接指向 /markdown/images/<rel>，不再依赖 base 拼接。
pub(crate) fn rewrite_markdown_image_links_to_absolute_urls(
    content: &str,
    job_id: &str,
    base_url: &str,
) -> String {
    let md_re = MARKDOWN_IMAGE_LINK.get_or_init(|| {
        regex::Regex::new(MARKDOWN_IMAGE_LINK_RE).expect("valid markdown image regex")
    });
    let html_dq = HTML_IMAGE_SRC_DQ
        .get_or_init(|| regex::Regex::new(HTML_IMAGE_SRC_DQ_RE).expect("valid html img dq regex"));
    let html_sq = HTML_IMAGE_SRC_SQ
        .get_or_init(|| regex::Regex::new(HTML_IMAGE_SRC_SQ_RE).expect("valid html img sq regex"));

    let rewritten_md = md_re.replace_all(content, |captures: &regex::Captures<'_>| {
        let alt = &captures[1];
        let raw_path = &captures[2];
        let absolute = absolute_markdown_image_url(raw_path, job_id, base_url);
        format!("![{alt}]({absolute})")
    });

    let rewritten_html_dq = html_dq.replace_all(&rewritten_md, |captures: &regex::Captures<'_>| {
        let prefix = &captures[1];
        let raw_path = &captures[2];
        let suffix = &captures[3];
        let absolute = absolute_markdown_image_url(raw_path, job_id, base_url);
        format!("{prefix}{absolute}{suffix}")
    });

    html_sq
        .replace_all(&rewritten_html_dq, |captures: &regex::Captures<'_>| {
            let prefix = &captures[1];
            let raw_path = &captures[2];
            let suffix = &captures[3];
            let absolute = absolute_markdown_image_url(raw_path, job_id, base_url);
            format!("{prefix}{absolute}{suffix}")
        })
        .into_owned()
}

fn absolute_markdown_image_url(raw_path: &str, job_id: &str, base_url: &str) -> String {
    let relative = normalize_markdown_image_rel(raw_path);
    if relative.is_empty() {
        return raw_path.to_string();
    }
    let resource_path = format!(
        "/api/v1/jobs/{job_id}/markdown/images/{}",
        url_path_escape(&relative)
    );
    to_absolute_url(base_url, &resource_path)
}

/// 归一化 markdown 图片相对路径 → 相对 images 目录的路径（不含 images/ 前缀）
fn normalize_markdown_image_rel(raw: &str) -> String {
    let mut path = raw.trim().trim_matches(|c| c == '<' || c == '>').to_string();
    // 去掉可选 title：仅当 `path "title"` / `path 'title'` 时截断
    // 文件名本身可含空格（chart a.png），不能见空白就截
    if let Some(idx) = path.find(" \"") {
        path = path[..idx].to_string();
    } else if let Some(idx) = path.find(" '") {
        path = path[..idx].to_string();
    }
    path = path.replace('\\', "/");
    while path.starts_with("./") {
        path = path[2..].to_string();
    }
    // 剥掉一层或多层 images/ 前缀，避免 images/images/...
    while path.starts_with("images/") {
        path = path["images/".len()..].to_string();
    }
    path.trim().to_string()
}

fn url_path_escape(path: &str) -> String {
    path.split('/')
        .map(percent_encode_path_segment)
        .collect::<Vec<_>>()
        .join("/")
}

fn percent_encode_path_segment(segment: &str) -> String {
    let mut encoded = String::new();
    for byte in segment.as_bytes() {
        let ch = *byte as char;
        if ch.is_ascii_alphanumeric() || matches!(ch, '-' | '_' | '.' | '~') {
            encoded.push(ch);
        } else {
            encoded.push_str(&format!("%{byte:02X}"));
        }
    }
    encoded
}

#[cfg(test)]
mod tests {
    use super::rewrite_markdown_image_links_to_absolute_urls;

    #[test]
    fn rewrites_markdown_image_links_with_escaped_brackets_in_alt_text() {
        let md = "Before ![Fig \\[A\\]](images/page-1/imgs/a.png) and ![Plain](images/b.png) after.";
        let rewritten =
            rewrite_markdown_image_links_to_absolute_urls(md, "job-1", "http://127.0.0.1:41000");
        assert_eq!(
            rewritten,
            "Before ![Fig \\[A\\]](http://127.0.0.1:41000/api/v1/jobs/job-1/markdown/images/page-1/imgs/a.png) and ![Plain](http://127.0.0.1:41000/api/v1/jobs/job-1/markdown/images/b.png) after."
        );
    }

    #[test]
    fn rewrites_markdown_image_links_with_multiple_escaped_brackets_and_title() {
        let md = r#"![Fig \[1\] & \[2\]](images/page-2/chart a.png "caption")"#;
        let rewritten =
            rewrite_markdown_image_links_to_absolute_urls(md, "job-2", "http://127.0.0.1:41000");
        assert_eq!(
            rewritten,
            r#"![Fig \[1\] & \[2\]](http://127.0.0.1:41000/api/v1/jobs/job-2/markdown/images/page-2/chart%20a.png)"#
        );
    }

    #[test]
    fn markdown_image_download_rejects_symlink_escaping_images_dir() {
        let root = std::env::temp_dir().join(format!(
            "rust-api-md-img-symlink-{}",
            fastrand::u64(..)
        ));
        let data_root = root.join("data");
        let job_root = data_root.join("jobs/job-sym");
        let images_dir = job_root.join("md/images");
        std::fs::create_dir_all(&images_dir).unwrap();
        let outside_secret = root.join("outside.png");
        std::fs::write(&outside_secret, b"secret-bytes").unwrap();
        let good_img = images_dir.join("ok.png");
        std::fs::write(&good_img, b"ok-bytes").unwrap();

        let escape_link = images_dir.join("escape.png");
        #[cfg(unix)]
        let symlink_created = std::os::unix::fs::symlink(&outside_secret, &escape_link).is_ok();
        #[cfg(windows)]
        let symlink_created = std::os::windows::fs::symlink_file(&outside_secret, &escape_link).is_ok();

        let db = crate::db::Db::new(data_root.join("db/jobs.db"), data_root.clone());
        db.init().unwrap();
        let mut job = crate::models::domain::JobSnapshot::new(
            "job-sym".to_string(),
            crate::models::request::CreateJobInput::default(),
            vec![],
        );
        job.artifacts = Some(crate::models::domain::JobArtifacts {
            job_root: Some(job_root.to_string_lossy().to_string()),
            ..crate::models::domain::JobArtifacts::default()
        });
        db.save_job(&job).unwrap();
        let downloads_dir = data_root.join("downloads");
        let downloads_lock = std::sync::Arc::new(tokio::sync::Mutex::new(()));
        let replay = crate::services::jobs::creation::context::ReplayDeps::new(
            &root,
            &root,
            "python",
            &data_root,
        );
        let deps = super::QueryJobsDeps::new(
            &db,
            &data_root,
            &downloads_dir,
            &downloads_lock,
            replay,
        );

        assert!(super::markdown_image_download(&deps, "job-sym", "ok.png").is_ok());
        if symlink_created {
            let err = super::markdown_image_download(&deps, "job-sym", "escape.png")
                .expect_err("symlink outside images_dir must be rejected");
            assert!(err.to_string().contains("invalid markdown image path"));
        }
        let _ = std::fs::remove_dir_all(&root);
    }
}
