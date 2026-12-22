"""Domain C: Job diagnostics, translation item inspection, and single-block replay."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..client import RetainPdfApiError, RetainPdfClient, encode_path_segment
from ..permissions import PermissionTier, require_permission
from . import FastMCP, register_tool


def register_translation_debug_tools(
    server: FastMCP,
    client: RetainPdfClient,
    registry: dict[str, Callable[..., Any]],
) -> None:
    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_get_job_diagnostics",
        tier=PermissionTier.READ,
        read_only=True,
        idempotent=True,
    )
    async def retainpdf_get_job_diagnostics(job_id: str) -> dict[str, Any]:
        """Fetch structured failure/render diagnostics and translation quality diagnostics for a job."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.READ,
            "retainpdf_get_job_diagnostics",
        )
        normalized_job_id = str(job_id or "").strip()
        if not normalized_job_id:
            raise RetainPdfApiError("job_id is required", error_code="invalid_argument")
        encoded = encode_path_segment(normalized_job_id)
        job_diag = await client.json("GET", f"/api/v1/jobs/{encoded}/diagnostics")
        translation_diag: Any = None
        translation_diag_error: str | None = None
        try:
            translation_diag = await client.json("GET", f"/api/v1/jobs/{encoded}/translation/diagnostics")
        except RetainPdfApiError as exc:
            if exc.status_code == 404:
                translation_diag_error = "not_available_yet"
            else:
                translation_diag_error = str(exc)
        result: dict[str, Any] = {
            "job_id": normalized_job_id,
            "job_diagnostics": job_diag,
            "translation_diagnostics": translation_diag,
        }
        if translation_diag_error:
            result["translation_diagnostics_status"] = translation_diag_error
        return result

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_list_translation_items",
        tier=PermissionTier.READ,
        read_only=True,
        idempotent=True,
    )
    async def retainpdf_list_translation_items(
        job_id: str,
        limit: int = 20,
        offset: int = 0,
        page: int | None = None,
        final_status: str = "",
        error_type: str = "",
        route: str = "",
        query: str = "",
    ) -> Any:
        """List paginated translation debug items for a job, optionally filtered by page/status/error_type/route/q."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.READ,
            "retainpdf_list_translation_items",
        )
        normalized_job_id = str(job_id or "").strip()
        if not normalized_job_id:
            raise RetainPdfApiError("job_id is required", error_code="invalid_argument")
        params: dict[str, Any] = {"limit": max(1, min(int(limit), 200)), "offset": max(0, int(offset))}
        if page is not None:
            params["page"] = int(page)
        for key, value in (
            ("final_status", final_status),
            ("error_type", error_type),
            ("route", route),
            ("q", query),
        ):
            if str(value or "").strip():
                params[key] = str(value).strip()
        return await client.json(
            "GET",
            f"/api/v1/jobs/{encode_path_segment(normalized_job_id)}/translation/items",
            params=params,
        )

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_get_translation_item",
        tier=PermissionTier.READ,
        read_only=True,
        idempotent=True,
    )
    async def retainpdf_get_translation_item(job_id: str, item_id: str) -> Any:
        """Read full source, translated text, routing trace, and repair metadata for one translation item."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.READ,
            "retainpdf_get_translation_item",
        )
        normalized_job_id = str(job_id or "").strip()
        normalized_item_id = str(item_id or "").strip()
        if not normalized_job_id or not normalized_item_id:
            raise RetainPdfApiError("job_id and item_id are required", error_code="invalid_argument")
        return await client.json(
            "GET",
            f"/api/v1/jobs/{encode_path_segment(normalized_job_id)}/translation/items/{encode_path_segment(normalized_item_id)}",
        )

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_replay_translation_item",
        tier=PermissionTier.WRITE,
        read_only=False,
    )
    async def retainpdf_replay_translation_item(job_id: str, item_id: str) -> Any:
        """Surgically replay translation for a single untranslated or broken block without retranslating the whole document."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.WRITE,
            "retainpdf_replay_translation_item",
        )
        normalized_job_id = str(job_id or "").strip()
        normalized_item_id = str(item_id or "").strip()
        if not normalized_job_id or not normalized_item_id:
            raise RetainPdfApiError("job_id and item_id are required", error_code="invalid_argument")
        return await client.json(
            "POST",
            f"/api/v1/jobs/{encode_path_segment(normalized_job_id)}/translation/items/{encode_path_segment(normalized_item_id)}/replay",
        )
