"""Domain F: Translation glossary CRUD, CSV/XLSX import parsing, and CSV export."""

from __future__ import annotations

import base64
import hashlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..client import RetainPdfApiError, RetainPdfClient, encode_path_segment
from ..permissions import PermissionTier, confirmation_required_response, require_permission
from . import FastMCP, register_tool

_GLOSSARY_ENTRY_UPSERT_FIELDS = frozenset(
    {"source", "target", "note", "level", "match_mode", "context"}
)


def _sanitize_glossary_entries(entries: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    cleaned: list[dict[str, Any]] = []
    if not entries:
        return cleaned
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        source = str(entry.get("source") or "").strip()
        if not source:
            continue
        item: dict[str, Any] = {"source": source}
        for key in ("target", "note", "level", "match_mode", "context"):
            if key in entry and entry[key] is not None:
                item[key] = str(entry[key])
        cleaned.append(item)
    return cleaned


def register_glossary_tools(
    server: FastMCP,
    client: RetainPdfClient,
    registry: dict[str, Callable[..., Any]],
) -> None:
    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_list_glossaries",
        tier=PermissionTier.READ,
        read_only=True,
        idempotent=True,
    )
    async def retainpdf_list_glossaries(
        enabled: bool | None = None,
        source_lang: str = "",
        target_lang: str = "",
        query: str = "",
    ) -> Any:
        """List translation glossaries stored by the local RetainPDF service."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.READ,
            "retainpdf_list_glossaries",
        )
        params: dict[str, Any] = {}
        if enabled is not None:
            params["enabled"] = str(bool(enabled)).lower()
        for key, value in (("source_lang", source_lang), ("target_lang", target_lang), ("q", query)):
            if str(value or "").strip():
                params[key] = str(value).strip()
        return await client.json("GET", "/api/v1/glossaries", params=params or None)

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_get_glossary",
        tier=PermissionTier.READ,
        read_only=True,
        idempotent=True,
    )
    async def retainpdf_get_glossary(glossary_id: str) -> Any:
        """Read one translation glossary and all its entries."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.READ,
            "retainpdf_get_glossary",
        )
        normalized_id = str(glossary_id or "").strip()
        if not normalized_id:
            raise RetainPdfApiError("glossary_id is required", error_code="invalid_argument")
        return await client.json("GET", f"/api/v1/glossaries/{encode_path_segment(normalized_id)}")

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_upsert_glossary",
        tier=PermissionTier.WRITE,
        read_only=False,
        idempotent=True,
    )
    async def retainpdf_upsert_glossary(
        name: str,
        entries: list[dict[str, Any]] | None = None,
        glossary_id: str = "",
        mode: str = "auto",
        description: str | None = None,
        source_lang: str | None = None,
        target_lang: str | None = None,
        enabled: bool | None = None,
        expected_updated_at: str | None = None,
        csv_text: str = "",
        csv_file_path: str = "",
        xlsx_file_path: str = "",
        idempotency_key: str = "",
    ) -> Any:
        """Create, update, or import a translation glossary.

        Supports inline entries, csv_text, or local csv_file_path / xlsx_file_path (parsed via server parse endpoints).
        mode: 'auto' (update if glossary_id else create), 'create', 'update', or 'import'.
        """
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.WRITE,
            "retainpdf_upsert_glossary",
        )
        norm_name = str(name or "").strip()
        if not norm_name:
            raise RetainPdfApiError("name is required", error_code="invalid_argument")
        norm_mode = str(mode or "auto").strip().lower()
        if norm_mode not in ("auto", "create", "update", "import"):
            raise RetainPdfApiError(
                f"Invalid mode {mode!r}; expected 'auto', 'create', 'update', or 'import'.",
                error_code="invalid_argument",
            )

        parsed_entries: list[dict[str, Any]] = []
        if str(csv_file_path or "").strip():
            src = Path(csv_file_path).expanduser().resolve()
            if not src.is_file():
                raise RetainPdfApiError(f"CSV file does not exist: {src}", error_code="file_not_found")
            text = src.read_text(encoding="utf-8-sig")
            parsed = await client.json("POST", "/api/v1/glossaries/parse-csv", json={"csv_text": text})
            if isinstance(parsed, dict) and isinstance(parsed.get("entries"), list):
                parsed_entries.extend(parsed["entries"])
        elif str(xlsx_file_path or "").strip():
            src = Path(xlsx_file_path).expanduser().resolve()
            if not src.is_file():
                raise RetainPdfApiError(f"XLSX file does not exist: {src}", error_code="file_not_found")
            encoded_b64 = base64.b64encode(src.read_bytes()).decode("ascii")
            parsed = await client.json(
                "POST",
                "/api/v1/glossaries/parse-xlsx",
                json={"file_name": src.name, "content_base64": encoded_b64},
            )
            if isinstance(parsed, dict) and isinstance(parsed.get("entries"), list):
                parsed_entries.extend(parsed["entries"])
        elif str(csv_text or "").strip():
            parsed = await client.json("POST", "/api/v1/glossaries/parse-csv", json={"csv_text": csv_text})
            if isinstance(parsed, dict) and isinstance(parsed.get("entries"), list):
                parsed_entries.extend(parsed["entries"])

        if entries:
            parsed_entries.extend(entries)

        final_entries = _sanitize_glossary_entries(parsed_entries)
        norm_id = str(glossary_id or "").strip()

        body: dict[str, Any] = {
            "name": norm_name,
            "entries": final_entries,
        }
        if norm_id:
            body["glossary_id"] = norm_id
        if description is not None:
            body["description"] = description
        if source_lang is not None:
            body["source_lang"] = source_lang
        if target_lang is not None:
            body["target_lang"] = target_lang
        if enabled is not None:
            body["enabled"] = bool(enabled)
        if expected_updated_at is not None:
            body["expected_updated_at"] = expected_updated_at

        if norm_mode == "import":
            return await client.json(
                "POST", "/api/v1/glossaries/import", json=body, idempotency_key=idempotency_key
            )
        if norm_mode == "update" or (norm_mode == "auto" and norm_id):
            if not norm_id:
                raise RetainPdfApiError(
                    "glossary_id is required when mode='update'.",
                    error_code="invalid_argument",
                )
            return await client.json(
                "PUT",
                f"/api/v1/glossaries/{encode_path_segment(norm_id)}",
                json=body,
                idempotency_key=idempotency_key,
            )
        return await client.json(
            "POST", "/api/v1/glossaries", json=body, idempotency_key=idempotency_key
        )

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_export_glossary",
        tier=PermissionTier.READ,
        read_only=True,
        idempotent=True,
    )
    async def retainpdf_export_glossary(
        glossary_id: str,
        output_path: str = "",
    ) -> dict[str, Any]:
        """Export a glossary as UTF-8 CSV text or save it to output_path."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.READ,
            "retainpdf_export_glossary",
        )
        normalized_id = str(glossary_id or "").strip()
        if not normalized_id:
            raise RetainPdfApiError("glossary_id is required", error_code="invalid_argument")
        response = await client.request(
            "GET", f"/api/v1/glossaries/{encode_path_segment(normalized_id)}/export.csv"
        )
        if response.status_code >= 400:
            client.unwrap(response)
        csv_bytes = response.content
        if output_path.strip():
            dest = Path(output_path).expanduser().resolve()
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(csv_bytes)
            return {
                "glossary_id": normalized_id,
                "path": str(dest),
                "bytes": len(csv_bytes),
                "sha256": hashlib.sha256(csv_bytes).hexdigest(),
            }
        text = csv_bytes.decode("utf-8-sig", errors="replace")
        return {
            "glossary_id": normalized_id,
            "csv_text": text,
            "characters": len(text),
        }

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_delete_glossary",
        tier=PermissionTier.DESTRUCTIVE,
        read_only=False,
        destructive=True,
    )
    async def retainpdf_delete_glossary(
        glossary_id: str,
        confirm: bool = False,
    ) -> dict[str, Any]:
        """Permanently delete a glossary. Requires confirm=True; confirm=False returns a dry-run preview."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.DESTRUCTIVE,
            "retainpdf_delete_glossary",
        )
        normalized_id = str(glossary_id or "").strip()
        if not normalized_id:
            raise RetainPdfApiError("glossary_id is required", error_code="invalid_argument")

        if not confirm:
            preview: dict[str, Any] = {"glossary_id": normalized_id}
            try:
                detail = await client.json(
                    "GET", f"/api/v1/glossaries/{encode_path_segment(normalized_id)}"
                )
                if isinstance(detail, dict):
                    preview["name"] = detail.get("name")
                    preview["entry_count"] = detail.get("entry_count")
            except Exception:
                pass
            return confirmation_required_response(
                operation="delete_glossary",
                target=preview,
                impact="Permanently deletes this glossary and all its entries from the local database.",
            )

        return await client.json(
            "DELETE", f"/api/v1/glossaries/{encode_path_segment(normalized_id)}"
        )
