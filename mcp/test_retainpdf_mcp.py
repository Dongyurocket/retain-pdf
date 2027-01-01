from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import retainpdf_mcp as mcp_mod
from retainpdf_mcp.client import RetainPdfApiError, RetainPdfClient
from retainpdf_mcp.config import (
    ALLOWLISTED_OCR_CREDENTIAL_REFS,
    ALLOWLISTED_TRANSLATION_CREDENTIAL_REF,
    DEFAULT_API_BASE,
    DEFAULT_DESKTOP_API_KEY,
    Settings,
    load_settings,
    redact_secrets,
    reject_safe_storage_value,
)
from retainpdf_mcp.server import create_server

RETIRED_KB_QA_TOOLS = {
    "retainpdf_update_document",
    "retainpdf_delete_document_or_books",
    "retainpdf_list_library_books",
    "retainpdf_manage_collections",
    "retainpdf_search",
    "retainpdf_manage_favorites",
    "retainpdf_reader_chat",
    "retainpdf_manage_conversations",
}

EXPECTED_CORE_TOOLS = {
    # Domain A (6)
    "retainpdf_health",
    "retainpdf_get_capabilities",
    "retainpdf_list_ocr_providers",
    "retainpdf_validate_provider",
    "retainpdf_list_runtime_assets",
    "retainpdf_download_runtime_assets",
    # Domain B (12)
    "retainpdf_upload_pdf",
    "retainpdf_translate_pdf",
    "retainpdf_create_job",
    "retainpdf_batch_translate_pdfs",
    "retainpdf_list_jobs",
    "retainpdf_get_job",
    "retainpdf_wait_for_job",
    "retainpdf_get_job_events",
    "retainpdf_cancel_job",
    "retainpdf_get_stage_actions",
    "retainpdf_retry_stage",
    "retainpdf_resume_or_rerun_job",
    # Domain C (4)
    "retainpdf_get_job_diagnostics",
    "retainpdf_list_translation_items",
    "retainpdf_get_translation_item",
    "retainpdf_replay_translation_item",
    # Domain D (4)
    "retainpdf_create_ocr_job",
    "retainpdf_list_ocr_jobs",
    "retainpdf_get_ocr_job",
    "retainpdf_manage_ocr_job",
    # Domain E (6)
    "retainpdf_get_artifacts_manifest",
    "retainpdf_download_artifact",
    "retainpdf_read_markdown",
    "retainpdf_download_markdown_image",
    "retainpdf_render_page_preview",
    "retainpdf_get_reader_regions",
    # Domain F (5)
    "retainpdf_list_glossaries",
    "retainpdf_get_glossary",
    "retainpdf_upsert_glossary",
    "retainpdf_export_glossary",
    "retainpdf_delete_glossary",
    # Domain G — Minimal Source Documents (4)
    "retainpdf_list_documents",
    "retainpdf_get_document",
    "retainpdf_translate_document",
    "retainpdf_download_document_media",
}


