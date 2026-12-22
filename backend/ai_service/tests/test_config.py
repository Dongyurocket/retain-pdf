import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient

from retainpdf_ai.agent import AskResult, RetrievalAgent
from retainpdf_ai.app import build_app
from retainpdf_ai.config import load_settings


ENV_KEYS = [
    "RETAIN_AI_API_KEYS",
    "RETAIN_AI_RUST_API_KEY",
    "RETAIN_AI_LLM_API_KEY",
    "RETAIN_TRANSLATION_API_KEY",
    "RETAIN_AI_LLM_BASE_URL",
    "RETAIN_DEFAULT_TRANSLATION_BASE_URL",
    "RETAIN_AI_LLM_MODEL",
    "RETAIN_DEFAULT_TRANSLATION_MODEL",
    "RETAIN_AI_LLM_URL",
]


def _clear_env(monkeypatch):
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def test_load_settings_falls_back_to_translation_key_and_defaults(monkeypatch):
    _clear_env(monkeypatch)
    monkeypatch.setenv("RETAIN_AI_API_KEYS", "desktop-api-key")
    monkeypatch.setenv("RETAIN_AI_RUST_API_KEY", "desktop-rust-key")
    monkeypatch.setenv("RETAIN_TRANSLATION_API_KEY", "sk-translation-secret")
    monkeypatch.setenv("RETAIN_DEFAULT_TRANSLATION_BASE_URL", "https://proxy.example/v1/")
    monkeypatch.setenv("RETAIN_DEFAULT_TRANSLATION_MODEL", "deepseek-chat")

    settings = load_settings()
    assert settings.llm_api_key == "sk-translation-secret"
    assert settings.llm_base_url == "https://proxy.example/v1"
    assert settings.llm_model == "deepseek-chat"
    # Settings repr must never leak secret keys.
    rendered = repr(settings)
    assert "sk-translation-secret" not in rendered
    assert "desktop-api-key" not in rendered
    assert "desktop-rust-key" not in rendered


def test_load_settings_prefers_explicit_ai_env_over_translation_fallback(monkeypatch):
    _clear_env(monkeypatch)
    monkeypatch.setenv("RETAIN_AI_LLM_API_KEY", "sk-ai-secret")
    monkeypatch.setenv("RETAIN_TRANSLATION_API_KEY", "sk-translation-secret")
    monkeypatch.setenv("RETAIN_AI_LLM_BASE_URL", "https://ai.example/v1/")
    monkeypatch.setenv("RETAIN_DEFAULT_TRANSLATION_BASE_URL", "https://proxy.example/v1")
    monkeypatch.setenv("RETAIN_AI_LLM_MODEL", "deepseek-reasoner")
    monkeypatch.setenv("RETAIN_DEFAULT_TRANSLATION_MODEL", "deepseek-chat")
    monkeypatch.setenv("RETAIN_AI_LLM_URL", "https://ai.example/full/chat")

    settings = load_settings()
    assert settings.llm_api_key == "sk-ai-secret"
    assert settings.llm_base_url == "https://ai.example/v1"
    assert settings.llm_model == "deepseek-reasoner"
    assert settings.llm_url == "https://ai.example/full/chat"
    assert "sk-ai-secret" not in repr(settings)


def test_load_settings_ignores_whitespace_only_ai_key_and_uses_fallback(monkeypatch):
    _clear_env(monkeypatch)
    monkeypatch.setenv("RETAIN_AI_LLM_API_KEY", "   ")
    monkeypatch.setenv("RETAIN_TRANSLATION_API_KEY", "  sk-fallback-secret  ")
    monkeypatch.setenv("RETAIN_AI_LLM_BASE_URL", "  ")
    monkeypatch.setenv("RETAIN_AI_LLM_MODEL", "  ")

    settings = load_settings()
    assert settings.llm_api_key == "sk-fallback-secret"
    assert settings.llm_base_url == "https://api.deepseek.com/v1"
    assert settings.llm_model == "deepseek-flash"


def test_ask_succeeds_without_request_key_via_translation_key_fallback(monkeypatch):
    _clear_env(monkeypatch)
    monkeypatch.setenv("RETAIN_AI_API_KEYS", "test-key")
    monkeypatch.setenv("RETAIN_TRANSLATION_API_KEY", "sk-hidden-translation-secret")

    class StubAgent(RetrievalAgent):
        def __init__(self):
            pass

        def ask(self, question, *, document_id="", job_id="", on_event=None, chat_fn=None, history=None):
            return AskResult(answer=f"已回答:{question}", citations=[], tool_trace=[], rounds=1)

    settings = load_settings()
    client = TestClient(build_app(settings, agent=StubAgent()))
    response = client.post(
        "/v1/ask",
        json={"question": "无需传明文 key"},
        headers={"X-API-Key": "test-key"},
    )
    assert response.status_code == 200
    assert response.json()["data"]["answer"] == "已回答:无需传明文 key"
    assert "sk-hidden-translation-secret" not in response.text
