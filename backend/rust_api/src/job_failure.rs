#[path = "job_failure_structured.rs"]
mod job_failure_structured;
#[path = "job_failure_support.rs"]
mod job_failure_support;

use crate::models::domain::{JobFailureInfo, JobSnapshot, JobStatusKind};
use crate::ocr_provider::{OcrErrorCategory, OcrProviderDiagnostics, OcrProviderKind};

use self::job_failure_structured::{
    classify_provider_auth_failure, classify_structured_failure, extract_structured_failure,
    PythonStructuredFailure,
};
use self::job_failure_support::{
    build_failure, contains_render_failure_signal, extract_upstream_host, first_error_excerpt,
    infer_failed_stage, provider_name, raw_diagnostic_from_process_result,
    raw_diagnostic_from_structured, raw_diagnostic_from_text, select_relevant_log_line,
    unknown_root_cause,
};

pub const STRUCTURED_FAILURE_LABEL: &str = "structured failure json";
pub const TRANSLATION_UNRESOLVED_ITEMS_CODE: &str = "translation_unresolved_items";

#[derive(Debug, serde::Deserialize)]
struct UnresolvedItemsFailurePayload {
    #[serde(default)]
    unresolved_count: Option<u64>,
    #[serde(default)]
    unresolved_items: Vec<serde_json::Value>,
    #[serde(default)]
    detail: Option<String>,
    #[serde(default)]
    root_cause: Option<String>,
}

fn extract_unresolved_items_payload(haystack: &str) -> Option<UnresolvedItemsFailurePayload> {
    for line in haystack.lines().rev() {
        let trimmed = line.trim();
        let Some(raw_json) = trimmed
            .strip_prefix(STRUCTURED_FAILURE_LABEL)
            .and_then(|rest| rest.strip_prefix(':'))
            .map(str::trim)
        else {
            continue;
        };
        if raw_json.is_empty() {
            continue;
        }
        let Ok(payload) = serde_json::from_str::<UnresolvedItemsFailurePayload>(raw_json) else {
            continue;
        };
        if payload.unresolved_count.is_some() || !payload.unresolved_items.is_empty() {
            return Some(payload);
        }
    }
    None
}

fn count_after_marker(text: &str, marker: &str) -> Option<usize> {
    let rest = text.split(marker).nth(1)?;
    let digits: String = rest
        .chars()
        .take_while(|character| character.is_ascii_digit())
        .collect();
    digits.parse().ok()
}

/// Count of unresolved translation items carried by the structured failure
/// payload. Falls back to the legacy export-gate message for older workers.
pub(crate) fn unresolved_items_count(haystack: &str) -> Option<usize> {
    let payload = extract_unresolved_items_payload(haystack);
    payload
        .as_ref()
        .and_then(|item| item.unresolved_count)
        .map(|value| value as usize)
        .filter(|value| *value > 0)
        .or_else(|| {
            payload
                .as_ref()
                .map(|item| item.unresolved_items.len())
                .filter(|value| *value > 0)
        })
        .or_else(|| count_after_marker(haystack, "unresolved_translation_count="))
}

fn classify_unresolved_items_failure(
    structured: Option<&PythonStructuredFailure>,
    failed_stage: &str,
    job: &JobSnapshot,
    error: &str,
    haystack: &str,
    raw_diagnostic: Option<crate::models::domain::JobRawDiagnostic>,
) -> Option<JobFailureInfo> {
    let is_structured_code = structured
        .and_then(|item| item.failure_code.as_deref())
        .is_some_and(|code| code == TRANSLATION_UNRESOLVED_ITEMS_CODE);
    // Older workers only logged the export-gate message; keep those jobs out
    // of the generic `python_unhandled_exception` bucket as well.
    let is_legacy_gate = haystack.contains("translation export gate blocked");
    if !is_structured_code
        && !haystack.contains(TRANSLATION_UNRESOLVED_ITEMS_CODE)
        && !is_legacy_gate
    {
        return None;
    }

    let payload = extract_unresolved_items_payload(haystack);
    let count = unresolved_items_count(haystack).unwrap_or(0);
    let summary = if count > 0 {
        format!("翻译未完成：{count} 个片段未解决")
    } else {
        structured
            .and_then(|item| item.summary.clone())
            .filter(|value| !value.trim().is_empty())
            .unwrap_or_else(|| "翻译未完成：存在未解决片段".to_string())
    };
    let root_cause = payload
        .as_ref()
        .and_then(|item| item.root_cause.clone().or_else(|| item.detail.clone()))
        .filter(|value| !value.trim().is_empty())
        .or_else(|| {
            structured
                .and_then(|item| item.root_cause.clone())
                .filter(|value| !value.trim().is_empty())
        })
        .or_else(|| first_error_excerpt(error, haystack));
    let stage = structured
        .and_then(|item| item.failed_stage.clone())
        .filter(|value| !value.trim().is_empty())
        .unwrap_or_else(|| {
            if failed_stage.trim().is_empty() {
                "translation".to_string()
            } else {
                failed_stage.to_string()
            }
        });
    let provider = structured
        .and_then(|item| item.provider.clone())
        .filter(|value| !value.trim().is_empty())
        .or_else(|| Some("translation".to_string()));
    let mut failure = build_failure(
        stage,
        TRANSLATION_UNRESOLVED_ITEMS_CODE,
        None,
        &summary,
        root_cause.clone(),
        true,
        extract_upstream_host(haystack),
        provider,
        Some("可只重试失败片段，或关闭流式/降低并发后重跑".to_string()),
        select_relevant_log_line(
            job,
            error,
            &[
                TRANSLATION_UNRESOLVED_ITEMS_CODE,
                "translation export gate blocked",
            ],
        ),
        root_cause,
        raw_diagnostic,
    );
    failure.failure_category = Some("translation".to_string());
    Some(failure)
}