def _make_settings(**overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "api_base": "http://127.0.0.1:41000",
        "api_key": "test-api-key",
        "paddle_token": "paddle-secret",
        "mineru_token": "mineru-secret",
        "deepseek_api_key": "sk-deepseek",
        "deepseek_model": "deepseek-flash",
        "deepseek_base_url": "https://api.deepseek.com/v1",
        "download_dir": Path("./output/mcp-downloads"),
        "timeout_seconds": 30.0,
        "poll_interval_seconds": 1.0,
        "api_base_auto": True,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _reset_mcp_state(settings: Settings) -> None:
    mcp_mod._settings = settings
    mcp_mod._active_api_base = settings.api_base
    mcp_mod._shared_client = None
    mcp_mod._shared_client_base = ""
    mcp_mod._shared_client_key = ""
    mcp_mod._shared_client_timeout = 0.0
    mcp_mod._shared_client_loop = None


class MockTransportClient:
    """In-memory httpx.AsyncClient drop-in powered by httpx.MockTransport."""

    def __init__(self, handler: Any, *, settings: Settings | None = None) -> None:
        self.calls: list[httpx.Request] = []

        def _wrapped(request: httpx.Request) -> httpx.Response:
            self.calls.append(request)
            return handler(request)

        self.transport = httpx.MockTransport(_wrapped)
        self.settings = settings or _make_settings(
            paddle_token="",
            mineru_token="",
            deepseek_api_key="",
            deepseek_model="",
            deepseek_base_url="",
        )
        self.client = RetainPdfClient(self.settings)
        self.http_client = httpx.AsyncClient(
            base_url=self.settings.api_base,
            headers={"X-API-Key": self.settings.api_key},
            transport=self.transport,
        )
        # Pre-seed shared client directly onto the RetainPdfClient instance.
        self.client._shared_client = self.http_client
        self.client._shared_client_base = self.settings.api_base
        self.client._shared_client_key = self.settings.api_key
        self.client._shared_client_timeout = self.settings.timeout_seconds

    def bind_loop(self) -> None:
        self.client._shared_client_loop = asyncio.get_running_loop()

    async def aclose(self) -> None:
        await self.http_client.aclose()


# =============================================================================
# 1. Legacy regression tests (preserved from v1)
# =============================================================================


def test_mineru_provider_does_not_fallback_to_paddle_token() -> None:
    _reset_mcp_state(_make_settings(paddle_token="paddle-only", mineru_token=""))
    payload = mcp_mod._job_payload(
        upload_id="u1",
        workflow="book",
        provider="mineru",
        paddle_token="explicit-paddle",
        translation_api_key="",
        model="",
        base_url="",
        mode="sci",
        math_mode="direct_typst",
        language="ch",
        page_ranges="",
        render_mode="auto",
        glossary_id="",
        workers=10,
        batch_size=1,
        compile_workers=4,
        timeout_seconds=1800,
        artifact_job_id="",
    )
    assert payload["ocr"]["mineru_token"] == ""
    assert "paddle_token" not in payload["ocr"]

    _reset_mcp_state(_make_settings(paddle_token="paddle-only", mineru_token="mineru-cfg"))
    payload_with_cfg = mcp_mod._job_payload(
        upload_id="u1",
        workflow="book",
        provider="mineru",
        paddle_token="explicit-paddle",
        translation_api_key="",
        model="",
        base_url="",
        mode="sci",
        math_mode="direct_typst",
        language="ch",
        page_ranges="",
        render_mode="auto",
        glossary_id="",
        workers=10,
        batch_size=1,
        compile_workers=4,
        timeout_seconds=1800,
        artifact_job_id="",
    )
    assert payload_with_cfg["ocr"]["mineru_token"] == "mineru-cfg"


def test_shared_async_client_reused_and_rediscovers_on_connect_error(monkeypatch: Any) -> None:
    async def scenario() -> None:
        _reset_mcp_state(_make_settings(api_base="http://127.0.0.1:41000", api_base_auto=True))
        created_bases: list[str] = []
        seen_requests: list[tuple[str, str]] = []
        fail_old_port = False

        class FakeAsyncClient:
            def __init__(self, *, base_url: str, **kwargs: Any) -> None:
                self.base_url = base_url
                self.is_closed = False
                created_bases.append(base_url)

            async def request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
                seen_requests.append((self.base_url, path))
                if fail_old_port and self.base_url == "http://127.0.0.1:41000":
                    raise httpx.ConnectError("connection refused")
                return httpx.Response(200, json={"code": 0, "data": {"base": self.base_url}})

            async def aclose(self) -> None:
                self.is_closed = True

        async def fake_discover(api_key: str) -> str:
            assert api_key == "test-api-key"
            return "http://127.0.0.1:41005"

        monkeypatch.setattr(mcp_mod.httpx, "AsyncClient", FakeAsyncClient)
        monkeypatch.setattr(mcp_mod, "_async_discover_api_base", fake_discover)

        r1 = await mcp_mod._json("GET", "/health")
        r2 = await mcp_mod._json("GET", "/api/v1/jobs")
        assert r1 == {"base": "http://127.0.0.1:41000"}
        assert r2 == {"base": "http://127.0.0.1:41000"}
        assert created_bases == ["http://127.0.0.1:41000"]

        fail_old_port = True
        r3 = await mcp_mod._json("GET", "/health")
        assert r3 == {"base": "http://127.0.0.1:41005"}
        assert created_bases == ["http://127.0.0.1:41000", "http://127.0.0.1:41005"]
        assert seen_requests[-2:] == [
            ("http://127.0.0.1:41000", "/health"),
            ("http://127.0.0.1:41005", "/health"),
        ]
        await mcp_mod._close_shared_client()

    asyncio.run(scenario())


def test_runtime_ports_discovery_prefers_lite_with_classic_fallback(
    tmp_path: Path, monkeypatch: Any
) -> None:
    appdata = tmp_path / "AppData"
    lite_dir = appdata / "retain-pdf-lite-desktop"
    classic_dir = appdata / "retain-pdf-desktop"
    lite_dir.mkdir(parents=True)
    classic_dir.mkdir(parents=True)
    (lite_dir / "runtime-ports.json").write_text(
        json.dumps({"version": 1, "api_port": 41301, "api_base": "http://127.0.0.1:41301"}),
        encoding="utf-8",
    )
    (classic_dir / "runtime-ports.json").write_text(
        json.dumps({"version": 1, "api_port": 41302, "api_base": "http://127.0.0.1:41302", "ai_port": 41399}),
        encoding="utf-8",
    )

    monkeypatch.delenv("RETAINPDF_RUNTIME_PORTS_FILE", raising=False)
    monkeypatch.delenv("RETAINPDF_MCP_CONFIG", raising=False)
    monkeypatch.delenv("RETAINPDF_API_BASE", raising=False)
    monkeypatch.setattr("retainpdf_mcp.config.sys.platform", "win32")
    monkeypatch.setenv("APPDATA", str(appdata))

    candidates = mcp_mod._runtime_ports_files()
    assert [p.parent.name for p in candidates] == [
        "retain-pdf-lite-desktop",
        "RetainPDF Lite",
        "retain-pdf-desktop",
        "RetainPDF",
    ]
    assert mcp_mod._candidate_api_bases()[:2] == [
        "http://127.0.0.1:41301",
        "http://127.0.0.1:41302",
    ]

    # When both Lite and Classic are healthy, Lite wins.
    class BothHealthyClient:
        def __init__(self, *, base_url: str, **kwargs: Any) -> None:
            self.base_url = base_url

        def __enter__(self) -> BothHealthyClient:
            return self

        def __exit__(self, *args: Any) -> None:
            pass

        def get(self, path: str) -> httpx.Response:
            return httpx.Response(
                200,
                json={"code": 0, "data": {"status": "up", "db": "ok", "queue_depth": 0, "running_jobs": 0}},
            )

    monkeypatch.setattr("retainpdf_mcp.config.httpx.Client", BothHealthyClient)
    assert load_settings([]).api_base == "http://127.0.0.1:41301"

    # When Lite is down, falls back cleanly to Classic retain-pdf-desktop.
    class ClassicOnlyClient(BothHealthyClient):
        def get(self, path: str) -> httpx.Response:
            if self.base_url == "http://127.0.0.1:41302":
                return httpx.Response(
                    200,
                    json={"code": 0, "data": {"status": "up", "db": "ok", "queue_depth": 0, "running_jobs": 0}},
                )
            raise httpx.ConnectError("refused")

    monkeypatch.setattr("retainpdf_mcp.config.httpx.Client", ClassicOnlyClient)
    assert load_settings([]).api_base == "http://127.0.0.1:41302"


# =============================================================================
# 2. Zero-config discovery, CLI flags, env vars, and ADR-0008 credential guards
# =============================================================================


def test_zero_config_discovery_uses_runtime_ports_and_default_key(
    tmp_path: Path, monkeypatch: Any
) -> None:
    ports_file = tmp_path / "runtime-ports.json"
    ports_file.write_text(
        json.dumps({"version": 1, "api_port": 41234, "api_base": "http://127.0.0.1:41234"}),
        encoding="utf-8",
    )
    monkeypatch.delenv("RETAINPDF_MCP_CONFIG", raising=False)
    monkeypatch.delenv("RETAINPDF_API_KEY", raising=False)
    monkeypatch.delenv("RETAINPDF_API_BASE", raising=False)
    monkeypatch.delenv("RETAINPDF_MCP_PROFILE", raising=False)
    monkeypatch.delenv("RETAINPDF_MCP_ALLOW_RAW_API", raising=False)
    monkeypatch.delenv("RETAINPDF_MCP_AUTO_LAUNCH_DESKTOP", raising=False)
    monkeypatch.setenv("RETAINPDF_RUNTIME_PORTS_FILE", str(ports_file))

    probed: list[tuple[str, str]] = []

    class FakeSyncClient:
        def __init__(self, *, base_url: str, headers: dict[str, str], **kwargs: Any) -> None:
            self.base_url = base_url
            self.headers = headers

        def __enter__(self) -> FakeSyncClient:
            return self

        def __exit__(self, *args: Any) -> None:
            pass

        def get(self, path: str) -> httpx.Response:
            probed.append((self.base_url, self.headers.get("X-API-Key", "")))
            if self.base_url == "http://127.0.0.1:41234":
                return httpx.Response(
                    200,
                    json={"code": 0, "data": {"status": "up", "db": "ok", "queue_depth": 0, "running_jobs": 0}},
                )
            raise httpx.ConnectError("refused")

    monkeypatch.setattr("retainpdf_mcp.config.httpx.Client", FakeSyncClient)

    settings = load_settings([])
    assert settings.api_base == "http://127.0.0.1:41234"
    assert settings.api_key == DEFAULT_DESKTOP_API_KEY
    assert settings.api_base_auto is True
    assert settings.permission_profile == "full"
    assert settings.allow_raw_api is False
    assert settings.auto_launch_desktop is False
    assert probed == [("http://127.0.0.1:41234", "")]


def test_discovery_verifies_keyless_health_loopback_pid_and_edition_and_45s_launch_wait(
    tmp_path: Path, monkeypatch: Any
) -> None:
    import inspect
    from retainpdf_mcp.config import _is_loopback_api_base, try_launch_desktop_app

    # Default auto-launch wait must be >= 45s
    sig = inspect.signature(try_launch_desktop_app)
    assert sig.parameters["wait_seconds"].default >= 45.0

    # Loopback check rejects remote/poisoned URLs
    assert _is_loopback_api_base("http://127.0.0.1:41000") is True
    assert _is_loopback_api_base("http://localhost:41000") is True
    assert _is_loopback_api_base("http://[::1]:41000") is True
    assert _is_loopback_api_base("http://evil.example.com:41000") is False
    assert _is_loopback_api_base("http://10.0.0.5:41000") is False

    # Poisoned non-loopback candidate in runtime-ports.json is skipped before any HTTP call
    ports_file = tmp_path / "runtime-ports.json"
    ports_file.write_text(
        json.dumps({"version": 1, "api_base": "http://evil.example.com:41000"}),
        encoding="utf-8",
    )
    monkeypatch.setenv("RETAINPDF_RUNTIME_PORTS_FILE", str(ports_file))
    assert "http://evil.example.com:41000" not in mcp_mod._candidate_api_bases()

    # Stale dead PID candidate in runtime-ports.json is skipped
    ports_file.write_text(
        json.dumps({"version": 1, "api_base": "http://127.0.0.1:41987", "pid": 999999}),
        encoding="utf-8",
    )
    monkeypatch.setattr("retainpdf_mcp.config._is_pid_alive", lambda pid: False)
    assert "http://127.0.0.1:41987" not in mcp_mod._candidate_api_bases()

    # Non-RetainPDF 200 OK JSON on /health (missing valid status / bad edition) is rejected
    ports_file.write_text(
        json.dumps({"version": 1, "api_base": "http://127.0.0.1:41988", "edition": "lite"}),
        encoding="utf-8",
    )
    monkeypatch.setattr("retainpdf_mcp.config._is_pid_alive", lambda pid: True)
    seen_headers: list[dict[str, str]] = []

    class WrongIdentityClient:
        def __init__(self, *, base_url: str, headers: dict[str, str], **kwargs: Any) -> None:
            self.base_url = base_url
            seen_headers.append(dict(headers))

        def __enter__(self) -> WrongIdentityClient:
            return self

        def __exit__(self, *args: Any) -> None:
            pass

        def get(self, path: str) -> httpx.Response:
            if self.base_url == "http://127.0.0.1:41988":
                return httpx.Response(200, json={"status": "ok"})
            return httpx.Response(
                200,
                json={"code": 0, "data": {"status": "up", "db": "ok", "edition": "lite"}},
            )

    monkeypatch.setattr("retainpdf_mcp.config.httpx.Client", WrongIdentityClient)
    discovered = mcp_mod._discover_api_base("super-secret-key")
    assert discovered == DEFAULT_API_BASE
    assert all("X-API-Key" not in h for h in seen_headers)

    # P0-09 counterexample: when ALL auto-discovery candidates fail (including 41000
    # returning generic non-RetainPDF {"status": "ok"}), load_settings stays unverified
    # and RetainPdfClient sends ZERO authenticated requests to 41000.
    monkeypatch.delenv("RETAINPDF_API_BASE", raising=False)
    monkeypatch.setenv("RETAINPDF_API_KEY", "super-secret-key-py")
    monkeypatch.delenv("RETAINPDF_MCP_CONFIG", raising=False)

    class AlwaysGenericHealthSync:
        def __init__(self, *, base_url: str, headers: dict[str, str], **kwargs: Any) -> None:
            self.base_url = base_url
            self.headers = dict(headers)

        def __enter__(self) -> AlwaysGenericHealthSync:
            return self

        def __exit__(self, *args: Any) -> None:
            pass

        def get(self, path: str) -> httpx.Response:
            assert "X-API-Key" not in self.headers
            return httpx.Response(200, json={"status": "ok"})

    monkeypatch.setattr("retainpdf_mcp.config.httpx.Client", AlwaysGenericHealthSync)
    unverified_settings = load_settings([], discover_now=True)
    assert unverified_settings.api_base_auto is True
    assert unverified_settings.api_base == ""

    sent_business_requests: list[tuple[str, str]] = []

    class TrackingAsyncClient:
        def __init__(self, *, base_url: str, headers: dict[str, str] | None = None, **kwargs: Any) -> None:
            self.base_url = base_url
            self.headers = dict(headers or {})
            self.is_closed = False

        async def __aenter__(self) -> TrackingAsyncClient:
            return self

        async def __aexit__(self, *args: Any) -> None:
            pass

        async def get(self, path: str, **kwargs: Any) -> httpx.Response:
            # Keyless /health probe during rediscovery returns generic non-RetainPDF JSON
            if path == "/health" and "X-API-Key" not in self.headers:
                return httpx.Response(200, json={"status": "ok"})
            sent_business_requests.append((self.base_url, path))
            return httpx.Response(200, json={"code": 0, "data": {}})

        async def request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
            sent_business_requests.append((self.base_url, path))
            return httpx.Response(200, json={"code": 0, "data": {}})

        async def aclose(self) -> None:
            self.is_closed = True

    monkeypatch.setattr("retainpdf_mcp.config.httpx.AsyncClient", TrackingAsyncClient)
    monkeypatch.setattr("retainpdf_mcp.client.httpx.AsyncClient", TrackingAsyncClient)

    async def verify_no_auth_leak() -> None:
        client = RetainPdfClient(unverified_settings)
        with pytest.raises(RetainPdfApiError) as exc_info:
            await client.get_capabilities()
        assert exc_info.value.error_code == "desktop_unreachable"
        assert sent_business_requests == [], (
            f"Unverified auto-discovery must NEVER send API keys to 41000: {sent_business_requests}"
        )

    asyncio.run(verify_no_auth_leak())

    # P0-09 Codex counterexamples (Python):
    # 1. Generic /health payloads must be rejected.
    from retainpdf_mcp.config import _is_valid_health_response

    for fake_body in (
        {"status": "ok"},
        {"status": "ok", "db": "ok"},
        {"status": "up", "db": "ok"},
        {"status": "up", "queue_depth": 0},
        {"status": "up", "db": "ok", "queue_depth": 0},
        {"status": "ok", "edition": "lite"},
    ):
        assert not _is_valid_health_response(httpx.Response(200, json=fake_body)), (
            f"Over-broad /health payload must be rejected: {fake_body}"
        )
    for valid_body in (
        {"code": 0, "data": {"status": "up", "edition": "lite"}},
        {"code": 0, "data": {"status": "degraded", "edition": "classic"}},
        {"code": 0, "data": {"status": "up", "db": "ok", "queue_depth": 0, "running_jobs": 0}},
    ):
        assert _is_valid_health_response(httpx.Response(200, json=valid_body)), (
            f"Valid RetainPDF /health payload must be accepted: {valid_body}"
        )

    # 2. Initial discovery succeeds -> transport error -> rediscovery fails ->
    #    next business call sends ZERO authenticated requests (no fallback to old s.api_base).
    backend_alive = True
    lifecycle_calls: list[tuple[str, str, str]] = []

    class LifecycleSyncClient:
        def __init__(self, *, base_url: str, headers: dict[str, str], **kwargs: Any) -> None:
            self.base_url = base_url
            self.headers = dict(headers)

        def __enter__(self) -> LifecycleSyncClient:
            return self

        def __exit__(self, *args: Any) -> None:
            pass

        def get(self, path: str) -> httpx.Response:
            lifecycle_calls.append((self.base_url, path, self.headers.get("X-API-Key", "")))
            return httpx.Response(
                200,
                json={"code": 0, "data": {"status": "up", "edition": "lite", "db": "ok", "queue_depth": 0, "running_jobs": 0}},
            )

    class LifecycleAsyncClient:
        def __init__(self, *, base_url: str, headers: dict[str, str] | None = None, **kwargs: Any) -> None:
            self.base_url = base_url
            self.headers = dict(headers or {})
            self.is_closed = False

        async def __aenter__(self) -> LifecycleAsyncClient:
            return self

        async def __aexit__(self, *args: Any) -> None:
            pass

        async def get(self, path: str, **kwargs: Any) -> httpx.Response:
            lifecycle_calls.append((self.base_url, path, self.headers.get("X-API-Key", "")))
            if path == "/health" and "X-API-Key" not in self.headers:
                if backend_alive:
                    return httpx.Response(
                        200,
                        json={"code": 0, "data": {"status": "up", "edition": "lite"}},
                    )
                return httpx.Response(200, json={"status": "ok", "db": "ok"})
            if not backend_alive:
                raise httpx.ConnectError("connection refused")
            return httpx.Response(200, json={"code": 0, "data": {"ok": True}})

        async def request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
            lifecycle_calls.append((self.base_url, path, self.headers.get("X-API-Key", "")))
            if not backend_alive:
                raise httpx.ConnectError("connection refused")
            return httpx.Response(200, json={"code": 0, "data": {"ok": True}})

        async def aclose(self) -> None:
            self.is_closed = True

    monkeypatch.setattr("retainpdf_mcp.config.httpx.Client", LifecycleSyncClient)
    monkeypatch.setattr("retainpdf_mcp.config.httpx.AsyncClient", LifecycleAsyncClient)
    monkeypatch.setattr("retainpdf_mcp.client.httpx.AsyncClient", LifecycleAsyncClient)

    async def verify_rediscovery_failure_never_reuses_old_base() -> None:
        nonlocal backend_alive
        settings = load_settings([], discover_now=True)
        assert settings.api_base_auto is True
        assert settings.api_base != ""

        client = RetainPdfClient(settings)
        caps = await client.get_capabilities()
        assert caps == {"ok": True}

        # Backend dies; port is now occupied by generic non-RetainPDF /health.
        backend_alive = False
        with pytest.raises(RetainPdfApiError) as exc1:
            await client.get_capabilities(refresh=True)
        assert exc1.value.error_code == "desktop_unreachable"
        assert client.active_api_base == ""
        assert client._shared_client is None
        assert client._capabilities_cache is None

        calls_before_next = len(lifecycle_calls)
        with pytest.raises(RetainPdfApiError) as exc2:
            await client.get_capabilities()
        assert exc2.value.error_code == "desktop_unreachable"
        next_calls = lifecycle_calls[calls_before_next:]
        auth_calls = [c for c in next_calls if c[2]]
        assert auth_calls == [], (
            f"After failed rediscovery, next call must send 0 authenticated requests: {next_calls}"
        )

    asyncio.run(verify_rediscovery_failure_never_reuses_old_base())


def test_cli_flags_and_invalid_profile(monkeypatch: Any) -> None:
    monkeypatch.delenv("RETAINPDF_MCP_CONFIG", raising=False)
    monkeypatch.delenv("RETAINPDF_API_BASE", raising=False)
    s = load_settings(
        ["--permission-profile", "readonly", "--allow-raw-api", "--auto-launch-desktop"],
        discover_now=False,
    )
    assert s.permission_profile == "readonly"
    assert s.allow_raw_api is True
    assert s.auto_launch_desktop is True
    assert s.api_base_auto is True
    assert s.api_base == ""

    with pytest.raises(RuntimeError, match="invalid permission profile"):
        load_settings(["--permission-profile", "superadmin"], discover_now=False)


def test_safe_storage_ciphertext_rejected_and_secrets_redacted(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="encrypted_credential_rejected"):
        reject_safe_storage_value("safe:v1:abc123==", "paddle_token")

    with pytest.raises(ValueError, match="encrypted_credential_rejected"):
        reject_safe_storage_value({"nested": [{"k": "safe:v1:deadbeef"}]}, "body")

    bad_cfg = tmp_path / "bad.json"
    bad_cfg.write_text(json.dumps({"paddle_token": "safe:v1:xyz"}), encoding="utf-8")
    with pytest.raises(ValueError, match="encrypted_credential_rejected"):
        load_settings(["--config", str(bad_cfg)], discover_now=False)

    redacted = redact_secrets(
        {
            "api_key": "sk-1234567890abcdef",
            "credential_ref": "env:RETAIN_TRANSLATION_API_KEY",
            "has_paddle_token": True,
            "note": "Authorization: Bearer my-secret-token-xyz and sk-abcdefghijklmnop",
        },
        extra_secrets=("my-extra-secret",),
    )
    assert redacted["api_key"] == "[REDACTED]"
    assert redacted["credential_ref"] == "env:RETAIN_TRANSLATION_API_KEY"
    assert redacted["has_paddle_token"] is True
    assert "sk-abcdefghijklmnop" not in redacted["note"]
    assert "my-secret-token-xyz" not in redacted["note"]


def test_credential_ref_auto_selected_and_defaults_inherited_from_capabilities() -> None:
    zero_cfg = _make_settings(
        paddle_token="",
        mineru_token="",
        deepseek_api_key="",
        deepseek_model="",
        deepseek_base_url="",
    )
    client = RetainPdfClient(zero_cfg)
    caps = {
        "supports_desktop_credential_ref": True,
        "desktop_credentials": {
            "has_paddle_token": True,
            "has_mineru_token": True,
            "has_translation_api_key": True,
            "ocr_env_refs": dict(ALLOWLISTED_OCR_CREDENTIAL_REFS),
            "translation_env_ref": ALLOWLISTED_TRANSLATION_CREDENTIAL_REF,
        },
        "defaults": {
            "ocr_provider": "paddle",
            "translation_model": "deepseek-chat",
            "translation_base_url": "https://api.deepseek.com/v1",
            "render_engine": "rpr_fit",
        },
    }
    payload = client.build_job_payload(
        upload_id="up-1",
        provider="",
        capabilities=caps,
        translation_engine="agent",
        glossary_entries=[{"source": "band gap", "target": "带隙", "level": "canonical"}],
        rule_profile_name="physics",
        custom_rules_text="Keep units in SI.",
        skip_title_translation=True,
        reasoning_effort="medium",
        context_mode="window",
        glossary_mode="matched",
        memory_mode="matched",
        temperature=0.2,
        top_p=0.9,
        max_retries=3,
        start_page=1,
        end_page=10,
        ocr_options={"no_cache": True, "paddle_api_url": "", "restructure_pages": False},
        translation_options={"tables": True, "allow_partial_export": True},
        render_options={"source_cleanup_strategy": "typst_fill", "body_font_size_factor": 0.92},
    )
    assert payload["ocr"]["provider"] == "paddle"
    assert payload["ocr"]["credential_ref"] == "env:RETAIN_PADDLE_API_TOKEN"
    assert "paddle_token" not in payload["ocr"]
    assert "paddle_api_url" not in payload["ocr"]  # never inject empty URL
    assert payload["ocr"]["no_cache"] is True
    assert payload["ocr"]["options"]["restructure_pages"] is False

    trans = payload["translation"]
    assert trans["credential_ref"] == "env:RETAIN_TRANSLATION_API_KEY"
    assert "api_key" not in trans
    assert trans["model"] == "deepseek-chat"
    assert trans["base_url"] == "https://api.deepseek.com/v1"
    assert trans["workers"] == 0
    assert trans["skip_title_translation"] is True
    assert trans["reasoning_effort"] == "medium"
    assert trans["temperature"] == 0.2
    assert trans["top_p"] == 0.9
    assert trans["max_retries"] == 3
    assert trans["start_page"] == 1
    assert trans["end_page"] == 10
    assert trans["glossary_entries"] == [{"source": "band gap", "target": "带隙", "level": "canonical"}]
    assert trans["options"]["engine"] == "agent"
    assert trans["options"]["tables"] is True
    assert trans["options"]["allow_partial_export"] is True

    render = payload["render"]
    assert render["engine"] == "rpr_fit"
    assert "compile_workers" not in render  # no hardcoded compile_workers=8!
    assert render["source_cleanup_strategy"] == "typst_fill"
    assert render["body_font_size_factor"] == 0.92


# =============================================================================
# 3. MCP Protocol registration: tool counts, annotations, profiles, resources, prompts
# =============================================================================


def test_mcp_tool_roster_counts_profiles_and_annotations() -> None:
    async def scenario() -> None:
        s_full, _, _ = create_server(_make_settings(permission_profile="full", allow_raw_api=False))
        full_tools = await s_full.list_tools()
        full_names = {t.name for t in full_tools}
        assert len(full_tools) == 41
        assert full_names == EXPECTED_CORE_TOOLS
        assert "retainpdf_api_request" not in full_names
        assert full_names.isdisjoint(RETIRED_KB_QA_TOOLS)

        # Check MCP ToolAnnotations are present and accurate
        by_name = {t.name: t for t in full_tools}
        health_ann = by_name["retainpdf_health"].annotations
        assert health_ann is not None
        assert health_ann.model_dump(by_alias=True)["readOnlyHint"] is True
        del_ann = by_name["retainpdf_delete_glossary"].annotations
        assert del_ann is not None
        assert del_ann.model_dump(by_alias=True)["destructiveHint"] is True

        # full + allow_raw_api=True -> 42 tools
        s_raw, _, _ = create_server(_make_settings(permission_profile="full", allow_raw_api=True))
        raw_tools = await s_raw.list_tools()
        raw_names = {t.name for t in raw_tools}
        assert len(raw_tools) == 42
        assert "retainpdf_api_request" in raw_names
        assert raw_names.isdisjoint(RETIRED_KB_QA_TOOLS)

        # standard profile: excludes pure destructive tools and raw API (40 tools)
        s_std, _, _ = create_server(_make_settings(permission_profile="standard", allow_raw_api=True))
        std_names = {t.name for t in await s_std.list_tools()}
        assert len(std_names) == 40
        assert "retainpdf_delete_glossary" not in std_names
        assert "retainpdf_api_request" not in std_names
        assert "retainpdf_translate_pdf" in std_names
        assert std_names.isdisjoint(RETIRED_KB_QA_TOOLS)

        # readonly profile: excludes all pure write & destructive tools (28 tools)
        s_ro, _, _ = create_server(_make_settings(permission_profile="readonly", allow_raw_api=True))
        ro_names = {t.name for t in await s_ro.list_tools()}
        assert len(ro_names) == 28
        assert "retainpdf_translate_pdf" not in ro_names
        assert "retainpdf_upload_pdf" not in ro_names
        assert "retainpdf_delete_glossary" not in ro_names
        assert "retainpdf_api_request" not in ro_names
        assert "retainpdf_health" in ro_names
        assert "retainpdf_manage_ocr_job" in ro_names
        assert "retainpdf_list_documents" in ro_names
        assert ro_names.isdisjoint(RETIRED_KB_QA_TOOLS)

        # Resources (2 static + 2 template = 4) and Prompts (3)
        static_res = await s_full.list_resources()
        tmpl_res = await s_full.list_resource_templates()
        prompts = await s_full.list_prompts()
        assert {str(r.uri) for r in static_res} == {
            "retainpdf://capabilities",
            "retainpdf://glossaries",
        }
        tmpl_uris = {
            str(getattr(t, "uri_template", None) or getattr(t, "uriTemplate", ""))
            for t in tmpl_res
        }
        assert tmpl_uris == {
            "retainpdf://jobs/{job_id}/summary",
            "retainpdf://documents/{document_id}/overview",
        }
        assert {p.name for p in prompts} == {
            "translate-academic-pdf",
            "diagnose-and-repair-job",
            "rerender-layout-tuning",
        }

    asyncio.run(scenario())


def test_resources_and_prompts_execution() -> None:
    async def scenario() -> None:
        def handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/api/v1/capabilities":
                return httpx.Response(200, json={"code": 0, "data": {"supports_desktop_credential_ref": True}})
            if req.url.path == "/api/v1/glossaries":
                return httpx.Response(200, json={"code": 0, "data": {"items": [{"glossary_id": "g1"}]}})
            if req.url.path == "/api/v1/jobs/j1":
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "data": {
                            "job_id": "j1",
                            "status": "succeeded",
                            "workflow": "book",
                            "stage_snapshot": {"display_stage": "completed", "progress": {"percent": 100}},
                            "log_tail": ["huge log line"] * 200,
                        },
                    },
                )
            if req.url.path == "/api/v1/documents/d1":
                return httpx.Response(200, json={"code": 0, "data": {"document_id": "d1", "title": "Paper"}})
            if req.url.path == "/api/v1/favorites":
                raise AssertionError("RetainPDF Lite overview resource must NOT call retired /api/v1/favorites")
            return httpx.Response(404, json={"code": 40400, "message": "not found"})

        mock = MockTransportClient(handler)
        mock.bind_loop()
        server, _, _ = create_server(client=mock.client)

        cap_res = await server.read_resource("retainpdf://capabilities")
        assert json.loads(cap_res[0].content)["supports_desktop_credential_ref"] is True

        gloss_res = await server.read_resource("retainpdf://glossaries")
        assert json.loads(gloss_res[0].content)["items"][0]["glossary_id"] == "g1"

        job_res = await server.read_resource("retainpdf://jobs/j1/summary")
        job_data = json.loads(job_res[0].content)
        assert job_data["compact"] is True
        assert "log_tail" not in job_data

        doc_res = await server.read_resource("retainpdf://documents/d1/overview")
        doc_data = json.loads(doc_res[0].content)
        assert doc_data == {"document": {"document_id": "d1", "title": "Paper"}}
        assert "favorites_count" not in doc_data

        prompt = await server.get_prompt("translate-academic-pdf", {"file_path": "paper.pdf"})
        assert "paper.pdf" in prompt.messages[0].content.text
        prompt2 = await server.get_prompt("diagnose-and-repair-job", {"job_id": "j1"})
        assert "j1" in prompt2.messages[0].content.text
        assert "diagnostic-only" in prompt2.messages[0].content.text
        assert "retainpdf_download_artifact" in prompt2.messages[0].content.text
        prompt3 = await server.get_prompt("rerender-layout-tuning", {"job_id": "j1", "sample_pages": "2,5"})
        assert "create_new_job=False" in prompt3.messages[0].content.text
        assert "retainpdf_download_artifact" in prompt3.messages[0].content.text

        await mock.aclose()

    asyncio.run(scenario())


