import importlib.util
import copy
import sys
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import requests


REPO_SCRIPTS_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_SCRIPTS_ROOT))

from foundation.shared.structured_errors import classify_exception
from services.translation.artifacts import TranslationRunDiagnostics
from services.translation.artifacts import classify_provider_family
from services.translation.artifacts import infer_stage_from_request_label
from services.translation.artifacts import translation_run_diagnostics_scope


def load_deepseek_client():
    package_paths = {
        "services": REPO_SCRIPTS_ROOT / "services",
        "services.translation": REPO_SCRIPTS_ROOT / "services" / "translation",
        "services.translation.llm": REPO_SCRIPTS_ROOT / "services" / "translation" / "llm",
        "services.translation.llm.providers": REPO_SCRIPTS_ROOT / "services" / "translation" / "llm" / "providers",
        "services.translation.llm.providers.deepseek": REPO_SCRIPTS_ROOT / "services" / "translation" / "llm" / "providers" / "deepseek",
        "services.translation.services.policy": REPO_SCRIPTS_ROOT / "services" / "translation" / "policy",
        "services.document_schema": REPO_SCRIPTS_ROOT / "services" / "document_schema",
    }
    for name, path in package_paths.items():
        module = sys.modules.get(name)
        if module is None:
            module = types.ModuleType(name)
            module.__path__ = [str(path)]
            sys.modules[name] = module
    spec = importlib.util.spec_from_file_location(
        "services.translation.llm.providers.deepseek.client",
        REPO_SCRIPTS_ROOT / "services" / "translation" / "llm" / "providers" / "deepseek" / "client.py",
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class _FakeResponse:
    def __init__(self, payload: dict):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class _SchemaRejectingResponse:
    status_code = 400
    url = "https://example.com/v1/chat/completions"
    reason = "Bad Request"
    text = '{"error":"json_schema unsupported"}'

    def raise_for_status(self):
        raise requests.HTTPError("400 Client Error: Bad Request", response=self)

    def json(self):
        return {}


class _RetryingSession:
    def __init__(self):
        self.calls = 0

    def post(self, *args, **kwargs):
        self.calls += 1
        if self.calls == 1:
            raise requests.ReadTimeout("read timed out")
        return _FakeResponse({"choices": [{"message": {"content": "ok"}}]})


class _DnsRetryingSession:
    def __init__(self):
        self.calls = 0

    def post(self, *args, **kwargs):
        self.calls += 1
        if self.calls <= 2:
            raise requests.ConnectionError(
                "HTTPSConnectionPool(host='api.deepseek.com', port=443): Max retries exceeded with url: /v1/chat/completions "
                "(Caused by NameResolutionError(\"<urllib3.connection.HTTPSConnection object at 0x0>: Failed to resolve "
                "'api.deepseek.com' ([Errno -3] Temporary failure in name resolution)\"))"
            )
        return _FakeResponse({"choices": [{"message": {"content": "ok"}}]})


class _SchemaFallbackSession:
    def __init__(self):
        self.calls = []

    def post(self, *args, **kwargs):
        self.calls.append(copy.deepcopy(kwargs.get("json", {})))
        response_format = kwargs.get("json", {}).get("response_format")
        if isinstance(response_format, dict) and response_format.get("type") == "json_schema":
            return _SchemaRejectingResponse()
        return _FakeResponse({"choices": [{"message": {"content": '{"ok": true}'}}]})


class _AlwaysBadRequestResponse:
    status_code = 400
    url = "https://example.com/v1/chat/completions"
    reason = "Bad Request"

    def __init__(self, text: str):
        self.text = text


class _AlwaysBadRequestSession:
    def __init__(self, text: str):
        self.text = text

    def post(self, *args, **kwargs):
        return _AlwaysBadRequestResponse(self.text)


class _StatusResponse:
    def __init__(self, status_code: int):
        self.status_code = status_code

class _RejectingResponse:
    def __init__(self, status_code: int, text: str):
        self.status_code = status_code
        self.url = "https://gateway.example/v1/chat/completions"
        self.reason = "Rejected"
        self.text = text
        self.headers = {}


class _RejectingSession:
    def __init__(self, status_code: int, text: str):
        self.calls = 0
        self.response = _RejectingResponse(status_code, text)

    def post(self, *args, **kwargs):
        self.calls += 1
        return self.response


class _ThrottleThenSuccessSession:
    def __init__(self):
        self.calls = 0

    def post(self, *args, **kwargs):
        self.calls += 1
        if self.calls == 1:
            return _RejectingResponse(429, '{"error":{"code":"rate_limit_exceeded"}}')
        return _FakeResponse({"choices": [{"message": {"content": "ok"}}]})


class TranslationRunDiagnosticsTests(unittest.TestCase):
    def test_classifier_helpers(self):
        self.assertEqual(
            classify_provider_family(base_url="https://api.deepseek.com/v1", model="deepseek-chat"),
            "deepseek_official",
        )
        self.assertEqual(
            classify_provider_family(base_url="https://example.com/v1", model="deepseek-r1"),
            "deepseek_compatible",
        )
        self.assertEqual(
            classify_provider_family(base_url="https://dashscope.aliyuncs.com/compatible-mode/v1", model="qwen"),
            "other",
        )
        self.assertEqual(infer_stage_from_request_label("book: batch 1/10"), "translation")
        self.assertEqual(infer_stage_from_request_label("book: batched_fast batch 1/10"), "translation")
        self.assertEqual(infer_stage_from_request_label("book: single_fast batch 1/10"), "translation")
        self.assertEqual(infer_stage_from_request_label("book: single_slow batch 1/10"), "translation")
        self.assertEqual(infer_stage_from_request_label("classification page 2"), "classification")
        self.assertEqual(infer_stage_from_request_label("mixed-split item-1"), "mixed_literal_split")

    def test_summary_aggregates_counts_and_peaks(self):
        run = TranslationRunDiagnostics(
            provider_family="deepseek_official",
            model="deepseek-chat",
            base_url="https://api.deepseek.com/v1",
            configured_workers=100,
            configured_batch_size=1,
            configured_classify_batch_size=12,
        )
        run.set_effective_settings(
            translation_workers=100,
            policy_workers=100,
            continuation_workers=8,
            mixed_split_workers=4,
            translation_batch_size=1,
        )
        run.set_workload(pending_items=66, total_batches=66)
        run.set_translation_queue_workers(
            batched_fast_workers=20,
            single_fast_workers=70,
            single_slow_workers=10,
            slow_worker_limit=10,
            batched_fast_batches=8,
            single_fast_batches=50,
            single_slow_batches=8,
        )
        run.set_translation_result_stats(
            applied_batches=66,
            apply_elapsed_ms=1234,
            max_result_drain_batch=32,
            flush_count=4,
            flushed_page_total=18,
            flush_elapsed_ms=456,
            max_flush_pages=7,
            tail_retry_drains=2,
            tail_retry_items=5,
            tail_retry_completed=4,
            tail_retry_failed=1,
            tail_retry_elapsed_ms=789,
            early_tail_retry_drains=1,
            final_tail_retry_drains=1,
        )
        run.mark_phase_start("translation_batches")
        time.sleep(0.002)
        run.mark_phase_end("translation_batches")

        started: list[int] = []

        def _worker():
            request_id = run.record_request_start(
                stage="translation",
                request_label="book: batch 1/2 item 1/2",
                timeout_s=120,
                attempt=1,
            )
            started.append(request_id)
            time.sleep(0.01)
            run.record_request_end(request_id, success=True, elapsed_ms=25)

        t1 = threading.Thread(target=_worker)
        t2 = threading.Thread(target=_worker)
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        retry_request_id = run.record_request_start(
            stage="translation",
            request_label="book: batch 1/2 item 2/2 req#1",
            timeout_s=120,
            attempt=2,
        )
        run.record_request_end(
            retry_request_id,
            success=False,
            elapsed_ms=120000,
            error_class="ReadTimeout",
        )

        summary = run.build_summary()
        self.assertEqual(summary["request_counts"]["total_http_attempts"], 3)
        self.assertEqual(summary["request_counts"]["succeeded_attempts"], 2)
        self.assertEqual(summary["request_counts"]["timeout_attempts"], 1)
        self.assertEqual(summary["request_counts"]["retried_attempts"], 1)
        self.assertGreaterEqual(summary["concurrency_observed"]["peak_inflight_translation_requests"], 2)
        self.assertEqual(summary["configured_workers"], 100)
        self.assertEqual(summary["pending_items"], 66)
        self.assertEqual(summary["result_apply"]["apply_elapsed_ms"], 1234)
        self.assertEqual(summary["result_apply"]["max_result_drain_batch"], 32)
        self.assertEqual(summary["translation_queue_split"]["batched_fast_batches"], 8)
        self.assertEqual(summary["translation_queue_split"]["fast_queue_batches"], 58)
        self.assertEqual(summary["translation_queue_split"]["single_slow_workers"], 10)
        self.assertEqual(summary["result_flush"]["flush_elapsed_ms"], 456)
        self.assertEqual(summary["result_flush"]["max_flush_pages"], 7)
        self.assertEqual(summary["tail_retry"]["tail_retry_items"], 5)
        self.assertEqual(summary["tail_retry"]["tail_retry_failed"], 1)
        self.assertEqual(summary["tail_retry"]["early_tail_retry_drains"], 1)
        self.assertEqual(summary["retry_summary"]["retrying_request_labels"], 1)

    def test_request_chat_content_records_retry_attempts(self):
        deepseek_client = load_deepseek_client()
        run = TranslationRunDiagnostics(
            provider_family="deepseek_official",
            model="deepseek-chat",
            base_url="https://api.deepseek.com/v1",
            configured_workers=16,
            configured_batch_size=1,
            configured_classify_batch_size=12,
        )
        session = _RetryingSession()
        with translation_run_diagnostics_scope(run):
            with patch.object(deepseek_client, "get_session", return_value=session):
                with patch.object(deepseek_client, "_drop_session", return_value=None):
                    with patch.object(deepseek_client.time, "sleep", return_value=None):
                        content = deepseek_client.request_chat_content(
                            [{"role": "user", "content": "hello"}],
                            api_key="token",
                            model="deepseek-chat",
                            base_url="https://api.deepseek.com/v1",
                            timeout=120,
                            request_label="book: batch 1/1 item 1/1",
                        )
        self.assertEqual(content, "ok")
        summary = run.build_summary()
        self.assertEqual(summary["request_counts"]["total_http_attempts"], 2)
        self.assertEqual(summary["request_counts"]["timeout_attempts"], 1)
        self.assertEqual(summary["request_counts"]["succeeded_attempts"], 1)
        self.assertEqual(summary["retry_summary"]["max_http_attempt"], 2)
        self.assertEqual(summary["adaptive_concurrency"]["current_limit"], 16)

    def test_auth_rejection_trips_run_breaker_for_remaining_requests(self):
        deepseek_client = load_deepseek_client()
        run = TranslationRunDiagnostics(
            provider_family="other", model="model", base_url="https://gateway.example/v1",
            configured_workers=2, configured_batch_size=1, configured_classify_batch_size=1,
        )
        session = _RejectingSession(401, '{"error":"invalid api key"}')
        kwargs = dict(api_key="token", model="model", base_url="https://gateway.example/v1", max_attempts=3)
        with translation_run_diagnostics_scope(run):
            with patch.object(deepseek_client, "get_session", return_value=session), patch.object(deepseek_client, "_prewarm_dns"), patch.object(deepseek_client.time, "sleep"):
                with self.assertRaises(requests.HTTPError):
                    deepseek_client.request_chat_content([{"role": "user", "content": "first"}], **kwargs)
                with self.assertRaises(requests.HTTPError):
                    deepseek_client.request_chat_content([{"role": "user", "content": "second"}], **kwargs)
        self.assertEqual(session.calls, 1)

    def test_model_and_region_business_rejections_trip_run_breaker(self):
        deepseek_client = load_deepseek_client()
        for status, body in [
            (429, '{"code":"model_not_found"}'),
            (404, '{"code":"model_not_found"}'),
            (400, '{"code":"invalid_model"}'),
            (403, '{"code":"unsupported_country_region_territory"}'),
        ]:
            run = TranslationRunDiagnostics(
                provider_family="other", model="model", base_url="https://gateway.example/v1",
                configured_workers=2, configured_batch_size=1, configured_classify_batch_size=1,
            )
            session = _RejectingSession(status, body)
            kwargs = dict(api_key="token", model="model", base_url="https://gateway.example/v1", max_attempts=3)
            with translation_run_diagnostics_scope(run):
                with patch.object(deepseek_client, "get_session", return_value=session), patch.object(deepseek_client, "_prewarm_dns"), patch.object(deepseek_client.time, "sleep"):
                    with self.assertRaises(requests.HTTPError):
                        deepseek_client.request_chat_content([{"role": "user", "content": "first"}], **kwargs)
                    with self.assertRaises(requests.HTTPError):
                        deepseek_client.request_chat_content([{"role": "user", "content": "second"}], **kwargs)
            self.assertEqual(session.calls, 1, body)

    def test_ordinary_429_throttling_remains_retryable(self):
        deepseek_client = load_deepseek_client()
        run = TranslationRunDiagnostics(
            provider_family="other", model="model", base_url="https://gateway.example/v1",
            configured_workers=1, configured_batch_size=1, configured_classify_batch_size=1,
        )
        session = _ThrottleThenSuccessSession()
        with translation_run_diagnostics_scope(run):
            with patch.object(deepseek_client, "get_session", return_value=session), patch.object(deepseek_client, "_prewarm_dns"), patch.object(deepseek_client.time, "sleep"):
                result = deepseek_client.request_chat_content(
                    [{"role": "user", "content": "retry"}], api_key="token", model="model",
                    base_url="https://gateway.example/v1", max_attempts=2,
                )
        self.assertEqual(result, "ok")
        self.assertEqual(session.calls, 2)

    def test_deepseek_session_pool_uses_small_per_thread_pool(self):
        deepseek_client = load_deepseek_client()
        run = TranslationRunDiagnostics(
            provider_family="deepseek_official",
            model="deepseek-chat",
            base_url="https://api.deepseek.com/v1",
            configured_workers=1000,
            configured_batch_size=1,
            configured_classify_batch_size=12,
        )
        with translation_run_diagnostics_scope(run):
            with patch.dict(deepseek_client.os.environ, {}, clear=False):
                session = deepseek_client._build_session()
        try:
            summary = run.build_summary()
            self.assertEqual(summary["http_pool_cap"], 1000)
            self.assertEqual(summary["http_pool_size"], 2)
        finally:
            session.close()

    def test_deepseek_session_pool_per_thread_cap_can_be_adjusted_by_env(self):
        deepseek_client = load_deepseek_client()
        run = TranslationRunDiagnostics(
            provider_family="deepseek_official",
            model="deepseek-chat",
            base_url="https://api.deepseek.com/v1",
            configured_workers=1000,
            configured_batch_size=1,
            configured_classify_batch_size=12,
        )
        run.configure_adaptive_concurrency(initial_limit=100, floor_limit=8)
        with translation_run_diagnostics_scope(run):
            with patch.dict(
                deepseek_client.os.environ,
                {
                    "RETAIN_TRANSLATION_HTTP_POOL_MAX": "128",
                    "RETAIN_TRANSLATION_HTTP_POOL_PER_THREAD": "4",
                },
                clear=False,
            ):
                session = deepseek_client._build_session()
        try:
            summary = run.build_summary()
            self.assertEqual(summary["http_pool_cap"], 128)
            self.assertEqual(summary["http_pool_size"], 4)
        finally:
            session.close()

    def test_deepseek_dns_prewarm_does_not_block_request_path(self):
        deepseek_client = load_deepseek_client()
        calls = []

        def slow_getaddrinfo(*_args, **_kwargs):
            calls.append(1)
            time.sleep(1)
            return []

        started = time.perf_counter()
        with patch.object(deepseek_client.transport.socket, "getaddrinfo", side_effect=slow_getaddrinfo):
            with patch.dict(deepseek_client.transport.os.environ, {"RETAIN_TRANSLATION_DNS_PREWARM_TIMEOUT_MS": "1"}, clear=False):
                deepseek_client._prewarm_dns("https://slow-dns.example/v1", request_label="dns-nonblocking-test")
                deepseek_client._prewarm_dns("https://slow-dns.example/v1", request_label="dns-nonblocking-test")

        self.assertLess(time.perf_counter() - started, 0.2)
        self.assertEqual(len(calls), 1)

    def test_adaptive_concurrency_applies_to_any_provider_family(self):
        run = TranslationRunDiagnostics(
            provider_family="other",
            model="qwen-plus",
            base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
            configured_workers=16,
            configured_batch_size=4,
            configured_classify_batch_size=8,
        )
        run.configure_adaptive_concurrency(initial_limit=16, floor_limit=4)

        run.acquire_request_slot()
        request_id = run.record_request_start(
            stage="translation",
            request_label="book: batch 1/1 item 1/1",
            timeout_s=120,
            attempt=1,
        )
        run.record_request_end(
            request_id,
            success=False,
            elapsed_ms=120000,
            error_class="ReadTimeout",
        )
        run.release_request_slot(
            success=False,
            elapsed_ms=120000,
            error_class="ReadTimeout",
        )

        summary = run.build_summary()
        self.assertTrue(summary["adaptive_concurrency"]["enabled"])
        self.assertEqual(summary["adaptive_concurrency"]["configured_limit"], 16)
        self.assertEqual(summary["adaptive_concurrency"]["initial_limit"], 16)
        self.assertEqual(summary["adaptive_concurrency"]["floor_limit"], 4)
        self.assertLess(summary["adaptive_concurrency"]["current_limit"], 16)

    def test_adaptive_concurrency_downshifts_on_slow_successes(self):
        run = TranslationRunDiagnostics(
            provider_family="other",
            model="qwen-plus",
            base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
            configured_workers=1000,
            configured_batch_size=1,
            configured_classify_batch_size=12,
        )
        run.configure_adaptive_concurrency(initial_limit=32, floor_limit=8)

        run.release_request_slot(success=True, elapsed_ms=90000)
        summary = run.build_summary()
        self.assertEqual(summary["adaptive_concurrency"]["current_limit"], 16)

        run.release_request_slot(success=True, elapsed_ms=60000)
        summary = run.build_summary()
        self.assertEqual(summary["adaptive_concurrency"]["current_limit"], 12)

    def test_adaptive_concurrency_downshifts_after_repeated_moderately_slow_successes(self):
        run = TranslationRunDiagnostics(
            provider_family="other",
            model="qwen-plus",
            base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
            configured_workers=1000,
            configured_batch_size=1,
            configured_classify_batch_size=12,
        )
        run.configure_adaptive_concurrency(initial_limit=32, floor_limit=8)

        run.release_request_slot(success=True, elapsed_ms=45000)
        self.assertEqual(run.build_summary()["adaptive_concurrency"]["current_limit"], 32)
        run.release_request_slot(success=True, elapsed_ms=45000)
        self.assertEqual(run.build_summary()["adaptive_concurrency"]["current_limit"], 27)

    def test_deepseek_official_keeps_limit_on_slow_success_and_timeout(self):
        run = TranslationRunDiagnostics(
            provider_family="deepseek_official",
            model="deepseek-chat",
            base_url="https://api.deepseek.com/v1",
            configured_workers=100,
            configured_batch_size=1,
            configured_classify_batch_size=12,
        )
        run.configure_adaptive_concurrency(initial_limit=100, floor_limit=8)

        run.release_request_slot(success=True, elapsed_ms=90000)
        run.release_request_slot(success=False, elapsed_ms=55000, error_class="ReadTimeout")

        self.assertEqual(run.build_summary()["adaptive_concurrency"]["current_limit"], 100)

    def test_request_chat_content_retries_dns_failures_even_when_max_attempts_is_one(self):
        deepseek_client = load_deepseek_client()
        session = _DnsRetryingSession()
        with patch.object(deepseek_client, "get_session", return_value=session):
            with patch.object(deepseek_client, "_drop_session", return_value=None):
                with patch.object(deepseek_client.time, "sleep", return_value=None):
                    with patch.object(deepseek_client, "_prewarm_dns", return_value=None):
                        content = deepseek_client.request_chat_content(
                            [{"role": "user", "content": "hello"}],
                            api_key="token",
                            model="deepseek-chat",
                            base_url="https://api.deepseek.com/v1",
                            timeout=120,
                            request_label="dns-retry-test",
                            max_attempts=1,
                        )
        self.assertEqual(content, "ok")
        self.assertEqual(session.calls, 3)

    def test_request_chat_content_falls_back_from_json_schema_on_400(self):
        deepseek_client = load_deepseek_client()
        session = _SchemaFallbackSession()
        with patch.object(deepseek_client, "get_session", return_value=session):
            content = deepseek_client.request_chat_content(
                [{"role": "user", "content": "hello"}],
                api_key="token",
                model="demo-model",
                base_url="https://example.com/v1",
                timeout=120,
                request_label="schema-test",
                response_format={
                    "type": "json_schema",
                    "json_schema": {
                        "name": "demo",
                        "strict": True,
                        "schema": {"type": "object", "additionalProperties": False, "properties": {}, "required": []},
                    },
                },
            )
        self.assertEqual(content, '{"ok": true}')
        self.assertEqual(session.calls[0]["response_format"]["type"], "json_schema")
        self.assertEqual(session.calls[1]["response_format"]["type"], "json_object")

    def test_request_chat_content_preemptively_downgrades_json_schema_for_deepseek_v1(self):
        deepseek_client = load_deepseek_client()
        session = _SchemaFallbackSession()
        with patch.object(deepseek_client, "get_session", return_value=session):
            content = deepseek_client.request_chat_content(
                [{"role": "user", "content": "hello"}],
                api_key="token",
                model="deepseek-chat",
                base_url="https://api.deepseek.com/v1",
                timeout=120,
                request_label="schema-capability-test",
                response_format={
                    "type": "json_schema",
                    "json_schema": {
                        "name": "demo",
                        "strict": True,
                        "schema": {"type": "object", "additionalProperties": False, "properties": {}, "required": []},
                    },
                },
            )
        self.assertEqual(content, '{"ok": true}')
        self.assertEqual(len(session.calls), 1)
        self.assertEqual(session.calls[0]["response_format"]["type"], "json_object")

    def test_request_chat_content_includes_response_body_and_request_meta_on_400(self):
        deepseek_client = load_deepseek_client()
        session = _AlwaysBadRequestSession('{"error":{"message":"prompt too long"}}')
        with patch.object(deepseek_client, "get_session", return_value=session):
            with self.assertRaises(requests.HTTPError) as ctx:
                deepseek_client.request_chat_content(
                    [{"role": "user", "content": "hello"}],
                    api_key="token",
                    model="demo-model",
                    base_url="https://example.com/v1",
                    timeout=120,
                    request_label="bad-request-test",
                )
        message = str(ctx.exception)
        self.assertIn("prompt too long", message)
        self.assertIn("request_meta=model=demo-model", message)
        self.assertIn("message_chars=5", message)
        self.assertIn("body_bytes=", message)


class StructuredFailureClassificationTests(unittest.TestCase):
    def test_classify_exception_maps_http_400_to_upstream_bad_request(self):
        try:
            raise requests.HTTPError(
                "400 Client Error: Bad Request for url: http://1.94.67.196:18080/v1/chat/completions",
                response=_StatusResponse(400),
            )
        except requests.HTTPError as exc:
            failure = classify_exception(exc, default_stage="translation", provider="translation")
        self.assertEqual(failure.error_type, "upstream_bad_request")
        self.assertEqual(failure.summary, "上游服务拒绝请求（400）")
        self.assertFalse(failure.retryable)

    def test_classify_exception_keeps_http_401_as_auth_failed(self):
        try:
            raise requests.HTTPError(
                "401 Client Error: Unauthorized for url: https://example.com/v1/chat/completions",
                response=_StatusResponse(401),
            )
        except requests.HTTPError as exc:
            failure = classify_exception(exc, default_stage="translation", provider="translation")
        self.assertEqual(failure.error_type, "auth_failed")
        self.assertEqual(failure.summary, "鉴权失败")
        self.assertFalse(failure.retryable)


    def test_credential_rejection_is_scoped_to_base_url_and_key_without_storing_key(self):
        diagnostics = TranslationRunDiagnostics(
            provider_family="other", model="model", base_url="https://gateway.example/v1",
            configured_workers=1, configured_batch_size=1, configured_classify_batch_size=1,
        )
        diagnostics.record_credential_rejection(
            base_url="https://gateway.example/v1", api_key="secret-key", status=403, message="forbidden"
        )
        self.assertEqual(
            diagnostics.credential_rejection(base_url="https://gateway.example/v1", api_key="secret-key"),
            (403, "forbidden"),
        )
        self.assertIsNone(
            diagnostics.credential_rejection(base_url="https://other.example/v1", api_key="secret-key")
        )
        self.assertNotIn("secret-key", repr(diagnostics._credential_rejections))

    def test_empty_sse_stream_usage_is_counted_before_compensation_retry(self):
        deepseek_client = load_deepseek_client()

        class _SseResponse:
            status_code = 200
            reason = "OK"
            url = "https://api.deepseek.com/v1/chat/completions"
            headers = {"Content-Type": "text/event-stream"}

            def __init__(self, lines: list[bytes]):
                self._lines = lines

            def iter_content(self, chunk_size: int = 8192):
                del chunk_size
                for line in self._lines:
                    yield line

        class _SequenceSession:
            def __init__(self, responses):
                self._responses = list(responses)
                self.calls = 0

            def post(self, *args, **kwargs):
                self.calls += 1
                return self._responses.pop(0)

        # Case 1: attempt 1 reports 11 tokens with empty body, attempt 2 succeeds with 17 tokens -> total 28.
        run1 = TranslationRunDiagnostics(
            provider_family="deepseek_official",
            model="deepseek-chat",
            base_url="https://api.deepseek.com/v1",
            configured_workers=4,
            configured_batch_size=1,
            configured_classify_batch_size=12,
        )
        session1 = _SequenceSession(
            [
                _SseResponse(
                    [
                        b'data: {"choices":[{"delta":{}}],"usage":{"prompt_tokens":6,"completion_tokens":5,"total_tokens":11}}\n\n',
                        b"data: [DONE]\n\n",
                    ]
                ),
                _SseResponse(
                    [
                        b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\n',
                        b'data: {"choices":[{"delta":{}}],"usage":{"prompt_tokens":10,"completion_tokens":7,"total_tokens":17}}\n\n',
                        b"data: [DONE]\n\n",
                    ]
                ),
            ]
        )
        with translation_run_diagnostics_scope(run1):
            with patch.object(deepseek_client, "should_use_stream_responses", return_value=True), \
                 patch.object(deepseek_client, "get_session", return_value=session1), \
                 patch.object(deepseek_client, "_prewarm_dns"), \
                 patch.object(deepseek_client, "_drop_session"), \
                 patch.object(deepseek_client.time, "sleep"):
                out1 = deepseek_client.request_chat_content(
                    [{"role": "user", "content": "hi"}],
                    api_key="token",
                    model="deepseek-chat",
                    base_url="https://api.deepseek.com/v1",
                    max_attempts=2,
                )
        self.assertEqual(out1, "ok")
        summary1 = run1.build_summary()
        self.assertEqual(summary1["token_usage"]["total_tokens"], 28)
        self.assertEqual(summary1["token_usage"]["prompt_tokens"], 16)
        self.assertEqual(summary1["token_usage"]["completion_tokens"], 12)
        self.assertEqual(summary1["token_usage"]["requests_with_usage"], 2)
        self.assertEqual(summary1["token_usage"]["requests_without_usage"], 0)
        self.assertEqual(summary1["empty_stream_retries"], 1)
        self.assertEqual(summary1["empty_stream_recovered"], 1)

        # Case 2: attempt 1 reports empty body without usage, attempt 2 succeeds with 17 tokens -> total 17, missing 1.
        run2 = TranslationRunDiagnostics(
            provider_family="deepseek_official",
            model="deepseek-chat",
            base_url="https://api.deepseek.com/v1",
            configured_workers=4,
            configured_batch_size=1,
            configured_classify_batch_size=12,
        )
        session2 = _SequenceSession(
            [
                _SseResponse([b"data: [DONE]\n\n"]),
                _SseResponse(
                    [
                        b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\n',
                        b'data: {"choices":[{"delta":{}}],"usage":{"prompt_tokens":10,"completion_tokens":7,"total_tokens":17}}\n\n',
                        b"data: [DONE]\n\n",
                    ]
                ),
            ]
        )
        with translation_run_diagnostics_scope(run2):
            with patch.object(deepseek_client, "should_use_stream_responses", return_value=True), \
                 patch.object(deepseek_client, "get_session", return_value=session2), \
                 patch.object(deepseek_client, "_prewarm_dns"), \
                 patch.object(deepseek_client, "_drop_session"), \
                 patch.object(deepseek_client.time, "sleep"):
                out2 = deepseek_client.request_chat_content(
                    [{"role": "user", "content": "hi"}],
                    api_key="token",
                    model="deepseek-chat",
                    base_url="https://api.deepseek.com/v1",
                    max_attempts=2,
                )
        self.assertEqual(out2, "ok")
        summary2 = run2.build_summary()
        self.assertEqual(summary2["token_usage"]["total_tokens"], 17)
        self.assertEqual(summary2["token_usage"]["requests_with_usage"], 1)
        self.assertEqual(summary2["token_usage"]["requests_without_usage"], 1)
        self.assertEqual(summary2["empty_stream_retries"], 1)


if __name__ == "__main__":
    unittest.main()