pub fn classify_job_failure(job: &JobSnapshot) -> Option<JobFailureInfo> {
    if !matches!(job.status, JobStatusKind::Failed) {
        return None;
    }

    let error = job.error.as_deref().unwrap_or("").trim();
    let haystack = if error.is_empty() {
        job.log_tail.join("\n")
    } else {
        format!("{error}\n{}", job.log_tail.join("\n"))
    };
    let diagnostics = job
        .artifacts
        .as_ref()
        .and_then(|artifacts| artifacts.ocr_provider_diagnostics.as_ref());
    let failed_stage = infer_failed_stage(job, &haystack);
    let structured = extract_structured_failure(STRUCTURED_FAILURE_LABEL, &haystack);
    let raw_diagnostic = structured
        .as_ref()
        .map(raw_diagnostic_from_structured)
        .or_else(|| raw_diagnostic_from_text(error, &haystack));

    if let Some(unresolved_failure) = classify_unresolved_items_failure(
        structured.as_ref(),
        &failed_stage,
        job,
        error,
        &haystack,
        raw_diagnostic.clone(),
    ) {
        return Some(unresolved_failure);
    }

    if let Some(structured_failure) = classify_structured_failure(
        structured.as_ref(),
        diagnostics,
        &failed_stage,
        job,
        error,
        &haystack,
    ) {
        return Some(structured_failure);
    }

    if let Some(provider_failure) = classify_provider_auth_failure(
        failed_stage.clone(),
        diagnostics,
        &haystack,
        select_relevant_log_line(
            job,
            error,
            &["401", "403", "Unauthorized", "missing or invalid X-API-Key"],
        ),
        error,
    ) {
        return Some(provider_failure);
    }

    if let Some(ocr_failure) = classify_ocr_provider_failure(
        diagnostics,
        &failed_stage,
        job,
        error,
        &haystack,
        raw_diagnostic.clone(),
    ) {
        return Some(ocr_failure);
    }

    if haystack.contains("Failed to resolve")
        || haystack.contains("NameResolutionError")
        || haystack.contains("Temporary failure in name resolution")
        || haystack.contains("socket.gaierror")
    {
        return Some(build_failure(
            failed_stage,
            "dns_resolution_failed",
            None,
            "外部模型服务域名解析失败",
            Some("容器在当前时刻无法解析上游模型服务域名，任务在翻译阶段中断".to_string()),
            true,
            extract_upstream_host(&haystack),
            provider_name(diagnostics),
            Some("优先重试一次；若持续失败，请检查 Docker DNS、宿主机网络或代理配置".to_string()),
            select_relevant_log_line(
                job,
                error,
                &[
                    "Temporary failure in name resolution",
                    "NameResolutionError",
                    "Failed to resolve",
                    "socket.gaierror",
                ],
            ),
            first_error_excerpt(error, &haystack),
            raw_diagnostic.clone(),
        ));
    }

    if haystack.contains("ReadTimeout")
        || haystack.contains("ConnectTimeout")
        || haystack.contains("timed out")
    {
        return Some(build_failure(
            failed_stage,
            "upstream_timeout",
            None,
            "外部服务请求超时",
            Some("任务调用 OCR 或模型服务时等待过久，超过超时阈值".to_string()),
            true,
            extract_upstream_host(&haystack),
            provider_name(diagnostics),
            Some("可直接重试；若频繁发生，建议降低并发或检查网络稳定性".to_string()),
            select_relevant_log_line(
                job,
                error,
                &[
                    "ReadTimeout",
                    "ConnectTimeout",
                    "timed out",
                    "api.deepseek.com",
                ],
            ),
            first_error_excerpt(error, &haystack),
            raw_diagnostic.clone(),
        ));
    }

    if job
        .result
        .as_ref()
        .is_some_and(|result| !result.success && result.return_code == -1)
    {
        let timeout_seconds = job.request_payload.runtime.timeout_seconds;
        return Some(build_failure(
            failed_stage,
            "process_timeout",
            Some("timeout".to_string()),
            "Python worker 执行超时",
            Some(format!(
                "Python 子进程超过运行时超时阈值后被终止（timeout_seconds={timeout_seconds}）"
            )),
            true,
            extract_upstream_host(&haystack),
            provider_name(diagnostics),
            Some("可从断点恢复或重试；若频繁发生，建议降低并发、增大 timeout_seconds，或检查上游网络耗时".to_string()),
            select_relevant_log_line(job, error, &["timeout", "timed out", "stderr before timeout"]),
            first_error_excerpt(error, &haystack),
            raw_diagnostic_from_process_result(job)
                .or_else(|| raw_diagnostic.clone()),
        ));
    }

    if haystack.contains("PlaceholderInventoryError")
        || haystack.contains("UnexpectedPlaceholderError")
        || haystack.contains("placeholder inventory mismatch")
        || haystack.contains("unexpected placeholders in translation")
        || haystack.contains("placeholder instability")
        || haystack.contains("degraded to keep_origin after repeated placeholder instability")
    {
        return Some(build_failure(
            failed_stage,
            "placeholder_unstable",
            None,
            "公式占位符校验失败",
            Some("模型返回的公式占位符数量或顺序与原文不一致，翻译结果未通过保护校验".to_string()),
            true,
            extract_upstream_host(&haystack),
            provider_name(diagnostics),
            Some("可直接重试；若稳定复现，建议对该块改用更保守的单块翻译/保留原文策略".to_string()),
            select_relevant_log_line(
                job,
                error,
                &[
                    "PlaceholderInventoryError",
                    "UnexpectedPlaceholderError",
                    "placeholder inventory mismatch",
                    "unexpected placeholders in translation",
                    "placeholder instability",
                    "degraded to keep_origin after repeated placeholder instability",
                ],
            ),
            first_error_excerpt(error, &haystack),
            raw_diagnostic.clone(),
        ));
    }

    if haystack.contains("source pdf not found") {
        return Some(build_failure(
            "normalization".to_string(),
            "source_pdf_missing",
            None,
            "源 PDF 缺失",
            Some("OCR 已完成，但进入标准化阶段时找不到任务工作目录中的源 PDF".to_string()),
            false,
            None,
            provider_name(diagnostics),
            Some(
                "检查桌面端任务目录下的 source/ 是否存在源 PDF，并确认打包环境没有丢失文件复制步骤"
                    .to_string(),
            ),
            select_relevant_log_line(job, error, &["source pdf not found"]),
            first_error_excerpt(error, &haystack),
            raw_diagnostic.clone(),
        ));
    }

    let lowered_haystack = haystack.to_ascii_lowercase();
    if ["model_not_found", "model_not_exist", "invalid_model"]
        .iter()
        .any(|marker| lowered_haystack.contains(marker))
        || (lowered_haystack.contains("model") && lowered_haystack.contains("does not exist"))
    {
        return Some(build_failure(
            failed_stage,
            "upstream_model_unavailable",
            None,
            "上游模型不存在或不可用",
            Some("上游拒绝了当前模型名称或该模型对当前账户不可用".to_string()),
            false,
            extract_upstream_host(&haystack),
            provider_name(diagnostics),
            Some("检查模型名称、服务商模型列表和账户模型权限".to_string()),
            select_relevant_log_line(
                job,
                error,
                &["model_not_found", "model_not_exist", "invalid_model"],
            ),
            first_error_excerpt(error, &haystack),
            raw_diagnostic.clone(),
        ));
    }
    if [
        "unsupported_country_region_territory",
        "region_not_supported",
        "country, region, or territory not supported",
    ]
    .iter()
    .any(|marker| lowered_haystack.contains(marker))
    {
        return Some(build_failure(
            failed_stage,
            "upstream_region_unsupported",
            None,
            "上游服务不支持当前国家或地区",
            Some("当前国家、地区或领土无法访问该服务".to_string()),
            false,
            extract_upstream_host(&haystack),
            provider_name(diagnostics),
            Some("确认服务商在该国家或地区提供服务，检查账户地区设置".to_string()),
            select_relevant_log_line(
                job,
                error,
                &[
                    "unsupported_country_region_territory",
                    "region_not_supported",
                ],
            ),
            first_error_excerpt(error, &haystack),
            raw_diagnostic.clone(),
        ));
    }
    let paddle_12001 = diagnostics
        .filter(|diagnostic| diagnostic.provider == OcrProviderKind::Paddle)
        .and_then(|diagnostic| diagnostic.last_error.as_ref())
        .and_then(|last_error| last_error.provider_code.as_deref())
        == Some("12001")
        || (lowered_haystack.contains("paddle") && contains_numeric_code_token(&haystack, "12001"));
    let quota_diagnostic = diagnostics
        .and_then(|diagnostic| diagnostic.last_error.as_ref())
        .is_some_and(|last_error| {
            matches!(
                last_error.category,
                OcrErrorCategory::QuotaExceeded | OcrErrorCategory::HtmlQuotaExceeded
            )
        });
    if paddle_12001
        || quota_diagnostic
        || lowered_haystack.contains("upstream_quota_exhausted")
        || lowered_haystack.contains("insufficient_quota")
        || lowered_haystack.contains("quota exhausted")
        || lowered_haystack.contains("quota_exceeded")
    {
        let upstream_code = if paddle_12001 {
            Some("12001".to_string())
        } else {
            diagnostics
                .and_then(|diagnostic| diagnostic.last_error.as_ref())
                .and_then(|last_error| last_error.provider_code.clone())
        };
        return Some(build_failure(
            failed_stage,
            "upstream_quota_exhausted",
            upstream_code,
            "上游账户额度已用尽",
            Some("Paddle 当日额度或翻译上游账户额度已用尽".to_string()),
            false,
            extract_upstream_host(&haystack),
            provider_name(diagnostics),
            Some("等待额度重置、检查账户用量或充值后重试".to_string()),
            select_relevant_log_line(job, error, &["12001", "quota", "额度"]),
            first_error_excerpt(error, &haystack),
            raw_diagnostic.clone(),
        ));
    }

    if lowered_haystack.contains("outofmemory")
        || lowered_haystack.contains("out of memory")
        || lowered_haystack.contains("cannot allocate memory")
    {
        return Some(build_failure(
            failed_stage,
            "out_of_memory",
            None,
            "运行内存不足",
            Some("进程申请内存失败或系统无法满足内存分配".to_string()),
            false,
            None,
            provider_name(diagnostics),
            Some("降低并发或处理规模后重试".to_string()),
            select_relevant_log_line(
                job,
                error,
                &["MemoryError", "out of memory", "cannot allocate memory"],
            ),
            first_error_excerpt(error, &haystack),
            raw_diagnostic.clone(),
        ));
    }

    if lowered_haystack.contains("filename too long")
        || lowered_haystack.contains("path too long")
        || lowered_haystack.contains("winerror 206")
    {
        return Some(build_failure(
            failed_stage,
            "path_too_long",
            None,
            "文件路径过长",
            Some("文件系统拒绝了超出长度限制的路径".to_string()),
            false,
            None,
            provider_name(diagnostics),
            Some("缩短输入文件名或任务目录路径后重试".to_string()),
            select_relevant_log_line(
                job,
                error,
                &["filename too long", "path too long", "WinError 206"],
            ),
            first_error_excerpt(error, &haystack),
            raw_diagnostic.clone(),
        ));
    }

    if lowered_haystack.contains("sslerror")
        || lowered_haystack.contains("ssl:")
        || lowered_haystack.contains("tls handshake")
        || lowered_haystack.contains("tls error")
        || lowered_haystack.contains("tls connection")
        || lowered_haystack.contains("tls_error")
        || lowered_haystack.contains("certificate verify failed")
        || lowered_haystack.contains("self signed certificate")
        || lowered_haystack.contains("x509:")
    {
        return Some(build_failure(
            failed_stage,
            "tls_error",
            None,
            "TLS 安全连接失败",
            Some("与上游服务建立 TLS 连接时握手或证书校验失败".to_string()),
            true,
            extract_upstream_host(&haystack),
            provider_name(diagnostics),
            Some("检查系统时间、证书链、代理 TLS 配置和网络拦截后重试".to_string()),
            select_relevant_log_line(
                job,
                error,
                &["SSLError", "TLS", "certificate verify failed"],
            ),
            first_error_excerpt(error, &haystack),
            raw_diagnostic.clone(),
        ));
    }

    if lowered_haystack.contains("connectionrefused")
        || lowered_haystack.contains("connection refused")
    {
        return Some(build_failure(
            failed_stage,
            "connection_refused",
            None,
            "上游连接被拒绝",
            Some("目标服务拒绝建立 TCP 连接".to_string()),
            true,
            extract_upstream_host(&haystack),
            provider_name(diagnostics),
            Some("检查服务地址、端口和上游服务状态后重试".to_string()),
            select_relevant_log_line(job, error, &["ConnectionRefused", "connection refused"]),
            first_error_excerpt(error, &haystack),
            raw_diagnostic.clone(),
        ));
    }

    if haystack.contains("401")
        || haystack.contains("403")
        || haystack.contains("missing or invalid X-API-Key")
        || haystack.contains("Unauthorized")
    {
        return Some(build_failure(
            failed_stage,
            "auth_failed",
            None,
            "鉴权失败",
            Some("当前任务使用的 API Key / Token 无效、过期或权限不足".to_string()),
            false,
            extract_upstream_host(&haystack),
            provider_name(diagnostics),
            Some("检查 MinerU Token、模型 API Key 或后端 X-API-Key 配置".to_string()),
            select_relevant_log_line(
                job,
                error,
                &["401", "403", "Unauthorized", "missing or invalid X-API-Key"],
            ),
            first_error_excerpt(error, &haystack),
            raw_diagnostic.clone(),
        ));
    }

    if haystack.contains("429")
        || haystack.contains("rate limit")
        || haystack.contains("Too Many Requests")
    {
        return Some(build_failure(
            failed_stage,
            "rate_limited",
            None,
            "上游服务触发限流",
            Some("短时间内请求过多，上游服务拒绝继续处理".to_string()),
            true,
            extract_upstream_host(&haystack),
            provider_name(diagnostics),
            Some("等待一段时间后重试，或降低 workers / 并发配置".to_string()),
            select_relevant_log_line(job, error, &["429", "rate limit", "Too Many Requests"]),
            first_error_excerpt(error, &haystack),
            raw_diagnostic.clone(),
        ));
    }

    if haystack.contains("packages.typst.org")
        || haystack.contains("failed to download package")
        || haystack.contains("downloading @preview/")
    {
        return Some(build_failure(
            "render".to_string(),
            "typst_dependency_download_failed",
            None,
            "Typst 渲染依赖下载失败",
            Some("渲染阶段需要的 Typst 包未能成功获取，导致 PDF 编译中断".to_string()),
            true,
            extract_upstream_host(&haystack),
            provider_name(diagnostics),
            Some(
                "检查桌面包是否已内置 Typst packages，或确认运行环境可访问 packages.typst.org"
                    .to_string(),
            ),
            select_relevant_log_line(
                job,
                error,
                &[
                    "failed to download package",
                    "packages.typst.org",
                    "downloading @preview/",
                ],
            ),
            first_error_excerpt(error, &haystack),
            raw_diagnostic.clone(),
        ));
    }

    if contains_render_failure_signal(&haystack) {
        return Some(build_failure(
            failed_stage,
            "render_failed",
            None,
            "排版或编译阶段失败",
            Some("翻译已部分完成，但在排版、渲染或 PDF 编译阶段中断".to_string()),
            false,
            None,
            provider_name(diagnostics),
            Some("检查 typst、字体、公式内容或中间产物目录是否完整".to_string()),
            select_relevant_log_line(
                job,
                error,
                &[
                    "typst compile",
                    "failed to compile",
                    "compile error",
                    "render failed",
                    "rendering failed",
                    "failed to render",
                    "typst error",
                    "font not found",
                    "missing bundled font",
                ],
            ),
            first_error_excerpt(error, &haystack),
            raw_diagnostic.clone(),
        ));
    }

    if let Some(result) = job.result.as_ref().filter(|result| !result.success) {
        return Some(build_failure(
            failed_stage,
            "process_exit_failed",
            Some(format!("exit_code_{}", result.return_code)),
            "Python worker 非零退出",
            Some(format!(
                "Python 子进程返回非零退出码 {}，但未匹配到更具体的失败分类",
                result.return_code
            )),
            true,
            extract_upstream_host(&haystack),
            provider_name(diagnostics),
            Some("查看 raw_exception_message、traceback 和 log_tail；如果已有中间产物，可尝试从断点恢复".to_string()),
            select_relevant_log_line(job, error, &[]),
            first_error_excerpt(error, &haystack),
            raw_diagnostic_from_process_result(job)
                .or_else(|| raw_diagnostic.clone()),
        ));
    }

    Some(build_failure(
        failed_stage,
        "unknown",
        diagnostics
            .and_then(|diag| diag.last_error.as_ref())
            .and_then(|err| err.provider_code.clone()),
        "任务失败，但暂未识别出明确根因",
        unknown_root_cause(error, &haystack, raw_diagnostic.as_ref()),
        true,
        extract_upstream_host(&haystack),
        provider_name(diagnostics),
        Some("查看 log_tail 和完整错误日志进一步排查".to_string()),
        select_relevant_log_line(job, error, &[]),
        first_error_excerpt(error, &haystack),
        raw_diagnostic,
    ))
}