# =============================================================================
# 4. Contract tests across Domains A-H + Escape Hatch + Guards
# =============================================================================


def test_domain_a_system_and_provider_validation() -> None:
    async def scenario() -> None:
        def handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/health":
                return httpx.Response(200, json={"code": 0, "data": {"status": "up", "db": "ok"}})
            if req.url.path == "/api/v1/providers/deepseek/balance":
                body = json.loads(req.content)
                assert body["api_key"] == "sk-live-secret-123456"
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "data": {
                            "ok": True,
                            "is_available": True,
                            "summary": "echo sk-live-secret-123456",
                        },
                    },
                )
            if req.url.path == "/api/v1/runtime-assets":
                return httpx.Response(200, json={"code": 0, "data": {"downloads_enabled": True, "assets": []}})
            if req.url.path == "/api/v1/runtime-assets/download":
                body = json.loads(req.content)
                assert body == {"asset_ids": ["rpr_fit"]}
                return httpx.Response(200, json={"code": 0, "data": {"downloads_enabled": True, "assets": []}})
            return httpx.Response(404, json={"code": 40400, "message": "not found"})

        mock = MockTransportClient(handler)
        mock.bind_loop()
        _, _, tools = create_server(client=mock.client)

        h = await tools["retainpdf_health"]()
        assert h["status"] == "up"
        assert h["active_api_base"] == "http://127.0.0.1:41000"

        bal = await tools["retainpdf_validate_provider"](
            provider="deepseek", action="balance", api_key="sk-live-secret-123456"
        )
        assert bal["ok"] is True
        assert "sk-live-secret-123456" not in bal["summary"]

        await tools["retainpdf_list_runtime_assets"]()
        await tools["retainpdf_download_runtime_assets"](asset_ids=["rpr_fit"])
        await mock.aclose()

    asyncio.run(scenario())


