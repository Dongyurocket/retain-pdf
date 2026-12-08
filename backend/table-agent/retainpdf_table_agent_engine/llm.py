"""Adapter to this repository's shared DeepSeek-compatible chat client."""
from __future__ import annotations

from typing import Any

from services.translation.llm.providers.deepseek.client import request_chat_content
from retainpdf_table_agent.contract import ChatResult

REQUEST_LABEL = "table-translate"
STRUCTURE_REQUEST_LABEL = "table-translate-structure"
_LABELS = {"table_structure": STRUCTURE_REQUEST_LABEL}
REQUEST_TIMEOUT_SECS = 180
REQUEST_MAX_ATTEMPTS = 2


def table_chat_fn(*, model: str, base_url: str, api_key: str, **_options: Any):
    def _call(messages: list[dict[str, Any]], *, purpose: str, response_format: dict | None = None) -> ChatResult:
        content = request_chat_content(
            messages,
            api_key=api_key,
            model=model,
            base_url=base_url,
            temperature=0.0,
            response_format=response_format,
            timeout=REQUEST_TIMEOUT_SECS,
            request_label=_LABELS.get(purpose, REQUEST_LABEL),
            max_attempts=REQUEST_MAX_ATTEMPTS,
        )
        return ChatResult(content=content)

    return _call


__all__ = ["REQUEST_LABEL", "STRUCTURE_REQUEST_LABEL", "table_chat_fn"]