fn contains_numeric_code_token(text: &str, code: &str) -> bool {
    text.match_indices(code).any(|(index, matched)| {
        let before_is_digit = text[..index]
            .chars()
            .next_back()
            .is_some_and(|character| character.is_ascii_digit());
        let after_is_digit = text[index + matched.len()..]
            .chars()
            .next()
            .is_some_and(|character| character.is_ascii_digit());
        !before_is_digit && !after_is_digit
    })
}

fn classify_ocr_provider_failure(
    diagnostics: Option<&OcrProviderDiagnostics>,
    failed_stage: &str,
    job: &JobSnapshot,
    error: &str,
    haystack: &str,
    raw_diagnostic: Option<crate::models::domain::JobRawDiagnostic>,
) -> Option<JobFailureInfo> {
    if !matches!(
        failed_stage.trim().to_ascii_lowercase().as_str(),
        "ocr"
            | "ocr_submitting"
            | "ocr_processing"
            | "ocr_upload"
            | "mineru_upload"
            | "mineru_processing"
    ) {
        return None;
    }
    let diagnostics = diagnostics?;
    let last_error = diagnostics.last_error.as_ref()?;
    let (failure_code, summary_label, retryable, suggestion) = match &last_error.category {
        OcrErrorCategory::EmptyFile
        | OcrErrorCategory::FileReadFailed
        | OcrErrorCategory::FileTooLarge
        | OcrErrorCategory::TooManyPages
        | OcrErrorCategory::UnsupportedFileFormat
        | OcrErrorCategory::ConversionFailed => (
            "ocr_file_rejected",
            "拒收了这份文件",
            false,
            "更换可读取的 PDF，或压缩、拆分后再提交。",
        ),
        OcrErrorCategory::InvalidRequest
        | OcrErrorCategory::TaskNotFound
        | OcrErrorCategory::OperationNotAllowed => (
            "upstream_bad_request",
            "拒绝了请求参数",
            false,
            "检查 OCR 请求参数和任务状态后重试。",
        ),
        OcrErrorCategory::Unauthorized
        | OcrErrorCategory::CredentialExpired
        | OcrErrorCategory::PermissionDenied => (
            "auth_failed",
            "拒绝了鉴权或访问",
            false,
            "检查 OCR 服务的 Token、权限和任务归属。",
        ),
        OcrErrorCategory::QueueFull => (
            "upstream_rate_limited",
            "排队已满或请求过快",
            true,
            "稍后重试，或降低 OCR 并发。",
        ),
        OcrErrorCategory::QuotaExceeded | OcrErrorCategory::HtmlQuotaExceeded => (
            "upstream_quota_exhausted",
            "服务商额度已用尽",
            false,
            "等待额度重置或检查服务商账户用量。",
        ),
        OcrErrorCategory::ServiceUnavailable
        | OcrErrorCategory::UploadLinkRequestFailed
        | OcrErrorCategory::UploadedFileMissing
        | OcrErrorCategory::ParseFailed
        | OcrErrorCategory::FileSplitFailed
        | OcrErrorCategory::PageCountReadFailed
        | OcrErrorCategory::WebReadFailed
        | OcrErrorCategory::RetryLimitReached
        | OcrErrorCategory::UploadFailed
        | OcrErrorCategory::ProviderFailed => (
            "ocr_provider_failed",
            "OCR 服务商处理失败",
            !matches!(&last_error.category, OcrErrorCategory::RetryLimitReached),
            "稍后重试，反复失败时可切换 OCR 服务商。",
        ),
        OcrErrorCategory::RemoteReadTimeout if last_error.provider_code.is_some() => (
            "ocr_provider_failed",
            "OCR 服务商读取文件超时",
            true,
            "稍后重试，反复失败时可切换 OCR 服务商。",
        ),
        _ => return None,
    };
    let provider_label = match &diagnostics.provider {
        OcrProviderKind::Paddle => "PaddleOCR",
        OcrProviderKind::Mineru => "MinerU",
        OcrProviderKind::Local => "本地 OCR",
        OcrProviderKind::Unknown => "OCR 服务商",
    };
    let provider_code = last_error
        .provider_code
        .as_deref()
        .map(str::trim)
        .filter(|code| !code.is_empty());
    let provider_message = last_error
        .provider_message
        .as_deref()
        .map(str::trim)
        .filter(|message| !message.is_empty());
    let mut summary = format!("{provider_label} {summary_label}");
    if let Some(code) = provider_code {
        summary.push_str(&format!("（{code}）"));
    }
    if let Some(message) = provider_message {
        summary.push_str(&format!(
            "：{}",
            message.chars().take(120).collect::<String>()
        ));
    }
    Some(build_failure(
        failed_stage.to_string(),
        failure_code,
        last_error.provider_code.clone(),
        &summary,
        provider_message
            .map(str::to_string)
            .or_else(|| last_error.operator_hint.clone()),
        retryable,
        extract_upstream_host(haystack),
        Some(provider_label.to_ascii_lowercase()),
        Some(suggestion.to_string()),
        select_relevant_log_line(job, error, &["Paddle", "MinerU"]),
        first_error_excerpt(error, haystack),
        raw_diagnostic,
    ))
}

