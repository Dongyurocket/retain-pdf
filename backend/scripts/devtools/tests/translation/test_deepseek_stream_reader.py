from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from unittest import mock

import pytest
import requests


REPO_SCRIPTS_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_SCRIPTS_ROOT))


from services.translation.artifacts import TranslationRunDiagnostics
from services.translation.artifacts import translation_run_diagnostics_scope
from services.translation.llm.providers.deepseek import client
from services.translation.llm.providers.deepseek import transport
from services.translation.llm.shared.stream_errors import StreamFrameDecodeError


_RAW_ENV = {
    "PDF_TRANSLATOR_DEEPSEEK_STREAM": "1",
    "RETAIN_TRANSLATION_SSE_READER": "raw",
}


class FakeStreamResponse:
    def __init__(
        self,
        chunks: list[bytes],
        *,
        content_type: str = "text/event-stream",
        status_code: int = 200,
        text: str = "",
        reason: str = "OK",
        url: str = "https://gateway.example/v1/chat/completions",
    ) -> None:
        self._chunks = list(chunks)
        self.headers = {"Content-Type": content_type}
        self.status_code = status_code
        self.text = text
        self.reason = reason
        self.url = url
        self.closed = False

    def iter_content(self, chunk_size: int = 8192):
        yield from self._chunks

    def iter_lines(self, decode_unicode: bool = False):
        text = b"".join(self._chunks).decode("utf-8")
        yield from text.splitlines()

    def close(self) -> None:
        self.closed = True


class FakeSession:
    def __init__(self, responses: list[FakeStreamResponse]) -> None:
        self._responses = list(responses)
        self.calls = 0

    def post(self, *args, **kwargs):
        self.calls += 1
        return self._responses.pop(0)


def _event(payload: dict) -> bytes:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")


def _done() -> bytes:
    return b"data: [DONE]\n\n"


def _content_event(text: str) -> bytes:
    return _event({"choices": [{"delta": {"content": text}}]})


def _read_raw(chunks: list[bytes], *, content_type: str = "text/event-stream"):
    response = FakeStreamResponse(chunks, content_type=content_type)
    with mock.patch.dict(os.environ, _RAW_ENV, clear=False):
        return client._read_streaming_chat_content(response)


def _request_chat(
    session: FakeSession,
    *,
    max_attempts: int | None = None,
    diagnostics: TranslationRunDiagnostics | None = None,
):
    kwargs = dict(
        messages=[{"role": "user", "content": "hello"}],
        api_key="test-secret",
        model="demo-model",
        base_url="https://gateway.example/v1",
        timeout=10,
        max_attempts=max_attempts,
    )
    with mock.patch.dict(os.environ, _RAW_ENV, clear=False):
        with mock.patch.object(client, "get_session", return_value=session):
            with mock.patch.object(client, "_drop_session") as drop_session:
                with mock.patch.object(client, "_prewarm_dns"):
                    with mock.patch.object(client.time, "sleep"):
                        if diagnostics is None:
                            content = client.request_chat_content(**kwargs)
                            return content, drop_session
                        with translation_run_diagnostics_scope(diagnostics):
                            content = client.request_chat_content(**kwargs)
                            return content, drop_session


def test_stream_reader_chinese_without_charset() -> None:
    content, usage = _read_raw([_content_event("配") + _done()], content_type="text/event-stream")

    assert content == "配"
    assert usage is None


def test_stream_reader_multibyte_split_across_chunks() -> None:
    payload = json.dumps({"choices": [{"delta": {"content": "配"}}]}, ensure_ascii=False).encode("utf-8")
    char_at = payload.index("配".encode("utf-8"))
    chunks = [
        b"data: " + payload[:char_at],
        payload[char_at : char_at + 1],
        payload[char_at + 1 : char_at + 2],
        payload[char_at + 2 :] + b"\n\n" + _done(),
    ]

    content, _usage = _read_raw(chunks)

    assert content == "配"


def test_stream_reader_crlf_keepalive_blank_and_done() -> None:
    body = (
        b": keepalive\r\n"
        b"\r\n"
        b'data: {"choices":[{"delta":{"content":"\xe9\x85\x8d"}}]}\r\n'
        b"event: message\r\n"
        b"id: 1\r\n"
        b"\r\n"
        b"data: [DONE]\r\n"
    )

    content, _usage = _read_raw([body])

    assert content == "配"