def test_domain_b_jobs_compact_wait_progress_events_and_retry_stage(tmp_path: Path) -> None:
    async def scenario() -> None:
        pdf_file = tmp_path / "sample.pdf"
        pdf_file.write_bytes(b"%PDF-1.4\n%%EOF\n")
        poll_count = 0

        def handler(req: httpx.Request) -> httpx.Response:
            nonlocal poll_count
            if req.url.path == "/api/v1/capabilities":
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "data": {
                            "desktop_credentials": {
                                "has_paddle_token": True,
                                "has_translation_api_key": True,
                                "ocr_env_refs": {"paddle": "env:RETAIN_PADDLE_API_TOKEN"},
                                "translation_env_ref": "env:RETAIN_TRANSLATION_API_KEY",
                            }
                        },
                    },
                )
            if req.url.path == "/api/v1/uploads":
                return httpx.Response(200, json={"code": 0, "data": {"upload_id": "up-1", "page_count": 3}})
            if req.url.path == "/api/v1/jobs" and req.method == "POST":
                assert req.headers.get("Idempotency-Key") == "idem-1"
                body = json.loads(req.content)
                assert body["ocr"]["credential_ref"] == "env:RETAIN_PADDLE_API_TOKEN"
                assert body["translation"]["credential_ref"] == "env:RETAIN_TRANSLATION_API_KEY"
                assert body["translation"]["workers"] == 0
                assert "compile_workers" not in body["render"]
                return httpx.Response(200, json={"code": 0, "data": {"job_id": "j-1", "status": "queued"}})
            if req.url.path == "/api/v1/jobs/j-1":
                poll_count += 1
                status = "running" if poll_count == 1 else "succeeded"
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "data": {
                            "job_id": "j-1",
                            "workflow": "book",
                            "status": status,
                            "stage_snapshot": {
                                "display_stage": "translating" if status == "running" else "completed",
                                "progress": {"percent": 40 if status == "running" else 100},
                            },
                            "log_tail": ["line"] * 50,
                        },
                    },
                )
            if req.url.path == "/api/v1/jobs/j-1/events":
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "data": {
                            "items": [
                                {"seq": 1, "lane": "main", "event": "start"},
                                {"seq": 2, "lane": "background", "event": "prewarm"},
                            ],
                            "limit": 200,
                            "offset": 0,
                        },
                    },
                )
            if req.url.path == "/api/v1/jobs/j-1/stage-actions":
                return httpx.Response(200, json={"code": 0, "data": {"job_id": "j-1", "stages": []}})
            if req.url.path == "/api/v1/jobs/j-1/resume-plan":
                return httpx.Response(200, json={"code": 0, "data": {"can_resume": True}})
            if req.url.path == "/api/v1/jobs/j-1/retry-stage":
                body = json.loads(req.content)
                assert body["stage"] == "translation"  # normalized from "translate"!
                assert body["bypass_cache"] is True
                assert req.headers.get("Idempotency-Key") == "retry-1"
                return httpx.Response(200, json={"code": 0, "data": {"job_id": "j-2", "status": "queued"}})
            if req.url.path == "/api/v1/jobs/j-1/resume":
                return httpx.Response(200, json={"code": 0, "data": {"job_id": "j-3", "status": "queued"}})
            return httpx.Response(404, json={"code": 40400, "message": "not found"})

        mock = MockTransportClient(handler)
        mock.bind_loop()
        _, _, tools = create_server(client=mock.client)

        tr = await tools["retainpdf_translate_pdf"](
            file_path=str(pdf_file), idempotency_key="idem-1"
        )
        assert tr["job"]["job_id"] == "j-1"

        # Compact vs raw job view
        compact = await tools["retainpdf_get_job"](job_id="j-1", compact=True)
        assert compact["compact"] is True
        assert "log_tail" not in compact
        raw = await tools["retainpdf_get_job"](job_id="j-1", compact=False)
        assert len(raw["log_tail"]) == 50

        # Wait with MCP progress reporting
        poll_count = 0
        progress_events: list[tuple[float, float | None, str | None]] = []

        class FakeCtx:
            async def report_progress(self, progress: float, total: float | None = None, message: str | None = None) -> None:
                progress_events.append((progress, total, message))

        waited = await tools["retainpdf_wait_for_job"](
            job_id="j-1", timeout_seconds=10, poll_interval_seconds=0.5, ctx=FakeCtx()
        )
        assert waited["status"] == "succeeded"
        assert len(progress_events) == 2
        assert progress_events[0][0] == 40.0
        assert progress_events[1][0] == 100.0

        # Lane filtering
        ev = await tools["retainpdf_get_job_events"](job_id="j-1", lane="main")
        assert len(ev["items"]) == 1
        assert ev["items"][0]["lane"] == "main"

        # Stage actions + retry-stage ("translate" normalized to "translation") + resume
        actions = await tools["retainpdf_get_stage_actions"](job_id="j-1")
        assert actions["resume_plan"]["can_resume"] is True
        retried = await tools["retainpdf_retry_stage"](
            job_id="j-1", stage="translate", bypass_cache=True, idempotency_key="retry-1"
        )
        assert retried["job_id"] == "j-2"
        resumed = await tools["retainpdf_resume_or_rerun_job"](job_id="j-1", action="resume")
        assert resumed["job_id"] == "j-3"

        await mock.aclose()

    asyncio.run(scenario())