#[cfg(test)]
mod tests {
    use super::classify_job_failure;
    use crate::models::domain::{JobSnapshot, JobStatusKind};
    use crate::models::request::CreateJobInput;
    use crate::models::{JobArtifacts, OcrProviderDiagnostics, OcrProviderErrorInfo};
    use crate::ocr_provider::{OcrErrorCategory, OcrProviderKind};

    fn failure_for_text(error: &str, stage: &str) -> crate::models::domain::JobFailureInfo {
        let mut job = JobSnapshot::new(
            "job-classification".to_string(),
            CreateJobInput::default(),
            vec!["python".to_string()],
        );
        job.status = JobStatusKind::Failed;
        job.error = Some(error.to_string());
        job.stage = Some(stage.to_string());
        classify_job_failure(&job).expect("classified failure")
    }

    fn failure_for_ocr_diagnostic(
        category: OcrErrorCategory,
        provider_code: Option<&str>,
        provider_message: &str,
    ) -> crate::models::domain::JobFailureInfo {
        let mut job = JobSnapshot::new(
            "job-ocr-diagnostic".to_string(),
            CreateJobInput::default(),
            vec!["python".to_string()],
        );
        job.status = JobStatusKind::Failed;
        job.stage = Some("ocr_processing".to_string());
        job.error = Some("Paddle OCR task failed".to_string());
        let mut diagnostic = OcrProviderDiagnostics::new(OcrProviderKind::Paddle);
        diagnostic.last_error = Some(OcrProviderErrorInfo {
            category,
            provider_code: provider_code.map(str::to_string),
            provider_message: Some(provider_message.to_string()),
            ..OcrProviderErrorInfo::default()
        });
        job.artifacts = Some(JobArtifacts {
            ocr_provider_diagnostics: Some(diagnostic),
            ..JobArtifacts::default()
        });
        classify_job_failure(&job).expect("classified OCR diagnostic")
    }

