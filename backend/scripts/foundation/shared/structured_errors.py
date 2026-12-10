from __future__ import annotations

import json
import re
import sys
import traceback
from dataclasses import asdict
from dataclasses import dataclass
from dataclasses import field
from typing import Any


STRUCTURED_FAILURE_LABEL = "structured failure json"
TRANSLATION_UNRESOLVED_ITEMS_CODE = "translation_unresolved_items"
TRANSLATION_UNRESOLVED_ITEMS_SUGGESTION = (
    "可只重试失败片段，或关闭流式/降低并发后重跑"
)

_SECRET_ASSIGNMENT_PATTERN = re.compile(
    r"(?i)\b(authorization|api[_-]?key|access[_-]?token|token|secret|password)\b"
    r"(\s*[:=]\s*)"
    r"(?:bearer\s+)?[^\s,;]+"
)
_BEARER_PATTERN = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+")
_SK_KEY_PATTERN = re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b")


def sanitize_failure_text(text: object, *, limit: int = 280) -> str:
    """Compact and redact credential-looking values from a failure excerpt."""
    compact = " ".join(str(text or "").split()).strip()
    if not compact:
        return ""
    compact = _SECRET_ASSIGNMENT_PATTERN.sub(r"\1\2<redacted>", compact)
    compact = _BEARER_PATTERN.sub("Bearer <redacted>", compact)
    compact = _SK_KEY_PATTERN.sub("sk-<redacted>", compact)
    if len(compact) <= limit:
        return compact
    return compact[: limit - 1].rstrip() + "…"


class TranslationUnresolvedItemsError(RuntimeError):
    """Raised when the export gate still has untranslated items after retries.

    The exception keeps structured context (`items`, `unresolved_count`,
    `root_cause`) so the Rust classifier can surface a dedicated failure code
    instead of the generic `python_unhandled_exception`.
    """

    failure_code = TRANSLATION_UNRESOLVED_ITEMS_CODE

    def __init__(self, items: list[dict[str, Any]], *, root_cause: str = "") -> None:
        normalized_items: list[dict[str, Any]] = []
        raw_excerpts: list[str] = []
        for raw_item in items or []:
            if not isinstance(raw_item, dict):
                continue
            entry = dict(raw_item)
            excerpt = str(entry.pop("raw_excerpt", "") or "").strip()
            if excerpt:
                raw_excerpts.append(excerpt)
            page_value = entry.get("page")
            if page_value is None:
                try:
                    page_value = int(entry.get("page_idx", 0) or 0) + 1
                except (TypeError, ValueError):
                    page_value = 0
            try:
                page = int(page_value)
            except (TypeError, ValueError):
                page = 0
            normalized_items.append(
                {
                    "item_id": str(entry.get("item_id", "") or ""),
                    "page": page,
                    "reason": str(entry.get("reason", "") or "untranslated"),
                }
            )
        self.items = normalized_items
        self.unresolved_count = len(normalized_items)
        self.root_cause = sanitize_failure_text(root_cause or (raw_excerpts[0] if raw_excerpts else ""))
        super().__init__(f"翻译未完成：{self.unresolved_count} 个片段未解决")


@dataclass
class StructuredFailure:
    failed_stage: str
    failure_code: str
    failure_category: str
    provider_stage: str
    provider_code: str
    suggestion: str
    raw_excerpt: str
    stage: str
    error_type: str
    summary: str
    detail: str
    retryable: bool
    upstream_host: str
    provider: str
    raw_exception_type: str
    raw_exception_message: str
    traceback: str
    unresolved_count: int = 0
    unresolved_items: list[dict[str, Any]] = field(default_factory=list)

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, separators=(",", ":"))


def _extract_upstream_host(text: str) -> str:
    for marker in ("host='", 'host="', "https://", "http://"):
        start = text.find(marker)
        if start == -1:
            continue
        rest = text[start + len(marker) :]
        host_chars: list[str] = []
        for char in rest:
            if char.isalnum() or char in ".-":
                host_chars.append(char)
                continue
            break
        host = "".join(host_chars).strip()
        if host:
            return host
    return ""


def infer_failure_stage(*, default_stage: str, trace_text: str, detail: str) -> str:
    combined = f"{trace_text}\n{detail}".lower()
    if any(
        token in combined
        for token in (
            "services.translation",
            "translate_only_pipeline",
            "translate_from_ocr",
            "direct_typst.py",
            "deepseek",
            "placeholderinventoryerror",
            "unexpectedplaceholdererror",
            "translationprotocolerror",
            "protocol/json shell",
        )
    ):
        return "translation"
    if any(token in combined for token in ("render_stage.py", "services.rendering", "typst compile", "typst error", "render failed", "failed to render")):
        return "render"
    if "normaliz" in combined or "document_schema" in combined:
        return "normalization"
    return default_stage


