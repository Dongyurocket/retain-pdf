"""Thin backward-compatible CLI & module re-export entry point for RetainPDF MCP Server v2.

Usage:
    python mcp/retainpdf_mcp.py [--config PATH] [--permission-profile full|standard|readonly]
                                [--allow-raw-api] [--auto-launch-desktop]
"""

from __future__ import annotations

import sys
from pathlib import Path

_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

import retainpdf_mcp as _pkg  # noqa: E402
from retainpdf_mcp import *  # noqa: E402, F401, F403
from retainpdf_mcp import (  # noqa: E402
    _TOOLS,
    _active_api_base,
    _async_discover_api_base,
    _close_shared_client,
    _download,
    _get_client,
    _get_settings,
    _headers,
    _job_payload,
    _json,
    _load_settings,
    _path,
    _rediscover_api_base,
    _request,
    _settings,
    _shared_client,
    _unwrap,
    _upload,
    httpx,
    run_stdio,
)

__all__ = list(_pkg.__all__)

if __name__ == "__main__":
    run_stdio()
