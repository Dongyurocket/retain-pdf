from __future__ import annotations

import hashlib
import json
import re
from typing import Any
from typing import Callable

import requests

from services.translation.artifacts import TranslationRunDiagnostics
from services.translation.artifacts import translation_run_diagnostics_scope
from services.translation.llm.shared import upstream_resilience
from services.translation.llm.shared.provider_runtime import request_chat_content
from retainpdf_translation_agent import AuthFailed
from retainpdf_translation_agent import ModelUnavailable
from retainpdf_translation_agent import NetworkFailed
from retainpdf_translation_agent import QuotaExhausted
from retainpdf_translation_agent import RateLimited
from retainpdf_translation_agent import RegionUnsupported

REQUEST_TIMEOUT_SECS = 300
TEMPERATURE = 0.0
TOOL_LABELS = {"submit_reading": "agent-read", "submit_review": "agent-review"}
PLAIN_LABEL = "agent-translate"
_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL)
ChatFn = Callable[..., str]


def _system_text(system: Any) -> str:
    if isinstance(system, str):
        return system
    return "\n\n".join(str(part.get("text") or "") for part in system or [] if isinstance(part, dict))


def _strict_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Convert a JSON schema to the strict subset accepted by chat-completions APIs."""
    result = dict(schema)
    properties = result.get("properties")
    if isinstance(properties, dict):
        required = set(result.get("required") or [])
        normalized: dict[str, Any] = {}
        for key, value in properties.items():
            child = _strict_schema(value) if isinstance(value, dict) else value
            if key not in required and isinstance(child, dict):
                child = {"anyOf": [child, {"type": "null"}]}
            normalized[key] = child
        result["properties"] = normalized
        result["required"] = list(properties)
        result["additionalProperties"] = False
    if isinstance(result.get("items"), dict):
        result["items"] = _strict_schema(result["items"])
    for key in ("anyOf", "oneOf", "allOf"):
        choices = result.get(key)
        if isinstance(choices, list):
            result[key] = [_strict_schema(choice) if isinstance(choice, dict) else choice for choice in choices]
    return result


def _tool_instruction(tool: dict) -> str:
    schema = json.dumps(tool.get("input_schema") or {}, ensure_ascii=False)
    return (
        f"Return one JSON object only, without a code fence. It is the `{tool['name']}` arguments "
        f"and must match this JSON Schema:\n{schema}"
    )


def openai_request(body: dict) -> tuple[list[dict[str, str]], dict | None, str, str | None]:
    """Convert the agent's Anthropic-shaped request into local chat-completions inputs."""
    tools = body.get("tools") or []
    choice = body.get("tool_choice") or {}
    if tools and (len(tools) != 1 or choice.get("type") != "tool"):
        raise ValueError("agent tool loop (search_book / lookup_term) is not supported over OpenAI-compatible APIs")
    tool = tools[0] if tools else None
    system = _system_text(body.get("system"))
    if tool is not None:
        instruction = _tool_instruction(tool)
        system = f"{system}\n\n{instruction}" if system else instruction
    messages: list[dict[str, str]] = [{"role": "system", "content": system}] if system else []
    for message in body.get("messages") or []:
        content = message.get("content")
        if not isinstance(content, str):
            content = "".join(str(part.get("text") or "") for part in content or [] if isinstance(part, dict))
        messages.append({"role": str(message.get("role") or "user"), "content": content})
    if tool is None:
        return messages, None, PLAIN_LABEL, None
    response_format = {
        "type": "json_schema",
        "json_schema": {
            "name": str(tool["name"]),
            "schema": _strict_schema(tool.get("input_schema") or {}),
            "strict": True,
        },
    }
    return messages, response_format, TOOL_LABELS.get(str(tool["name"]), PLAIN_LABEL), str(tool["name"])


def _decode_json(text: str) -> dict | None:
    text = (text or "").strip()
    match = _FENCE_RE.match(text)
    if match:
        text = match.group(1)
    try:
        data = json.loads(text)
    except ValueError:
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            return None
        try:
            data = json.loads(text[start : end + 1])
        except ValueError:
            return None
    return data if isinstance(data, dict) else None


