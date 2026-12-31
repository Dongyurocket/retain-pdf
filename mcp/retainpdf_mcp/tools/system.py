"""Domain A: System health, capabilities, OCR providers, credential validation, and runtime assets."""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

import httpx

from ..client import RetainPdfApiError, RetainPdfClient
from ..config import read_runtime_ports_entries, redact_secrets, reject_safe_storage_value
from ..permissions import PermissionTier, require_permission
from . import FastMCP, register_tool


def _entry_api_base(entry: dict[str, Any]) -> str:
    base = str(entry.get("api_base") or "").strip().rstrip("/")
    if base:
        return base
    api_port = entry.get("api_port")
    if isinstance(api_port, int) and 0 < api_port < 65536:
        return f"http://127.0.0.1:{api_port}"
    return ""


async def _probe_ai_service_summary(active_api_base: str = "") -> dict[str, Any]:
    """Report companion AI service state cleanly; in RetainPDF Lite the AI sidecar is retired."""
    norm_active = str(active_api_base or "").strip().rstrip("/")
    entries = read_runtime_ports_entries()
    matched_entry: dict[str, Any] | None = None
    if norm_active:
        for entry in entries:
            if _entry_api_base(entry) == norm_active:
                matched_entry = entry
                break
    elif entries:
        matched_entry = entries[0]

    ai_port: int | None = None
    if matched_entry is not None:
        port = matched_entry.get("ai_port")
        if isinstance(port, int) and 0 < port < 65536:
            ai_port = port

    if ai_port is None:
        return {
            "known": False,
            "enabled": False,
            "retired": True,
            "status": "retired",
            "translation_affected": False,
            "message": (
                "Built-in AI Q&A service is retired in RetainPDF Lite; "
                "PDF OCR, translation, and rendering capabilities are unaffected."
            ),
        }

    ai_base = f"http://127.0.0.1:{ai_port}"
    try:
        async with httpx.AsyncClient(base_url=ai_base, timeout=1.5, trust_env=False) as probe:
            resp = await probe.get("/healthz")
            if resp.status_code == 200:
                return {
                    "known": True,
                    "enabled": True,
                    "retired": False,
                    "reachable": True,
                    "ai_base": ai_base,
                    "translation_affected": False,
                    "detail": resp.json(),
                }
            return {
                "known": True,
                "enabled": True,
                "retired": False,
                "reachable": False,
                "ai_base": ai_base,
                "status_code": resp.status_code,
                "translation_affected": False,
            }
    except Exception:
        return {
            "known": True,
            "enabled": True,
            "retired": False,
            "reachable": False,
            "ai_base": ai_base,
            "translation_affected": False,
        }