def test_stream_reader_u0085_inside_json_string() -> None:
    text = "第一\u0085第二"
    event = _content_event(text)
    assert b"\xc2\x85" in event

    content, _usage = _read_raw([event, _done()])

    assert content == text


def test_stream_reader_u2028_inside_json_string() -> None:
    text = "第一\u2028第二"
    event = _content_event(text)
    assert b"\xe2\x80\xa8" in event

    content, _usage = _read_raw([event, _done()])

    assert content == text


def test_stream_reader_truncated_frame_retries_then_succeeds() -> None:
    broken = b'data: {"choices":[{"delta":{"content":"\xe9\x85\x8d"}\n\n'
    good = _content_event("配") + _done()
    session = FakeSession([FakeStreamResponse([broken]), FakeStreamResponse([good])])

    content, drop_session = _request_chat(session)

    assert content == "配"
    assert session.calls == 2
    drop_session.assert_called_once()


def test_stream_reader_bad_frames_stop_after_three_attempts() -> None:
    broken = b'data: {"choices":[{"delta":{"content":"\xe9\x85\x8d"}\n\n'
    session = FakeSession([FakeStreamResponse([broken]) for _ in range(3)])
    diagnostics = TranslationRunDiagnostics(
        provider_family="other",
        model="demo-model",
        base_url="https://gateway.example/v1",
        configured_workers=1,
        configured_batch_size=1,
        configured_classify_batch_size=1,
    )

    with mock.patch.dict(os.environ, _RAW_ENV, clear=False):
        with mock.patch.object(client, "get_session", return_value=session):
            with mock.patch.object(client, "_drop_session") as drop_session:
                with mock.patch.object(client, "_prewarm_dns"):
                    with mock.patch.object(client.time, "sleep"):
                        with translation_run_diagnostics_scope(diagnostics):
                            with pytest.raises(StreamFrameDecodeError):
                                client.request_chat_content(
                                    [{"role": "user", "content": "hello"}],
                                    api_key="test-secret",
                                    model="demo-model",
                                    base_url="https://gateway.example/v1",
                                    timeout=10,
                                    max_attempts=5,
                                )

    assert session.calls == 3
    assert drop_session.call_count == 3
    assert diagnostics.build_summary()["stream_decode_errors"] == 3


def test_stream_reader_does_not_retry_401() -> None:
    session = FakeSession(
        [
            FakeStreamResponse(
                [],
                status_code=401,
                reason="Unauthorized",
                text='{"error":"invalid api key"}',
            )
        ]
    )

    with pytest.raises(requests.HTTPError) as exc_info:
        _request_chat(session, max_attempts=3)

    assert exc_info.value.response is not None
    assert exc_info.value.response.status_code == 401
    assert session.calls == 1


def test_stream_reader_usage_chunk_is_recorded() -> None:
    usage = {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4}
    body = (
        _content_event("配")
        + _event({"choices": [], "usage": usage})
        + _done()
    )

    content, recorded_usage = _read_raw([body])

    assert content == "配"
    assert recorded_usage == usage


def test_stream_reader_truncates_frame_error_context() -> None:
    payload = (
        b'data: {"choices":[{"delta":{"content":"'
        + ("a" * 300).encode("utf-8")
        + b"\xff"
        + b'"}}]}\n\n'
    )
    response = FakeStreamResponse(
        [payload],
        content_type="text/event-stream; charset=iso-8859-1",
    )

    with pytest.raises(StreamFrameDecodeError) as exc_info:
        with mock.patch.dict(os.environ, _RAW_ENV, clear=False):
            client._read_streaming_chat_content(response)

    exc = exc_info.value
    assert exc.content_type == "text/event-stream; charset=iso-8859-1"
    assert exc.line_length == len(payload[6:].strip())
    assert len(exc.prefix) <= 80
    assert len(exc.suffix) <= 80
    assert ("a" * 300) not in str(exc)
    assert "test-secret" not in str(exc)


