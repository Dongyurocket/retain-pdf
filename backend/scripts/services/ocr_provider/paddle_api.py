from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any
from typing import Callable

import requests

from foundation.shared.local_env import get_secret
from services.network.retry import RetainNetworkError
from services.network.retry import RetainRateLimitError
from services.network.retry import direct_session
from services.network.retry import request_with_retry
from services.network.retry import stepped_poll_interval
from services.pipeline_shared.upstream_wait import error_code_from_body
from services.pipeline_shared.upstream_wait import upstream_wait_scope
from services.ocr_provider.provider_config import normalize_paddle_model_name


PADDLE_BASE_URL = "https://paddleocr.aistudio-app.com"
PADDLE_TOKEN_ENV = "RETAIN_PADDLE_API_TOKEN"
PADDLE_ENV_FILE = "paddle.env"
PADDLE_RETRY_ATTEMPTS_ENV = "RETAIN_PADDLE_RETRY_ATTEMPTS"
PADDLE_RETRY_BACKOFF_ENV = "RETAIN_PADDLE_RETRY_BACKOFF_SECONDS"
PADDLE_MAX_INPUT_IMAGES = 999
_SESSION: requests.Session | None = None


class PaddleNetworkError(RetainNetworkError):
    pass


class PaddleRateLimitError(RetainRateLimitError, PaddleNetworkError):
    pass


class PaddleQuotaExhaustedError(RuntimeError):
    """Paddle rejected the request because the account quota is exhausted."""


class PaddleSubmitError(RuntimeError):
    def __init__(self, code: int | None, message: str, trace_id: str, http_status: int | None = None):
        self.code = code
        self.trace_id = trace_id
        self.http_status = http_status
        super().__init__(message)


def get_paddle_token(*, explicit_value: str = "") -> str:
    return get_secret(
        explicit_value=explicit_value,
        env_var=PADDLE_TOKEN_ENV,
        env_file_name=PADDLE_ENV_FILE,
    )


def normalize_model_name(model: str) -> str:
    return normalize_paddle_model_name(model)


def build_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"bearer {token.strip()}",
        "Accept": "application/json",
    }


def _retry_attempts() -> int:
    raw = os.environ.get(PADDLE_RETRY_ATTEMPTS_ENV, "").strip()
    try:
        value = int(raw) if raw else 3
    except ValueError:
        value = 3
    return max(1, value)


def _retry_backoff_seconds() -> float:
    raw = os.environ.get(PADDLE_RETRY_BACKOFF_ENV, "").strip()
    try:
        value = float(raw) if raw else 0.5
    except ValueError:
        value = 0.5
    return max(0.1, value)


def _build_session() -> requests.Session:
    return direct_session(pool_connections=8, pool_maxsize=8)


def _get_session() -> requests.Session:
    global _SESSION
    if _SESSION is None:
        _SESSION = _build_session()
    return _SESSION


def _request_with_retry(method: str, url: str, *, timeout: int, **kwargs: Any) -> requests.Response:
    try:
        return request_with_retry(
            _get_session(),
            method,
            url,
            timeout=timeout,
            attempts=_retry_attempts(),
            backoff_seconds=_retry_backoff_seconds(),
            label="Paddle OCR",
            wait_context_factory=lambda status, delay, attempt, maximum, source, code: upstream_wait_scope(
                provider="paddle",
                http_status=status,
                wait_s=delay,
                attempt=attempt,
                max_attempts=maximum,
                wait_source=source,
                user_stage="ocr",
                code=code,
            ),
            **kwargs,
        )
    except RetainRateLimitError as err:
        raise PaddleRateLimitError(str(err)) from err
    except RetainNetworkError as err:
        raise PaddleNetworkError(str(err)) from err


