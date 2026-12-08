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
