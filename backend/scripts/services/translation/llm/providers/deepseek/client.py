from __future__ import annotations
from contextlib import contextmanager
from dataclasses import dataclass, field
import json
import os
import re
import socket
import threading
import time
from typing import Any
from typing import Iterator

import requests

from foundation.shared.local_env import get_secret
from services.translation.artifacts import get_active_translation_run_diagnostics
from services.translation.artifacts import infer_stage_from_request_label
from services.translation.llm.shared import upstream_resilience as _resilience
from services.translation.llm.shared.stream_errors import PREVIEW_CHARS
from services.translation.llm.shared.stream_errors import StreamFrameDecodeError
from services.translation.llm.providers.deepseek import transport
from services.translation.llm.shared.prompt_building import build_messages
from services.translation.llm.shared.prompt_building import build_single_item_fallback_messages
from services.translation.llm.shared.response_parsing import extract_json_text
from services.translation.llm.shared.response_parsing import extract_single_item_translation_text
from services.translation.llm.shared.response_parsing import unwrap_translation_shell
from services.pipeline_shared.upstream_wait import error_code_from_exception
from services.pipeline_shared.upstream_wait import upstream_wait_scope
from services.pipeline_shared.upstream_wait import vendor_for_base_url


DEFAULT_BASE_URL = "https://api.deepseek.com/v1"
DEFAULT_MODEL = "deepseek-flash"
DEFAULT_API_KEY_ENV = "DEEPSEEK_API_KEY"
DEFAULT_API_KEY_FILE = "deepseek.env"
STREAM_RESPONSES_ENV = "PDF_TRANSLATOR_DEEPSEEK_STREAM"
SSE_READER_ENV = "RETAIN_TRANSLATION_SSE_READER"
SSE_READER_RAW = "raw"
SSE_READER_LEGACY = "legacy"
SSE_MAX_BUFFER_BYTES = 8 * 1024 * 1024
STREAM_FRAME_RETRY_ATTEMPTS = 3
HTTP_RETRY_ATTEMPTS = transport.HTTP_RETRY_ATTEMPTS
DNS_RETRY_MIN_ATTEMPTS = transport.DNS_RETRY_MIN_ATTEMPTS
HTTP_RATE_LIMIT_WAIT_MAX_SECS = transport.HTTP_RATE_LIMIT_WAIT_MAX_SECS


@dataclass
class ActiveLlmConfig:
    url: str = ""
    temperature: float | None = None
    top_p: float | None = None
    timeout: int | None = None
    max_attempts: int | None = None
    reasoning_effort: str = ""
    extra_body: dict[str, Any] = field(default_factory=dict)


_ACTIVE_LLM_CONFIG_LOCK = threading.Lock()
_ACTIVE_LLM_CONFIG: ActiveLlmConfig | None = None
_JSON_SCHEMA_UNSUPPORTED_LOCK = threading.Lock()
_JSON_SCHEMA_UNSUPPORTED_KEYS: set[tuple[str, str]] = set()
_NO_TEMPERATURE_MODEL_RE = re.compile(r"^(?:o1|o3|o4|gpt-5)(?:$|[-\._])", re.IGNORECASE)
_OPENAI_O_SERIES_RE = re.compile(r"^(?:o1|o3|o4)(?:$|[-\._])", re.IGNORECASE)
_OPENAI_GPT5_RE = re.compile(r"^gpt-5(?:$|[-\._])", re.IGNORECASE)
_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>\s*", re.DOTALL | re.IGNORECASE)


def attempts_from_max_retries(max_retries: int | None) -> int | None:
    if max_retries is None:
        return None
    return max(1, int(max_retries) + 1)


def _short_model_name(model: str) -> str:
    normalized = (model or "").strip().lower()
    return normalized.rsplit("/", 1)[-1] if "/" in normalized else normalized


def _model_forbids_temperature(model: str) -> bool:
    return bool(_NO_TEMPERATURE_MODEL_RE.match(_short_model_name(model)))


