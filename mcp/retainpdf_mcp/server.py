"""RetainPDF MCP server factory assembling all tool domains, resources, and prompts."""

from __future__ import annotations

import logging
import sys
from collections.abc import Callable
from typing import Any

from .client import RetainPdfClient, default_client
from .config import Settings, load_settings
from .prompts import register_prompts
from .resources import register_resources
from .tools import FastMCP
from .tools.artifacts import register_artifact_tools
from .tools.glossaries import register_glossary_tools
from .tools.jobs import register_job_tools
from .tools.library import register_library_tools
from .tools.ocr import register_ocr_tools
from .tools.raw import register_raw_api_tools
from .tools.reader_and_ai import register_reader_and_ai_tools
from .tools.system import register_system_tools
from .tools.translation_debug import register_translation_debug_tools

SERVER_INSTRUCTIONS = (
    "Full-access RetainPDF MCP Server v2 for local PDF OCR, bilingual translation, layout-preserving rendering, "
    "diagnostics, stage retry/in-place re-rendering, glossaries, library management, FTS5 search, and grounded AI Q&A. "
    "Check retainpdf_get_capabilities first; use retainpdf_translate_pdf with wait_for_completion=False and workers=0 "
    "for multi-page documents, then poll in segments with retainpdf_wait_for_job and deliver outputs via retainpdf_download_artifact."
)


def create_server(
    settings: Settings | None = None,
    *,
    client: RetainPdfClient | None = None,
) -> tuple[FastMCP, RetainPdfClient, dict[str, Callable[..., Any]]]:
    """Build an isolated FastMCP/MCPServer instance with tools filtered by permission profile."""
    active_client = client if client is not None else RetainPdfClient(settings)
    if settings is not None and client is not None:
        active_client.reset(settings)

    server = FastMCP("retain-pdf", instructions=SERVER_INSTRUCTIONS)
    registry: dict[str, Callable[..., Any]] = {}

    register_system_tools(server, active_client, registry)
    register_job_tools(server, active_client, registry)
    register_translation_debug_tools(server, active_client, registry)
    register_ocr_tools(server, active_client, registry)
    register_artifact_tools(server, active_client, registry)
    register_glossary_tools(server, active_client, registry)
    register_library_tools(server, active_client, registry)
    register_reader_and_ai_tools(server, active_client, registry)
    register_raw_api_tools(server, active_client, registry)

    register_resources(server, active_client)
    register_prompts(server)

    return server, active_client, registry


def run_stdio(argv: list[str] | None = None) -> None:
    """CLI entrypoint: load zero-config or JSON settings, register permitted tools, and serve stdio MCP."""
    logging.basicConfig(
        stream=sys.stderr,
        level=logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )
    settings = load_settings(argv, discover_now=True)
    default_client.reset(settings)
    server, _, _ = create_server(settings=settings, client=default_client)
    server.run("stdio")