def build_optional_payload(model: str, options: dict[str, Any] | None = None) -> dict[str, Any]:
    normalized = normalize_model_name(model).lower()
    if "pp-structurev3" in normalized:
        return {
            "max_num_input_imgs": PADDLE_MAX_INPUT_IMAGES,
            "markdownIgnoreLabels": [
                "header",
                "header_image",
                "footer",
                "footer_image",
                "number",
                "footnote",
                "aside_text",
            ],
            "useChartRecognition": False,
            "useRegionDetection": True,
            "useDocOrientationClassify": False,
            "useDocUnwarping": False,
            "useTextlineOrientation": False,
            "useSealRecognition": True,
            "useFormulaRecognition": True,
            "useTableRecognition": True,
            "layoutThreshold": 0.5,
            "layoutNms": True,
            "layoutUnclipRatio": 1,
            "textDetLimitType": "min",
            "textDetLimitSideLen": 64,
            "textDetThresh": 0.3,
            "textDetBoxThresh": 0.6,
            "textDetUnclipRatio": 1.5,
            "textRecScoreThresh": 0,
            "sealDetLimitType": "min",
            "sealDetLimitSideLen": 736,
            "sealDetThresh": 0.2,
            "sealDetBoxThresh": 0.6,
            "sealDetUnclipRatio": 0.5,
            "sealRecScoreThresh": 0,
            "useTableOrientationClassify": True,
            "useOcrResultsWithTableCells": True,
            "useE2eWiredTableRecModel": False,
            "useE2eWirelessTableRecModel": False,
            "useWiredTableCellsTransToHtml": False,
            "useWirelessTableCellsTransToHtml": False,
            "parseLanguage": "default",
            "visualize": False,
        }
    config_path = Path(__file__).resolve().parents[3] / "config" / "paddle_optional_payload.json"
    payload = json.loads(config_path.read_text(encoding="utf-8"))
    payload["max_num_input_imgs"] = PADDLE_MAX_INPUT_IMAGES
    model_options = dict(options or {})
    is_vl18 = is_paddle_vl_18_model(normalized)
    if is_vl18:
        payload.update(restructurePages=False, mergeTables=False, relevelTitles=False)
    for key, option in (("restructurePages", "restructure_pages"), ("mergeTables", "merge_tables"), ("relevelTitles", "relevel_titles"), ("useSealRecognition", "use_seal_recognition")):
        if option in model_options:
            payload[key] = model_options[option]
    if is_vl18:
        payload["useLayoutDeform"] = bool(model_options.get("use_layout_deform", False))
        for key, option in (("layoutDeformConfThresh", "layout_deform_conf_thresh"), ("layoutDeformMinRoll", "layout_deform_min_roll"), ("layoutDeformMinShear", "layout_deform_min_shear"), ("layoutDeformMinKeystone", "layout_deform_min_keystone"), ("layoutSplitFormula", "layout_split_formula")):
            if option in model_options:
                payload[key] = model_options[option]
    return payload


def is_paddle_vl_18_model(model: str) -> bool:
    return normalize_model_name(model).strip().lower() == "paddleocr-vl-1.8"


def _check_envelope(payload: dict[str, Any], *, stage: str) -> dict[str, Any]:
    code = _extract_envelope_code(payload)
    message = str(payload.get("msg", payload.get("errorMsg", payload.get("message", ""))) or "")
    trace_id = str(payload.get("traceId", payload.get("logId", "")) or "")
    if code != 0:
        error = PaddleSubmitError(code, f"Paddle {stage} failed: code={code} msg={message} traceId={trace_id}", trace_id)
        if code == 12001:
            raise PaddleQuotaExhaustedError(str(error)) from error
        raise error
    return payload


def _extract_envelope_code(payload: dict[str, Any]) -> int:
    raw_code = payload.get("code", payload.get("errorCode", 0))
    try:
        return int(raw_code or 0)
    except (TypeError, ValueError):
        return -1


def _check_submit_response(response: requests.Response, *, stage: str) -> dict[str, Any]:
    try:
        payload = response.json()
    except (ValueError, json.JSONDecodeError):
        payload = {}
    if isinstance(payload, dict):
        if _extract_envelope_code(payload) != 0:
            return _check_envelope(payload, stage=stage)
    if response.status_code >= 400:
        raise PaddleSubmitError(response.status_code, f"Paddle {stage} failed: HTTP {response.status_code}", "", response.status_code)
    return payload if isinstance(payload, dict) else {}


def _submit_with_retry(send: Callable[[], requests.Response]) -> requests.Response:
    attempts = min(5, _retry_attempts())

    def wait(
        attempt: int,
        *,
        http_status: int | None = None,
        code: str | None = None,
        wait_source: str = "backoff",
    ) -> None:
        delay = min(8.0, _retry_backoff_seconds() * (2 ** attempt))
        with upstream_wait_scope(
            provider="paddle",
            http_status=http_status,
            wait_s=delay,
            attempt=attempt + 1,
            max_attempts=attempts,
            wait_source=wait_source,
            user_stage="ocr",
            code=code,
        ):
            time.sleep(delay)

    for attempt in range(attempts):
        try:
            response = send()
            try:
                payload = response.json()
            except (ValueError, json.JSONDecodeError):
                payload = {}
            if isinstance(payload, dict):
                code = _extract_envelope_code(payload)
                if code == 12001:
                    _check_envelope(payload, stage="submit")
                transient_envelope = code == 10010
            else:
                transient_envelope = False
            transient_status = response.status_code in {429, 500, 502, 503, 504}
            if (transient_envelope or transient_status) and attempt + 1 < attempts:
                wait(
                    attempt,
                    http_status=response.status_code,
                    code=error_code_from_body(str(getattr(response, "text", "") or "")),
                    wait_source="backoff",
                )
                continue
            return response
        except (PaddleNetworkError, RetainRateLimitError, requests.RequestException) as exc:
            if attempt + 1 >= attempts:
                raise
            response = getattr(exc, "response", None)
            status = getattr(response, "status_code", None)
            wait(
                attempt,
                http_status=status,
                code=error_code_from_body(str(getattr(response, "text", "") or "")),
            )
    raise RuntimeError("Paddle submit failed without a response")


