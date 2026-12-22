"""Shared helpers and MCP SDK v1/v2 compatibility shims for RetainPDF tool modules."""

from __future__ import annotations

from collections.abc import Callable
import functools
from typing import Any

try:
    from mcp.server.fastmcp import Context, FastMCP
    from mcp.server.fastmcp.exceptions import ToolError
except ModuleNotFoundError:  # mcp>=2 renamed FastMCP to MCPServer
    from mcp.server.mcpserver import Context, MCPServer as FastMCP
    from mcp.server.mcpserver.exceptions import ToolError

from ..client import RetainPdfApiError, RetainPdfClient, encode_path_segment
from ..permissions import PermissionTier, is_tool_allowed, make_annotations

ARTIFACT_ALIASES: dict[str, str] = {
    "side_by_side": "side-by-side",
    "side_by_side_pdf": "side-by-side",
    "bilingual": "side-by-side",
    "bilingual_pdf": "side-by-side",
    "bundle": "download",
    "zip": "download",
    "normalized_document": "normalized-document",
    "normalization_report": "normalization-report",
}


def normalize_artifact_name(artifact: str) -> str:
    raw = str(artifact or "download").strip()
    return ARTIFACT_ALIASES.get(raw.lower(), raw)


async def download_job_artifact(
    client: RetainPdfClient,
    job_id: str,
    artifact: str = "download",
    output_path: str = "",
    *,
    include_job_dir: bool = False,
) -> dict[str, Any]:
    normalized_job_id = str(job_id or "").strip()
    if not normalized_job_id:
        raise RetainPdfApiError("job_id is required", error_code="invalid_argument")
    norm_artifact = normalize_artifact_name(artifact)
    encoded_job = encode_path_segment(normalized_job_id)

    endpoints: dict[str, tuple[str, str, dict[str, Any] | None]] = {
        "pdf": (f"/api/v1/jobs/{encoded_job}/pdf", ".pdf", None),
        "side-by-side": (f"/api/v1/jobs/{encoded_job}/pdf/side-by-side", "-side-by-side.pdf", None),
        "markdown": (f"/api/v1/jobs/{encoded_job}/markdown", ".md", {"raw": "true"}),
        "download": (f"/api/v1/jobs/{encoded_job}/download", ".zip", None),
        "normalized-document": (f"/api/v1/jobs/{encoded_job}/normalized-document", ".json", None),
        "normalization-report": (f"/api/v1/jobs/{encoded_job}/normalization-report", ".json", None),
        "cover": (f"/api/v1/jobs/{encoded_job}/cover", ".jpg", None),
        "thumbnail": (f"/api/v1/jobs/{encoded_job}/thumbnail", ".jpg", None),
    }
    if norm_artifact in endpoints:
        endpoint, suffix, params = endpoints[norm_artifact]
    else:
        endpoint = f"/api/v1/jobs/{encoded_job}/artifacts/{encode_path_segment(norm_artifact)}"
        suffix = ""
        params = {"include_job_dir": "true"} if include_job_dir else None

    safe_name = norm_artifact.replace("/", "_").replace("\\", "_")
    default_filename = f"{normalized_job_id}-{safe_name}{suffix}"
    downloaded = await client.download_stream(
        endpoint,
        output_path=output_path,
        default_filename=default_filename,
        params=params,
    )
    return {
        "job_id": normalized_job_id,
        "artifact": norm_artifact,
        "path": downloaded["path"],
        "bytes": downloaded["bytes"],
        "sha256": downloaded["sha256"],
    }


def compact_job_view(job: Any) -> Any:
    """Distill a verbose JobDetailView into a clean LLM-friendly summary."""
    if not isinstance(job, dict):
        return job
    snapshot = job.get("stage_snapshot") if isinstance(job.get("stage_snapshot"), dict) else {}
    compact: dict[str, Any] = {
        "job_id": job.get("job_id"),
        "workflow": job.get("workflow"),
        "status": job.get("status"),
        "display_stage": snapshot.get("display_stage") or snapshot.get("stage"),
        "stage": snapshot.get("stage"),
        "substage": snapshot.get("substage"),
        "stage_detail": snapshot.get("stage_detail"),
        "progress": snapshot.get("progress"),
        "stages": job.get("stages"),
        "timestamps": job.get("timestamps"),
        "actions": job.get("actions"),
        "artifacts_display": job.get("artifacts_display"),
        "book_summary": job.get("book_summary"),
        "failure_diagnostic": job.get("failure_diagnostic"),
        "error": job.get("error"),
        "compact": True,
    }
    for optional_key in (
        "trace_id",
        "provider_trace_id",
        "ocr_job",
        "glossary_summary",
        "normalization_summary",
    ):
        if job.get(optional_key) is not None:
            compact[optional_key] = job.get(optional_key)
    return compact


def register_tool(
    server: FastMCP,
    client: RetainPdfClient,
    registry: dict[str, Callable[..., Any]],
    *,
    name: str,
    tier: PermissionTier,
    read_only: bool = False,
    destructive: bool = False,
    idempotent: bool = False,
    open_world: bool = False,
    is_raw_api: bool = False,
    has_read_actions: bool = False,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Register a tool function onto the MCP server when permitted by the active profile."""
    if client._settings is not None:
        profile = client._settings.permission_profile
        allow_raw = client._settings.allow_raw_api
    else:
        import os
        from ..config import parse_bool

        profile = os.environ.get("RETAINPDF_MCP_PROFILE", "full").strip().lower() or "full"
        allow_raw = parse_bool(os.environ.get("RETAINPDF_MCP_ALLOW_RAW_API", ""), default=False)
    allowed = is_tool_allowed(
        profile,
        tier,
        is_raw_api=is_raw_api,
        allow_raw_api=allow_raw,
        has_read_actions=has_read_actions,
    )
    annotations = make_annotations(
        read_only=read_only,
        destructive=destructive,
        idempotent=idempotent,
        open_world=open_world,
    )

    def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        registry[name] = fn
        if allowed:
            @functools.wraps(fn)
            async def mcp_wrapper(*args: Any, **kwargs: Any) -> Any:
                try:
                    return await fn(*args, **kwargs)
                except (RetainPdfApiError, PermissionError, ValueError) as exc:
                    raise ToolError(str(exc)) from None

            server.tool(name=name, annotations=annotations)(mcp_wrapper)
        return fn

    return decorator


__all__ = [
    "Context",
    "FastMCP",
    "compact_job_view",
    "download_job_artifact",
    "normalize_artifact_name",
    "register_tool",
]