def _http_status_code(exc: BaseException, text: str) -> int | None:
    response = getattr(exc, "response", None)
    status_code = getattr(response, "status_code", None)
    if isinstance(status_code, int):
        return status_code
    match = re.search(r"\b([45]\d{2})\s+Client Error\b", text)
    if match:
        return int(match.group(1))
    return None


def _extract_provider_code(text: str) -> str:
    patterns = (
        r"\bcode\s*[=:]\s*([A-Z]\d{3,}|[A-Z]{1,10}-\d{2,}|\d{3,})\b",
        r"\berror[_\s-]*code\s*[=:]\s*([A-Z]\d{3,}|[A-Z]{1,10}-\d{2,}|\d{3,})\b",
        r"\blogId\s*[=:]\s*([A-Za-z0-9_-]{6,})\b",
    )
    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            return match.group(1).strip()
    return ""


def _extract_provider_stage(text: str) -> str:
    known_stages = (
        "mineru_upload",
        "mineru_processing",
        "paddle_processing",
        "paddle_running",
        "paddle_submit",
    )
    lowered = text.lower()
    for stage in known_stages:
        if stage in lowered:
            return stage
    return ""


def _failure_category_for(*, failure_code: str, failed_stage: str) -> str:
    if failure_code == "upstream_quota_exhausted":
        return "billing"
    if failure_code in {"auth_failed"}:
        return "auth"
    if failure_code in {"upstream_model_unavailable", "upstream_region_unsupported"}:
        return "provider"
    if failure_code in {"dns_resolution_failed"}:
        return "network"
    if failure_code in {"upstream_timeout"}:
        return "timeout"
    if failure_code in {"upstream_rate_limited"}:
        return "rate_limit"
    if failure_code in {
        "upstream_bad_request",
        "source_pdf_missing",
        "source_pdf_open_failed",
    }:
        return "input"
    if failed_stage == "normalization" or failure_code in {
        "json_decode_failed",
        "document_schema_validation_failed",
    }:
        return "normalization"
    if failed_stage == "render" or failure_code in {
        "typst_dependency_download_failed",
        "render_failed",
    }:
        return "render"
    if failed_stage == "translation" or failure_code in {
        "placeholder_unstable",
        "translation_protocol_shell",
        TRANSLATION_UNRESOLVED_ITEMS_CODE,
    }:
        return "translation"
    return "internal"


def _suggestion_for(*, failure_code: str, failure_category: str, provider: str) -> str:
    provider_label = provider.strip() or "上游服务"
    suggestions = {
        "auth_failed": f"检查 {provider_label} 凭据、模型 API Key 或相关访问令牌是否有效。",
        "upstream_quota_exhausted": f"检查 {provider_label} 账户余额、消费上限或可用额度。",
        "upstream_model_unavailable": "检查模型名称、上游模型列表和当前账户的模型权限。",
        "upstream_region_unsupported": "该服务目前不支持此国家或地区，检查服务区域或账户访问范围。",
        "dns_resolution_failed": "检查当前机器的 DNS / 网络连通性，确认目标域名可解析后再重试。",
        "upstream_timeout": "检查网络质量、上游服务负载或适当增大超时后再重试。",
        "upstream_rate_limited": f"{provider_label} 当前限流，请稍后重试或降低并发。",
        "upstream_bad_request": "检查请求参数、输入文件和上游接口约束，修正后再重试。",
        "placeholder_unstable": "检查公式占位符保护链和当前批次输入，必要时缩小批次或切换保守模式。",
        "translation_protocol_shell": "检查翻译提示词与模型返回；该错误通常表示模型输出了 JSON/协议外壳而不是纯译文。",
        TRANSLATION_UNRESOLVED_ITEMS_CODE: TRANSLATION_UNRESOLVED_ITEMS_SUGGESTION,
        "typst_dependency_download_failed": "检查 Typst 依赖源网络连通性，必要时预热依赖或重试。",
        "render_failed": "检查渲染输入、字体和 Typst 编译日志，修正渲染问题后重试。",
        "json_decode_failed": "检查 OCR 原始结果是否完整有效，必要时重新拉取或重新生成。",
        "document_schema_validation_failed": "检查标准化输出是否满足 document.v1 契约，再重新执行后续阶段。",
        "source_pdf_missing": "检查任务工作目录和源 PDF 路径，确认文件存在且可访问。",
        "source_pdf_open_failed": "检查源 PDF 是否损坏或不可读，替换输入文件后重试。",
    }
    if failure_code in suggestions:
        return suggestions[failure_code]
    category_suggestions = {
        "auth": f"检查 {provider_label} 鉴权配置和权限范围。",
        "network": "检查网络、代理和 DNS 配置后再重试。",
        "timeout": "检查上游服务响应时间或增大超时后再试。",
        "rate_limit": "降低并发、等待限流窗口恢复后再重试。",
        "input": "检查输入内容、文件路径和请求参数。",
        "normalization": "检查 OCR 输出和标准化输入契约。",
        "translation": "检查翻译阶段输入、批次划分和模型返回。",
        "render": "检查渲染输入、字体和编译环境。",
        "provider": f"检查 {provider_label} 返回的错误码与原始响应。",
        "internal": "查看 traceback 与任务日志，定位未分类的内部异常。",
    }
    return category_suggestions.get(failure_category, "查看 traceback 与任务日志，定位失败根因。")