    #[test]
    fn maps_ocr_file_rejection_and_provider_task_failure() {
        let rejected = failure_for_ocr_diagnostic(
            OcrErrorCategory::FileTooLarge,
            Some("10004"),
            "file exceeds provider limit",
        );
        assert_eq!(rejected.failure_code.as_deref(), Some("ocr_file_rejected"));
        assert_eq!(rejected.provider_code.as_deref(), Some("10004"));
        assert!(!rejected.retryable);

        let failed = failure_for_ocr_diagnostic(
            OcrErrorCategory::ParseFailed,
            Some("11003"),
            "provider parser failed",
        );
        assert_eq!(failed.failure_code.as_deref(), Some("ocr_provider_failed"));
        assert_eq!(failed.provider_code.as_deref(), Some("11003"));
        assert!(failed.retryable);
    }

    #[test]
    fn classifies_environment_fallback_failures_explicitly() {
        assert_eq!(
            failure_for_text("MemoryError: out of memory", "translation").category,
            "out_of_memory"
        );
        assert_eq!(
            failure_for_text("OSError: [WinError 206] filename too long", "rendering").category,
            "path_too_long"
        );
    }

    #[test]
    fn tls_and_connection_refused_are_not_rate_limits() {
        assert_eq!(
            failure_for_text(
                "requests.exceptions.SSLError: certificate verify failed",
                "translation"
            )
            .category,
            "tls_error"
        );
        assert_eq!(
            failure_for_text("ConnectionRefusedError: connection refused", "translation").category,
            "connection_refused"
        );
        let ordinary_rate_limit = failure_for_text("HTTP 429 Too Many Requests", "translation");
        assert_eq!(ordinary_rate_limit.category, "rate_limited");
        assert!(ordinary_rate_limit.retryable);
        assert_ne!(
            failure_for_text("tls_file_name parse failed", "translation").category,
            "tls_error"
        );
    }

