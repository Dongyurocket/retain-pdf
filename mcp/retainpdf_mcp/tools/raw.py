"""Optional gated escape hatch: retainpdf_api_request (strictly /api/v1/*, profile=full + allow_raw_api=True)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from urllib.parse import unquote

from ..client import RetainPdfApiError, RetainPdfClient
from ..config import redact_secrets, reject_safe_storage_value
from ..permissions import PermissionTier, confirmation_required_response, require_permission
from . import FastMCP, register_tool

_ALLOWED_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE"})


def _validate_api_v1_path(path: str) -> str:
    raw = str(path or "").strip()
    if not raw.startswith("/api/v1/"):
        raise RetainPdfApiError(
            f"Path {path!r} rejected: retainpdf_api_request strictly allows paths starting with '/api/v1/'.",
            error_code="invalid_raw_api_path",
        )
    if "://" in raw or "\\" in raw or "\r" in raw or "\n" in raw:
        raise RetainPdfApiError(
            f"Path {path!r} contains forbidden characters.",
            error_code="invalid_raw_api_path",
        )
    # Check both raw and percent-decoded segments for path traversal.
    for candidate in (raw, unquote(raw)):
        path_only = candidate.split("?", 1)[0]
        if "\\" in path_only:
            raise RetainPdfApiError(
                f"Path {path!r} contains forbidden backslash.",
                error_code="invalid_raw_api_path",
            )
        segments = path_only.split("/")
        if any(seg == ".." for seg in segments):
            raise RetainPdfApiError(
                f"Path {path!r} rejected: '..' traversal is not permitted.",
                error_code="path_traversal_rejected",
            )
        if not path_only.startswith("/api/v1/"):
            raise RetainPdfApiError(
                f"Decoded path {path!r} must stay under '/api/v1/'.",
                error_code="invalid_raw_api_path",
            )
    return raw


def register_raw_api_tools(
    server: FastMCP,
    client: RetainPdfClient,
    registry: dict[str, Callable[..., Any]],
) -> None:
    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_api_request",
        tier=PermissionTier.DESTRUCTIVE,
        read_only=False,
        destructive=True,
        is_raw_api=True,
    )
    async def retainpdf_api_request(
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
        body: Any = None,
        idempotency_key: str = "",
        confirm: bool = False,
    ) -> Any:
        """Gated raw escape hatch for experimental /api/v1/* endpoints.

        Only available when permission_profile='full' AND allow_raw_api=True (RETAINPDF_MCP_ALLOW_RAW_API=1).
        Enforces /api/v1/* prefix, blocks '..' traversal and safe:v1: ciphertext, requires confirm=True on DELETE,
        and redacts secrets in output/errors.
        """
        s = client.get_settings()
        require_permission(
            s.permission_profile,
            PermissionTier.DESTRUCTIVE,
            "retainpdf_api_request",
            is_raw_api=True,
            allow_raw_api=s.allow_raw_api,
        )

        norm_method = str(method or "").strip().upper()
        if norm_method not in _ALLOWED_METHODS:
            raise RetainPdfApiError(
                f"Unsupported HTTP method {method!r}; expected one of {sorted(_ALLOWED_METHODS)}.",
                error_code="invalid_method",
            )

        clean_path = _validate_api_v1_path(path)
        reject_safe_storage_value(params, "params")
        reject_safe_storage_value(body, "body")

        if norm_method == "DELETE" and not confirm:
            return confirmation_required_response(
                operation="raw_api_delete",
                target={"method": norm_method, "path": clean_path, "params": params},
                impact="Executes a raw HTTP DELETE against the local RetainPDF API.",
            )

        kwargs: dict[str, Any] = {}
        if params is not None:
            kwargs["params"] = params
        if body is not None:
            kwargs["json"] = body

        response = await client.request(
            norm_method,
            clean_path,
            idempotency_key=idempotency_key,
            **kwargs,
        )
        content_type = response.headers.get("content-type", "")
        if "application/json" in content_type.lower():
            data = client.unwrap(response)
            return redact_secrets(data, s.secret_values())
        if response.status_code >= 400:
            client.unwrap(response)
        text = response.text[:50000]
        return {
            "status_code": response.status_code,
            "content_type": content_type,
            "body": redact_secrets(text, s.secret_values()),
            "truncated": len(response.text) > 50000,
        }
