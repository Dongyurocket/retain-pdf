"""Domain G: Documents, direct re-translation, source/cover media, library books, deletions, and collections."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..client import RetainPdfApiError, RetainPdfClient, encode_path_segment
from ..permissions import PermissionTier, confirmation_required_response, require_permission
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
        """List documents in the local library, filtered by reading_status, tag, collection_id, or job_id.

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
        """Read a document record and its active_job_id metadata."""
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
        name="retainpdf_update_document",
        tier=PermissionTier.WRITE,
        read_only=False,
        idempotent=True,
    )
    async def retainpdf_update_document(
        document_id: str,
        title: str | None = None,
        reading_status: str | None = None,
        tags: list[str] | None = None,
        idempotency_key: str = "",
    ) -> Any:
        """Update document title, reading_status ('unread'|'reading'|'done'), or replace tags."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.WRITE,
            "retainpdf_update_document",
        )
        normalized_id = str(document_id or "").strip()
        if not normalized_id:
            raise RetainPdfApiError("document_id is required", error_code="invalid_argument")
        body: dict[str, Any] = {}
        if title is not None:
            body["title"] = title
        if reading_status is not None:
            norm_status = str(reading_status).strip().lower()
            if norm_status not in ("unread", "reading", "done"):
                raise RetainPdfApiError(
                    f"Invalid reading_status {reading_status!r}; expected 'unread', 'reading', or 'done'.",
                    error_code="invalid_argument",
                )
            body["reading_status"] = norm_status
        if tags is not None:
            body["tags"] = [str(t).strip() for t in tags if str(t).strip()]
        if not body:
            raise RetainPdfApiError(
                "At least one of title, reading_status, or tags must be provided.",
                error_code="invalid_argument",
            )
        return await client.json(
            "PATCH",
            f"/api/v1/documents/{encode_path_segment(normalized_id)}",
            json=body,
            idempotency_key=idempotency_key,
        )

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
        """Start a new translation job directly for an existing library document without re-uploading its PDF."""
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
        """Download a library document's source PDF ('source.pdf'), 'cover', or 'thumbnail'."""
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

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_delete_document_or_books",
        tier=PermissionTier.DESTRUCTIVE,
        read_only=False,
        destructive=True,
    )
    async def retainpdf_delete_document_or_books(
        document_id: str = "",
        job_id: str = "",
        job_ids: list[str] | None = None,
        force: bool = False,
        confirm: bool = False,
    ) -> dict[str, Any]:
        """Permanently delete a document (with all its jobs/uploads) or one/more library book jobs.

        Requires confirm=True. When confirm=False, inspects favorites protection and returns a dry-run preview.
        """
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.DESTRUCTIVE,
            "retainpdf_delete_document_or_books",
        )
        doc_id = str(document_id or "").strip()
        single_job = str(job_id or "").strip()
        batch_jobs = [str(j).strip() for j in (job_ids or []) if str(j).strip()]

        provided = sum(1 for x in (bool(doc_id), bool(single_job), bool(batch_jobs)) if x)
        if provided != 1:
            raise RetainPdfApiError(
                "Provide exactly one of document_id, job_id, or job_ids.",
                error_code="invalid_argument",
            )

        if not confirm:
            warnings: list[str] = []
            target: dict[str, Any] = {"force": bool(force)}
            if doc_id:
                target["document_id"] = doc_id
                try:
                    favs = await client.json("GET", "/api/v1/favorites", params={"document_id": doc_id})
                    fav_list = favs.get("favorites", []) if isinstance(favs, dict) else []
                    target["favorites_count"] = len(fav_list)
                    if fav_list:
                        warnings.append(
                            f"Document has {len(fav_list)} favorite(s); server will reject deletion with HTTP 409 unless favorites are removed first."
                        )
                except Exception:
                    pass
                impact = "Permanently deletes the document record, its associated jobs, uploads, and disk files."
            elif batch_jobs:
                target["job_ids"] = batch_jobs
                impact = f"Permanently deletes {len(batch_jobs)} library book job(s) and their disk artifacts."
            else:
                target["job_id"] = single_job
                impact = "Permanently deletes this library book job, child OCR jobs, and disk artifacts."

            if force:
                warnings.append("force=True will cancel/remove running jobs immediately.")
            return confirmation_required_response(
                operation="delete_document_or_books",
                target=target,
                impact=impact,
                warnings=warnings or None,
            )

        if doc_id:
            params = {"force": "true"} if force else None
            return await client.json(
                "DELETE",
                f"/api/v1/documents/{encode_path_segment(doc_id)}",
                params=params,
            )
        if batch_jobs:
            return await client.json(
                "POST",
                "/api/v1/library/books/delete",
                json={"ids": batch_jobs, "force": bool(force)},
            )
        params = {"force": "true"} if force else None
        return await client.json(
            "DELETE",
            f"/api/v1/library/books/{encode_path_segment(single_job)}",
            params=params,
        )

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_list_library_books",
        tier=PermissionTier.READ,
        read_only=True,
        idempotent=True,
    )
    async def retainpdf_list_library_books(
        limit: int = 20,
        offset: int = 0,
        query: str = "",
        status: str = "",
        provider: str = "",
        job_ids: list[str] | str | None = None,
        job_id: str = "",
    ) -> Any:
        """List processed library books or inspect a single book when job_id is given."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.READ,
            "retainpdf_list_library_books",
        )
        single = str(job_id or "").strip()
        if single:
            return await client.json("GET", f"/api/v1/library/books/{encode_path_segment(single)}")

        params: dict[str, Any] = {"limit": max(1, min(int(limit), 100)), "offset": max(0, int(offset))}
        for key, value in (("q", query), ("status", status), ("provider", provider)):
            if str(value or "").strip():
                params[key] = str(value).strip()
        if isinstance(job_ids, list):
            joined = ",".join(str(j).strip() for j in job_ids if str(j).strip())
            if joined:
                params["job_ids"] = joined
        elif isinstance(job_ids, str) and job_ids.strip():
            params["job_ids"] = job_ids.strip()
        return await client.json("GET", "/api/v1/library/books", params=params)

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_manage_collections",
        tier=PermissionTier.DESTRUCTIVE,
        read_only=False,
        destructive=True,
        has_read_actions=True,
    )
    async def retainpdf_manage_collections(
        action: str,
        collection_id: str = "",
        name: str = "",
        parent_id: str | None = None,
        sort_order: int | None = None,
        document_id: str = "",
        document_ids: list[str] | None = None,
        confirm: bool = False,
    ) -> Any:
        """Manage library collections (folders).

        action: 'list' [R], 'create' [W], 'update' [W], 'delete' [D, requires confirm=True],
        'add_documents' [W], or 'remove_document' [W].
        """
        act = str(action or "").strip().lower()
        profile = client.get_settings().permission_profile

        if act == "list":
            require_permission(profile, PermissionTier.READ, "retainpdf_manage_collections", action="list")
            return await client.json("GET", "/api/v1/collections")

        if act == "create":
            require_permission(profile, PermissionTier.WRITE, "retainpdf_manage_collections", action="create")
            norm_name = str(name or "").strip()
            if not norm_name:
                raise RetainPdfApiError("name is required for action='create'", error_code="invalid_argument")
            body: dict[str, Any] = {"name": norm_name}
            if parent_id is not None:
                body["parent_id"] = parent_id
            return await client.json("POST", "/api/v1/collections", json=body)

        cid = str(collection_id or "").strip()
        if not cid:
            raise RetainPdfApiError(
                f"collection_id is required for action={act!r}",
                error_code="invalid_argument",
            )
        encoded_cid = encode_path_segment(cid)

        if act == "update":
            require_permission(profile, PermissionTier.WRITE, "retainpdf_manage_collections", action="update")
            body = {}
            if str(name or "").strip():
                body["name"] = name.strip()
            if sort_order is not None:
                body["sort_order"] = int(sort_order)
            if not body:
                raise RetainPdfApiError(
                    "Provide name and/or sort_order for action='update'.",
                    error_code="invalid_argument",
                )
            return await client.json("PATCH", f"/api/v1/collections/{encoded_cid}", json=body)

        if act == "delete":
            require_permission(profile, PermissionTier.DESTRUCTIVE, "retainpdf_manage_collections", action="delete")
            if not confirm:
                return confirmation_required_response(
                    operation="delete_collection",
                    target={"collection_id": cid},
                    impact="Deletes the collection folder (documents inside are NOT deleted).",
                )
            return await client.json("DELETE", f"/api/v1/collections/{encoded_cid}")

        if act == "add_documents":
            require_permission(
                profile, PermissionTier.WRITE, "retainpdf_manage_collections", action="add_documents"
            )
            ids = [str(d).strip() for d in (document_ids or []) if str(d).strip()]
            if str(document_id or "").strip():
                ids.append(document_id.strip())
            if not ids:
                raise RetainPdfApiError(
                    "document_ids (or document_id) is required for action='add_documents'.",
                    error_code="invalid_argument",
                )
            return await client.json(
                "POST", f"/api/v1/collections/{encoded_cid}/documents", json={"document_ids": ids}
            )

        if act == "remove_document":
            require_permission(
                profile, PermissionTier.WRITE, "retainpdf_manage_collections", action="remove_document"
            )
            did = str(document_id or "").strip()
            if not did:
                raise RetainPdfApiError(
                    "document_id is required for action='remove_document'.",
                    error_code="invalid_argument",
                )
            return await client.json(
                "DELETE",
                f"/api/v1/collections/{encoded_cid}/documents/{encode_path_segment(did)}",
            )

        raise RetainPdfApiError(
            f"Unsupported collection action {action!r}; expected list, create, update, delete, add_documents, or remove_document.",
            error_code="invalid_action",
        )