def _drop_nulls(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _drop_nulls(item) for key, item in value.items() if item is not None}
    if isinstance(value, list):
        return [_drop_nulls(item) for item in value]
    return value


def anthropic_response(content: str, *, tool_name: str | None, usage: dict[str, int], stop_reason: str = "end_turn") -> dict:
    if tool_name is None:
        parts = [{"type": "text", "text": content}]
    else:
        data = _decode_json(content)
        data = _drop_nulls(data) if data is not None else None
        parts = ([{"type": "tool_use", "name": tool_name, "input": data}]
                 if data is not None else [{"type": "text", "text": content}])
    return {"content": parts, "stop_reason": stop_reason, "usage": usage}


def anthropic_usage_fields(token_usage: dict[str, Any]) -> dict[str, int]:
    prompt = int(token_usage.get("prompt_tokens") or 0)
    cached = int(token_usage.get("prompt_cache_hit_tokens") or 0)
    return {
        "input_tokens": max(0, prompt - cached),
        "cache_read_input_tokens": cached,
        "output_tokens": int(token_usage.get("completion_tokens") or 0),
    }


def _stop_error(error: BaseException) -> BaseException | None:
    status = upstream_resilience.http_status_of(error)
    code = upstream_resilience.business_failure_code(error)
    description = upstream_resilience.describe_upstream_error(error)
    if upstream_resilience.is_quota_error(error) or (status == 429 and code == "upstream_quota_exhausted"):
        return QuotaExhausted(f"model API HTTP {status}: {description}")
    if code == "upstream_model_unavailable":
        return ModelUnavailable(f"model API HTTP {status}: {description}")
    if code == "upstream_region_unsupported":
        return RegionUnsupported(f"model API HTTP {status}: {description}")
    if upstream_resilience.is_auth_error(error):
        return AuthFailed(f"model API HTTP {status}: {description}")
    if status is None and isinstance(error, (requests.ConnectionError, requests.Timeout)):
        return NetworkFailed(f"model API unreachable: {description}")
    if status in {429, 500, 502, 503, 504, 529} or isinstance(error, (requests.ConnectionError, requests.Timeout)):
        return RateLimited(f"model API still failing: {description}")
    return None


def make_openai_transport(
    *,
    api_key: str,
    model: str,
    base_url: str,
    run_diagnostics: TranslationRunDiagnostics | None = None,
    chat: ChatFn | None = None,
) -> Callable[[dict], dict]:
    """Bind the standard-library agent contract to the repository chat client."""
    if not api_key:
        raise AuthFailed("model API key is empty")
    send = chat or request_chat_content

    def transport(body: dict) -> dict:
        messages, response_format, label, tool_name = openai_request(body)
        diagnostics = TranslationRunDiagnostics(
            provider_family="translation_agent",
            model=model,
            base_url=base_url,
            configured_workers=1,
            configured_batch_size=0,
            configured_classify_batch_size=0,
        )
        digest = hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
        try:
            with translation_run_diagnostics_scope(diagnostics):
                content = send(
                    messages,
                    api_key=api_key,
                    model=model,
                    base_url=base_url,
                    temperature=TEMPERATURE,
                    response_format=response_format,
                    timeout=REQUEST_TIMEOUT_SECS,
                    request_label=f"{label} {digest[:12]}",
                )
        except Exception as error:  # noqa: BLE001 - map known failures to agent stop states
            stop = _stop_error(error)
            if stop is not None:
                raise stop from error
            raise
        token_usage = dict(diagnostics.build_summary().get("token_usage") or {})
        if run_diagnostics is not None:
            run_diagnostics.record_token_usage(token_usage)
        return anthropic_response(content, tool_name=tool_name, usage=anthropic_usage_fields(token_usage))

    return transport


__all__ = ["anthropic_response", "anthropic_usage_fields", "make_openai_transport", "openai_request"]