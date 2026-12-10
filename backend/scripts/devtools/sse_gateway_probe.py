"""Probe a real OpenAI-compatible gateway for SSE frame integrity.

The probe reads ``baseUrl`` / ``model`` / ``modelApiKey`` from the desktop
config into memory only. It prints aggregate statistics and never prints the
API key, request prompts, or response bodies.

Example (PowerShell, from the repository root):

    python backend/scripts/devtools/sse_gateway_probe.py --requests 60 --concurrency 30 --compare-nonstream 3
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import as_completed
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPTS_ROOT = REPO_ROOT / "backend" / "scripts"
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.append(str(SCRIPTS_ROOT))

import requests

from services.translation.public import request_chat_content


PROBE_PROMPT = "只输出以下四个字，不要解释：配置成功"
COMPARE_PROMPTS = (
    "只输出以下四个字，不要解释：配置成功",
    "只输出以下四个字，不要解释：网关正常",
    "只输出以下四个字，不要解释：流式一致",
)
STREAM_ENV = "PDF_TRANSLATOR_DEEPSEEK_STREAM"
_THREAD_CAPTURES = threading.local()


class ProbeSetupError(RuntimeError):
    """A local setup problem that is safe to print."""


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Probe a real gateway for malformed SSE frames; prints statistics only.",
    )
    parser.add_argument("--requests", type=int, default=60, help="Number of streaming requests (default: 60)")
    parser.add_argument("--concurrency", type=int, default=30, help="Maximum concurrent streaming requests (default: 30)")
    parser.add_argument(
        "--compare-nonstream",
        type=int,
        default=3,
        help="Number of stream vs non-stream prompt pairs (default: 3)",
    )
    parser.add_argument("--timeout", type=float, default=120.0, help="Per-request timeout in seconds (default: 120)")
    parser.add_argument(
        "--config",
        default="",
        help="Optional desktop-config.json path; defaults to %%APPDATA%%\\retain-pdf-desktop\\desktop-config.json",
    )
    return parser.parse_args(argv)


def _default_config_path() -> Path:
    appdata = os.environ.get("APPDATA", "").strip()
    if appdata:
        return Path(appdata) / "retain-pdf-desktop" / "desktop-config.json"
    return Path.home() / "AppData" / "Roaming" / "retain-pdf-desktop" / "desktop-config.json"


def _first_non_empty(payload: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _load_gateway_config(path: Path) -> dict[str, str]:
    if not path.is_file():
        raise ProbeSetupError(f"desktop config not found: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ProbeSetupError(f"desktop config could not be parsed: {type(exc).__name__}") from exc
    if not isinstance(payload, dict):
        raise ProbeSetupError("desktop config is not a JSON object")

    translation_options = payload.get("translationOptions")
    if not isinstance(translation_options, dict):
        translation_options = {}
    developer_config = payload.get("developerConfig")
    if not isinstance(developer_config, dict):
        developer_config = {}

    base_url = _first_non_empty(
        payload,
        "baseUrl",
        "url",
    ) or _first_non_empty(
        translation_options,
        "baseUrl",
        "url",
    ) or _first_non_empty(
        developer_config,
        "baseUrl",
        "url",
    )
    model = _first_non_empty(payload, "model") or _first_non_empty(
        translation_options,
        "model",
    ) or _first_non_empty(developer_config, "model")
    api_key = _first_non_empty(payload, "modelApiKey")

    if not base_url:
        raise ProbeSetupError("desktop config has no baseUrl")
    if not model:
        raise ProbeSetupError("desktop config has no model")
    if not api_key:
        raise ProbeSetupError("desktop config has no modelApiKey")
    return {"base_url": base_url, "model": model, "api_key": api_key}


class _ContentTypeRecorder:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counts: dict[str, dict[str, int]] = {"stream": {}, "nonstream": {}}

    def record(self, content_type: str, *, stream: bool) -> None:
        mode = "stream" if stream else "nonstream"
        key = content_type.strip() or "<missing>"
        with self._lock:
            bucket = self._counts[mode]
            bucket[key] = bucket.get(key, 0) + 1

    def as_dict(self) -> dict[str, dict[str, int]]:
        with self._lock:
            return {mode: dict(counts) for mode, counts in self._counts.items()}


class _StreamCapture:
    """Tee a streaming response and validate its SSE frames for statistics.

    This is deliberately independent from the production reader: it records
    what arrived, while the production path still performs the real parsing
    and retry. The byte-level check mirrors the reader's contract (UTF-8 JSON
    per ``data:`` line, split on ``b"\\n"`` only).
    """

    def __init__(self) -> None:
        self._chunks: list[bytes] = []

    def attach(self, response: requests.Response) -> None:
        original_iter_content = response.iter_content

        def _iter_content(*args: Any, **kwargs: Any):
            for chunk in original_iter_content(*args, **kwargs):
                if chunk:
                    self._chunks.append(chunk.encode("utf-8") if isinstance(chunk, str) else bytes(chunk))
                yield chunk

        response.iter_content = _iter_content  # type: ignore[method-assign]

    def is_valid(self) -> bool:
        raw = b"".join(self._chunks)
        if not raw:
            return True
        for line in raw.split(b"\n"):
            line = line.rstrip(b"\r")
            if not line.startswith(b"data:"):
                continue
            payload = line[5:].strip()
            if not payload or payload == b"[DONE]":
                continue
            try:
                data = json.loads(payload.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return False
            if not isinstance(data, dict):
                return False
        return True


def _normalize_content(text: str) -> str:
    return "".join(str(text or "").split())


def _percentile(values: list[int], percentile: int) -> int:
    if not values:
        return 0
    if len(values) == 1:
        return int(values[0])
    rank = (len(values) - 1) * (percentile / 100.0)
    lower = int(rank)
    upper = min(len(values) - 1, lower + 1)
    if lower == upper:
        return int(values[lower])
    weight = rank - lower
    return int(round(values[lower] * (1.0 - weight) + values[upper] * weight))


def _latency_summary(latencies: list[int]) -> dict[str, int | float]:
    if not latencies:
        return {"count": 0, "p50": 0, "p95": 0, "max": 0, "mean": 0.0}
    ordered = sorted(latencies)
    return {
        "count": len(ordered),
        "p50": _percentile(ordered, 50),
        "p95": _percentile(ordered, 95),
        "max": ordered[-1],
        "mean": round(sum(ordered) / len(ordered), 2),
    }


def _status_code(exc: BaseException) -> int | None:
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    try:
        return int(status) if status is not None else None
    except (TypeError, ValueError):
        return None


def _chat_content(
    *,
    config: dict[str, str],
    prompt: str,
    timeout: float,
) -> str:
    return request_chat_content(
        [{"role": "user", "content": prompt}],
        api_key=config["api_key"],
        model=config["model"],
        base_url=config["base_url"],
        temperature=0.0,
        timeout=timeout,
    )


def _stream_one(
    *,
    config: dict[str, str],
    prompt: str,
    timeout: float,
) -> dict[str, Any]:
    captures: list[_StreamCapture] = []
    _THREAD_CAPTURES.items = captures
    started = time.perf_counter()
    try:
        content = _chat_content(config=config, prompt=prompt, timeout=timeout)
        result: dict[str, Any] = {"ok": True, "empty": not bool(content.strip())}
    except Exception as exc:  # noqa: BLE001 - the probe reports classes, never messages
        result = {
            "ok": False,
            "error_class": type(exc).__name__,
            "status_code": _status_code(exc),
        }
    finally:
        _THREAD_CAPTURES.items = None
    result["elapsed_ms"] = int(round((time.perf_counter() - started) * 1000))
    result["bad_frames"] = sum(1 for capture in captures if not capture.is_valid())
    return result


def _run_stream_batch(
    *,
    args: argparse.Namespace,
    config: dict[str, str],
) -> dict[str, Any]:
    count = max(0, int(args.requests))
    concurrency = max(1, int(args.concurrency))
    if count == 0:
        return {
            "attempted": 0,
            "succeeded": 0,
            "failed": 0,
            "empty_content": 0,
            "bad_frames": 0,
            "latency_ms": _latency_summary([]),
        }

    os.environ[STREAM_ENV] = "1"
    latencies: list[int] = []
    error_classes: dict[str, int] = {}
    status_codes: dict[str, int] = {}
    succeeded = 0
    empty_content = 0
    failed = 0
    bad_frames = 0
    lock = threading.Lock()

    with ThreadPoolExecutor(max_workers=min(concurrency, count)) as pool:
        futures = [
            pool.submit(
                _stream_one,
                config=config,
                prompt=PROBE_PROMPT,
                timeout=float(args.timeout),
            )
            for _ in range(count)
        ]
        for future in as_completed(futures):
            result = future.result()
            with lock:
                latencies.append(int(result.get("elapsed_ms", 0)))
                bad_frames += int(result.get("bad_frames", 0))
                if result.get("ok"):
                    succeeded += 1
                    if result.get("empty"):
                        empty_content += 1
                else:
                    failed += 1
                    error_class = str(result.get("error_class", "") or "UnknownError")
                    error_classes[error_class] = error_classes.get(error_class, 0) + 1
                    status_code = result.get("status_code")
                    if status_code is not None:
                        status_key = str(status_code)
                        status_codes[status_key] = status_codes.get(status_key, 0) + 1

    return {
        "attempted": count,
        "succeeded": succeeded,
        "failed": failed,
        "empty_content": empty_content,
        "bad_frames": bad_frames,
        "latency_ms": _latency_summary(latencies),
        "error_classes": error_classes,
        "http_status_counts": status_codes,
    }


def _run_comparisons(
    *,
    args: argparse.Namespace,
    config: dict[str, str],
) -> dict[str, Any]:
    requested = max(0, int(args.compare_nonstream))
    result: dict[str, Any] = {
        "requested": requested,
        "completed": 0,
        "equal": 0,
        "mismatched": 0,
        "errors": 0,
        "error_classes": {},
    }
    if requested == 0:
        return result

    for index in range(requested):
        prompt = COMPARE_PROMPTS[index % len(COMPARE_PROMPTS)]
        try:
            os.environ[STREAM_ENV] = "1"
            stream_text = _chat_content(config=config, prompt=prompt, timeout=float(args.timeout))
            os.environ[STREAM_ENV] = "0"
            nonstream_text = _chat_content(config=config, prompt=prompt, timeout=float(args.timeout))
        except Exception as exc:  # noqa: BLE001 - report class only
            result["errors"] += 1
            error_class = type(exc).__name__
            bucket = result["error_classes"]
            bucket[error_class] = bucket.get(error_class, 0) + 1
            continue
        result["completed"] += 1
        if _normalize_content(stream_text) == _normalize_content(nonstream_text):
            result["equal"] += 1
        else:
            result["mismatched"] += 1
    return result


def _run_probe(args: argparse.Namespace, config: dict[str, str]) -> dict[str, Any]:
    recorder = _ContentTypeRecorder()
    original_post = requests.Session.post

    def _recording_post(session_self, *args: Any, **kwargs: Any) -> requests.Response:
        response = original_post(session_self, *args, **kwargs)
        try:
            content_type = str(response.headers.get("Content-Type", "") or "")
        except Exception:  # noqa: BLE001 - diagnostics must not break the request
            content_type = "<unknown>"
        stream = bool(kwargs.get("stream"))
        recorder.record(content_type, stream=stream)
        if stream:
            captures = getattr(_THREAD_CAPTURES, "items", None)
            if captures is not None:
                capture = _StreamCapture()
                capture.attach(response)
                captures.append(capture)
        return response

    previous_stream_env = os.environ.get(STREAM_ENV)
    started = time.perf_counter()
    requests.Session.post = _recording_post  # type: ignore[method-assign]
    try:
        stream_stats = _run_stream_batch(args=args, config=config)
        comparison_stats = _run_comparisons(args=args, config=config)
    finally:
        requests.Session.post = original_post  # type: ignore[method-assign]
        if previous_stream_env is None:
            os.environ.pop(STREAM_ENV, None)
        else:
            os.environ[STREAM_ENV] = previous_stream_env

    if comparison_stats["requested"] == 0:
        stream_vs_nonstream_equal: bool | None = None
    else:
        stream_vs_nonstream_equal = (
            comparison_stats["mismatched"] == 0
            and comparison_stats["errors"] == 0
            and comparison_stats["completed"] == comparison_stats["requested"]
        )

    bad_frames = int(stream_stats.get("bad_frames", 0) or 0)
    content_type_counts = recorder.as_dict()
    return {
        "ok": (
            stream_stats["failed"] == 0
            and bad_frames == 0
            and stream_vs_nonstream_equal is not False
        ),
        "requests": int(args.requests),
        "concurrency": int(args.concurrency),
        "bad_frames": bad_frames,
        "total_http_requests": sum(sum(counts.values()) for counts in content_type_counts.values()),
        "stream": stream_stats,
        "content_type_counts": content_type_counts,
        "stream_vs_nonstream_equal": stream_vs_nonstream_equal,
        "compare_nonstream": comparison_stats,
        "model": config["model"],
        "elapsed_ms": int(round((time.perf_counter() - started) * 1000)),
    }


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    config_path = Path(args.config).expanduser() if args.config else _default_config_path()
    try:
        config = _load_gateway_config(config_path)
        summary = _run_probe(args, config)
    except ProbeSetupError as exc:
        print(json.dumps({"ok": False, "error": "ProbeSetupError", "message": str(exc)}, ensure_ascii=False, indent=2))
        return 2
    except Exception as exc:  # noqa: BLE001 - never print exception text that may contain credentials
        print(
            json.dumps(
                {"ok": False, "error": type(exc).__name__, "message": "probe failed before request statistics were available"},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 2
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
