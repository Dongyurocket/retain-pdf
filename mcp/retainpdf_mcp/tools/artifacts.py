"""Domain E: Artifact manifest, streaming downloads, paginated Markdown, images, page previews, and reader regions."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import quote

from ..client import RetainPdfApiError, RetainPdfClient, encode_path_segment
from ..permissions import PermissionTier, require_permission
from . import FastMCP, download_job_artifact, register_tool


def _validate_relative_asset_path(raw_path: str) -> str:
    cleaned = str(raw_path or "").strip().lstrip("/")
    if not cleaned:
        raise RetainPdfApiError("image_path is required", error_code="invalid_argument")
    if "\\" in cleaned or ".." in cleaned.split("/"):
        raise RetainPdfApiError("image_path must not contain '..' or backslashes", error_code="invalid_path")
    return cleaned


def register_artifact_tools(
    server: FastMCP,
    client: RetainPdfClient,
    registry: dict[str, Callable[..., Any]],
) -> None:
    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_get_artifacts_manifest",
        tier=PermissionTier.READ,
        read_only=True,
        idempotent=True,
    )
    async def retainpdf_get_artifacts_manifest(
        job_id: str,
        include_links: bool = False,
    ) -> Any:
        """List published artifacts and readiness state for a job (optionally with summary download links)."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.READ,
            "retainpdf_get_artifacts_manifest",
        )
        normalized_job_id = str(job_id or "").strip()
        if not normalized_job_id:
            raise RetainPdfApiError("job_id is required", error_code="invalid_argument")
        encoded = encode_path_segment(normalized_job_id)
        if not include_links:
            return await client.json("GET", f"/api/v1/jobs/{encoded}/artifacts-manifest")
        manifest, links = await asyncio.gather(
            client.json("GET", f"/api/v1/jobs/{encoded}/artifacts-manifest"),
            client.json("GET", f"/api/v1/jobs/{encoded}/artifacts"),
        )
        return {"job_id": normalized_job_id, "manifest": manifest, "artifacts": links}

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_download_artifact",
        tier=PermissionTier.READ,
        read_only=True,
        idempotent=True,
    )
    async def retainpdf_download_artifact(
        job_id: str,
        artifact: str = "download",
        output_path: str = "",
        include_job_dir: bool = False,
    ) -> dict[str, Any]:
        """Download a job artifact to local disk and return {job_id, artifact, path, bytes, sha256}.

        artifact supports: 'pdf', 'side-by-side', 'markdown', 'download' (zip bundle),
        'normalized-document', 'normalization-report', 'cover', 'thumbnail', or any artifact_key.
        """
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.READ,
            "retainpdf_download_artifact",
        )
        return await download_job_artifact(
            client,
            job_id,
            artifact,
            output_path,
            include_job_dir=include_job_dir,
        )

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_read_markdown",
        tier=PermissionTier.READ,
        read_only=True,
        idempotent=True,
    )
    async def retainpdf_read_markdown(
        job_id: str,
        offset_chars: int = 0,
        max_chars: int = 50000,
        include_images_manifest: bool = False,
    ) -> dict[str, Any]:
        """Read translated Markdown for a completed job with offset_chars chunking and optional image manifest."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.READ,
            "retainpdf_read_markdown",
        )
        normalized_job_id = str(job_id or "").strip()
        if not normalized_job_id:
            raise RetainPdfApiError("job_id is required", error_code="invalid_argument")
        encoded = encode_path_segment(normalized_job_id)
        start = max(0, int(offset_chars))
        limit = max(1, min(int(max_chars), 500000))

        images: list[Any] | None = None
        if include_images_manifest:
            doc = await client.json("GET", f"/api/v1/jobs/{encoded}/markdown/document")
            text = str(doc.get("content") or "") if isinstance(doc, dict) else ""
            images = doc.get("images") if isinstance(doc, dict) and isinstance(doc.get("images"), list) else []
        else:
            response = await client.request(
                "GET",
                f"/api/v1/jobs/{encoded}/markdown",
                params={"raw": "true"},
            )
            if response.status_code >= 400:
                client.unwrap(response)
            text = response.text

        chunk = text[start : start + limit]
        total_chars = len(text)
        next_offset = start + len(chunk)
        has_more = next_offset < total_chars
        result: dict[str, Any] = {
            "job_id": normalized_job_id,
            "content": chunk,
            "offset_chars": start,
            "returned_chars": len(chunk),
            "next_offset_chars": next_offset if has_more else None,
            "has_more": has_more,
            "truncated": has_more,
            "characters": total_chars,
        }
        if include_images_manifest:
            result["images"] = images or []
            result["image_count"] = len(images or [])
        return result

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_download_markdown_image",
        tier=PermissionTier.READ,
        read_only=True,
        idempotent=True,
    )
    async def retainpdf_download_markdown_image(
        job_id: str,
        image_path: str,
        output_path: str = "",
    ) -> dict[str, Any]:
        """Download an image referenced in translated Markdown to local disk for multimodal inspection."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.READ,
            "retainpdf_download_markdown_image",
        )
        normalized_job_id = str(job_id or "").strip()
        if not normalized_job_id:
            raise RetainPdfApiError("job_id is required", error_code="invalid_argument")
        rel_path = _validate_relative_asset_path(image_path)
        encoded_rel = "/".join(quote(seg, safe="") for seg in rel_path.split("/"))
        file_name = Path(rel_path).name or "image.png"
        dl = await client.download_stream(
            f"/api/v1/jobs/{encode_path_segment(normalized_job_id)}/markdown/images/{encoded_rel}",
            output_path=output_path,
            default_filename=f"{normalized_job_id}-img-{file_name}",
        )
        return {
            "job_id": normalized_job_id,
            "image_path": rel_path,
            **dl,
        }

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_render_page_preview",
        tier=PermissionTier.READ,
        read_only=True,
        idempotent=True,
    )
    async def retainpdf_render_page_preview(
        job_id: str,
        page: int,
        kind: str = "translated",
        width: int | None = None,
        dpi: int | None = None,
        output_path: str = "",
    ) -> dict[str, Any]:
        """Render a JPEG preview of one source or translated PDF page to disk for visual layout QA."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.READ,
            "retainpdf_render_page_preview",
        )
        normalized_job_id = str(job_id or "").strip()
        if not normalized_job_id:
            raise RetainPdfApiError("job_id is required", error_code="invalid_argument")
        page_num = int(page)
        if page_num < 1:
            raise RetainPdfApiError("page must be >= 1", error_code="invalid_argument")
        norm_kind = str(kind or "translated").strip().lower()
        if norm_kind not in ("source", "translated"):
            raise RetainPdfApiError(
                f"kind must be 'source' or 'translated', got {kind!r}",
                error_code="invalid_argument",
            )
        params: dict[str, Any] = {"kind": norm_kind}
        if width is not None and int(width) > 0:
            params["width"] = int(width)
        if dpi is not None and int(dpi) > 0:
            params["dpi"] = int(dpi)

        dl = await client.download_stream(
            f"/api/v1/jobs/{encode_path_segment(normalized_job_id)}/preview/pages/{page_num}",
            output_path=output_path,
            default_filename=f"{normalized_job_id}-page-{page_num}-{norm_kind}.jpg",
            params=params,
        )
        return {
            "job_id": normalized_job_id,
            "page": page_num,
            "kind": norm_kind,
            **dl,
        }

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_get_reader_regions",
        tier=PermissionTier.READ,
        read_only=True,
        idempotent=True,
    )
    async def retainpdf_get_reader_regions(
        job_id: str,
        page_start: int | None = None,
        page_end: int | None = None,
        limit: int = 100,
        offset: int = 0,
        include_metadata: bool = True,
    ) -> dict[str, Any]:
        """Read source/translated aligned blocks and PDF bbox coordinates with page range and pagination."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.READ,
            "retainpdf_get_reader_regions",
        )
        normalized_job_id = str(job_id or "").strip()
        if not normalized_job_id:
            raise RetainPdfApiError("job_id is required", error_code="invalid_argument")
        encoded = encode_path_segment(normalized_job_id)

        if include_metadata:
            regions_data, metadata_data = await asyncio.gather(
                client.json("GET", f"/api/v1/jobs/{encoded}/reader/regions"),
                client.json("GET", f"/api/v1/jobs/{encoded}/reader/metadata"),
            )
        else:
            regions_data = await client.json("GET", f"/api/v1/jobs/{encoded}/reader/regions")
            metadata_data = None

        all_items = regions_data.get("items", []) if isinstance(regions_data, dict) else []
        if not isinstance(all_items, list):
            all_items = []

        def _item_page(item: Any) -> int | None:
            if not isinstance(item, dict):
                return None
            for side in ("source", "translated"):
                box = item.get(side)
                if isinstance(box, dict) and isinstance(box.get("page"), int):
                    return box["page"]
            return None

        filtered: list[Any] = []
        for item in all_items:
            pg = _item_page(item)
            if page_start is not None and (pg is None or pg < int(page_start)):
                continue
            if page_end is not None and (pg is None or pg > int(page_end)):
                continue
            filtered.append(item)

        start_idx = max(0, int(offset))
        page_limit = max(1, min(int(limit), 500))
        sliced = filtered[start_idx : start_idx + page_limit]
        has_more = (start_idx + len(sliced)) < len(filtered)

        result: dict[str, Any] = {
            "job_id": normalized_job_id,
            "total": len(all_items),
            "filtered_total": len(filtered),
            "offset": start_idx,
            "limit": page_limit,
            "has_more": has_more,
            "items": sliced,
        }
        if page_start is not None:
            result["page_start"] = int(page_start)
        if page_end is not None:
            result["page_end"] = int(page_end)
        if include_metadata:
            result["metadata"] = metadata_data
        return result