    #[test]
    fn only_standalone_paddle_12001_gets_the_paddle_code() {
        let quota = failure_for_text("HTTP 429 insufficient_quota", "translation");
        assert_eq!(
            quota.failure_code.as_deref(),
            Some("upstream_quota_exhausted")
        );
        assert_eq!(quota.provider_code, None);

        let timestamp = failure_for_text("job-2026120012 failed", "ocr_processing");
        assert_ne!(
            timestamp.failure_code.as_deref(),
            Some("upstream_quota_exhausted")
        );
        let paddle = failure_for_text(
            "Paddle errorCode=12001 daily quota exhausted",
            "ocr_processing",
        );
        assert_eq!(
            paddle.failure_code.as_deref(),
            Some("upstream_quota_exhausted")
        );
        assert_eq!(paddle.provider_code.as_deref(), Some("12001"));
    }

    #[test]
    fn model_and_region_business_rejections_are_non_retryable() {
        for (message, expected) in [
            ("HTTP 429 model_not_found", "upstream_model_unavailable"),
            ("invalid_model", "upstream_model_unavailable"),
            (
                "unsupported_country_region_territory",
                "upstream_region_unsupported",
            ),
            (
                "country, region, or territory not supported",
                "upstream_region_unsupported",
            ),
        ] {
            let failure = failure_for_text(message, "translation");
            assert_eq!(failure.failure_code.as_deref(), Some(expected), "{message}");
            assert!(!failure.retryable, "{message}");
        }
    }

    #[test]
    fn classify_job_failure_maps_placeholder_instability() {
        let mut job = JobSnapshot::new(
            "job-failure".to_string(),
            CreateJobInput::default(),
            vec!["python".to_string()],
        );
        job.status = JobStatusKind::Failed;
        job.error = Some("PlaceholderInventoryError: placeholder inventory mismatch".to_string());
        job.stage = Some("translation".to_string());
        job.stage_detail = Some("正在翻译".to_string());

        let failure = classify_job_failure(&job).expect("failure");
        assert_eq!(failure.category, "placeholder_unstable");
        assert_eq!(failure.stage, "translation");
    }

    #[test]
    fn classify_job_failure_does_not_treat_render_mode_log_as_render_failure() {
        let mut job = JobSnapshot::new(
            "job-failure".to_string(),
            CreateJobInput::default(),
            vec!["python".to_string()],
        );
        job.status = JobStatusKind::Failed;
        job.error = Some("PlaceholderInventoryError: placeholder inventory mismatch".to_string());
        job.stage = Some("translation".to_string());
        job.stage_detail = Some("正在翻译".to_string());
        job.log_tail = vec![
            "auto render mode selected: overlay (removable_items=18, checked_items=18, removable_ratio=1.00)"
                .to_string(),
        ];

        let failure = classify_job_failure(&job).expect("failure");
        assert_eq!(failure.category, "placeholder_unstable");
        assert_eq!(failure.stage, "translation");
    }

    #[test]
    fn classify_job_failure_maps_typst_compile_error_to_render_stage() {
        let mut job = JobSnapshot::new(
            "job-failure".to_string(),
            CreateJobInput::default(),
            vec!["python".to_string()],
        );
        job.status = JobStatusKind::Failed;
        job.error = Some("typst compile failed: font not found".to_string());
        job.stage = Some("translation".to_string());
        job.stage_detail = Some("正在翻译".to_string());

        let failure = classify_job_failure(&job).expect("failure");
        assert_eq!(failure.category, "render_failed");
        assert_eq!(failure.stage, "render");
    }

    #[test]
    fn classify_job_failure_maps_typst_package_download_failure() {
        let mut job = JobSnapshot::new(
            "job-failure".to_string(),
            CreateJobInput::default(),
            vec!["python".to_string()],
        );
        job.status = JobStatusKind::Failed;
        job.error = Some(
            "RuntimeError: downloading @preview/cmarker:0.1.8\nerror: failed to download package (https://packages.typst.org/preview/cmarker-0.1.8.tar.gz: Connection Failed)"
                .to_string(),
        );
        job.stage = Some("rendering".to_string());
        job.stage_detail = Some("正在准备渲染".to_string());

        let failure = classify_job_failure(&job).expect("failure");
        assert_eq!(failure.category, "typst_dependency_download_failed");
        assert_eq!(failure.stage, "render");
        assert_eq!(failure.upstream_host.as_deref(), Some("packages.typst.org"));
    }

