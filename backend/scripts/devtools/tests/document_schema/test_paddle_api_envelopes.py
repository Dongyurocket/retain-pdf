from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_SCRIPTS_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_SCRIPTS_ROOT))

from services.ocr_provider import paddle_api


class _Response:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


@pytest.mark.parametrize(
    ("body", "code", "trace"),
    [
        ({"code": 10010, "msg": "queue busy", "traceId": "trace-a"}, 10010, "trace-a"),
        ({"errorCode": 10010, "errorMsg": "queue busy", "logId": "trace-b"}, 10010, "trace-b"),
    ],
)
def test_check_envelope_accepts_both_error_key_styles(body, code, trace):
    with pytest.raises(paddle_api.PaddleSubmitError) as caught:
        paddle_api._check_envelope(body, stage="submit")
    assert caught.value.code == code
    assert trace in str(caught.value)


@pytest.mark.parametrize(
    "envelope",
    [
        {"code": 0, "msg": "ok", "traceId": "trace-a", "data": {"state": "running"}},
        {"errorCode": 0, "errorMsg": "ok", "logId": "trace-b", "data": {"state": "running"}},
    ],
)
def test_poll_query_uses_dual_key_envelope_checker(monkeypatch, envelope):
    response = _Response(200, envelope)
    monkeypatch.setattr(paddle_api, "_request_with_retry", lambda *args, **kwargs: response)

    assert paddle_api.query_job(token="token", job_id="job-1") == {"state": "running"}


@pytest.mark.parametrize(
    "body",
    [
        {"code": 12001, "msg": "daily quota exhausted", "traceId": "trace"},
        {"errorCode": 12001, "errorMsg": "daily quota exhausted", "logId": "trace"},
    ],
)
def test_http_200_quota_envelope_is_quota_failure(body):
    with pytest.raises(paddle_api.PaddleQuotaExhaustedError):
        paddle_api._check_envelope(body, stage="submit")


def test_http_403_quota_code_is_quota_failure():
    response = _Response(403, {"errorCode": 12001, "errorMsg": "quota", "logId": "x"})
    with pytest.raises(paddle_api.PaddleQuotaExhaustedError):
        paddle_api._check_submit_response(response, stage="submit")


class _TextResponse:
    def __init__(self, text: str):
        self.status_code = 200
        self.text = text


