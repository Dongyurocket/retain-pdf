"""Structured progress events for provider rate-limit and temporary-unavailable waits."""

from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from typing import Any
from typing import Iterator
from urllib.parse import urlsplit


UPSTREAM_WAIT_STATUSES = frozenset({429, 503})
_REASONS = {429: "rate_limited", 503: "unavailable"}
_VENDOR_HOSTS = (
    ("api.deepseek.com", "deepseek"),
    ("dashscope.aliyuncs.com", "qwen"),
    ("dashscope-intl.aliyuncs.com", "qwen"),
    ("api.openai.com", "openai"),
    ("api.anthropic.com", "anthropic"),
    ("open.bigmodel.cn", "zhipu"),
)


def wait_reason(http_status: int | None) -> str | None:
    try:
        return _REASONS.get(int(http_status)) if http_status is not None else None
    except (TypeError, ValueError):
        return None


def vendor_for_base_url(base_url: str) -> str:
    try:
        host = (urlsplit(str(base_url or "").strip()).hostname or "").lower()
    except ValueError:
        return "custom"
    for known_host, vendor in _VENDOR_HOSTS:
        if host == known_host or host.endswith(f".{known_host}"):
            return vendor
    return "custom"


def error_code_from_body(body: str) -> str | None:
    try:
        payload = json.loads(body or "")
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    error = payload.get("error")
    candidates = []
    if isinstance(error, dict):
        candidates.extend((error.get("code"), error.get("type")))
    candidates.extend((payload.get("code"), payload.get("type")))
    for value in candidates:
        if isinstance(value, (str, int)) and not isinstance(value, bool):
            code = str(value).strip()
            if code and len(code) <= 64:
                return code
    return None


def error_code_from_exception(exc: BaseException) -> str | None:
    response = getattr(exc, "response", None)
    try:
        body = str(getattr(response, "text", "") or "")
    except Exception:  # noqa: BLE001 - diagnostic enrichment must not change retry behavior
        return None
    return error_code_from_body(body)


def build_wait_info(
    *,
    provider: str,
    http_status: int,
    wait_s: float,
    attempt: int | None,
    max_attempts: int | None,
    wait_source: str,
    code: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    started = now or datetime.now(timezone.utc)
    delay = max(0.0, float(wait_s))
    return {
        "provider": str(provider or "custom"),
        "http_status": int(http_status),
        "reason": wait_reason(http_status),
        "code": str(code or "").strip() or None,
        "retry_after_s": round(delay, 3),
        "wait_source": str(wait_source or "").strip() or None,
        "attempt": int(attempt) if attempt is not None else None,
        "max_attempts": int(max_attempts) if max_attempts is not None else None,
        "started_at": started.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "until": (started + timedelta(seconds=delay))
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z"),
    }


def _writer():
    from services.pipeline_shared.events import get_process_pipeline_event_writer

    return get_process_pipeline_event_writer()


def _report_start(writer, *, user_stage: str, info: dict[str, Any]) -> bool:
    if writer is None:
        return False
    try:
        writer.begin_upstream_wait(
            user_stage=user_stage,
            info=info,
            message=(
                f"上游暂不可用，等待重试（{info['provider']} HTTP {info['http_status']}，"
                f"约 {info['retry_after_s']:.0f} 秒）"
            ),
        )
        return True
    except Exception as exc:  # noqa: BLE001
        print(f"upstream wait report failed: {type(exc).__name__}: {exc}", flush=True)
        return False


@contextmanager
def upstream_wait_scope(
    *,
    provider: str,
    http_status: int | None,
    wait_s: float,
    attempt: int | None,
    max_attempts: int | None,
    wait_source: str,
    user_stage: str,
    code: str | None = None,
) -> Iterator[None]:
    writer = None
    reported = False
    if wait_reason(http_status) is not None:
        try:
            writer = _writer()
            info = build_wait_info(
                provider=provider,
                http_status=int(http_status),
                wait_s=wait_s,
                attempt=attempt,
                max_attempts=max_attempts,
                wait_source=wait_source,
                code=code,
            )
            reported = _report_start(writer, user_stage=user_stage, info=info)
        except Exception as exc:  # noqa: BLE001 - progress reporting is always best-effort
            print(f"upstream wait report failed: {type(exc).__name__}: {exc}", flush=True)
    try:
        yield
    finally:
        if reported and writer is not None:
            try:
                writer.end_upstream_wait(
                    user_stage=user_stage,
                    message="上游等待结束，继续请求",
                )
            except Exception as exc:  # noqa: BLE001
                print(f"upstream wait report failed: {type(exc).__name__}: {exc}", flush=True)


__all__ = [
    "UPSTREAM_WAIT_STATUSES",
    "build_wait_info",
    "error_code_from_body",
    "error_code_from_exception",
    "upstream_wait_scope",
    "vendor_for_base_url",
    "wait_reason",
]