    #[test]
    fn classify_job_failure_prefers_structured_python_failure() {
        let mut job = crate::models::JobSnapshot::new(
            "job-failure".to_string(),
            CreateJobInput::default(),
            vec!["python".to_string()],
        );
        job.status = crate::models::JobStatusKind::Failed;
        job.stage = Some("failed".to_string());
        job.error = Some(
            "Traceback (most recent call last):\nRuntimeError: boom\nstructured failure json: {\"stage\":\"normalization\",\"error_type\":\"document_schema_validation_failed\",\"summary\":\"标准化文档校验失败\",\"detail\":\"normalized document schema validation failed\",\"retryable\":false,\"upstream_host\":\"\",\"provider\":\"ocr\",\"raw_exception_type\":\"RuntimeError\",\"raw_exception_message\":\"normalized document schema validation failed\",\"traceback\":\"Traceback (most recent call last):\\nRuntimeError: boom\"}\n"
                .to_string(),
        );

        let failure = classify_job_failure(&job).expect("failure");
        assert_eq!(failure.category, "document_schema_validation_failed");
        assert_eq!(failure.stage, "normalization");
        assert_eq!(failure.failed_stage.as_deref(), Some("normalization"));
        assert_eq!(
            failure.failure_code.as_deref(),
            Some("document_schema_validation_failed")
        );
        assert_eq!(failure.failure_category.as_deref(), Some("normalization"));
        assert_eq!(
            failure
                .raw_diagnostic
                .as_ref()
                .and_then(|item| item.structured_error_type.as_deref()),
            Some("document_schema_validation_failed")
        );
    }

    #[test]
    fn classify_job_failure_accepts_new_structured_failure_protocol() {
        let mut job = crate::models::JobSnapshot::new(
            "job-failure-new-structured".to_string(),
            CreateJobInput::default(),
            vec!["python".to_string()],
        );
        job.status = crate::models::JobStatusKind::Failed;
        job.stage = Some("failed".to_string());
        job.error = Some(
            "Traceback (most recent call last):\nRuntimeError: boom\nstructured failure json: {\"failed_stage\":\"ocr_processing\",\"failure_code\":\"auth_failed\",\"failure_category\":\"auth\",\"summary\":\"鉴权失败\",\"root_cause\":\"MinerU token expired\",\"retryable\":false,\"upstream_host\":\"mineru.net\",\"provider\":\"mineru\",\"provider_stage\":\"mineru_processing\",\"provider_code\":\"A0211\",\"suggestion\":\"更新 Token\",\"raw_excerpt\":\"token expired\",\"raw_exception_type\":\"RuntimeError\",\"raw_exception_message\":\"token expired\",\"traceback\":\"Traceback (most recent call last):\\nRuntimeError: boom\"}\n"
                .to_string(),
        );

        let failure = classify_job_failure(&job).expect("failure");
        assert_eq!(failure.stage, "ocr_processing");
        assert_eq!(failure.category, "auth_failed");
        assert_eq!(failure.code.as_deref(), Some("A0211"));
        assert_eq!(failure.failed_stage.as_deref(), Some("ocr_processing"));
        assert_eq!(failure.failure_code.as_deref(), Some("auth_failed"));
        assert_eq!(failure.failure_category.as_deref(), Some("auth"));
        assert_eq!(failure.provider_stage.as_deref(), Some("mineru_processing"));
        assert_eq!(failure.provider_code.as_deref(), Some("A0211"));
        assert_eq!(failure.raw_excerpt.as_deref(), Some("token expired"));
        assert_eq!(failure.raw_error_excerpt.as_deref(), Some("token expired"));
        assert_eq!(failure.suggestion.as_deref(), Some("更新 Token"));
    }

    #[test]
    fn classify_job_failure_maps_missing_source_pdf() {
        let mut job = crate::models::JobSnapshot::new(
            "job-missing-source-pdf".to_string(),
            CreateJobInput::default(),
            vec!["python".to_string()],
        );
        job.status = crate::models::JobStatusKind::Failed;
        job.stage = Some("failed".to_string());
        job.error =
            Some("RuntimeError: source pdf not found: /tmp/jobs/job/source/input.pdf".to_string());

        let failure = classify_job_failure(&job).expect("failure");
        assert_eq!(failure.category, "source_pdf_missing");
        assert_eq!(failure.stage, "normalization");
        assert_eq!(failure.summary, "源 PDF 缺失");
        assert!(!failure.retryable);
    }

