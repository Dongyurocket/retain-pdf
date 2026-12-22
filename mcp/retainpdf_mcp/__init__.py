"""RetainPDF MCP Server v2 modular package and backward-compatible exports."""

from __future__ import annotations

import asyncio
import sys
from typing import Any

import httpx

from .client import RetainPdfApiError, RetainPdfClient, default_client, encode_path_segment
from .config import (
    ALLOWLISTED_OCR_CREDENTIAL_REFS,
    ALLOWLISTED_TRANSLATION_CREDENTIAL_REF,
    DEFAULT_API_BASE,
    DEFAULT_DESKTOP_API_KEY,
    SAFE_STORAGE_PREFIX,
    Settings,
    _async_discover_api_base,
    _candidate_api_bases,
    _discover_api_base,
    _runtime_ports_files,
    load_settings,
    redact_secrets,
    reject_safe_storage_value,
)
from .permissions import PermissionProfile, PermissionTier
from .server import create_server, run_stdio
from .tools import FastMCP, download_job_artifact

# Backward-compatible module-level state synced with `default_client`.
_settings: Settings | None = None
_active_api_base: str = ""
_shared_client: httpx.AsyncClient | None = None
_shared_client_base: str = ""
_shared_client_key: str = ""
_shared_client_timeout: float = 0.0
_shared_client_loop: asyncio.AbstractEventLoop | None = None

default_client.bind_compat_module(sys.modules[__name__])


def _load_settings(argv: list[str] | None = None) -> Settings:
    return load_settings(argv)


def _get_settings() -> Settings:
    return default_client.get_settings()


def _headers(current: Settings | None = None) -> dict[str, str]:
    return default_client._headers(current)


async def _close_shared_client() -> None:
    await default_client.close_shared_client()


async def _get_client() -> httpx.AsyncClient:
    return await default_client.get_client()


async def _rediscover_api_base() -> bool:
    return await default_client.rediscover_api_base()


def _path(value: str) -> str:
    return encode_path_segment(value)


def _unwrap(response: httpx.Response) -> Any:
    return default_client.unwrap(response)


async def _request(method: str, path: str, **kwargs: Any) -> httpx.Response:
    return await default_client.request(method, path, **kwargs)


async def _json(method: str, path: str, **kwargs: Any) -> Any:
    return await default_client.json(method, path, **kwargs)


_orig_json = _json


async def _upload(file_path: str, developer_mode: bool = False) -> Any:
    return await default_client.upload_pdf(file_path, developer_mode)


async def _download(job_id: str, artifact: str = "download", output_path: str = "") -> dict[str, Any]:
    return await download_job_artifact(default_client, job_id, artifact, output_path)


def _job_payload(
    upload_id: str,
    workflow: str,
    provider: str,
    paddle_token: str,
    translation_api_key: str,
    model: str,
    base_url: str,
    mode: str,
    math_mode: str,
    language: str,
    page_ranges: str,
    render_mode: str,
    glossary_id: str,
    workers: int,
    batch_size: int,
    compile_workers: int,
    timeout_seconds: int,
    artifact_job_id: str,
    mineru_token: str = "",
    **extra: Any,
) -> dict[str, Any]:
    return default_client.build_job_payload(
        upload_id=upload_id,
        workflow=workflow,
        provider=provider,
        paddle_token=paddle_token,
        mineru_token=mineru_token,
        translation_api_key=translation_api_key,
        model=model,
        base_url=base_url,
        mode=mode,
        math_mode=math_mode,
        language=language,
        page_ranges=page_ranges,
        render_mode=render_mode,
        glossary_id=glossary_id,
        workers=workers,
        batch_size=batch_size,
        compile_workers=compile_workers,
        timeout_seconds=timeout_seconds,
        artifact_job_id=artifact_job_id,
        **extra,
    )


mcp, _client, _TOOLS = create_server(client=default_client)

# Re-export every tool function at package top-level for compatibility and static verification.
globals().update(_TOOLS)

__all__ = [
    "ALLOWLISTED_OCR_CREDENTIAL_REFS",
    "ALLOWLISTED_TRANSLATION_CREDENTIAL_REF",
    "DEFAULT_API_BASE",
    "DEFAULT_DESKTOP_API_KEY",
    "FastMCP",
    "PermissionProfile",
    "PermissionTier",
    "RetainPdfApiError",
    "RetainPdfClient",
    "SAFE_STORAGE_PREFIX",
    "Settings",
    "create_server",
    "default_client",
    "load_settings",
    "mcp",
    "redact_secrets",
    "reject_safe_storage_value",
    "run_stdio",
    *sorted(_TOOLS.keys()),
]