def _apply_reasoning_effort(
    body: dict[str, Any],
    *,
    reasoning_effort: str,
    model: str,
    base_url: str,
) -> None:
    effort = str(reasoning_effort or "").strip().lower()
    if not effort or effort == "auto":
        return
    normalized_base = normalize_base_url(base_url).lower()
    short_model = _short_model_name(model)
    is_deepseek = "api.deepseek.com" in normalized_base or "deepseek" in short_model
    is_qwen = "dashscope" in normalized_base or short_model.startswith(("qwen", "qwq"))
    is_glm = "bigmodel.cn" in normalized_base or short_model.startswith("glm")
    is_openai_o_series = bool(_OPENAI_O_SERIES_RE.match(short_model))
    is_openai_gpt5 = bool(_OPENAI_GPT5_RE.match(short_model))
    is_openai_host = "api.openai.com" in normalized_base

    if effort in {"disabled", "off"}:
        if is_qwen:
            body.setdefault("enable_thinking", False)
        elif is_glm:
            body.setdefault("thinking", {"type": "disabled"})
        elif is_openai_gpt5 or (is_openai_host and not is_openai_o_series):
            body["reasoning_effort"] = "none"
        return
    if effort == "none":
        if is_qwen:
            body.setdefault("enable_thinking", False)
        elif is_glm:
            body.setdefault("thinking", {"type": "disabled"})
        elif is_deepseek or is_openai_o_series:
            return
        else:
            body["reasoning_effort"] = "none"
        return
    body["reasoning_effort"] = effort


def _resolve_effective_timeout(timeout: int, configured_timeout: int | None) -> int:
    resolved = max(1, int(timeout))
    if configured_timeout is None:
        return resolved
    configured = max(1, int(configured_timeout))
    if resolved == 120:
        return configured
    if configured == 120:
        return resolved
    scaled = int(round(resolved * (configured / 120.0)))
    return max(1, min(configured, scaled))


def strip_think_blocks(text: str) -> str:
    raw = str(text or "")
    if "<think" not in raw.lower() and "</think>" not in raw.lower():
        return raw
    stripped = _THINK_BLOCK_RE.sub("", raw)
    if "</think>" in stripped.lower():
        stripped = re.split(r"</think>\s*", stripped, maxsplit=1, flags=re.IGNORECASE)[-1]
    elif stripped.lstrip().lower().startswith("<think>"):
        stripped = ""
    return stripped.strip()


def _json_schema_capability_key(*, model: str, base_url: str) -> tuple[str, str]:
    return (normalize_base_url(base_url).lower(), (model or "").strip().lower())


def clear_json_schema_capability_cache() -> None:
    with _JSON_SCHEMA_UNSUPPORTED_LOCK:
        _JSON_SCHEMA_UNSUPPORTED_KEYS.clear()


def get_active_llm_config() -> ActiveLlmConfig | None:
    with _ACTIVE_LLM_CONFIG_LOCK:
        return _ACTIVE_LLM_CONFIG


def set_active_llm_config(config: ActiveLlmConfig | None) -> None:
    global _ACTIVE_LLM_CONFIG
    with _ACTIVE_LLM_CONFIG_LOCK:
        _ACTIVE_LLM_CONFIG = config


@contextmanager
def active_llm_config_scope(
    *,
    url: str = "",
    temperature: float | None = None,
    top_p: float | None = None,
    timeout: int | None = None,
    max_attempts: int | None = None,
    reasoning_effort: str = "",
    extra_body: dict[str, Any] | None = None,
):
    global _ACTIVE_LLM_CONFIG
    new_config = ActiveLlmConfig(
        url=(url or "").strip(),
        temperature=temperature,
        top_p=top_p,
        timeout=timeout,
        max_attempts=max_attempts,
        reasoning_effort=(reasoning_effort or "").strip(),
        extra_body=dict(extra_body or {}),
    )
    with _ACTIVE_LLM_CONFIG_LOCK:
        previous = _ACTIVE_LLM_CONFIG
        _ACTIVE_LLM_CONFIG = new_config
    try:
        yield new_config
    finally:
        with _ACTIVE_LLM_CONFIG_LOCK:
            _ACTIVE_LLM_CONFIG = previous


