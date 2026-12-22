"""Read-only MCP Resources for RetainPDF capabilities, glossaries, job summaries, and document overviews."""

from __future__ import annotations

import json
from typing import Any

from .client import RetainPdfClient, encode_path_segment
from .tools import FastMCP, compact_job_view


def _dump_json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


def register_resources(server: FastMCP, client: RetainPdfClient) -> None:
    @server.resource(
        "retainpdf://capabilities",
        name="retainpdf-capabilities",
        description="Snapshot of local RetainPDF capabilities, desktop credential readiness, provider limits, and runtime assets.",
        mime_type="application/json",
    )
    async def capabilities_resource() -> str:
        data = await client.get_capabilities(refresh=False)
        return _dump_json(data)

    @server.resource(
        "retainpdf://glossaries",
        name="retainpdf-glossaries",
        description="Index of translation glossaries stored in the local RetainPDF service.",
        mime_type="application/json",
    )
    async def glossaries_resource() -> str:
        data = await client.json("GET", "/api/v1/glossaries")
        return _dump_json(data)

    @server.resource(
        "retainpdf://jobs/{job_id}/summary",
        name="retainpdf-job-summary",
        description="Compact status, stage progress, failure diagnostic, and artifact readiness summary for one job.",
        mime_type="application/json",
    )
    async def job_summary_resource(job_id: str) -> str:
        detail = await client.json("GET", f"/api/v1/jobs/{encode_path_segment(job_id.strip())}")
        return _dump_json(compact_job_view(detail))

    @server.resource(
        "retainpdf://documents/{document_id}/overview",
        name="retainpdf-document-overview",
        description="Document metadata, tags, reading status, active_job_id, and favorites count.",
        mime_type="application/json",
    )
    async def document_overview_resource(document_id: str) -> str:
        norm_id = document_id.strip()
        doc = await client.json("GET", f"/api/v1/documents/{encode_path_segment(norm_id)}")
        favorites_count = 0
        try:
            favs = await client.json("GET", "/api/v1/favorites", params={"document_id": norm_id})
            if isinstance(favs, dict) and isinstance(favs.get("favorites"), list):
                favorites_count = len(favs["favorites"])
        except Exception:
            pass
        overview = {
            "document": doc,
            "favorites_count": favorites_count,
        }
        return _dump_json(overview)