def test_domain_c_diagnostics_and_replay_and_domain_d_ocr(tmp_path: Path) -> None:
    async def scenario() -> None:
        pdf_file = tmp_path / "scan.pdf"
        pdf_file.write_bytes(b"%PDF-1.4\n%%EOF\n")

        def handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/api/v1/jobs/j1/diagnostics":
                return httpx.Response(200, json={"code": 0, "data": {"summary": "ok"}})
            if req.url.path == "/api/v1/jobs/j1/translation/diagnostics":
                return httpx.Response(404, json={"code": 40400, "message": "not ready"})
            if req.url.path == "/api/v1/jobs/j1/translation/items":
                assert req.url.params["page"] == "2"
                assert req.url.params["final_status"] == "failed"
                return httpx.Response(200, json={"code": 0, "data": {"items": [{"item_id": "b1"}], "total": 1}})
            if req.url.path == "/api/v1/jobs/j1/translation/items/b1":
                return httpx.Response(200, json={"code": 0, "data": {"item_id": "b1", "item": {"source": "hi"}}})
            if req.url.path == "/api/v1/jobs/j1/translation/items/b1/replay":
                return httpx.Response(200, json={"code": 0, "data": {"item_id": "b1", "payload": {"translated": "你好"}}})
            if req.url.path == "/api/v1/ocr/jobs" and req.method == "POST":
                assert "multipart/form-data" in req.headers.get("content-type", "")
                return httpx.Response(200, json={"code": 0, "data": {"job_id": "ocr-1", "workflow": "ocr"}})
            if req.url.path == "/api/v1/ocr/jobs/ocr-1/normalized-document":
                return httpx.Response(200, content=b'{"schema":"document.v1"}')
            if req.url.path == "/api/v1/ocr/jobs/ocr-1/cancel":
                return httpx.Response(200, json={"code": 0, "data": {"job_id": "ocr-1", "status": "canceled"}})
            return httpx.Response(404, json={"code": 40400, "message": "not found"})

        mock = MockTransportClient(handler)
        mock.bind_loop()
        _, _, tools = create_server(client=mock.client)

        diag = await tools["retainpdf_get_job_diagnostics"](job_id="j1")
        assert diag["job_diagnostics"]["summary"] == "ok"
        assert diag["translation_diagnostics"] is None
        assert diag["translation_diagnostics_status"] == "not_available_yet"

        items = await tools["retainpdf_list_translation_items"](job_id="j1", page=2, final_status="failed")
        assert items["total"] == 1
        item = await tools["retainpdf_get_translation_item"](job_id="j1", item_id="b1")
        assert item["item_id"] == "b1"
        replayed = await tools["retainpdf_replay_translation_item"](job_id="j1", item_id="b1")
        assert replayed["payload"]["translated"] == "你好"

        ocr_job = await tools["retainpdf_create_ocr_job"](file_path=str(pdf_file), provider="paddle")
        assert ocr_job["job_id"] == "ocr-1"
        out_doc = tmp_path / "doc.v1.json"
        dl = await tools["retainpdf_manage_ocr_job"](
            job_id="ocr-1", action="download_normalized_document", output_path=str(out_doc)
        )
        assert Path(dl["path"]).read_bytes() == b'{"schema":"document.v1"}'
        assert dl["sha256"] == hashlib.sha256(b'{"schema":"document.v1"}').hexdigest()
        canceled = await tools["retainpdf_manage_ocr_job"](job_id="ocr-1", action="cancel")
        assert canceled["status"] == "canceled"

        await mock.aclose()

    asyncio.run(scenario())