def _env_int(name: str, default: int, *, minimum: int = 1) -> int:
    return transport.env_int(name, default, minimum=minimum)


def normalize_base_url(base_url: str) -> str:
    return transport.normalize_base_url(base_url)


def _hostname_from_base_url(base_url: str) -> str:
    return transport.hostname_from_base_url(base_url)


def is_dns_resolution_error(exc: Exception) -> bool:
    return transport.is_dns_resolution_error(exc)


def _prewarm_dns(base_url: str, *, request_label: str = "") -> None:
    transport.prewarm_dns(base_url, request_label=request_label)


def chat_completions_url(base_url: str) -> str:
    return transport.chat_completions_url(base_url)


def build_headers(api_key: str) -> dict[str, str]:
    return transport.build_headers(api_key)


def _message_chars(messages: list[dict[str, str]]) -> int:
    total = 0
    for message in messages:
        if not isinstance(message, dict):
            continue
        total += len(str(message.get("content", "") or ""))
    return total


def _body_bytes(body: dict[str, Any]) -> int:
    return len(json.dumps(body, ensure_ascii=False).encode("utf-8"))


def _response_text_excerpt(response: requests.Response, *, max_chars: int = 800) -> str:
    try:
        text = response.text or ""
    except Exception as exc:  # noqa: BLE001
        return f"<failed to read response body: {type(exc).__name__}: {exc}>"
    compact = " ".join(text.strip().split())
    if len(compact) > max_chars:
        return f"{compact[:max_chars]}...<truncated>"
    return compact


def _request_meta_summary(
    *,
    model: str,
    messages: list[dict[str, str]],
    body: dict[str, Any],
    use_stream: bool,
) -> str:
    response_format = body.get("response_format")
    response_format_type = (
        str(response_format.get("type", "") or "")
        if isinstance(response_format, dict)
        else ("present" if response_format is not None else "none")
    )
    return (
        f"model={model} messages={len(messages)} message_chars={_message_chars(messages)} "
        f"body_bytes={_body_bytes(body)} stream={use_stream} response_format={response_format_type or 'none'}"
    )


def _raise_for_status_with_context(
    response: requests.Response,
    *,
    model: str,
    messages: list[dict[str, str]],
    body: dict[str, Any],
    use_stream: bool,
) -> None:
    status_code = int(getattr(response, "status_code", 200) or 200)
    if status_code < 400:
        return
    response_body = _response_text_excerpt(response) or "<empty>"
    reason = getattr(response, "reason", "") or "Error"
    url = getattr(response, "url", "") or "<unknown-url>"
    hint = _resilience.hint_for_status(status_code)
    hint_suffix = f" | {hint}" if hint else ""
    raise requests.HTTPError(
        f"{status_code} Client Error: {reason} for url: {url} | "
        f"response_body={response_body} | "
        f"request_meta={_request_meta_summary(model=model, messages=messages, body=body, use_stream=use_stream)}"
        f"{hint_suffix}",
        response=response,
    )


def _supports_response_schema_fallback(response_format: dict[str, Any] | None) -> bool:
    if not isinstance(response_format, dict):
        return False
    return str(response_format.get("type", "") or "").strip().lower() == "json_schema"


def _provider_supports_json_schema(*, model: str, base_url: str) -> bool:
    key = _json_schema_capability_key(model=model, base_url=base_url)
    with _JSON_SCHEMA_UNSUPPORTED_LOCK:
        if key in _JSON_SCHEMA_UNSUPPORTED_KEYS:
            return False
    normalized_base, normalized_model = key
    if "api.deepseek.com" in normalized_base:
        return False
    if normalized_model.startswith("deepseek"):
        return False
    return True


