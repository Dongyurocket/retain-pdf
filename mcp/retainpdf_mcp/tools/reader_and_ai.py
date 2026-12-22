"""Domain H: Cross-book FTS5 search, favorites + image assets, reader AI Q&A, and conversations."""

from __future__ import annotations

import mimetypes
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..client import RetainPdfApiError, RetainPdfClient, _TRANSPORT_RETRY_ERRORS, encode_path_segment
from ..config import reject_safe_storage_value
from ..permissions import PermissionTier, confirmation_required_response, require_permission
from . import FastMCP, register_tool


async def _upload_asset(client: RetainPdfClient, asset_file_path: str) -> Any:
    source = Path(asset_file_path).expanduser().resolve()
    if not source.is_file():
        raise RetainPdfApiError(f"Asset file does not exist: {source}", error_code="file_not_found")
    mime, _ = mimetypes.guess_type(source.name)
    content_type = mime or "application/octet-stream"
    with source.open("rb") as handle:
        http_client = await client.get_client()
        try:
            response = await http_client.post(
                "/api/v1/assets",
                files={"file": (source.name, handle, content_type)},
            )
        except _TRANSPORT_RETRY_ERRORS as exc:
            if not await client.rediscover_api_base():
                raise client._unreachable_error(exc) from exc
            handle.seek(0)
            http_client = await client.get_client()
            response = await http_client.post(
                "/api/v1/assets",
                files={"file": (source.name, handle, content_type)},
            )
    return client.unwrap(response)