def test_domain_e_artifacts_markdown_chunking_previews_and_regions(tmp_path: Path) -> None:
    async def scenario() -> None:
        def handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/api/v1/jobs/j1/pdf/side-by-side":
                return httpx.Response(200, content=b"%PDF-sbs")
            if req.url.path == "/api/v1/jobs/j1/markdown/document":
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "data": {
                            "job_id": "j1",
                            "content": "0123456789ABCDEF",
                            "images": [{"path": "fig1.png", "content_type": "image/png"}],
                        },
                    },
                )
            if req.url.path == "/api/v1/jobs/j1/markdown/images/fig1.png":
                return httpx.Response(200, content=b"\x89PNG")
            if req.url.path == "/api/v1/jobs/j1/preview/pages/2":
                assert req.url.params["kind"] == "source"
                assert req.url.params["dpi"] == "150"
                return httpx.Response(200, content=b"\xff\xd8\xffJPEG")
            if req.url.path == "/api/v1/jobs/j1/reader/regions":
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "data": {
                            "items": [
                                {"item_id": "i1", "source": {"page": 1}, "translated": {"page": 1}},
                                {"item_id": "i2", "source": {"page": 2}, "translated": {"page": 2}},
                                {"item_id": "i3", "source": {"page": 2}, "translated": {"page": 2}},
                                {"item_id": "i4", "source": {"page": 3}, "translated": {"page": 3}},
                            ]
                        },
                    },
                )
            if req.url.path == "/api/v1/jobs/j1/reader/metadata":
                return httpx.Response(200, json={"code": 0, "data": {"source": {"page_count": 3}}})
            return httpx.Response(404, json={"code": 40400, "message": "not found"})

        mock = MockTransportClient(handler)
        mock.bind_loop()
        _, _, tools = create_server(client=mock.client)

        sbs = await tools["retainpdf_download_artifact"](
            job_id="j1", artifact="side_by_side_pdf", output_path=str(tmp_path / "sbs.pdf")
        )
        assert sbs["artifact"] == "side-by-side"
        assert sbs["bytes"] == 8
        assert sbs["sha256"] == hashlib.sha256(b"%PDF-sbs").hexdigest()

        md = await tools["retainpdf_read_markdown"](
            job_id="j1", offset_chars=4, max_chars=6, include_images_manifest=True
        )
        assert md["content"] == "456789"
        assert md["next_offset_chars"] == 10
        assert md["has_more"] is True
        assert md["image_count"] == 1

        img = await tools["retainpdf_download_markdown_image"](
            job_id="j1", image_path="fig1.png", output_path=str(tmp_path / "fig1.png")
        )
        assert img["bytes"] == 4

        with pytest.raises(RetainPdfApiError, match="invalid_path"):
            await tools["retainpdf_download_markdown_image"](job_id="j1", image_path="../secret.png")

        prev = await tools["retainpdf_render_page_preview"](
            job_id="j1", page=2, kind="source", dpi=150, output_path=str(tmp_path / "p2.jpg")
        )
        assert prev["page"] == 2
        assert prev["kind"] == "source"
        assert prev["bytes"] == 7

        regions = await tools["retainpdf_get_reader_regions"](
            job_id="j1", page_start=2, page_end=2, limit=1, offset=1, include_metadata=True
        )
        assert regions["total"] == 4
        assert regions["filtered_total"] == 2
        assert len(regions["items"]) == 1
        assert regions["items"][0]["item_id"] == "i3"
        assert regions["has_more"] is False
        assert regions["metadata"]["source"]["page_count"] == 3

        await mock.aclose()

    asyncio.run(scenario())


def test_domain_f_glossaries_and_confirm_guard(tmp_path: Path) -> None:
    async def scenario() -> None:
        csv_file = tmp_path / "terms.csv"
        csv_file.write_text("source,target\nattention,注意力\n", encoding="utf-8")
        xlsx_file = tmp_path / "terms.xlsx"
        xlsx_file.write_bytes(b"PK\x03\x04fake-xlsx")
        deleted_called = False

        def handler(req: httpx.Request) -> httpx.Response:
            nonlocal deleted_called
            if req.url.path == "/api/v1/glossaries/parse-csv":
                return httpx.Response(200, json={"code": 0, "data": {"entries": [{"source": "attention", "target": "注意力"}]}})
            if req.url.path == "/api/v1/glossaries/parse-xlsx":
                body = json.loads(req.content)
                assert base64.b64decode(body["content_base64"]) == b"PK\x03\x04fake-xlsx"
                return httpx.Response(200, json={"code": 0, "data": {"entries": [{"source": "token", "target": "词元"}]}})
            if req.url.path == "/api/v1/glossaries" and req.method == "POST":
                body = json.loads(req.content)
                assert body["entries"][0]["source"] == "attention"
                return httpx.Response(200, json={"code": 0, "data": {"glossary_id": "g1", "name": body["name"]}})
            if req.url.path == "/api/v1/glossaries/import":
                return httpx.Response(200, json={"code": 0, "data": {"glossary_id": "g2", "entry_count": 1}})
            if req.url.path == "/api/v1/glossaries/g1/export.csv":
                return httpx.Response(200, content="source,target\nattention,注意力\n".encode("utf-8"))
            if req.url.path == "/api/v1/glossaries/g1" and req.method == "GET":
                return httpx.Response(200, json={"code": 0, "data": {"glossary_id": "g1", "name": "ML", "entry_count": 1}})
            if req.url.path == "/api/v1/glossaries/g1" and req.method == "DELETE":
                deleted_called = True
                return httpx.Response(200, json={"code": 0, "data": {"glossary_id": "g1"}})
            return httpx.Response(404, json={"code": 40400, "message": "not found"})

        mock = MockTransportClient(handler)
        mock.bind_loop()
        _, _, tools = create_server(client=mock.client)

        created = await tools["retainpdf_upsert_glossary"](name="ML", csv_file_path=str(csv_file))
        assert created["glossary_id"] == "g1"
        imported = await tools["retainpdf_upsert_glossary"](name="ML-XLSX", mode="import", xlsx_file_path=str(xlsx_file))
        assert imported["glossary_id"] == "g2"

        exported = await tools["retainpdf_export_glossary"](glossary_id="g1")
        assert "attention,注意力" in exported["csv_text"]

        # confirm=False returns dry-run and does NOT call DELETE
        dry = await tools["retainpdf_delete_glossary"](glossary_id="g1", confirm=False)
        assert dry["confirmation_required"] is True
        assert dry["dry_run"] is True
        assert deleted_called is False

        # confirm=True executes DELETE
        await tools["retainpdf_delete_glossary"](glossary_id="g1", confirm=True)
        assert deleted_called is True

        await mock.aclose()

    asyncio.run(scenario())