def test_stream_reader_buffer_limit_raises_frame_error() -> None:
    response = FakeStreamResponse([b"data: " + (b"x" * 100)])

    with mock.patch.object(client, "SSE_MAX_BUFFER_BYTES", 64):
        with pytest.raises(StreamFrameDecodeError) as exc_info:
            list(client._iter_sse_data_raw(response))

    assert exc_info.value.line_length > 64
    assert exc_info.value.content_type == "text/event-stream"


def test_stream_reader_legacy_switch_remains_available() -> None:
    response = FakeStreamResponse([_content_event("配") + _done()])

    with mock.patch.dict(
        os.environ,
        {"PDF_TRANSLATOR_DEEPSEEK_STREAM": "1", "RETAIN_TRANSLATION_SSE_READER": "legacy"},
        clear=False,
    ):
        content, _usage = client._read_streaming_chat_content(response)

    assert content == "配"


def test_transport_classifies_frame_error_as_retryable_transport_error() -> None:
    exc = StreamFrameDecodeError(
        "bad frame",
        content_type="text/event-stream",
        line_length=12,
        prefix="data: {",
        suffix="}",
    )

    assert transport.is_transport_error(exc) is True
    assert transport.should_drop_session_after_error(exc) is True
    assert transport.is_transport_error(ValueError("model output is not JSON")) is False


def test_stream_decode_error_is_counted_in_run_diagnostics() -> None:
    diagnostics = TranslationRunDiagnostics(
        provider_family="other",
        model="demo-model",
        base_url="https://gateway.example/v1",
        configured_workers=2,
        configured_batch_size=1,
        configured_classify_batch_size=1,
    )
    broken = b'data: {"choices":[{"delta":{"content":"\xe9\x85\x8d"}\n\n'
    good = _content_event("配") + _done()
    session = FakeSession([FakeStreamResponse([broken]), FakeStreamResponse([good])])

    content, _drop_session = _request_chat(session, diagnostics=diagnostics)
    summary = diagnostics.build_summary()

    assert content == "配"
    assert summary["stream_decode_errors"] == 1
    assert summary["last_stream_error"] == {
        "content_type": "text/event-stream",
        "line_length": len(broken[6:].strip()),
        "attempt": 1,
    }


def test_stream_decode_diagnostics_keep_only_last_error() -> None:
    diagnostics = TranslationRunDiagnostics(
        provider_family="other",
        model="demo-model",
        base_url="https://gateway.example/v1",
        configured_workers=1,
        configured_batch_size=1,
        configured_classify_batch_size=1,
    )

    diagnostics.record_stream_decode_error(
        content_type="text/event-stream",
        line_length=10,
        attempt=1,
    )
    diagnostics.record_stream_decode_error(
        content_type="text/event-stream; charset=utf-8",
        line_length=20,
        attempt=2,
    )

    summary = diagnostics.build_summary()
    assert summary["stream_decode_errors"] == 2
    assert summary["last_stream_error"] == {
        "content_type": "text/event-stream; charset=utf-8",
        "line_length": 20,
        "attempt": 2,
    }


@pytest.mark.parametrize("limit, calls", [(1, 1), (2, 2), (5, 2)])
def test_empty_done_is_compensated_at_most_once(limit, calls):
    session = FakeSession([FakeStreamResponse([_done()]) for _ in range(3)])
    with pytest.raises(client.EmptyCompletedStream):
        _request_chat(session, max_attempts=limit)
    assert session.calls == calls


def test_empty_done_recovery_and_unterminated_eof():
    diagnostics = TranslationRunDiagnostics(
        provider_family="other", model="demo", base_url="https://gateway.example/v1",
        configured_workers=1, configured_batch_size=1, configured_classify_batch_size=1,
    )
    session = FakeSession([FakeStreamResponse([_done()]), FakeStreamResponse([_content_event("ok"), _done()])])
    assert _request_chat(session, max_attempts=2, diagnostics=diagnostics)[0] == "ok"
    summary = diagnostics.build_summary()
    assert summary["empty_streams"] == summary["empty_stream_retries"] == summary["empty_stream_recovered"] == 1
    assert summary["empty_stream_failed"] == 0
    for chunks in ([], [_event({"error": {"code": 401}}), _done()]):
        session = FakeSession([FakeStreamResponse(chunks)])
        with pytest.raises(ValueError):
            _request_chat(session, max_attempts=3)
        assert session.calls == 1