def _fallback_response_format(response_format: dict[str, Any] | None) -> dict[str, str] | None:
    if not _supports_response_schema_fallback(response_format):
        return response_format
    return {"type": "json_object"}


def should_use_stream_responses() -> bool:
    value = os.environ.get(STREAM_RESPONSES_ENV, "")
    return value.strip().lower() in {"1", "true", "yes", "on"}


def should_trust_env_proxy() -> bool:
    return transport.should_trust_env_proxy()


def _build_session() -> requests.Session:
    return transport.build_session()


def _drop_session(session_key: str) -> None:
    transport.drop_session(session_key)


def get_session() -> requests.Session:
    return transport.get_session()


def _request_session_key() -> str:
    return transport.request_session_key()


def is_transport_error(exc: Exception) -> bool:
    return transport.is_transport_error(exc)


def _is_retryable_http_error(exc: Exception) -> bool:
    return is_transport_error(exc)


def _should_drop_session_after_error(exc: Exception) -> bool:
    return transport.should_drop_session_after_error(exc)


def _retry_delay(attempt: int) -> float:
    return transport.retry_delay(attempt)


def _retry_after_delay(exc: Exception, attempt: int) -> tuple[float, str]:
    return transport.retry_after_delay(exc, attempt)


def _extract_stream_delta_text(data: dict[str, Any]) -> str:
    choices = data.get("choices")
    if not isinstance(choices, list):
        return ""
    chunks: list[str] = []
    for choice in choices:
        if not isinstance(choice, dict):
            continue
        delta = choice.get("delta")
        if isinstance(delta, dict):
            content = delta.get("content")
            if isinstance(content, str) and content:
                chunks.append(content)
            continue
        message = choice.get("message")
        if isinstance(message, dict):
            content = message.get("content")
            if isinstance(content, str) and content:
                chunks.append(content)
    return "".join(chunks)


def _response_content_type(response: requests.Response | Any) -> str:
    headers = getattr(response, "headers", None) or {}
    try:
        return str(headers.get("Content-Type", "") or "")
    except Exception:  # noqa: BLE001 - header lookup must never mask the frame error
        return ""


def _frame_preview(payload: bytes) -> tuple[str, str]:
    preview_bytes = max(1, PREVIEW_CHARS * 4)
    prefix = payload[:preview_bytes].decode("utf-8", errors="replace")[:PREVIEW_CHARS]
    suffix = payload[-preview_bytes:].decode("utf-8", errors="replace")[-PREVIEW_CHARS:]
    return prefix, suffix


def _stream_frame_error(
    message: str,
    *,
    response: requests.Response | Any,
    payload: bytes,
    line_length: int | None = None,
) -> StreamFrameDecodeError:
    prefix, suffix = _frame_preview(payload)
    return StreamFrameDecodeError(
        message,
        content_type=_response_content_type(response),
        line_length=len(payload) if line_length is None else line_length,
        prefix=prefix,
        suffix=suffix,
    )


def _sse_reader_mode() -> str:
    mode = os.environ.get(SSE_READER_ENV, "").strip().lower()
    return SSE_READER_LEGACY if mode == SSE_READER_LEGACY else SSE_READER_RAW