def register_system_tools(
    server: FastMCP,
    client: RetainPdfClient,
    registry: dict[str, Callable[..., Any]],
) -> None:
    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_health",
        tier=PermissionTier.READ,
        read_only=True,
        idempotent=True,
    )
    async def retainpdf_health(include_ai_probe: bool = False) -> dict[str, Any]:
        """Check whether the local RetainPDF Rust API is healthy and return active connection info.

        When include_ai_probe=True on RetainPDF Lite, reports ai_service.status='retired' with
        translation_affected=False without degrading core translation health.
        """
        require_permission(client.get_settings().permission_profile, PermissionTier.READ, "retainpdf_health")
        data = await client.json("GET", "/health")
        if isinstance(data, dict):
            result = dict(data)
            result.setdefault("active_api_base", client.active_api_base)
            if include_ai_probe:
                existing_ai = result.get("ai_service")
                if isinstance(existing_ai, dict):
                    ai_info = dict(existing_ai)
                    ai_info.setdefault("translation_affected", False)
                    result["ai_service"] = ai_info
                else:
                    result["ai_service"] = await _probe_ai_service_summary(client.active_api_base)
            return result
        return {"health": data, "active_api_base": client.active_api_base}

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_get_capabilities",
        tier=PermissionTier.READ,
        read_only=True,
        idempotent=True,
    )
    async def retainpdf_get_capabilities(refresh: bool = False) -> dict[str, Any]:
        """Inspect local RetainPDF capabilities: desktop_credentials readiness, rpr_fit/scan_ocr, provider limits, and runtime assets."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.READ,
            "retainpdf_get_capabilities",
        )
        return await client.get_capabilities(refresh=refresh)

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_list_ocr_providers",
        tier=PermissionTier.READ,
        read_only=True,
        idempotent=True,
    )
    async def retainpdf_list_ocr_providers() -> Any:
        """List OCR providers supported by the connected local RetainPDF service."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.READ,
            "retainpdf_list_ocr_providers",
        )
        return await client.json("GET", "/api/v1/providers/ocr")

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_validate_provider",
        tier=PermissionTier.READ,
        read_only=True,
        idempotent=True,
        open_world=True,
    )
    async def retainpdf_validate_provider(
        provider: str,
        action: str = "validate",
        token: str = "",
        api_key: str = "",
        base_url: str = "",
        model: str = "",
        model_version: str = "",
        api_protocol: str = "openai",
    ) -> dict[str, Any]:
        """Validate a Paddle/MinerU/DeepSeek provider credential or query DeepSeek account balance.

        provider: "paddle", "mineru", or "deepseek"
        action: "validate" (all providers) or "balance" (deepseek only)
        """
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.READ,
            "retainpdf_validate_provider",
        )
        prov = str(provider or "").strip().lower()
        act = str(action or "validate").strip().lower()
        if prov not in ("paddle", "mineru", "deepseek"):
            raise RetainPdfApiError(
                f"Unsupported provider {provider!r}; expected 'paddle', 'mineru', or 'deepseek'.",
                error_code="invalid_provider",
            )
        if act not in ("validate", "balance"):
            raise RetainPdfApiError(
                f"Unsupported action {action!r}; expected 'validate' or 'balance'.",
                error_code="invalid_action",
            )
        if act == "balance" and prov != "deepseek":
            raise RetainPdfApiError(
                "action='balance' is only supported when provider='deepseek'.",
                error_code="invalid_action",
            )

        reject_safe_storage_value(token, "token")
        reject_safe_storage_value(api_key, "api_key")

        s = client.get_settings()
        supplied = str(token or api_key or "").strip()
        if not supplied:
            if prov == "paddle":
                supplied = s.paddle_token or os.environ.get("RETAIN_PADDLE_API_TOKEN", "").strip()
            elif prov == "mineru":
                supplied = s.mineru_token or os.environ.get("RETAIN_MINERU_API_TOKEN", "").strip()
            elif prov == "deepseek":
                supplied = s.deepseek_api_key or os.environ.get("RETAIN_TRANSLATION_API_KEY", "").strip()

        if not supplied:
            caps = await client.get_capabilities_best_effort() or {}
            creds = caps.get("desktop_credentials") if isinstance(caps.get("desktop_credentials"), dict) else {}
            ready_flag = {
                "paddle": bool(creds.get("has_paddle_token")),
                "mineru": bool(creds.get("has_mineru_token")),
                "deepseek": bool(creds.get("has_translation_api_key")),
            }[prov]
            return {
                "ok": False,
                "status": "credential_required_for_probe",
                "provider": prov,
                "action": act,
                "desktop_credential_configured": ready_flag,
                "message": (
                    f"The Rust {prov} probe endpoint requires an explicit credential in the request body. "
                    + (
                        "Desktop backend already reports this credential ready for jobs via credential_ref."
                        if ready_flag
                        else "No credential was found in MCP settings/env or desktop backend."
                    )
                ),
            }

        if prov == "paddle":
            body: dict[str, Any] = {"paddle_token": supplied}
            if base_url.strip():
                body["base_url"] = base_url.strip()
            endpoint = "/api/v1/providers/paddle/validate-token"
        elif prov == "mineru":
            body = {"mineru_token": supplied}
            if base_url.strip():
                body["base_url"] = base_url.strip()
            if model_version.strip():
                body["model_version"] = model_version.strip()
            endpoint = "/api/v1/providers/mineru/validate-token"
        else:
            body = {"api_key": supplied}
            effective_base = base_url.strip() or s.deepseek_base_url
            effective_model = model.strip() or s.deepseek_model
            if effective_base:
                body["base_url"] = effective_base
            if act == "validate":
                if effective_model:
                    body["model"] = effective_model
                if api_protocol.strip():
                    body["api_protocol"] = api_protocol.strip()
                endpoint = "/api/v1/providers/deepseek/validate-token"
            else:
                endpoint = "/api/v1/providers/deepseek/balance"

        resp = await client.json("POST", endpoint, json=body)
        return redact_secrets(resp, (supplied, *s.secret_values()))

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_list_runtime_assets",
        tier=PermissionTier.READ,
        read_only=True,
        idempotent=True,
    )
    async def retainpdf_list_runtime_assets() -> Any:
        """List local runtime assets (fonts, typst, rpr_fit, scan_ocr) and their readiness state."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.READ,
            "retainpdf_list_runtime_assets",
        )
        return await client.json("GET", "/api/v1/runtime-assets")

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_download_runtime_assets",
        tier=PermissionTier.WRITE,
        read_only=False,
        idempotent=True,
        open_world=True,
    )
    async def retainpdf_download_runtime_assets(
        asset_ids: list[str] | None = None,
    ) -> Any:
        """Trigger server-side download of optional runtime assets (e.g. ['rpr_fit', 'scan_ocr'])."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.WRITE,
            "retainpdf_download_runtime_assets",
        )
        body: dict[str, Any] = {}
        if asset_ids is not None:
            body["asset_ids"] = [str(a).strip() for a in asset_ids if str(a).strip()]
        return await client.json("POST", "/api/v1/runtime-assets/download", json=body)