    #[test]
    fn classify_job_failure_accepts_dual_key_structured_failure_protocol() {
        // 真实 worker 负载：stage/failed_stage、error_type/failure_code 双写。
        // serde 的 alias 对同字段重复键报 duplicate field，曾导致结构化失败静默
        // 退化为 process_exit_failed（2026-09-15 deepseek 模型名 400 案例）。
        let mut job = crate::models::JobSnapshot::new(
            "job-dual-key-structured".to_string(),
            CreateJobInput::default(),
            vec!["python".to_string()],
        );
        job.status = crate::models::JobStatusKind::Failed;
        job.stage = Some("failed".to_string());
        job.error = Some(
            "Traceback (most recent call last):\nrequests.exceptions.HTTPError: 400 Client Error: Bad Request for url: https://api.deepseek.com/v1/chat/completions\nstructured failure json: {\"failed_stage\":\"translation\",\"failure_code\":\"upstream_bad_request\",\"failure_category\":\"input\",\"provider_stage\":\"\",\"provider_code\":\"\",\"suggestion\":\"检查请求参数、输入文件和上游接口约束，修正后再重试。\",\"raw_excerpt\":\"HTTPError: 400 Client Error\",\"stage\":\"translation\",\"error_type\":\"upstream_bad_request\",\"summary\":\"上游服务拒绝请求（400）\",\"detail\":\"The supported API model names are deepseek-flash, deepseek-v4-pro, but you passed deepseek-v4.1-flash.\",\"retryable\":false,\"upstream_host\":\"api.deepseek.com\",\"provider\":\"translation\",\"raw_exception_type\":\"HTTPError\",\"raw_exception_message\":\"HTTPError: 400 Client Error\",\"traceback\":\"Traceback (most recent call last):\"}\n"
                .to_string(),
        );
        job.result = Some(crate::models::ProcessResult {
            success: false,
            return_code: 1,
            duration_seconds: 1.0,
            command: vec!["python".to_string()],
            cwd: "/tmp".to_string(),
            stdout: "".to_string(),
            stderr: "HTTPError: 400 Client Error".to_string(),
        });

        let failure = classify_job_failure(&job).expect("failure");
        assert_eq!(failure.category, "upstream_bad_request");
        assert_eq!(failure.stage, "translation");
        assert!(!failure.retryable);
        assert_eq!(failure.summary, "上游服务拒绝请求（400）");
        assert_eq!(failure.failed_stage.as_deref(), Some("translation"));
        assert_eq!(failure.failure_code.as_deref(), Some("upstream_bad_request"));
        assert_eq!(failure.failure_category.as_deref(), Some("input"));
        assert_eq!(failure.upstream_host.as_deref(), Some("api.deepseek.com"));
        assert_eq!(
            failure.suggestion.as_deref(),
            Some("检查请求参数、输入文件和上游接口约束，修正后再重试。")
        );
        assert_eq!(
            failure
                .raw_diagnostic
                .as_ref()
                .and_then(|item| item.structured_error_type.as_deref()),
            Some("upstream_bad_request")
        );
    }

    #[test]
    fn classify_job_failure_maps_translation_unresolved_items() {
        let mut job = JobSnapshot::new(
            "job-unresolved-items".to_string(),
            CreateJobInput::default(),
            vec!["python".to_string()],
        );
        job.status = JobStatusKind::Failed;
        job.stage = Some("failed".to_string());
        let payload = serde_json::json!({
            "failed_stage": "translation",
            "failure_code": "translation_unresolved_items",
            "failure_category": "translation",
            "summary": "翻译未完成：6 个片段未解决",
            "detail": "StreamFrameDecodeError: invalid chunk header at frame 3",
            "retryable": true,
            "suggestion": "可只重试失败片段，或关闭流式/降低并发后重跑",
            "raw_excerpt": "StreamFrameDecodeError: invalid chunk header at frame 3",
            "unresolved_count": 6,
            "unresolved_items": [
                {"item_id": "p001-b001", "page": 1, "reason": "stream_decode_failed"}
            ],
            "raw_exception_type": "TranslationUnresolvedItemsError",
            "raw_exception_message": "翻译未完成：6 个片段未解决",
            "traceback": "Traceback (most recent call last):"
        });
        job.error = Some(format!(
            "Traceback (most recent call last):\nTranslationUnresolvedItemsError: 翻译未完成：6 个片段未解决\nstructured failure json: {payload}\n"
        ));

        let failure = classify_job_failure(&job).expect("failure");
        assert_eq!(
            failure.failure_code.as_deref(),
            Some("translation_unresolved_items")
        );
        assert_eq!(failure.failure_category.as_deref(), Some("translation"));
        assert_eq!(failure.stage, "translation");
        assert_eq!(failure.failed_stage.as_deref(), Some("translation"));
        assert_eq!(failure.summary, "翻译未完成：6 个片段未解决");
        assert!(failure.retryable);
        assert_eq!(
            failure.root_cause.as_deref(),
            Some("StreamFrameDecodeError: invalid chunk header at frame 3")
        );
        assert_eq!(
            failure.suggestion.as_deref(),
            Some("可只重试失败片段，或关闭流式/降低并发后重跑")
        );
        assert_eq!(
            failure
                .raw_diagnostic
                .as_ref()
                .and_then(|item| item.structured_error_type.as_deref()),
            Some("translation_unresolved_items")
        );
    }

    #[test]
    fn classify_job_failure_maps_legacy_export_gate_message() {
        let failure = failure_for_text(
            "RuntimeError: translation export gate blocked: unresolved_translation_count=6 preview=p1:p001-b001:stream_decode_failed",
            "translation",
        );
        assert_eq!(
            failure.failure_code.as_deref(),
            Some("translation_unresolved_items")
        );
        assert_eq!(failure.summary, "翻译未完成：6 个片段未解决");
        assert!(failure.retryable);
        assert_eq!(
            failure.suggestion.as_deref(),
            Some("可只重试失败片段，或关闭流式/降低并发后重跑")
        );
    }

    #[test]
    fn classify_job_failure_maps_unknown_process_exit() {
        let mut job = crate::models::JobSnapshot::new(
            "job-process-exit".to_string(),
            CreateJobInput::default(),
            vec!["python".to_string()],
        );
        job.status = crate::models::JobStatusKind::Failed;
        job.stage = Some("failed".to_string());
        job.stage_detail = Some("Python worker 执行失败".to_string());
        job.error = Some("plain worker failure".to_string());
        job.result = Some(crate::models::ProcessResult {
            success: false,
            return_code: 17,
            duration_seconds: 0.5,
            command: vec!["python".to_string()],
            cwd: "/tmp".to_string(),
            stdout: "".to_string(),
            stderr: "CustomWorkerError: bad state".to_string(),
        });

        let failure = classify_job_failure(&job).expect("failure");
        assert_eq!(failure.category, "process_exit_failed");
        assert_eq!(failure.failure_code.as_deref(), Some("process_exit_failed"));
        assert_eq!(failure.failure_category.as_deref(), Some("internal"));
        assert_eq!(failure.provider_code.as_deref(), Some("exit_code_17"));
        assert_eq!(
            failure
                .raw_diagnostic
                .as_ref()
                .and_then(|item| item.raw_exception_type.as_deref()),
            Some("CustomWorkerError")
        );
    }
}