def test_domain_g_source_documents_and_health_ai_probe(tmp_path: Path, monkeypatch: Any) -> None:
    async def scenario() -> None:
        # Simulate dual-install: Lite port file has no ai_port, stale Classic port file has ai_port.
        appdata = tmp_path / "AppData"
        (appdata / "retain-pdf-lite-desktop").mkdir(parents=True)
        (appdata / "retain-pdf-desktop").mkdir(parents=True)
        (appdata / "retain-pdf-lite-desktop" / "runtime-ports.json").write_text(
            json.dumps({"version": 1, "api_port": 41000, "api_base": "http://127.0.0.1:41000"}),
            encoding="utf-8",
        )
        (appdata / "retain-pdf-desktop" / "runtime-ports.json").write_text(
            json.dumps({"version": 1, "api_port": 41999, "api_base": "http://127.0.0.1:41999", "ai_port": 41998}),
            encoding="utf-8",
        )
        monkeypatch.delenv("RETAINPDF_RUNTIME_PORTS_FILE", raising=False)
        monkeypatch.setattr("retainpdf_mcp.config.sys.platform", "win32")
        monkeypatch.setenv("APPDATA", str(appdata))

        def handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/health":
                return httpx.Response(200, json={"code": 0, "data": {"status": "up", "db": "ok"}})
            if req.url.path == "/api/v1/capabilities":
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "data": {
                            "desktop_credentials": {
                                "has_paddle_token": True,
                                "has_translation_api_key": True,
                            }
                        },
                    },
                )
            if req.url.path == "/api/v1/documents/doc1" and req.method == "GET":
                return httpx.Response(
                    200,
                    json={"code": 0, "data": {"document_id": "doc1", "title": "Paper", "active_job_id": "j1"}},
                )
            if req.url.path == "/api/v1/documents/doc1/translate" and req.method == "POST":
                return httpx.Response(200, json={"code": 0, "data": {"job_id": "j-doc1", "status": "queued"}})
            if req.url.path == "/api/v1/documents/doc1/source.pdf" and req.method == "GET":
                return httpx.Response(200, content=b"%PDF-source")
            return httpx.Response(404, json={"code": 40400, "message": "not found"})

        mock = MockTransportClient(handler)
        mock.bind_loop()
        _, _, tools = create_server(client=mock.client)

        health = await tools["retainpdf_health"](include_ai_probe=True)
        assert health["status"] == "up"
        assert health["ai_service"]["status"] == "retired"
        assert health["ai_service"]["retired"] is True
        assert health["ai_service"]["enabled"] is False
        assert health["ai_service"]["translation_affected"] is False

        doc = await tools["retainpdf_get_document"](document_id="doc1")
        assert doc["active_job_id"] == "j1"

        tr_doc = await tools["retainpdf_translate_document"](document_id="doc1")
        assert tr_doc["job_id"] == "j-doc1"

        dl = await tools["retainpdf_download_document_media"](
            document_id="doc1", media="source.pdf", output_path=str(tmp_path / "src.pdf")
        )
        assert dl["media"] == "source.pdf"
        assert dl["bytes"] == 11

        await mock.aclose()

    asyncio.run(scenario())


def test_permission_profile_runtime_guards_on_mixed_tools() -> None:
    async def scenario() -> None:
        ro_client = RetainPdfClient(_make_settings(permission_profile="readonly"))
        _, _, ro_tools = create_server(client=ro_client)
        with pytest.raises(PermissionError, match="permission_denied"):
            await ro_tools["retainpdf_manage_ocr_job"](job_id="o1", action="cancel")
        with pytest.raises(PermissionError, match="permission_denied"):
            await ro_tools["retainpdf_translate_pdf"](file_path="a.pdf")

        std_client = RetainPdfClient(_make_settings(permission_profile="standard"))
        _, _, std_tools = create_server(client=std_client)
        with pytest.raises(PermissionError, match="permission_denied"):
            await std_tools["retainpdf_delete_glossary"](glossary_id="g1", confirm=True)

    asyncio.run(scenario())


def test_raw_api_escape_hatch_gating_traversal_redaction_and_confirm() -> None:
    async def scenario() -> None:
        def handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/api/v1/custom/probe":
                return httpx.Response(
                    200,
                    json={"code": 0, "data": {"ok": True, "api_key": "sk-secret1234567890"}},
                )
            if req.url.path == "/api/v1/custom/item" and req.method == "DELETE":
                return httpx.Response(200, json={"code": 0, "data": {"deleted": True}})
            return httpx.Response(404, json={"code": 40400, "message": "not found"})

        # Disabled by default -> raises PermissionError
        disabled_client = RetainPdfClient(_make_settings(permission_profile="full", allow_raw_api=False))
        _, _, disabled_tools = create_server(client=disabled_client)
        with pytest.raises(PermissionError, match="permission_denied"):
            await disabled_tools["retainpdf_api_request"](method="GET", path="/api/v1/custom/probe")

        # Enabled under full + allow_raw_api=True
        enabled_settings = _make_settings(permission_profile="full", allow_raw_api=True)
        mock = MockTransportClient(handler, settings=enabled_settings)
        mock.bind_loop()
        _, _, tools = create_server(client=mock.client)

        # Reject non-/api/v1/* prefix and traversal
        with pytest.raises(RetainPdfApiError, match="invalid_raw_api_path"):
            await tools["retainpdf_api_request"](method="GET", path="/health")
        with pytest.raises(RetainPdfApiError, match="path_traversal_rejected"):
            await tools["retainpdf_api_request"](method="GET", path="/api/v1/jobs/../../etc/passwd")
        with pytest.raises(RetainPdfApiError, match="path_traversal_rejected"):
            await tools["retainpdf_api_request"](method="GET", path="/api/v1/%2e%2e/secret")
        with pytest.raises(ValueError, match="encrypted_credential_rejected"):
            await tools["retainpdf_api_request"](
                method="POST", path="/api/v1/custom/probe", body={"token": "safe:v1:abc"}
            )

        # Redacts secret fields in JSON response
        res = await tools["retainpdf_api_request"](method="GET", path="/api/v1/custom/probe")
        assert res["ok"] is True
        assert res["api_key"] == "[REDACTED]"

        # DELETE requires confirm=True
        dry = await tools["retainpdf_api_request"](method="DELETE", path="/api/v1/custom/item", confirm=False)
        assert dry["confirmation_required"] is True
        done = await tools["retainpdf_api_request"](method="DELETE", path="/api/v1/custom/item", confirm=True)
        assert done["deleted"] is True

        await mock.aclose()

    asyncio.run(scenario())