def submit_local_file(
    *,
    token: str,
    file_path: Path,
    model: str,
    optional_payload: dict[str, Any],
    base_url: str = "",
) -> tuple[str, str]:
    resolved_base = (base_url or PADDLE_BASE_URL).strip().rstrip("/")
    file_bytes = file_path.read_bytes()
    response = _submit_with_retry(lambda: _get_session().post(
        f"{resolved_base}/api/v2/ocr/jobs", headers=build_headers(token),
        data={"model": model, "optionalPayload": json.dumps(optional_payload, ensure_ascii=False)},
        files={"file": (file_path.name, file_bytes)}, timeout=120,
    ))
    envelope = _check_submit_response(response, stage="submit")
    data = dict(envelope.get("data") or {})
    job_id = str(data.get("jobId", "") or "").strip()
    if not job_id:
        raise RuntimeError("Paddle submit returned empty jobId")
    return job_id, str(envelope.get("traceId", envelope.get("logId", "")) or "").strip()


def submit_remote_url(
    *,
    token: str,
    source_url: str,
    model: str,
    optional_payload: dict[str, Any],
    base_url: str = "",
) -> tuple[str, str]:
    resolved_base = (base_url or PADDLE_BASE_URL).strip().rstrip("/")
    response = _submit_with_retry(lambda: _get_session().post(
        f"{resolved_base}/api/v2/ocr/jobs",
        headers={**build_headers(token), "Content-Type": "application/json"},
        json={"fileUrl": source_url, "model": model, "optionalPayload": optional_payload}, timeout=120,
    ))
    envelope = _check_submit_response(response, stage="submit")
    data = dict(envelope.get("data") or {})
    job_id = str(data.get("jobId", "") or "").strip()
    if not job_id:
        raise RuntimeError("Paddle submit returned empty jobId")
    return job_id, str(envelope.get("traceId", envelope.get("logId", "")) or "").strip()


def query_job(*, token: str, job_id: str, base_url: str = "") -> dict[str, Any]:
    resolved_base = (base_url or PADDLE_BASE_URL).strip().rstrip("/")
    response = _request_with_retry(
        "get",
        f"{resolved_base}/api/v2/ocr/jobs/{job_id}",
        headers=build_headers(token),
        timeout=120,
    )
    envelope = _check_envelope(response.json(), stage="poll")
    return dict(envelope.get("data") or {})


def _extract_single_page_info(info: dict[str, Any]) -> dict[str, Any] | None:
    page_keys = ("width", "height", "pageWidth", "pageHeight", "dpi", "rotation", "pageIndex", "pageNo")
    extracted = {key: info[key] for key in page_keys if key in info}
    return extracted or None


