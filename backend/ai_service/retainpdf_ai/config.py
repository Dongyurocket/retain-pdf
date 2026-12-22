"""环境变量配置。所有凭证只走环境变量,代码与仓库不落任何密钥。"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _repo_root() -> Path:
    # backend/ai_service/retainpdf_ai/config.py -> 仓库根
    return Path(__file__).resolve().parents[3]


@dataclass(frozen=True)
class Settings:
    host: str = "127.0.0.1"
    port: int = 41100
    # 本服务自身的认证 key 集合(与 Rust API 同风格的 X-API-Key)
    api_keys: frozenset[str] = field(default_factory=frozenset, repr=False)
    # 调用 Rust API 用
    rust_api_base: str = "http://127.0.0.1:41000"
    rust_api_key: str = field(default="", repr=False)
    # LLM(DeepSeek 或兼容端点)
    llm_url: str = ""
    llm_base_url: str = "https://api.deepseek.com/v1"
    llm_model: str = "deepseek-flash"
    llm_api_key: str = field(default="", repr=False)
    llm_timeout_s: float = 60.0
    # agent 循环护栏
    max_tool_rounds: int = 6
    # B2 memory：近期窗口 / 超过则压缩 / MemoryView 字符上限
    memory_window_turns: int = 6
    memory_compress_after_turns: int = 12
    memory_max_chars: int = 24000
    # 任务产物根目录(data/jobs/<job_id>/...)
    data_root: Path = field(default_factory=lambda: _repo_root() / "data")


def _first_non_empty(*values: str) -> str:
    for value in values:
        cleaned = (value or "").strip()
        if cleaned:
            return cleaned
    return ""


def load_settings() -> Settings:
    api_keys = frozenset(
        key.strip()
        for key in os.environ.get("RETAIN_AI_API_KEYS", "").split(",")
        if key.strip()
    )
    data_root = os.environ.get("RETAIN_AI_DATA_ROOT", "").strip()
    llm_api_key = _first_non_empty(
        os.environ.get("RETAIN_AI_LLM_API_KEY", ""),
        os.environ.get("RETAIN_TRANSLATION_API_KEY", ""),
    )
    llm_base_url = _first_non_empty(
        os.environ.get("RETAIN_AI_LLM_BASE_URL", ""),
        os.environ.get("RETAIN_DEFAULT_TRANSLATION_BASE_URL", ""),
        "https://api.deepseek.com/v1",
    ).rstrip("/")
    llm_model = _first_non_empty(
        os.environ.get("RETAIN_AI_LLM_MODEL", ""),
        os.environ.get("RETAIN_DEFAULT_TRANSLATION_MODEL", ""),
        "deepseek-flash",
    )
    llm_url = os.environ.get("RETAIN_AI_LLM_URL", "").strip()
    return Settings(
        host=os.environ.get("RETAIN_AI_HOST", "127.0.0.1"),
        port=int(os.environ.get("RETAIN_AI_PORT", "41100")),
        api_keys=api_keys,
        rust_api_base=os.environ.get("RETAIN_AI_RUST_API_BASE", "http://127.0.0.1:41000").rstrip("/"),
        rust_api_key=os.environ.get("RETAIN_AI_RUST_API_KEY", "").strip(),
        llm_url=llm_url,
        llm_base_url=llm_base_url,
        llm_model=llm_model,
        llm_api_key=llm_api_key,
        llm_timeout_s=float(os.environ.get("RETAIN_AI_LLM_TIMEOUT_S", "60")),
        max_tool_rounds=int(os.environ.get("RETAIN_AI_MAX_TOOL_ROUNDS", "6")),
        memory_window_turns=int(os.environ.get("RETAIN_AI_MEMORY_WINDOW_TURNS", "6")),
        memory_compress_after_turns=int(os.environ.get("RETAIN_AI_MEMORY_COMPRESS_AFTER_TURNS", "12")),
        memory_max_chars=int(os.environ.get("RETAIN_AI_MEMORY_MAX_CHARS", "24000")),
        data_root=Path(data_root) if data_root else _repo_root() / "data",
    )