def register_reader_and_ai_tools(
    server: FastMCP,
    client: RetainPdfClient,
    registry: dict[str, Callable[..., Any]],
) -> None:
    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_search",
        tier=PermissionTier.READ,
        read_only=True,
        idempotent=True,
    )
    async def retainpdf_search(
        query: str,
        limit: int = 20,
        document_id: str = "",
    ) -> Any:
        """Full-text FTS5 bilingual search across the library (or one document_id), returning anchored snippets."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.READ,
            "retainpdf_search",
        )
        q = str(query or "").strip()
        if not q:
            raise RetainPdfApiError("query is required", error_code="invalid_argument")
        params: dict[str, Any] = {"q": q, "limit": max(1, min(int(limit), 100))}
        if str(document_id or "").strip():
            params["document_id"] = document_id.strip()
        return await client.json("GET", "/api/v1/search", params=params)

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_manage_favorites",
        tier=PermissionTier.DESTRUCTIVE,
        read_only=False,
        destructive=True,
        has_read_actions=True,
    )
    async def retainpdf_manage_favorites(
        action: str,
        favorite_id: str = "",
        document_id: str = "",
        job_id: str = "",
        page_idx: int | None = None,
        block_id: str = "",
        char_start: int | None = None,
        char_end: int | None = None,
        kind: str = "",
        quote_text: str = "",
        translated_quote_text: str = "",
        note: str | None = None,
        asset_id: str = "",
        asset_file_path: str = "",
        rect_json: str = "",
        output_path: str = "",
        confirm: bool = False,
    ) -> Any:
        """Manage anchored favorites/excerpts and content-addressed screenshot assets.

        action: 'list' [R], 'create' [W], 'update' [W], 'delete' [D, confirm=True],
        'upload_asset' [W], or 'download_asset' [R].
        """
        act = str(action or "").strip().lower()
        profile = client.get_settings().permission_profile

        if act == "list":
            require_permission(profile, PermissionTier.READ, "retainpdf_manage_favorites", action="list")
            params = {"document_id": document_id.strip()} if str(document_id or "").strip() else None
            return await client.json("GET", "/api/v1/favorites", params=params)

        if act == "upload_asset":
            require_permission(profile, PermissionTier.WRITE, "retainpdf_manage_favorites", action="upload_asset")
            if not str(asset_file_path or "").strip():
                raise RetainPdfApiError(
                    "asset_file_path is required for action='upload_asset'.",
                    error_code="invalid_argument",
                )
            return await _upload_asset(client, asset_file_path)

        if act == "download_asset":
            require_permission(profile, PermissionTier.READ, "retainpdf_manage_favorites", action="download_asset")
            aid = str(asset_id or "").strip()
            if not aid:
                raise RetainPdfApiError(
                    "asset_id is required for action='download_asset'.",
                    error_code="invalid_argument",
                )
            dl = await client.download_stream(
                f"/api/v1/assets/{encode_path_segment(aid)}",
                output_path=output_path,
                default_filename=f"asset-{aid}",
            )
            return {"asset_id": aid, **dl}

        if act == "create":
            require_permission(profile, PermissionTier.WRITE, "retainpdf_manage_favorites", action="create")
            norm_doc_id = str(document_id or "").strip()
            norm_job_id = str(job_id or "").strip()
            if not norm_doc_id and not norm_job_id:
                raise RetainPdfApiError(
                    "Either document_id or job_id is required for action='create'.",
                    error_code="invalid_argument",
                )
            if page_idx is None or not str(quote_text or "").strip():
                raise RetainPdfApiError(
                    "page_idx and non-empty quote_text are required for action='create'.",
                    error_code="invalid_argument",
                )
            resolved_asset_id = str(asset_id or "").strip()
            if not resolved_asset_id and str(asset_file_path or "").strip():
                uploaded = await _upload_asset(client, asset_file_path)
                if isinstance(uploaded, dict):
                    resolved_asset_id = str(uploaded.get("asset_id") or "").strip()

            body: dict[str, Any] = {
                "document_id": norm_doc_id,
                "page_idx": int(page_idx),
                "block_id": str(block_id or "").strip(),
                "quote_text": quote_text,
            }
            if norm_job_id:
                body["job_id"] = norm_job_id
            if char_start is not None:
                body["char_start"] = int(char_start)
            if char_end is not None:
                body["char_end"] = int(char_end)
            if str(kind or "").strip():
                body["kind"] = kind.strip()
            if str(translated_quote_text or "").strip():
                body["translated_quote_text"] = translated_quote_text
            if note is not None:
                body["note"] = note
            if resolved_asset_id:
                body["asset_id"] = resolved_asset_id
            if str(rect_json or "").strip():
                body["rect_json"] = rect_json
            return await client.json("POST", "/api/v1/favorites", json=body)

        fid = str(favorite_id or "").strip()
        if not fid:
            raise RetainPdfApiError(
                f"favorite_id is required for action={act!r}.",
                error_code="invalid_argument",
            )
        encoded_fid = encode_path_segment(fid)

        if act == "update":
            require_permission(profile, PermissionTier.WRITE, "retainpdf_manage_favorites", action="update")
            if note is None:
                raise RetainPdfApiError(
                    "note is required for action='update' (pass empty string '' to clear the note).",
                    error_code="invalid_argument",
                )
            return await client.json("PATCH", f"/api/v1/favorites/{encoded_fid}", json={"note": note})

        if act == "delete":
            require_permission(profile, PermissionTier.DESTRUCTIVE, "retainpdf_manage_favorites", action="delete")
            if not confirm:
                return confirmation_required_response(
                    operation="delete_favorite",
                    target={"favorite_id": fid},
                    impact="Permanently deletes this saved favorite/excerpt.",
                )
            return await client.json("DELETE", f"/api/v1/favorites/{encoded_fid}")

        raise RetainPdfApiError(
            f"Unsupported favorites action {action!r}; expected list, create, update, delete, upload_asset, or download_asset.",
            error_code="invalid_action",
        )

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_reader_chat",
        tier=PermissionTier.READ,
        read_only=True,
        open_world=True,
    )
    async def retainpdf_reader_chat(
        job_id: str = "",
        message: str = "",
        page: int | None = None,
        history: list[dict[str, Any]] | None = None,
        document_id: str = "",
        conversation_id: str = "",
        force_compress: bool = False,
        llm_model: str = "",
        llm_base_url: str = "",
        llm_url: str = "",
        llm_api_key: str = "",
        parent_id: str = "",
        regenerate: bool = False,
    ) -> Any:
        """Ask a grounded question about a translated document (or the full library) via POST /api/v1/ai/ask.

        When no explicit llm_api_key is configured, omits it so the local retainpdf-ai service reuses desktop credentials.
        """
        del history  # Multi-turn state is persisted server-side via conversation_id.
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.READ,
            "retainpdf_reader_chat",
        )
        reject_safe_storage_value(llm_api_key, "llm_api_key")

        s = client.get_settings()
        question = str(message or "").strip()
        if not question:
            raise RetainPdfApiError("message is required", error_code="invalid_argument")
        if page is not None and int(page) > 0:
            question = f"（参考第 {int(page)} 页）\n{question}"

        body: dict[str, Any] = {
            "question": question,
            "stream": False,
        }
        if force_compress:
            body["force_compress"] = True
        if regenerate:
            body["regenerate"] = True
        if str(parent_id or "").strip():
            body["parent_id"] = parent_id.strip()

        eff_model = str(llm_model or "").strip() or s.deepseek_model
        eff_key = str(llm_api_key or "").strip() or s.deepseek_api_key
        eff_base = str(llm_base_url or "").strip() or s.deepseek_base_url
        eff_url = str(llm_url or "").strip()
        if eff_model:
            body["llm_model"] = eff_model
        if eff_key:
            body["llm_api_key"] = eff_key
        if eff_base:
            body["llm_base_url"] = eff_base.rstrip("/")
        if eff_url:
            body["llm_url"] = eff_url

        if str(job_id or "").strip():
            body["job_id"] = job_id.strip()
        if str(document_id or "").strip():
            body["document_id"] = document_id.strip()
        if str(conversation_id or "").strip():
            body["conversation_id"] = conversation_id.strip()

        return await client.json("POST", "/api/v1/ai/ask", json=body)

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_manage_conversations",
        tier=PermissionTier.DESTRUCTIVE,
        read_only=False,
        destructive=True,
        has_read_actions=True,
    )
    async def retainpdf_manage_conversations(
        action: str,
        conversation_id: str = "",
        document_id: str = "",
        title: str = "",
        head_id: str = "",
        limit: int = 50,
        offset: int = 0,
        role: str = "",
        content: str = "",
        citations_json: str = "",
        tool_trace_json: str = "",
        model: str = "",
        parent_id: str = "",
        message_id: str = "",
        set_head: bool = True,
        confirm: bool = False,
    ) -> Any:
        """Manage AI Q&A conversation threads and message history.

        action: 'list' [R], 'create' [W], 'get' [R], 'update' [W],
        'delete' [D, confirm=True], or 'append_message' [W].
        """
        act = str(action or "").strip().lower()
        profile = client.get_settings().permission_profile

        if act == "list":
            require_permission(profile, PermissionTier.READ, "retainpdf_manage_conversations", action="list")
            params: dict[str, Any] = {"limit": max(1, min(int(limit), 200)), "offset": max(0, int(offset))}
            if str(document_id or "").strip():
                params["document_id"] = document_id.strip()
            return await client.json("GET", "/api/v1/ai/conversations", params=params)

        if act == "create":
            require_permission(profile, PermissionTier.WRITE, "retainpdf_manage_conversations", action="create")
            body = {
                "title": str(title or "").strip(),
                "document_id": str(document_id or "").strip(),
            }
            return await client.json("POST", "/api/v1/ai/conversations", json=body)

        cid = str(conversation_id or "").strip()
        if not cid:
            raise RetainPdfApiError(
                f"conversation_id is required for action={act!r}.",
                error_code="invalid_argument",
            )
        encoded_cid = encode_path_segment(cid)

        if act == "get":
            require_permission(profile, PermissionTier.READ, "retainpdf_manage_conversations", action="get")
            return await client.json("GET", f"/api/v1/ai/conversations/{encoded_cid}")

        if act == "update":
            require_permission(profile, PermissionTier.WRITE, "retainpdf_manage_conversations", action="update")
            body = {}
            if str(title or "").strip():
                body["title"] = title.strip()
            if str(head_id or "").strip():
                body["head_id"] = head_id.strip()
            if not body:
                raise RetainPdfApiError(
                    "Provide title and/or head_id for action='update'.",
                    error_code="invalid_argument",
                )
            return await client.json("PATCH", f"/api/v1/ai/conversations/{encoded_cid}", json=body)

        if act == "delete":
            require_permission(
                profile, PermissionTier.DESTRUCTIVE, "retainpdf_manage_conversations", action="delete"
            )
            if not confirm:
                return confirmation_required_response(
                    operation="delete_conversation",
                    target={"conversation_id": cid},
                    impact="Permanently deletes this AI conversation and all its messages.",
                )
            return await client.json("DELETE", f"/api/v1/ai/conversations/{encoded_cid}")

        if act == "append_message":
            require_permission(
                profile, PermissionTier.WRITE, "retainpdf_manage_conversations", action="append_message"
            )
            norm_role = str(role or "").strip()
            if not norm_role or not str(content or "").strip():
                raise RetainPdfApiError(
                    "role and content are required for action='append_message'.",
                    error_code="invalid_argument",
                )
            body: dict[str, Any] = {
                "role": norm_role,
                "content": content,
                "set_head": bool(set_head),
            }
            for k, v in (
                ("citations_json", citations_json),
                ("tool_trace_json", tool_trace_json),
                ("model", model),
                ("parent_id", parent_id),
                ("message_id", message_id),
            ):
                if str(v or "").strip():
                    body[k] = v
            return await client.json("POST", f"/api/v1/ai/conversations/{encoded_cid}/messages", json=body)

        raise RetainPdfApiError(
            f"Unsupported conversation action {action!r}; expected list, create, get, update, delete, or append_message.",
            error_code="invalid_action",
        )