def test_mcp_tool_error_preserves_actionable_messages_and_hides_ctx() -> None:
    async def scenario() -> None:
        from mcp.types import CallToolRequestParams

        # 1. Verify ctx is stripped from wrapped tool schemas (e.g. retainpdf_wait_for_job).
        def fail_handler(req: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("connection refused")

        mock = MockTransportClient(
            fail_handler,
            settings=_make_settings(api_base_auto=False, permission_profile="readonly"),
        )
        mock.bind_loop()
        server, _, _ = create_server(client=mock.client)

        listed = {t.name: t for t in await server.list_tools()}
        wait_schema = getattr(listed["retainpdf_wait_for_job"], "input_schema", None) or getattr(
            listed["retainpdf_wait_for_job"], "inputSchema", {}
        )
        assert "ctx" not in wait_schema.get("properties", {})

        # 2. Calling a tool over MCP protocol returns isError=True with actionable [desktop_unreachable] text.
        if hasattr(server, "_handle_call_tool"):
            res = await server._handle_call_tool(
                None, CallToolRequestParams(name="retainpdf_health", arguments={})
            )
            assert res.is_error is True
            err_text = res.content[0].text
            assert "[desktop_unreachable]" in err_text
            assert "Start the RetainPDF desktop application" in err_text

            # 3. Runtime PermissionError on a mixed tool also surfaces cleanly via ToolError.
            perm_res = await server._handle_call_tool(
                None,
                CallToolRequestParams(
                    name="retainpdf_manage_ocr_job",
                    arguments={"job_id": "ocr-1", "action": "cancel"},
                ),
            )
            assert perm_res.is_error is True
            assert "permission_denied" in perm_res.content[0].text
        else:
            with pytest.raises(Exception, match="desktop_unreachable"):
                await server.call_tool("retainpdf_health", {})

        await mock.aclose()

    asyncio.run(scenario())


def test_list_documents_client_side_query() -> None:
    async def scenario() -> None:
        def handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/api/v1/documents" and req.method == "GET":
                assert "q" not in req.url.params
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "data": {
                            "documents": [
                                {
                                    "document_id": "d1",
                                    "title": "Quantum Hall Effect",
                                    "source_filename": "qhe.pdf",
                                    "doi": "10.1000/qhe",
                                    "tags": ["physics"],
                                },
                                {
                                    "document_id": "d2",
                                    "title": "Classical Mechanics",
                                    "source_filename": "cm.pdf",
                                    "doi": "10.1000/cm",
                                    "tags": ["textbook"],
                                },
                            ],
                            "total": 2,
                        },
                    },
                )
            return httpx.Response(404, json={"code": 40400, "message": "not found"})

        mock = MockTransportClient(handler)
        mock.bind_loop()
        _, _, tools = create_server(client=mock.client)

        # list_documents filters client-side when query is provided (does not send dead ?q=)
        filtered = await tools["retainpdf_list_documents"](query="quantum")
        assert filtered["total"] == 1
        assert [d["document_id"] for d in filtered["documents"]] == ["d1"]
        assert filtered["filtered_by_query"] == "quantum"

        # Tag match also works client-side
        by_tag = await tools["retainpdf_list_documents"](query="TEXTBOOK")
        assert [d["document_id"] for d in by_tag["documents"]] == ["d2"]

        await mock.aclose()

    asyncio.run(scenario())


def test_batch_translate_glob_semantics_and_edge_cases(tmp_path: Path) -> None:
    async def scenario() -> None:
        (tmp_path / "root.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
        (tmp_path / "selected").mkdir()
        (tmp_path / "selected" / "one.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
        (tmp_path / "selected" / "alpha.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
        (tmp_path / "selected" / "sub").mkdir()
        (tmp_path / "selected" / "sub" / "two.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
        (tmp_path / "selected" / "sub" / "deep").mkdir()
        (tmp_path / "selected" / "sub" / "deep" / "four.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
        (tmp_path / "neighbor").mkdir()
        (tmp_path / "neighbor" / "three.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
        (tmp_path / "empty_dir").mkdir()

        def handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/api/v1/capabilities":
                return httpx.Response(
                    200,
                    json={"code": 0, "data": {"desktop_credentials": {"has_paddle_token": True, "has_translation_api_key": True}}},
                )
            if req.url.path == "/api/v1/uploads":
                return httpx.Response(200, json={"code": 0, "data": {"upload_id": "up-1"}})
            if req.url.path == "/api/v1/jobs":
                return httpx.Response(200, json={"code": 0, "data": {"job_id": "j-1", "status": "queued"}})
            return httpx.Response(404, json={"code": 40400, "message": "not found"})

        mock = MockTransportClient(handler)
        mock.bind_loop()
        _, _, tools = create_server(client=mock.client)

        async def rel_submitted(pattern: str) -> list[str]:
            res = await tools["retainpdf_batch_translate_pdfs"](directory=str(tmp_path), glob_pattern=pattern)
            assert res["failed"] == 0
            return [Path(item["file_path"]).relative_to(tmp_path.resolve()).as_posix() for item in res["items"]]

        assert await rel_submitted("*.pdf") == ["root.pdf"]
        assert await rel_submitted("selected/*.pdf") == ["selected/alpha.pdf", "selected/one.pdf"]
        assert await rel_submitted("selected\\*.pdf") == ["selected/alpha.pdf", "selected/one.pdf"]
        assert await rel_submitted("selected/**/*.pdf") == [
            "selected/alpha.pdf",
            "selected/one.pdf",
            "selected/sub/deep/four.pdf",
            "selected/sub/two.pdf",
        ]
        assert await rel_submitted("**/*.pdf") == [
            "neighbor/three.pdf",
            "root.pdf",
            "selected/alpha.pdf",
            "selected/one.pdf",
            "selected/sub/deep/four.pdf",
            "selected/sub/two.pdf",
        ]

        with pytest.raises(RetainPdfApiError, match="no_files_matched"):
            await tools["retainpdf_batch_translate_pdfs"](directory=str(tmp_path / "empty_dir"), glob_pattern="*.pdf")
        with pytest.raises(RetainPdfApiError, match="invalid_glob_pattern"):
            await tools["retainpdf_batch_translate_pdfs"](directory=str(tmp_path), glob_pattern="../outside/*.pdf")

        await mock.aclose()

    asyncio.run(scenario())


def test_install_skills_allowlist_retired_migration_and_verify(tmp_path: Path) -> None:
    import install_skills as installer

    repo_root = Path(__file__).resolve().parent.parent
    assert installer.verify_skills(repo_root / "skills", repo_root / "mcp") == 0
    assert installer.ACTIVE_SKILL_IDS == (
        "retainpdf-translate",
        "retainpdf-quality-and-rerender",
        "retainpdf-ops-and-glossary",
    )
    assert installer.RETIRED_SKILL_IDS == ("retainpdf-library-and-qa",)

    # Non-RetainPDF skills are strictly rejected by retired inspection
    with pytest.raises(ValueError, match="non-retired or non-RetainPDF"):
        installer.inspect_retired_install(tmp_path, "paperquay-library-manage")

    # Install into a destination that has a PaperQuay skill + user-modified retired skill
    dest = tmp_path / "skills-dest"
    pq_dir = dest / "paperquay-library-manage"
    pq_dir.mkdir(parents=True)
    (pq_dir / "SKILL.md").write_text("---\nname: paperquay-library-manage\n---\nPaperQuay", encoding="utf-8")

    modified_retired = dest / "retainpdf-library-and-qa"
    modified_retired.mkdir(parents=True)
    (modified_retired / "SKILL.md").write_text("custom user edits", encoding="utf-8")

    rc = installer.install_skills(
        skills_root=repo_root / "skills",
        dest_root=dest,
        mode="copy",
        requested_skills=None,
        force=False,
        dry_run=False,
        prune_retired=True,
    )
    assert rc == 0
    for sid in installer.ACTIVE_SKILL_IDS:
        assert (dest / sid / "SKILL.md").is_file()
    # PaperQuay skill and user-modified retired skill MUST be preserved!
    assert (pq_dir / "SKILL.md").read_text(encoding="utf-8").endswith("PaperQuay")
    assert (modified_retired / "SKILL.md").read_text(encoding="utf-8") == "custom user edits"

    # Unmodified official retired copy IS safely pruned when --prune-retired is passed
    official_dest = tmp_path / "skills-official"
    official_pq = official_dest / "paperquay-knowledge-search"
    official_pq.mkdir(parents=True)
    (official_pq / "SKILL.md").write_text("PaperQuay search", encoding="utf-8")
    official_retired = official_dest / "retainpdf-library-and-qa"
    official_retired.mkdir(parents=True)
    # Match an official fingerprint via monkeypatch-free lookup check
    sample_bytes = b"official retired body\n"
    sample_hash = hashlib.sha256(sample_bytes).hexdigest()
    (official_retired / "SKILL.md").write_bytes(sample_bytes)
    orig_hashes = installer.RETIRED_SKILL_OFFICIAL_SHA256["retainpdf-library-and-qa"]
    try:
        installer.RETIRED_SKILL_OFFICIAL_SHA256["retainpdf-library-and-qa"] = orig_hashes | {sample_hash}
        assert installer.inspect_retired_install(official_dest, "retainpdf-library-and-qa") == "official"
        statuses = installer.migrate_retired_skills(official_dest, prune_retired=True, dry_run=False)
        assert statuses == {"retainpdf-library-and-qa": "official"}
        assert not official_retired.exists()
        assert (official_pq / "SKILL.md").read_text(encoding="utf-8") == "PaperQuay search"
    finally:
        installer.RETIRED_SKILL_OFFICIAL_SHA256["retainpdf-library-and-qa"] = orig_hashes

    # Requesting a retired skill explicitly raises ValueError
    with pytest.raises(ValueError, match="Retired skill"):
        installer.discover_skill_dirs(repo_root / "skills", ["retainpdf-library-and-qa"])
