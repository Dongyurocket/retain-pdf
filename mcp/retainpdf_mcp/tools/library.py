"""Domain G (Lite): Minimal source-document lookup, direct re-translation, and source/cover media."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..client import RetainPdfApiError, RetainPdfClient, encode_path_segment
from ..permissions import PermissionTier, require_permission
from . import Context, FastMCP, download_job_artifact, normalize_artifact_name, register_tool
from .jobs import _wait_for_job_impl


def register_library_tools(
    server: FastMCP,
    client: RetainPdfClient,
    registry: dict[str, Callable[..., Any]],
) -> None:
    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_list_documents",
        tier=PermissionTier.READ,
        read_only=True,
        idempotent=True,
    )
    async def retainpdf_list_documents(
        limit: int = 20,
        offset: int = 0,
        query: str = "",
        reading_status: str = "",
        tag: str = "",
        collection_id: str = "",
        job_id: str = "",
    ) -> Any:
        """List source documents in the local RetainPDF catalog, optionally filtered by job_id or client-side query.

        When query is non-empty, applies a client-side case-insensitive substring filter over title,
        source_filename, doi, and tags (the Rust /api/v1/documents route does not accept a server-side q param).
        """
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.READ,
            "retainpdf_list_documents",
        )
        norm_query = str(query or "").strip().lower()
        page_limit = max(1, min(int(limit), 100))
        page_offset = max(0, int(offset))

        params: dict[str, Any] = {
            "limit": 100 if norm_query else page_limit,
            "offset": 0 if norm_query else page_offset,
        }
        for key, value in (
            ("reading_status", reading_status),
            ("tag", tag),
            ("collection_id", collection_id),
            ("job_id", job_id),
        ):
            if str(value or "").strip():
                params[key] = str(value).strip()
        data = await client.json("GET", "/api/v1/documents", params=params)
        if not norm_query or not isinstance(data, dict) or not isinstance(data.get("documents"), list):
            return data

        def _matches(doc: Any) -> bool:
            if not isinstance(doc, dict):
                return False
            fields = [
                str(doc.get("title") or ""),
                str(doc.get("source_filename") or ""),
                str(doc.get("doi") or ""),
            ]
            tags = doc.get("tags")
            if isinstance(tags, list):
                fields.extend(str(t) for t in tags)
            return any(norm_query in f.lower() for f in fields)

        matched = [doc for doc in data["documents"] if _matches(doc)]
        return {
            **data,
            "documents": matched[page_offset : page_offset + page_limit],
            "total": len(matched),
            "filtered_by_query": query.strip(),
        }

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_get_document",
        tier=PermissionTier.READ,
        read_only=True,
        idempotent=True,
    )
    async def retainpdf_get_document(document_id: str) -> Any:
        """Read a source document record and its active_job_id metadata."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.READ,
            "retainpdf_get_document",
        )
        normalized_id = str(document_id or "").strip()
        if not normalized_id:
            raise RetainPdfApiError("document_id is required", error_code="invalid_argument")
        return await client.json("GET", f"/api/v1/documents/{encode_path_segment(normalized_id)}")

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_translate_document",
        tier=PermissionTier.WRITE,
        read_only=False,
        idempotent=True,
    )
    async def retainpdf_translate_document(
        document_id: str,
        workflow: str = "book",
        provider: str = "paddle",
        model: str = "",
        base_url: str = "",
        mode: str = "sci",
        math_mode: str = "direct_typst",
        language: str = "ch",
        page_ranges: str = "",
        render_mode: str = "auto",
        render_engine: str = "",
        translation_engine: str = "",
        glossary_id: str = "",
        glossary_entries: list[dict[str, Any]] | None = None,
        rule_profile_name: str = "",
        custom_rules_text: str = "",
        skip_title_translation: bool = False,
        reasoning_effort: str = "",
        context_mode: str = "",
        glossary_mode: str = "",
        memory_mode: str = "",
        temperature: float | None = None,
        top_p: float | None = None,
        max_retries: int | None = None,
        start_page: int | None = None,
        end_page: int | None = None,
        workers: int = 0,
        batch_size: int = 1,
        compile_workers: int = 0,
        timeout_seconds: int = 1800,
        ocr_options: dict[str, Any] | None = None,
        translation_options: dict[str, Any] | None = None,
        render_options: dict[str, Any] | None = None,
        idempotency_key: str = "",
        wait_for_completion: bool = False,
        wait_timeout_seconds: int = 180,
        download_artifacts: list[str] | None = None,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        """Start a new translation job directly for an existing source document without re-uploading its PDF."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.WRITE,
            "retainpdf_translate_document",
        )
        normalized_id = str(document_id or "").strip()
        if not normalized_id:
            raise RetainPdfApiError("document_id is required", error_code="invalid_argument")

        caps = await client.get_capabilities_best_effort()
        payload = client.build_job_payload(
            workflow=workflow,
            provider=provider,
            model=model,
            base_url=base_url,
            mode=mode,
            math_mode=math_mode,
            language=language,
            page_ranges=page_ranges,
            render_mode=render_mode,
            render_engine=render_engine,
            translation_engine=translation_engine,
            glossary_id=glossary_id,
            glossary_entries=glossary_entries,
            rule_profile_name=rule_profile_name,
            custom_rules_text=custom_rules_text,
            skip_title_translation=skip_title_translation,
            reasoning_effort=reasoning_effort,
            context_mode=context_mode,
            glossary_mode=glossary_mode,
            memory_mode=memory_mode,
            temperature=temperature,
            top_p=top_p,
            max_retries=max_retries,
            start_page=start_page,
            end_page=end_page,
            workers=workers,
            batch_size=batch_size,
            compile_workers=compile_workers,
            timeout_seconds=timeout_seconds,
            ocr_options=ocr_options,
            translation_options=translation_options,
            render_options=render_options,
            capabilities=caps,
        )
        job = await client.json(
            "POST",
            f"/api/v1/documents/{encode_path_segment(normalized_id)}/translate",
            json=payload,
            idempotency_key=idempotency_key,
        )
        if not wait_for_completion:
            return job
        s = client.get_settings()
        job_id = str(job.get("job_id", "")) if isinstance(job, dict) else ""
        result: dict[str, Any] = {"document_id": normalized_id, "job": job}
        if job_id:
            final = await _wait_for_job_impl(
                client,
                job_id,
                timeout_seconds=wait_timeout_seconds if wait_timeout_seconds > 0 else timeout_seconds,
                poll_interval_seconds=s.poll_interval_seconds,
                compact=True,
                ctx=ctx,
            )
            result["final"] = final
            if download_artifacts and isinstance(final, dict) and final.get("status") == "succeeded":
                result["downloads"] = [
                    await download_job_artifact(client, job_id, normalize_artifact_name(art))
                    for art in download_artifacts
                ]
        return result

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_download_document_media",
        tier=PermissionTier.READ,
        read_only=True,
        idempotent=True,
    )
    async def retainpdf_download_document_media(
        document_id: str,
        media: str = "source.pdf",
        output_path: str = "",
    ) -> dict[str, Any]:
        """Download a source document's original PDF ('source.pdf'), 'cover', or 'thumbnail'."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.READ,
            "retainpdf_download_document_media",
        )
        normalized_id = str(document_id or "").strip()
        if not normalized_id:
            raise RetainPdfApiError("document_id is required", error_code="invalid_argument")
        norm_media = str(media or "source.pdf").strip().lower()
        media_map = {
            "source": ("source.pdf", ".pdf"),
            "source.pdf": ("source.pdf", ".pdf"),
            "cover": ("cover", "-cover.jpg"),
            "thumbnail": ("thumbnail", "-thumbnail.jpg"),
        }
        if norm_media not in media_map:
            raise RetainPdfApiError(
                f"Invalid media {media!r}; expected 'source.pdf', 'cover', or 'thumbnail'.",
                error_code="invalid_argument",
            )
        route_leaf, suffix = media_map[norm_media]
        dl = await client.download_stream(
            f"/api/v1/documents/{encode_path_segment(normalized_id)}/{route_leaf}",
            output_path=output_path,
            default_filename=f"{normalized_id}{suffix}",
        )
        return {"document_id": normalized_id, "media": route_leaf, **dl}