def _iter_sse_data_raw(response: requests.Response | Any) -> Iterator[bytes]:
    """Yield ``data:`` payloads as raw UTF-8 bytes.

    Splitting happens on the byte newline only. ``str.splitlines()`` must not
    be used here: it also splits on characters such as U+0085 and U+2028 that
    may legitimately appear inside a JSON string.
    """
    buffer = b""
    for chunk in response.iter_content(chunk_size=8192):
        if not chunk:
            continue
        if isinstance(chunk, str):
            chunk = chunk.encode("utf-8")
        buffer += chunk
        while b"\n" in buffer:
            line, buffer = buffer.split(b"\n", 1)
            line = line.rstrip(b"\r")
            if len(line) > SSE_MAX_BUFFER_BYTES:
                raise _stream_frame_error(
                    f"SSE frame line exceeded {SSE_MAX_BUFFER_BYTES} bytes",
                    response=response,
                    payload=line,
                    line_length=len(line),
                )
            if line.startswith(b"data:"):
                payload = line[5:].strip()
                if payload:
                    yield payload
        if len(buffer) > SSE_MAX_BUFFER_BYTES:
            raise _stream_frame_error(
                f"SSE frame buffer exceeded {SSE_MAX_BUFFER_BYTES} bytes without a newline",
                response=response,
                payload=buffer,
                line_length=len(buffer),
            )
    tail = buffer.rstrip(b"\r").strip()
    if not tail:
        return
    if len(tail) > SSE_MAX_BUFFER_BYTES:
        raise _stream_frame_error(
            f"SSE trailing frame exceeded {SSE_MAX_BUFFER_BYTES} bytes",
            response=response,
            payload=tail,
            line_length=len(tail),
        )
    if tail.startswith(b"data:"):
        payload = tail[5:].strip()
        if payload:
            yield payload


def _iter_sse_data_legacy(response: requests.Response | Any) -> Iterator[bytes]:
    """Rollback reader kept behind RETAIN_TRANSLATION_SSE_READER=legacy."""
    for raw_line in response.iter_lines(decode_unicode=True):
        if raw_line is None:
            continue
        line = raw_line.strip()
        if not line or not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if not payload:
            continue
        if isinstance(payload, bytes):
            yield payload
        else:
            yield payload.encode("utf-8")


def _iter_sse_data(response: requests.Response | Any) -> Iterator[bytes]:
    if _sse_reader_mode() == SSE_READER_LEGACY:
        yield from _iter_sse_data_legacy(response)
        return
    yield from _iter_sse_data_raw(response)


class EmptyCompletedStream(ValueError):
    """A complete SSE response ended without any output text."""

    def __init__(self, message: str, *, usage: dict | None = None) -> None:
        super().__init__(message)
        self.usage = usage if isinstance(usage, dict) else None


def _read_streaming_chat_content(response: requests.Response | Any) -> tuple[str, dict | None]:
    chunks: list[str] = []
    usage: dict | None = None
    for payload in _iter_sse_data(response):
        if payload == b"[DONE]":
            if not "".join(chunks).strip():
                raise EmptyCompletedStream("Stream response did not contain any content.", usage=usage)
            break
        try:
            text = payload.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise _stream_frame_error(
                f"SSE data frame is not valid UTF-8: {exc}",
                response=response,
                payload=payload,
            ) from exc
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise _stream_frame_error(
                f"SSE data frame is not valid JSON: {exc}",
                response=response,
                payload=payload,
            ) from exc
        if not isinstance(data, dict):
            raise _stream_frame_error(
                "SSE data frame JSON is not an object",
                response=response,
                payload=payload,
            )
        if data.get("error"):
            raise ValueError("Upstream returned an SSE error frame.")
        piece = _extract_stream_delta_text(data)
        if piece:
            chunks.append(piece)
        # DeepSeek reports token usage on the final stream chunk.
        chunk_usage = data.get("usage")
        if isinstance(chunk_usage, dict):
            usage = chunk_usage
    return "".join(chunks), usage


