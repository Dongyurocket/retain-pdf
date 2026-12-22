"""Domain D: Standalone OCR-only pipeline jobs (document.v1.json extraction)."""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..client import RetainPdfApiError, RetainPdfClient, _TRANSPORT_RETRY_ERRORS, encode_path_segment
from ..config import reject_safe_storage_value
from ..permissions import PermissionTier, require_permission
from . import FastMCP, compact_job_view, register_tool


def register_ocr_tools(
    server: FastMCP,
    client: RetainPdfClient,
    registry: dict[str, Callable[..., Any]],
) -> None:
    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_create_ocr_job",
        tier=PermissionTier.WRITE,
        read_only=False,
    )
    async def retainpdf_create_ocr_job(
        file_path: str = "",
        source_url: str = "",
        provider: str = "paddle",
        language: str = "ch",
        page_ranges: str = "",
        is_ocr: bool = False,
        disable_formula: bool = False,
        disable_table: bool = False,
        no_cache: bool = False,
        paddle_model: str = "",
        paddle_api_url: str = "",
        model_version: str = "",
        paddle_token: str = "",
        mineru_token: str = "",
        ocr_options: dict[str, Any] | None = None,
        timeout_seconds: int = 1800,
        developer_mode: bool = False,
    ) -> Any:
        """Create an OCR-only job (POST /api/v1/ocr/jobs multipart) to produce normalized document.v1.json."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.WRITE,
            "retainpdf_create_ocr_job",
        )
        reject_safe_storage_value(paddle_token, "paddle_token")
        reject_safe_storage_value(mineru_token, "mineru_token")
        reject_safe_storage_value(ocr_options, "ocr_options")

        has_file = bool(str(file_path or "").strip())
        has_url = bool(str(source_url or "").strip())
        if not has_file and not has_url:
            raise RetainPdfApiError(
                "Either file_path or source_url is required for retainpdf_create_ocr_job.",
                error_code="invalid_argument",
            )

        s = client.get_settings()
        prov = str(provider or "paddle").strip()
        prov_lower = prov.lower()

        fields: dict[str, str] = {
            "provider": prov,
            "language": str(language or "ch").strip(),
            "timeout_seconds": str(int(timeout_seconds)),
            "developer_mode": str(bool(developer_mode)).lower(),
        }
        if has_url:
            fields["source_url"] = source_url.strip()
        if page_ranges.strip():
            fields["page_ranges"] = page_ranges.strip()
        if is_ocr:
            fields["is_ocr"] = "true"
        if disable_formula:
            fields["disable_formula"] = "true"
        if disable_table:
            fields["disable_table"] = "true"
        if no_cache:
            fields["no_cache"] = "true"
        if paddle_model.strip():
            fields["paddle_model"] = paddle_model.strip()
        # Never send empty paddle_api_url (preserves auto-chunking).
        if paddle_api_url.strip():
            fields["paddle_api_url"] = paddle_api_url.strip()
        if model_version.strip():
            fields["model_version"] = model_version.strip()

        if prov_lower == "paddle":
            eff_token = (
                paddle_token.strip()
                or s.paddle_token
                or os.environ.get("RETAIN_PADDLE_API_TOKEN", "").strip()
            )
            if eff_token:
                fields["paddle_token"] = eff_token
        elif prov_lower == "mineru":
            eff_token = (
                mineru_token.strip()
                or s.mineru_token
                or os.environ.get("RETAIN_MINERU_API_TOKEN", "").strip()
            )
            if eff_token:
                fields["mineru_token"] = eff_token

        if isinstance(ocr_options, dict) and ocr_options:
            fields["ocr_options"] = json.dumps(ocr_options, ensure_ascii=False)

        if has_file:
            source = Path(file_path).expanduser().resolve()
            if not source.is_file():
                raise RetainPdfApiError(f"PDF file does not exist: {source}", error_code="file_not_found")
            if source.suffix.lower() != ".pdf":
                raise RetainPdfApiError(f"RetainPDF expects a .pdf file: {source}", error_code="invalid_file_type")
            with source.open("rb") as handle:
                http_client = await client.get_client()
                try:
                    response = await http_client.post(
                        "/api/v1/ocr/jobs",
                        files={"file": (source.name, handle, "application/pdf")},
                        data=fields,
                    )
                except _TRANSPORT_RETRY_ERRORS as exc:
                    if not await client.rediscover_api_base():
                        raise client._unreachable_error(exc) from exc
                    handle.seek(0)
                    http_client = await client.get_client()
                    response = await http_client.post(
                        "/api/v1/ocr/jobs",
                        files={"file": (source.name, handle, "application/pdf")},
                        data=fields,
                    )
            return client.unwrap(response)

        # source_url only: still send multipart/form-data since Rust route uses axum Multipart extractor.
        multipart_parts = [(k, (None, v)) for k, v in fields.items()]
        response = await client.request("POST", "/api/v1/ocr/jobs", files=multipart_parts)
        return client.unwrap(response)

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_list_ocr_jobs",
        tier=PermissionTier.READ,
        read_only=True,
        idempotent=True,
    )
    async def retainpdf_list_ocr_jobs(
        limit: int = 20,
        offset: int = 0,
        status: str = "",
        provider: str = "",
        query: str = "",
    ) -> Any:
        """List standalone OCR-only jobs."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.READ,
            "retainpdf_list_ocr_jobs",
        )
        params: dict[str, Any] = {"limit": max(1, min(int(limit), 100)), "offset": max(0, int(offset))}
        for key, value in (("status", status), ("provider", provider), ("q", query)):
            if str(value or "").strip():
                params[key] = str(value).strip()
        return await client.json("GET", "/api/v1/ocr/jobs", params=params)

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_get_ocr_job",
        tier=PermissionTier.READ,
        read_only=True,
        idempotent=True,
    )
    async def retainpdf_get_ocr_job(
        job_id: str,
        compact: bool = True,
        include_events: bool = False,
        include_manifest: bool = False,
        events_limit: int = 100,
    ) -> dict[str, Any]:
        """Read status for an OCR-only job, optionally including its event stream and artifacts manifest."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.READ,
            "retainpdf_get_ocr_job",
        )
        normalized_job_id = str(job_id or "").strip()
        if not normalized_job_id:
            raise RetainPdfApiError("job_id is required", error_code="invalid_argument")
        encoded = encode_path_segment(normalized_job_id)
        detail = await client.json("GET", f"/api/v1/ocr/jobs/{encoded}")
        view = compact_job_view(detail) if compact else detail
        if not include_events and not include_manifest:
            return view
        result: dict[str, Any] = {"job": view}
        if include_events:
            result["events"] = await client.json(
                "GET",
                f"/api/v1/ocr/jobs/{encoded}/events",
                params={"limit": max(1, min(int(events_limit), 1000)), "offset": 0},
            )
        if include_manifest:
            result["artifacts_manifest"] = await client.json(
                "GET", f"/api/v1/ocr/jobs/{encoded}/artifacts-manifest"
            )
        return result

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_manage_ocr_job",
        tier=PermissionTier.WRITE,
        read_only=False,
        has_read_actions=True,
    )
    async def retainpdf_manage_ocr_job(
        job_id: str,
        action: str,
        artifact_key: str = "",
        output_path: str = "",
        include_job_dir: bool = False,
    ) -> Any:
        """Manage an OCR-only job: cancel or download normalized outputs.

        action:
          - "cancel" (write): cancel a queued/running OCR job
          - "list_artifacts" (read): fetch artifacts + manifest
          - "download_normalized_document" (read): download document.v1.json
          - "download_normalization_report" (read): download normalization report JSON
          - "download_artifact" (read): download a registered artifact by artifact_key
        """
        normalized_job_id = str(job_id or "").strip()
        if not normalized_job_id:
            raise RetainPdfApiError("job_id is required", error_code="invalid_argument")
        act = str(action or "").strip().lower()
        encoded = encode_path_segment(normalized_job_id)
        profile = client.get_settings().permission_profile

        if act == "cancel":
            require_permission(profile, PermissionTier.WRITE, "retainpdf_manage_ocr_job", action="cancel")
            return await client.json("POST", f"/api/v1/ocr/jobs/{encoded}/cancel")

        require_permission(profile, PermissionTier.READ, "retainpdf_manage_ocr_job", action=act or "read")
        if act == "list_artifacts":
            artifacts = await client.json("GET", f"/api/v1/ocr/jobs/{encoded}/artifacts")
            manifest = await client.json("GET", f"/api/v1/ocr/jobs/{encoded}/artifacts-manifest")
            return {"job_id": normalized_job_id, "artifacts": artifacts, "artifacts_manifest": manifest}
        if act == "download_normalized_document":
            dl = await client.download_stream(
                f"/api/v1/ocr/jobs/{encoded}/normalized-document",
                output_path=output_path,
                default_filename=f"{normalized_job_id}-normalized-document.json",
            )
            return {"job_id": normalized_job_id, "artifact": "normalized-document", **dl}
        if act == "download_normalization_report":
            dl = await client.download_stream(
                f"/api/v1/ocr/jobs/{encoded}/normalization-report",
                output_path=output_path,
                default_filename=f"{normalized_job_id}-normalization-report.json",
            )
            return {"job_id": normalized_job_id, "artifact": "normalization-report", **dl}
        if act == "download_artifact":
            key = str(artifact_key or "").strip()
            if not key:
                raise RetainPdfApiError(
                    "artifact_key is required when action='download_artifact'.",
                    error_code="invalid_argument",
                )
            params = {"include_job_dir": "true"} if include_job_dir else None
            dl = await client.download_stream(
                f"/api/v1/ocr/jobs/{encoded}/artifacts/{encode_path_segment(key)}",
                output_path=output_path,
                default_filename=f"{normalized_job_id}-{key.replace('/', '_')}",
                params=params,
            )
            return {"job_id": normalized_job_id, "artifact": key, **dl}

        raise RetainPdfApiError(
            f"Unsupported OCR job action {action!r}; expected one of: cancel, list_artifacts, "
            "download_normalized_document, download_normalization_report, download_artifact.",
            error_code="invalid_action",
        )