def _assemble_jsonl_data_info(
    line_records: list[tuple[list[Any], dict[str, Any] | None]],
    total_pages: int,
) -> tuple[dict[str, Any], bool, int | None]:
    """Support both first-line full `dataInfo` and per-line `dataInfo` formats."""
    base_info: dict[str, Any] = {}
    declared_num_pages: int | None = None
    first_full_pages: list[Any] | None = None

    for line_items, line_info in line_records:
        if not isinstance(line_info, dict) or not line_info:
            continue
        if not base_info:
            base_info = {
                k: v
                for k, v in line_info.items()
                if k not in ("pages", "width", "height", "pageWidth", "pageHeight")
            }
        raw_num = line_info.get("numPages")
        if isinstance(raw_num, int) and raw_num > 0 and declared_num_pages is None:
            declared_num_pages = raw_num
        pages_list = line_info.get("pages")
        if (
            first_full_pages is None
            and isinstance(pages_list, list)
            and len(pages_list) > 0
            and (len(pages_list) == total_pages or (len(pages_list) > len(line_items) and len(line_records) > 1))
        ):
            first_full_pages = list(pages_list)

    # Format A: first-line full `dataInfo.pages` covering the whole document/chunk
    # (when subsequent lines do not provide distinct per-line `dataInfo`).
    per_line_info_count = sum(
        1
        for line_items, line_info in line_records
        if isinstance(line_info, dict)
        and (
            (isinstance(line_info.get("pages"), list) and len(line_info.get("pages") or []) == len(line_items))
            or (_extract_single_page_info(line_info) is not None and len(line_items) == 1)
        )
    )
    if first_full_pages is not None and not (len(line_records) > 1 and per_line_info_count > 1):
        data_info = dict(base_info)
        data_info["pages"] = first_full_pages
        data_info["numPages"] = declared_num_pages if declared_num_pages is not None else len(first_full_pages)
        complete = len(first_full_pages) == total_pages and all(isinstance(p, dict) and bool(p) for p in first_full_pages)
        return data_info, complete, declared_num_pages

    # Format B: per-line `dataInfo` (each line supplies `pages` for its own items or direct width/height).
    assembled_pages: list[dict[str, Any]] = []
    any_info = False
    complete = True
    for line_items, line_info in line_records:
        item_count = len(line_items)
        if item_count == 0:
            continue
        if isinstance(line_info, dict) and line_info:
            pages_list = line_info.get("pages")
            if isinstance(pages_list, list) and pages_list:
                any_info = True
                if len(pages_list) == item_count:
                    assembled_pages.extend(dict(p) if isinstance(p, dict) else {} for p in pages_list)
                else:
                    complete = False
                    for idx in range(item_count):
                        entry = pages_list[idx] if idx < len(pages_list) and isinstance(pages_list[idx], dict) else {}
                        assembled_pages.append(dict(entry))
                continue
            single_page = _extract_single_page_info(line_info)
            if single_page is not None:
                any_info = True
                if item_count == 1:
                    assembled_pages.append(single_page)
                else:
                    complete = False
                    assembled_pages.append(single_page)
                    assembled_pages.extend({} for _ in range(item_count - 1))
                continue
        complete = False
        assembled_pages.extend({} for _ in range(item_count))

    if not any_info:
        data_info = dict(base_info)
        if declared_num_pages is not None:
            data_info["numPages"] = declared_num_pages
        return data_info, total_pages == 0, declared_num_pages

    data_info = dict(base_info)
    data_info["pages"] = assembled_pages
    data_info["numPages"] = len(assembled_pages)
    complete = complete and len(assembled_pages) == total_pages and all(bool(p) for p in assembled_pages)
    return data_info, complete, declared_num_pages if len(line_records) == 1 else None


def download_jsonl_result(*, jsonl_url: str, expected_pages: int | None = None) -> dict[str, Any]:
    response = _request_with_retry("get", jsonl_url, timeout=300)
    layout_results: list[Any] = []
    line_records: list[tuple[list[Any], dict[str, Any] | None]] = []
    line_count = 0
    for raw_line in response.text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        line_count += 1
        payload = json.loads(line)
        result = dict(payload.get("result") or {})
        raw_items = result.get("layoutParsingResults")
        items = list(raw_items) if isinstance(raw_items, list) else []
        # Preserve blank pages (items with empty parsing_res_list) at their exact index.
        layout_results.extend(items)
        raw_info = result.get("dataInfo")
        line_info = dict(raw_info) if isinstance(raw_info, dict) else None
        line_records.append((items, line_info))

    data_info, data_info_complete, declared_num_pages = _assemble_jsonl_data_info(
        line_records,
        len(layout_results),
    )

    if expected_pages is not None and len(layout_results) != expected_pages:
        raise RuntimeError(
            f"Paddle JSONL result page count mismatch: received {len(layout_results)} pages, expected {expected_pages}"
        )
    if (
        expected_pages is None
        and declared_num_pages is not None
        and declared_num_pages > 0
        and len(layout_results) < declared_num_pages
    ):
        raise RuntimeError(
            f"Paddle JSONL result is missing pages: received {len(layout_results)} of {declared_num_pages} pages"
        )

    return {
        "layoutParsingResults": layout_results,
        "dataInfo": data_info,
        "_meta": {
            "source": "paddle_jsonl",
            "lineCount": line_count,
            "dataInfoComplete": data_info_complete,
        },
    }


def poll_until_done(
    *,
    token: str,
    job_id: str,
    poll_interval: int,
    poll_timeout: int,
    base_url: str = "",
    progress_callback: Callable[[str, dict[str, Any]], None] | None = None,
) -> tuple[dict[str, Any], str]:
    started = time.time()
    while True:
        payload = query_job(token=token, job_id=job_id, base_url=base_url)
        state = str(payload.get("state", "") or "").strip()
        print(f"paddle task {job_id}: state={state}", flush=True)
        if progress_callback is not None:
            progress_callback(state, payload)
        if state == "done":
            result_url = dict(payload.get("resultUrl") or {})
            jsonl_url = str(result_url.get("jsonUrl", "") or "").strip()
            if not jsonl_url:
                raise RuntimeError("Paddle task finished but resultUrl.jsonUrl is missing")
            return payload, jsonl_url
        if state == "failed":
            raise RuntimeError(
                f"Paddle task failed: {payload.get('msg', payload.get('errorMsg', '')) or 'unknown error'}"
            )
        elapsed = time.time() - started
        if elapsed > poll_timeout:
            raise TimeoutError(f"Timed out waiting for Paddle task {job_id}")
        time.sleep(stepped_poll_interval(elapsed, poll_interval))