def request_chat_content(
    messages: list[dict[str, str]],
    api_key: str = "",
    model: str = DEFAULT_MODEL,
    base_url: str = DEFAULT_BASE_URL,
    temperature: float = 0.2,
    response_format: dict[str, str] | None = None,
    timeout: int = 120,
    request_label: str = "",
    max_attempts: int | None = None,
    url: str = "",
    top_p: float | None = None,
    reasoning_effort: str = "",
    extra_body: dict[str, Any] | None = None,
) -> str:
    last_error: Exception | None = None
    active_config = get_active_llm_config()
    if active_config is not None:
        if not url and active_config.url:
            url = active_config.url
        if active_config.temperature is not None and response_format is None and (temperature is None or temperature == 0.2):
            temperature = active_config.temperature
        if top_p is None and active_config.top_p is not None:
            top_p = active_config.top_p
        if active_config.timeout is not None:
            timeout = _resolve_effective_timeout(timeout, active_config.timeout)
        if active_config.max_attempts is not None:
            if max_attempts is None or active_config.max_attempts == 1:
                max_attempts = active_config.max_attempts
        if not reasoning_effort and active_config.reasoning_effort:
            reasoning_effort = active_config.reasoning_effort
        if active_config.extra_body:
            merged_extra = dict(active_config.extra_body)
            if extra_body:
                merged_extra.update(extra_body)
            extra_body = merged_extra
    if temperature is None:
        temperature = 0.2
    request_stage = infer_stage_from_request_label(request_label)
    diagnostics = get_active_translation_run_diagnostics()
    if diagnostics is not None and api_key:
        rejected = diagnostics.credential_rejection(base_url=base_url, api_key=api_key)
        if rejected is not None:
            status, reason = rejected
            response = requests.Response()
            response.status_code = status
            response.url = ""
            response.reason = "Credential rejected by upstream"
            response._content = reason.encode("utf-8", errors="replace")
            raise requests.HTTPError(
                f"Translation credential already rejected by upstream (HTTP {status}), request skipped: {reason}",
                response=response,
            )
    active_response_format = response_format
    if _supports_response_schema_fallback(active_response_format) and not _provider_supports_json_schema(
        model=model,
        base_url=base_url,
    ):
        active_response_format = _fallback_response_format(active_response_format)
    attempted_schema_fallback = False
    accumulated_rate_limit_wait = 0
    body: dict[str, Any] = {
        "model": model,
        "messages": messages,
    }
    if not _model_forbids_temperature(model):
        body["temperature"] = temperature
    if top_p is not None:
        body["top_p"] = top_p
    _apply_reasoning_effort(
        body,
        reasoning_effort=reasoning_effort,
        model=model,
        base_url=url or base_url,
    )
    if extra_body:
        for k, v in extra_body.items():
            if k == "temperature" and _model_forbids_temperature(model):
                continue
            if k not in body:
                body[k] = v
    use_stream = should_use_stream_responses()
    if use_stream:
        body["stream"] = True
        body.setdefault("stream_options", {"include_usage": True})
    if active_response_format is not None:
        body["response_format"] = active_response_format

    attempt_limit = max(1, int(HTTP_RETRY_ATTEMPTS if max_attempts is None else max_attempts))
    empty_retry = False
    initial_limit = attempt_limit
    dns_retry_limit = max(attempt_limit, DNS_RETRY_MIN_ATTEMPTS)
    attempt = 1
    while attempt <= attempt_limit:
        started = time.perf_counter()
        diagnostics_request_id: int | None = None
        slot_acquired = False
        attempt_usage_recorded = False
        try:
            if diagnostics is not None:
                diagnostics.acquire_request_slot()
                slot_acquired = True
                diagnostics_request_id = diagnostics.record_request_start(
                    stage=request_stage,
                    request_label=request_label,
                    timeout_s=timeout,
                    attempt=attempt,
                )
            target_url = transport.resolve_request_url(url=url, base_url=base_url)
            _prewarm_dns(url or base_url, request_label=request_label)
            if request_label:
                print(
                    f"{request_label}: http attempt {attempt}/{attempt_limit} -> {model} {target_url} timeout={timeout}s stream={use_stream}",
                    flush=True,
                )
            response = get_session().post(
                target_url,
                headers=build_headers(api_key),
                json=body,
                timeout=timeout,
                stream=use_stream,
            )
            _raise_for_status_with_context(
                response,
                model=model,
                messages=messages,
                body=body,
                use_stream=use_stream,
            )
            if use_stream:
                content, usage = _read_streaming_chat_content(response)
                if diagnostics is not None:
                    if isinstance(usage, dict):
                        diagnostics.record_token_usage(usage)
                    else:
                        diagnostics.record_missing_token_usage()
                    attempt_usage_recorded = True
                content = strip_think_blocks(content)
                if not content.strip():
                    raise ValueError("Stream response did not contain any content.")
            else:
                data: dict[str, Any] = response.json()
                usage = data.get("usage")
                if diagnostics is not None:
                    if isinstance(usage, dict):
                        diagnostics.record_token_usage(usage)
                    else:
                        diagnostics.record_missing_token_usage()
                    attempt_usage_recorded = True
                raw_content = data["choices"][0]["message"].get("content")
                content = strip_think_blocks("" if raw_content is None else str(raw_content))
                if raw_content is None or (raw_content and not content.strip()):
                    raise ValueError("Chat completion response did not contain any content.")
            if diagnostics is not None and empty_retry:
                diagnostics.record_empty_stream(empty=False, retry=False, recovered=True)
            if request_label:
                elapsed = time.perf_counter() - started
                print(f"{request_label}: http ok in {elapsed:.2f}s", flush=True)
            if diagnostics is not None and diagnostics_request_id is not None:
                diagnostics.record_request_end(
                    diagnostics_request_id,
                    success=True,
                    elapsed_ms=int(round((time.perf_counter() - started) * 1000)),
                )
            if diagnostics is not None and slot_acquired:
                diagnostics.release_request_slot(
                    success=True,
                    elapsed_ms=int(round((time.perf_counter() - started) * 1000)),
                )
            return content
        except (requests.RequestException, StreamFrameDecodeError, ValueError, KeyError, json.JSONDecodeError, socket.gaierror) as exc:
            last_error = exc
            if diagnostics is not None and isinstance(exc, EmptyCompletedStream) and not attempt_usage_recorded:
                if isinstance(exc.usage, dict):
                    diagnostics.record_token_usage(exc.usage)
                else:
                    diagnostics.record_missing_token_usage()
                attempt_usage_recorded = True
            elapsed = time.perf_counter() - started
            status_code = exc.response.status_code if isinstance(exc, requests.HTTPError) and exc.response is not None else None
            response_text = ""
            if isinstance(exc, requests.HTTPError) and exc.response is not None:
                response_text = str(getattr(exc.response, "text", "") or "").lower()
            quota_markers = ("insufficient_quota", "credit_balance_exhausted", "arrearage", "prepaidbilloverdue", "postpaidbilloverdue", "budgetlimitexceeded", "quota exhausted", "欠费", "额度已用完")
            business_failure_code = _resilience.business_failure_code(exc)
            if diagnostics is not None and isinstance(exc, StreamFrameDecodeError):
                diagnostics.record_stream_decode_error(
                    content_type=exc.content_type,
                    line_length=exc.line_length,
                    attempt=attempt,
                )
            if diagnostics is not None and api_key and (
                status_code in {401, 403, 402}
                or (status_code == 429 and any(marker in response_text for marker in quota_markers))
                or bool(business_failure_code)
            ):
                diagnostics.record_credential_rejection(
                    base_url=base_url, api_key=api_key, status=int(status_code or 0), message=str(exc)
                )
            if diagnostics is not None and diagnostics_request_id is not None:
                diagnostics.record_request_end(
                    diagnostics_request_id,
                    success=False,
                    elapsed_ms=int(round(elapsed * 1000)),
                    status_code=status_code,
                    error_class=type(exc).__name__,
                )
            if diagnostics is not None and slot_acquired:
                diagnostics.release_request_slot(
                    success=False,
                    elapsed_ms=int(round(elapsed * 1000)),
                    status_code=status_code,
                    error_class=type(exc).__name__,
                )
            if request_label:
                print(
                    f"{request_label}: http failed attempt {attempt}/{attempt_limit} after {elapsed:.2f}s: {type(exc).__name__}: {exc}",
                    flush=True,
                )
            empty = isinstance(exc, EmptyCompletedStream)
            compensate = empty and not empty_retry and attempt < min(initial_limit, attempt_limit)
            if diagnostics is not None and (empty or empty_retry):
                diagnostics.record_empty_stream(empty=empty, retry=compensate)
            if empty_retry or (empty and not compensate):
                raise
            if compensate:
                empty_retry = True
            if status_code in {401, 403, 402} or (
                status_code == 429 and any(marker in response_text for marker in quota_markers)
            ) or business_failure_code:
                raise
            if (
                not attempted_schema_fallback
                and _supports_response_schema_fallback(active_response_format)
                and isinstance(exc, requests.HTTPError)
                and exc.response is not None
                and exc.response.status_code == 400
            ):
                attempted_schema_fallback = True
                with _JSON_SCHEMA_UNSUPPORTED_LOCK:
                    _JSON_SCHEMA_UNSUPPORTED_KEYS.add(
                        _json_schema_capability_key(model=model, base_url=base_url)
                    )
                active_response_format = _fallback_response_format(active_response_format)
                if active_response_format is None:
                    body.pop("response_format", None)
                else:
                    body["response_format"] = active_response_format
                if request_label:
                    print(f"{request_label}: response_format fallback json_schema -> json_object after 400", flush=True)
                continue
            dns_failure = is_dns_resolution_error(exc)
            if dns_failure and attempt_limit < dns_retry_limit:
                attempt_limit = dns_retry_limit
            # Frame decoding has a dedicated budget of at most three attempts,
            # even when the caller configured a larger HTTP retry budget.
            # 401/402/403 and quota failures still return before this branch.
            if isinstance(exc, StreamFrameDecodeError):
                attempt_limit = STREAM_FRAME_RETRY_ATTEMPTS
            # Drop a possibly truncated connection even when this is the last
            # attempt; the next request must not reuse the poisoned session.
            if _should_drop_session_after_error(exc):
                _drop_session(_request_session_key())
            if attempt >= attempt_limit or not (compensate or _is_retryable_http_error(exc)):
                raise
            if dns_failure:
                transport.clear_dns_cache_for_base_url(base_url)
            delay_secs, delay_kind = _retry_after_delay(exc, attempt)
            if status_code == 429:
                accumulated_rate_limit_wait += delay_secs
                if accumulated_rate_limit_wait > HTTP_RATE_LIMIT_WAIT_MAX_SECS:
                    raise requests.HTTPError(
                        f"rate-limit wait budget exceeded ({accumulated_rate_limit_wait}s > {HTTP_RATE_LIMIT_WAIT_MAX_SECS}s)",
                        response=exc.response if isinstance(exc, requests.HTTPError) else None,
                    ) from exc
            if request_label:
                print(
                    f"{request_label}: retrying in {delay_secs:.2f}s ({delay_kind})",
                    flush=True,
                )
            with upstream_wait_scope(
                provider=vendor_for_base_url(base_url),
                http_status=status_code,
                wait_s=delay_secs,
                attempt=attempt,
                max_attempts=attempt_limit,
                wait_source=delay_kind,
                user_stage="translation",
                code=error_code_from_exception(exc),
            ):
                time.sleep(delay_secs)
        attempt += 1

    if last_error is not None:
        raise last_error
    raise RuntimeError("Chat completion failed without an exception.")


def translate_batch(
    batch: list[dict],
    api_key: str = "",
    model: str = DEFAULT_MODEL,
    base_url: str = DEFAULT_BASE_URL,
    mode: str = "fast",
) -> dict[str, str]:
    from services.translation.llm.shared.orchestration.retrying_translator import translate_batch as _translate_batch

    return _translate_batch(batch, api_key=api_key, model=model, base_url=base_url, mode=mode)


def get_api_key(explicit_api_key: str = "", env_var: str = DEFAULT_API_KEY_ENV, required: bool = True) -> str:
    api_key = get_secret(
        explicit_value=explicit_api_key,
        env_var=env_var,
        env_file_name=DEFAULT_API_KEY_FILE,
    )
    if required and not api_key:
        raise RuntimeError(f"Missing API key. Set {env_var}, scripts/.env/{DEFAULT_API_KEY_FILE}, or pass --api-key.")
    return api_key