def _build_raw_excerpt(detail: str, raw_traceback: str) -> str:
    text = detail.strip()
    if not text:
        lines = [line.strip() for line in raw_traceback.splitlines() if line.strip()]
        text = lines[-1] if lines else ""
    compact = re.sub(r"\s+", " ", text).strip()
    if len(compact) <= 280:
        return compact
    return compact[:277].rstrip() + "..."


def _classify_unresolved_items_failure(
    exc: TranslationUnresolvedItemsError,
    *,
    raw_traceback: str,
    provider: str,
) -> StructuredFailure:
    root_cause = sanitize_failure_text(exc.root_cause)
    summary = f"翻译未完成：{exc.unresolved_count} 个片段未解决"
    detail = root_cause or summary
    failure_category = "translation"
    return StructuredFailure(
        failed_stage="translation",
        failure_code=exc.failure_code,
        failure_category=failure_category,
        provider_stage="",
        provider_code="",
        suggestion=_suggestion_for(
            failure_code=exc.failure_code,
            failure_category=failure_category,
            provider=provider,
        ),
        raw_excerpt=_build_raw_excerpt(detail, raw_traceback),
        stage="translation",
        error_type=exc.failure_code,
        summary=summary,
        detail=detail,
        retryable=True,
        upstream_host=_extract_upstream_host(detail),
        provider=provider.strip() or "translation",
        raw_exception_type=type(exc).__name__,
        raw_exception_message=str(exc).strip(),
        traceback=raw_traceback.strip(),
        unresolved_count=exc.unresolved_count,
        unresolved_items=list(exc.items),
    )


