from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
import retainpdf_mcp as mcp_mod


def _make_settings(**overrides: Any) -> mcp_mod.Settings:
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
    return mcp_mod.Settings(**defaults)


def _reset_mcp_state(settings: mcp_mod.Settings) -> None:
    mcp_mod._settings = settings
    mcp_mod._active_api_base = settings.api_base
    mcp_mod._shared_client = None
    mcp_mod._shared_client_base = ""
    mcp_mod._shared_client_key = ""
    mcp_mod._shared_client_timeout = 0.0
    mcp_mod._shared_client_loop = None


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

        # Two sequential calls reuse the same AsyncClient instance.
        r1 = await mcp_mod._json("GET", "/health")
        r2 = await mcp_mod._json("GET", "/api/v1/jobs")
        assert r1 == {"base": "http://127.0.0.1:41000"}
        assert r2 == {"base": "http://127.0.0.1:41000"}
        assert created_bases == ["http://127.0.0.1:41000"]

        # Port dies -> automatic rediscovery switches to 41005 and retries once.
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


def test_reader_chat_uses_ai_ask_endpoint(monkeypatch: Any) -> None:
    async def scenario() -> None:
        _reset_mcp_state(_make_settings())
        captured: dict[str, Any] = {}

        async def fake_json(method: str, path: str, **kwargs: Any) -> Any:
            captured["method"] = method
            captured["path"] = path
            captured["json"] = kwargs.get("json")
            return {"answer": "ok", "citations": [], "conversation_id": "conv-1"}

        monkeypatch.setattr(mcp_mod, "_json", fake_json)
        res = await mcp_mod.retainpdf_reader_chat(
            job_id="job-123",
            message="核心结论是什么？",
            page=3,
            conversation_id="conv-1",
        )
        assert res["answer"] == "ok"
        assert captured["method"] == "POST"
        assert captured["path"] == "/api/v1/ai/ask"
        body = captured["json"]
        assert body["job_id"] == "job-123"
        assert body["conversation_id"] == "conv-1"
        assert body["stream"] is False
        assert "第 3 页" in body["question"]
        assert "核心结论是什么？" in body["question"]
        assert body["llm_model"] == "deepseek-flash"
        assert body["llm_api_key"] == "sk-deepseek"
        assert body["llm_base_url"] == "https://api.deepseek.com/v1"

    asyncio.run(scenario())