def test_download_jsonl_supports_first_line_full_and_per_line_datainfo_and_blank_pages(monkeypatch):
    import json

    # Format A: first-line full dataInfo across 3 mixed portrait/landscape pages (middle page blank)
    lines_full = [
        json.dumps(
            {
                "result": {
                    "layoutParsingResults": [{"pageIndex": 0, "prunedResult": {"parsing_res_list": [{"block_label": "text"}]}}],
                    "dataInfo": {
                        "numPages": 3,
                        "pages": [
                            {"width": 600, "height": 800},
                            {"width": 800, "height": 600},
                            {"width": 612, "height": 792},
                        ],
                    },
                }
            }
        ),
        json.dumps({"result": {"layoutParsingResults": [{"pageIndex": 1, "prunedResult": {"parsing_res_list": []}}]}}),
        json.dumps({"result": {"layoutParsingResults": [{"pageIndex": 2, "prunedResult": {"parsing_res_list": [{"block_label": "text"}]}}]}}),
    ]
    monkeypatch.setattr(paddle_api, "_request_with_retry", lambda *a, **k: _TextResponse("\n".join(lines_full)))
    full_result = paddle_api.download_jsonl_result(jsonl_url="https://example.test/full.jsonl", expected_pages=3)
    assert len(full_result["layoutParsingResults"]) == 3
    assert full_result["layoutParsingResults"][1]["prunedResult"]["parsing_res_list"] == []
    assert [p["width"] for p in full_result["dataInfo"]["pages"]] == [600, 800, 612]
    assert full_result["_meta"]["dataInfoComplete"] is True

    # Format B: per-line dataInfo (direct width/height per line) with mixed orientations
    lines_per_page = [
        json.dumps(
            {
                "result": {
                    "layoutParsingResults": [{"pageIndex": 0, "prunedResult": {"parsing_res_list": [{"block_label": "text"}]}}],
                    "dataInfo": {"width": 600, "height": 800},
                }
            }
        ),
        json.dumps(
            {
                "result": {
                    "layoutParsingResults": [{"pageIndex": 1, "prunedResult": {"parsing_res_list": []}}],
                    "dataInfo": {"width": 900, "height": 600},
                }
            }
        ),
        json.dumps(
            {
                "result": {
                    "layoutParsingResults": [{"pageIndex": 2, "prunedResult": {"parsing_res_list": [{"block_label": "text"}]}}],
                    "dataInfo": {"pages": [{"width": 612, "height": 792}]},
                }
            }
        ),
    ]
    monkeypatch.setattr(paddle_api, "_request_with_retry", lambda *a, **k: _TextResponse("\n".join(lines_per_page)))
    per_line_result = paddle_api.download_jsonl_result(jsonl_url="https://example.test/per-line.jsonl", expected_pages=3)
    assert len(per_line_result["layoutParsingResults"]) == 3
    assert [p["width"] for p in per_line_result["dataInfo"]["pages"]] == [600, 900, 612]
    assert per_line_result["_meta"]["dataInfoComplete"] is True

    # Missing pages fails clearly (both via expected_pages and via declared numPages)
    with pytest.raises(RuntimeError, match="expected 4"):
        paddle_api.download_jsonl_result(jsonl_url="https://example.test/per-line.jsonl", expected_pages=4)

    missing_lines = [
        json.dumps(
            {
                "result": {
                    "layoutParsingResults": [{"pageIndex": 0, "prunedResult": {"parsing_res_list": []}}],
                    "dataInfo": {"numPages": 10, "pages": [{"width": 600, "height": 800}] * 10},
                }
            }
        )
    ]
    monkeypatch.setattr(paddle_api, "_request_with_retry", lambda *a, **k: _TextResponse("\n".join(missing_lines)))
    with pytest.raises(RuntimeError, match="missing pages"):
        paddle_api.download_jsonl_result(jsonl_url="https://example.test/missing.jsonl")


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
def test_submit_retries_transient_http_status(monkeypatch, status):
    responses = [_Response(status, {}), _Response(200, {"code": 0, "data": {"jobId": "job"}})]
    calls = []
    monkeypatch.setattr(paddle_api, "_get_session", lambda: object())
    monkeypatch.setattr(paddle_api, "_request_with_retry", lambda *a, **k: None)
    monkeypatch.setattr(paddle_api.time, "sleep", lambda _: None)
    monkeypatch.setattr(paddle_api, "_retry_attempts", lambda: 2)
    monkeypatch.setattr(paddle_api, "_retry_backoff_seconds", lambda: 0.01)
    def send():
        calls.append(1)
        return responses.pop(0)
    result = paddle_api._submit_with_retry(send)
    assert len(calls) == 2
    assert result.status_code == 200


def test_submit_retries_transient_http_200_envelope(monkeypatch):
    responses = [_Response(200, {"code": 10010, "msg": "busy"}), _Response(200, {"errorCode": 0, "data": {"jobId": "job"}})]
    monkeypatch.setattr(paddle_api.time, "sleep", lambda _: None)
    monkeypatch.setattr(paddle_api, "_retry_attempts", lambda: 2)
    monkeypatch.setattr(paddle_api, "_retry_backoff_seconds", lambda: 0.01)
    assert paddle_api._submit_with_retry(lambda: responses.pop(0)).status_code == 200


def test_submit_does_not_retry_nontransient_envelope(monkeypatch):
    calls = []
    monkeypatch.setattr(paddle_api, "_retry_attempts", lambda: 3)
    response = _Response(200, {"errorCode": 12001, "errorMsg": "quota"})
    with pytest.raises(paddle_api.PaddleQuotaExhaustedError):
        paddle_api._submit_with_retry(lambda: calls.append(1) or response)
    assert len(calls) == 1