def classify_exception(exc: BaseException, *, default_stage: str, provider: str = "") -> StructuredFailure:
    raw_traceback = traceback.format_exc()
    exc_type = type(exc).__name__
    message = str(exc).strip()
    detail = message or exc_type
    if isinstance(exc, TranslationUnresolvedItemsError):
        return _classify_unresolved_items_failure(
            exc,
            raw_traceback=raw_traceback,
            provider=provider,
        )
    lowered = f"{exc_type}\n{detail}\n{raw_traceback}".lower()
    stage = infer_failure_stage(default_stage=default_stage, trace_text=raw_traceback, detail=detail)
    upstream_host = _extract_upstream_host(f"{detail}\n{raw_traceback}")
    http_status_code = _http_status_code(exc, f"{detail}\n{raw_traceback}")
    provider_code = _extract_provider_code(f"{detail}\n{raw_traceback}")
    provider_stage = _extract_provider_stage(f"{detail}\n{raw_traceback}")
    paddle_quota_code = "paddle" in provider.strip().lower() and provider_code == "12001"

    error_type = "python_unhandled_exception"
    summary = "任务失败，但暂未识别出明确根因"
    retryable = True

    if any(token in lowered for token in ("model_not_found", "model_not_exist", "invalid_model")) or ("model" in lowered and "does not exist" in lowered):
        error_type = "upstream_model_unavailable"
        summary = "上游模型不存在或不可用"
        retryable = False
    elif any(token in lowered for token in ("unsupported_country_region_territory", "region_not_supported", "country, region, or territory not supported")):
        error_type = "upstream_region_unsupported"
        summary = "上游服务不支持当前国家或地区"
        retryable = False
    elif any(token in lowered for token in ("failed to resolve", "temporary failure in name resolution", "nameresolutionerror", "socket.gaierror")):
        error_type = "dns_resolution_failed"
        summary = "外部服务域名解析失败"
    elif any(token in lowered for token in ("readtimeout", "connecttimeout", "timed out")):
        error_type = "upstream_timeout"
        summary = "外部服务请求超时"
    elif stage == "render" and any(token in lowered for token in ("filenotfounderror", "no such file or directory")):
        error_type = "render_failed"
        summary = "排版或编译阶段失败"
        retryable = True
    elif http_status_code == 402 or paddle_quota_code or any(token in lowered for token in ("insufficient_quota", "credit_balance_exhausted", "arrearage", "prepaidbilloverdue", "postpaidbilloverdue", "budgetlimitexceeded", "quota exhausted", "账户欠费", "额度已用完")):
        error_type = "upstream_quota_exhausted"
        summary = "上游账户余额或额度不足"
        retryable = False
        if default_stage in {"translation", "translate", "translation_prepare"} or "chat/completions" in lowered:
            stage = "translation"
    elif http_status_code == 429 or any(token in lowered for token in ("rate limited", "rate limit", "too many requests", "retry-after")):
        error_type = "upstream_rate_limited"
        summary = "外部服务请求被限流"
    elif http_status_code in {401, 403} or any(
        token in lowered
        for token in (
            "unauthorized",
            "forbidden",
            "invalid api key",
            "token expired",
            "missing api key",
            "missing or invalid x-api-key",
        )
    ):
        error_type = "auth_failed"
        summary = "鉴权失败"
        retryable = False
    elif http_status_code == 400:
        error_type = "upstream_bad_request"
        summary = "上游服务拒绝请求（400）"
        retryable = False
    elif any(
        token in lowered
        for token in (
            "placeholderinventoryerror",
            "unexpectedplaceholdererror",
            "placeholder inventory mismatch",
            "placeholder instability",
        )
    ):
        error_type = "placeholder_unstable"
        summary = "公式占位符校验失败"
    elif any(token in lowered for token in ("translationprotocolerror", "protocol/json shell")):
        error_type = "translation_protocol_shell"
        summary = "翻译模型返回了协议或 JSON 外壳"
        stage = "translation"
    elif any(token in lowered for token in ("failed to download package", "packages.typst.org", "downloading @preview/")):
        error_type = "typst_dependency_download_failed"
        summary = "Typst 渲染依赖下载失败"
    elif any(
        token in lowered
        for token in (
            "typst runtime failed to start",
            "winerror 193",
            "winerror 5",
        )
    ):
        error_type = "typst_runtime_failed"
        summary = "Typst 运行时启动失败"
        retryable = False
        stage = "render"
    elif any(token in lowered for token in ("typst compile", "typst error", "render failed", "failed to render", "font not found", "missing bundled font")):
        error_type = "render_failed"
        summary = "排版或编译阶段失败"
        retryable = False
        stage = "render"
    elif any(token in lowered for token in ("jsondecodeerror", "expecting value", "extra data", "invalid control character")):
        error_type = "json_decode_failed"
        summary = "OCR 结果 JSON 解析失败"
        stage = "normalization"
        retryable = False
    elif any(token in lowered for token in ("validationerror", "normalized document schema validation failed")):
        error_type = "document_schema_validation_failed"
        summary = "标准化文档校验失败"
        stage = "normalization"
        retryable = False
    elif "source pdf not found" in lowered:
        error_type = "source_pdf_missing"
        summary = "源 PDF 缺失"
        stage = "normalization"
        retryable = False
    elif any(token in lowered for token in ("fitz.fitzerror", "pymupdf", "cannot open broken document", "file data error")):
        error_type = "source_pdf_open_failed"
        summary = "源 PDF 打开失败"
        stage = "normalization"
        retryable = False

    failure_category = _failure_category_for(failure_code=error_type, failed_stage=stage)
    if provider.strip() and failure_category == "internal" and provider.strip() != "translation":
        failure_category = "provider"
    suggestion = _suggestion_for(
        failure_code=error_type,
        failure_category=failure_category,
        provider=provider,
    )
    raw_excerpt = _build_raw_excerpt(detail, raw_traceback)

    return StructuredFailure(
        failed_stage=stage,
        failure_code=error_type,
        failure_category=failure_category,
        provider_stage=provider_stage,
        provider_code=provider_code,
        suggestion=suggestion,
        raw_excerpt=raw_excerpt,
        stage=stage,
        error_type=error_type,
        summary=summary,
        detail=detail,
        retryable=retryable,
        upstream_host=upstream_host,
        provider=provider.strip(),
        raw_exception_type=exc_type,
        raw_exception_message=message,
        traceback=raw_traceback.strip(),
    )


def emit_structured_failure(exc: BaseException, *, default_stage: str, provider: str = "") -> None:
    failure = classify_exception(exc, default_stage=default_stage, provider=provider)
    traceback_text = failure.traceback.strip()
    if traceback_text:
        print(traceback_text, file=sys.stderr, flush=True)
    print(f"{STRUCTURED_FAILURE_LABEL}: {failure.to_json()}", file=sys.stderr, flush=True)


def run_with_structured_failure(main_fn: Any, *, default_stage: str, provider: str = "") -> None:
    try:
        main_fn()
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001
        emit_structured_failure(exc, default_stage=default_stage, provider=provider)
        raise SystemExit(1) from None
