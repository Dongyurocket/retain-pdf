"""MCP bridge for the local RetainPDF HTTP API.

The server keeps provider credentials in a local JSON file and exposes the
stable upload/job/artifact operations to stdio MCP clients.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
try:
    from mcp.server.fastmcp import FastMCP
except ModuleNotFoundError:  # mcp>=2 renamed FastMCP to MCPServer
    from mcp.server.mcpserver import MCPServer as FastMCP


LOG = logging.getLogger("retainpdf-mcp")

DEFAULT_API_BASE = "http://127.0.0.1:41000"

_TRANSPORT_RETRY_ERRORS = (
    httpx.ConnectError,
    httpx.ConnectTimeout,
    httpx.RemoteProtocolError,
)


# Electron 的 userData 目录取 package.json 的 name（retain-pdf-desktop），
# 而 productName 是 RetainPDF；两种命名都探测，兼容开发/打包与历史安装。
_USERDATA_DIR_NAMES = ("retain-pdf-desktop", "RetainPDF")


def _runtime_ports_files() -> list[Path]:
    """Candidate locations of the desktop runtime-ports.json port file."""
    paths: list[Path] = []
    override = os.environ.get("RETAINPDF_RUNTIME_PORTS_FILE", "").strip()
    if override:
        paths.append(Path(override).expanduser())
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA", "").strip()
        if appdata:
            for name in _USERDATA_DIR_NAMES:
                paths.append(Path(appdata) / name / "runtime-ports.json")
    elif sys.platform == "darwin":
        for name in _USERDATA_DIR_NAMES:
            paths.append(Path.home() / "Library" / "Application Support" / name / "runtime-ports.json")
    else:
        config_home = os.environ.get("XDG_CONFIG_HOME", "").strip()
        base = Path(config_home) if config_home else Path.home() / ".config"
        for name in _USERDATA_DIR_NAMES:
            paths.append(base / name / "runtime-ports.json")
    return paths


def _candidate_api_bases() -> list[str]:
    candidates: list[str] = []
    for path in _runtime_ports_files():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        base = str(data.get("api_base") or "").strip().rstrip("/")
        if base:
            candidates.append(base)
    candidates.append(DEFAULT_API_BASE)
    deduped: list[str] = []
    seen: set[str] = set()
    for base in candidates:
        if base not in seen:
            seen.add(base)
            deduped.append(base)
    return deduped


def _discover_api_base(api_key: str) -> str:
    """Resolve the desktop API base when ports are assigned dynamically.

    The desktop bind-probes candidate ports and records the winner in
    runtime-ports.json. The file is only a hint (it can go stale after a
    crash), so every candidate is verified with /health before use; when
    discovery fails we fall back to the historical default so the failure
    mode stays identical to a fixed-configuration bridge.
    """
    for base in _candidate_api_bases():
        try:
            with httpx.Client(
                base_url=base,
                headers={"X-API-Key": api_key},
                timeout=2.0,
                trust_env=False,
            ) as client:
                if client.get("/health").status_code == 200:
                    LOG.info("RetainPDF MCP discovered API base %s", base)
                    return base
        except httpx.HTTPError:
            continue
    LOG.warning("RetainPDF MCP found no healthy API via discovery; using %s", DEFAULT_API_BASE)
    return DEFAULT_API_BASE


async def _async_discover_api_base(api_key: str) -> str | None:
    """Async port rediscovery after a transport failure on a dynamic desktop port."""
    for base in _candidate_api_bases():
        try:
            async with httpx.AsyncClient(
                base_url=base,
                headers={"X-API-Key": api_key},
                timeout=2.0,
                trust_env=False,
            ) as probe_client:
                response = await probe_client.get("/health")
                if response.status_code == 200:
                    LOG.info("RetainPDF MCP rediscovered API base %s", base)
                    return base
        except httpx.HTTPError:
            continue
    return None


@dataclass(frozen=True)
class Settings:
    api_base: str
    api_key: str
    paddle_token: str
    deepseek_api_key: str
    deepseek_model: str
    deepseek_base_url: str
    download_dir: Path
    timeout_seconds: float
    poll_interval_seconds: float
    mineru_token: str = ""
    api_base_auto: bool = False


def _config_path() -> Path:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--config")
    args, _ = parser.parse_known_args()
    value = args.config or os.environ.get("RETAINPDF_MCP_CONFIG")
    if not value:
        raise RuntimeError("RetainPDF MCP config is missing; pass --config or RETAINPDF_MCP_CONFIG")
    return Path(value).expanduser().resolve()


def _load_settings() -> Settings:
    path = _config_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise RuntimeError(f"cannot read MCP config: {path}") from exc
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"invalid MCP config JSON: {path}") from exc

    def value(name: str, env_name: str, default: str = "") -> str:
        return str(raw.get(name) or os.environ.get(env_name) or default).strip()

    api_key = value("api_key", "RETAINPDF_API_KEY")
    if not api_key:
        raise RuntimeError("RetainPDF MCP api_key is missing")
    configured_base = value("api_base", "RETAINPDF_API_BASE").rstrip("/")
    api_base_auto = not configured_base or configured_base.lower() == "auto"
    api_base = _discover_api_base(api_key) if api_base_auto else configured_base
    download_dir = Path(value("download_dir", "RETAINPDF_MCP_DOWNLOAD_DIR", "./output/mcp-downloads"))
    return Settings(
        api_base=api_base,
        api_key=api_key,
        paddle_token=value("paddle_token", "PADDLE_API_KEY"),
        mineru_token=value("mineru_token", "MINERU_API_TOKEN"),
        deepseek_api_key=value("deepseek_api_key", "DEEPSEEK_API_KEY"),
        deepseek_model=value("deepseek_model", "RETAINPDF_AI_MODEL", "deepseek-flash"),
        deepseek_base_url=value("deepseek_base_url", "RETAINPDF_AI_BASE_URL", "https://api.deepseek.com/v1").rstrip("/"),
        download_dir=download_dir,
        timeout_seconds=float(raw.get("timeout_seconds", os.environ.get("RETAINPDF_MCP_TIMEOUT", 120))),
        poll_interval_seconds=float(raw.get("poll_interval_seconds", 5)),
        api_base_auto=api_base_auto,
    )


_settings: Settings | None = None
_active_api_base: str = ""
_shared_client: httpx.AsyncClient | None = None
_shared_client_base: str = ""
_shared_client_key: str = ""
_shared_client_timeout: float = 0.0
_shared_client_loop: asyncio.AbstractEventLoop | None = None

mcp = FastMCP(
    "retain-pdf",
    instructions=(
        "Local RetainPDF PDF OCR, translation, rendering, job tracking, and artifact tools. "
        "Use translate_pdf for the normal workflow, then wait_for_job and download_artifact."
    ),
)


def _get_settings() -> Settings:
    global _settings, _active_api_base
    if _settings is None:
        _settings = _load_settings()
        _active_api_base = _settings.api_base
    return _settings


def _headers(current: Settings | None = None) -> dict[str, str]:
    s = current or _get_settings()
    return {"X-API-Key": s.api_key}


async def _close_shared_client() -> None:
    global _shared_client, _shared_client_base, _shared_client_key, _shared_client_timeout, _shared_client_loop
    client = _shared_client
    _shared_client = None
    _shared_client_base = ""
    _shared_client_key = ""
    _shared_client_timeout = 0.0
    _shared_client_loop = None
    if client is not None and not client.is_closed:
        try:
            await client.aclose()
        except Exception:
            pass


async def _get_client() -> httpx.AsyncClient:
    global _active_api_base, _shared_client, _shared_client_base, _shared_client_key, _shared_client_timeout, _shared_client_loop
    s = _get_settings()
    base = (_active_api_base or s.api_base).rstrip("/")
    loop = asyncio.get_running_loop()
    if (
        _shared_client is not None
        and not _shared_client.is_closed
        and _shared_client_base == base
        and _shared_client_key == s.api_key
        and _shared_client_timeout == s.timeout_seconds
        and _shared_client_loop is loop
    ):
        return _shared_client
    await _close_shared_client()
    _shared_client = httpx.AsyncClient(
        base_url=base,
        headers=_headers(s),
        timeout=s.timeout_seconds,
        trust_env=False,
    )
    _shared_client_base = base
    _shared_client_key = s.api_key
    _shared_client_timeout = s.timeout_seconds
    _shared_client_loop = loop
    return _shared_client


async def _rediscover_api_base() -> bool:
    """Re-probe runtime-ports.json / default port when the current desktop port died."""
    global _active_api_base
    s = _get_settings()
    if not s.api_base_auto:
        return False
    discovered = await _async_discover_api_base(s.api_key)
    if not discovered:
        return False
    _active_api_base = discovered.rstrip("/")
    await _close_shared_client()
    return True


def _path(value: str) -> str:
    return quote(str(value), safe="")


def _unwrap(response: httpx.Response) -> Any:
    try:
        payload = response.json()
    except ValueError as exc:
        detail = response.text[:300].replace("\n", " ")
        raise RuntimeError(f"RetainPDF returned non-JSON HTTP {response.status_code}: {detail}") from exc
    if response.status_code >= 400:
        message = payload.get("message", "request failed") if isinstance(payload, dict) else "request failed"
        raise RuntimeError(f"RetainPDF HTTP {response.status_code}: {message}")
    if isinstance(payload, dict) and "code" in payload:
        code = payload.get("code")
        if code not in (0, "0", None):
            raise RuntimeError(f"RetainPDF API error {code}: {payload.get('message', 'request failed')}")
        return payload.get("data", payload)
    return payload


async def _request(method: str, path: str, **kwargs: Any) -> httpx.Response:
    client = await _get_client()
    try:
        return await client.request(method, path, **kwargs)
    except _TRANSPORT_RETRY_ERRORS:
        if not await _rediscover_api_base():
            raise
        client = await _get_client()
        return await client.request(method, path, **kwargs)


async def _json(method: str, path: str, **kwargs: Any) -> Any:
    response = await _request(method, path, **kwargs)
    return _unwrap(response)


async def _upload(file_path: str, developer_mode: bool = False) -> Any:
    source = Path(file_path).expanduser().resolve()
    if not source.is_file():
        raise RuntimeError(f"PDF file does not exist: {source}")
    if source.suffix.lower() != ".pdf":
        raise RuntimeError(f"RetainPDF expects a .pdf file: {source}")
    with source.open("rb") as handle:
        client = await _get_client()
        try:
            response = await client.post(
                "/api/v1/uploads",
                files={"file": (source.name, handle, "application/pdf")},
                data={"developer_mode": str(developer_mode).lower()},
            )
        except _TRANSPORT_RETRY_ERRORS:
            if not await _rediscover_api_base():
                raise
            handle.seek(0)
            client = await _get_client()
            response = await client.post(
                "/api/v1/uploads",
                files={"file": (source.name, handle, "application/pdf")},
                data={"developer_mode": str(developer_mode).lower()},
            )
    return _unwrap(response)


def _job_payload(
    upload_id: str,
    workflow: str,
    provider: str,
    paddle_token: str,
    translation_api_key: str,
    model: str,
    base_url: str,
    mode: str,
    math_mode: str,
    language: str,
    page_ranges: str,
    render_mode: str,
    glossary_id: str,
    workers: int,
    batch_size: int,
    compile_workers: int,
    timeout_seconds: int,
    artifact_job_id: str,
    mineru_token: str = "",
) -> dict[str, Any]:
    s = _get_settings()
    ocr: dict[str, Any] = {"provider": provider, "language": language}
    if page_ranges:
        ocr["page_ranges"] = page_ranges
    if provider == "paddle":
        ocr["paddle_token"] = paddle_token or s.paddle_token
    elif provider == "mineru":
        ocr["mineru_token"] = mineru_token or s.mineru_token
    translation: dict[str, Any] = {
        "mode": mode,
        "math_mode": math_mode,
        "model": model or s.deepseek_model,
        "base_url": base_url or s.deepseek_base_url,
        "api_key": translation_api_key or s.deepseek_api_key,
        "batch_size": batch_size,
        "workers": workers,
    }
    if glossary_id:
        translation["glossary_id"] = glossary_id
    source: dict[str, Any] = {"upload_id": upload_id}
    if artifact_job_id:
        source["artifact_job_id"] = artifact_job_id
    payload: dict[str, Any] = {"workflow": workflow, "source": source, "ocr": ocr}
    if workflow != "render":
        payload["translation"] = translation
    if workflow in ("book", "render"):
        payload["render"] = {"render_mode": render_mode, "compile_workers": compile_workers}
    payload["runtime"] = {"timeout_seconds": timeout_seconds}
    return payload


async def _create_job(**kwargs: Any) -> Any:
    return await _json("POST", "/api/v1/jobs", json=_job_payload(**kwargs))


async def _job(job_id: str) -> Any:
    return await _json("GET", f"/api/v1/jobs/{_path(job_id)}")


async def _wait(job_id: str, timeout_seconds: int, poll_interval_seconds: float) -> Any:
    deadline = asyncio.get_running_loop().time() + max(1, min(timeout_seconds, 86400))
    terminal = {"succeeded", "failed", "canceled", "cancelled"}
    last: Any = None
    while True:
        last = await _job(job_id)
        status = str(last.get("status", "")).lower() if isinstance(last, dict) else ""
        if status in terminal:
            return last
        if asyncio.get_running_loop().time() >= deadline:
            return {"timed_out": True, "job": last}
        await asyncio.sleep(max(0.5, poll_interval_seconds))


@mcp.tool()
async def retainpdf_health() -> dict[str, Any]:
    """Check whether the local RetainPDF Rust API is healthy."""
    return await _json("GET", "/health")


@mcp.tool()
async def retainpdf_translate_pdf(
    file_path: str,
    workflow: str = "book",
    provider: str = "paddle",
    model: str = "",
    mode: str = "sci",
    page_ranges: str = "",
    language: str = "ch",
    render_mode: str = "auto",
    glossary_id: str = "",
    workers: int = 50,
    batch_size: int = 1,
    compile_workers: int = 8,
    timeout_seconds: int = 1800,
    wait_for_completion: bool = False,
    output_path: str = "",
) -> dict[str, Any]:
    """Upload a PDF and create a RetainPDF OCR/translation/render job.

    Set wait_for_completion=true to wait for a terminal job state. If output_path
    is also supplied, the completed ZIP bundle is downloaded there.
    """
    s = _get_settings()
    upload = await _upload(file_path)
    upload_id = str(upload.get("upload_id", ""))
    if not upload_id:
        raise RuntimeError("RetainPDF upload response did not contain upload_id")
    job = await _create_job(
        upload_id=upload_id,
        workflow=workflow,
        provider=provider,
        paddle_token="",
        mineru_token="",
        translation_api_key="",
        model=model,
        base_url="",
        mode=mode,
        math_mode="direct_typst",
        language=language,
        page_ranges=page_ranges,
        render_mode=render_mode,
        glossary_id=glossary_id,
        workers=workers,
        batch_size=batch_size,
        compile_workers=compile_workers,
        timeout_seconds=timeout_seconds,
        artifact_job_id="",
    )
    result: dict[str, Any] = {"upload": upload, "job": job}
    job_id = str(job.get("job_id", "")) if isinstance(job, dict) else ""
    if wait_for_completion and job_id:
        final = await _wait(job_id, timeout_seconds, s.poll_interval_seconds)
        result["final"] = final
        if output_path and isinstance(final, dict) and final.get("status") == "succeeded":
            result["download"] = await _download(job_id, "download", output_path)
    return result


@mcp.tool()
async def retainpdf_upload_pdf(file_path: str, developer_mode: bool = False) -> dict[str, Any]:
    """Upload a local PDF and return its RetainPDF upload metadata."""
    return await _upload(file_path, developer_mode)


@mcp.tool()
async def retainpdf_create_job(
    upload_id: str,
    workflow: str = "book",
    provider: str = "paddle",
    model: str = "",
    base_url: str = "",
    mode: str = "sci",
    math_mode: str = "direct_typst",
    language: str = "ch",
    page_ranges: str = "",
    render_mode: str = "auto",
    glossary_id: str = "",
    workers: int = 50,
    batch_size: int = 1,
    compile_workers: int = 8,
    timeout_seconds: int = 1800,
    artifact_job_id: str = "",
) -> dict[str, Any]:
    """Create a job from an existing RetainPDF upload_id."""
    return await _create_job(
        upload_id=upload_id, workflow=workflow, provider=provider, paddle_token="",
        mineru_token="", translation_api_key="", model=model, base_url=base_url, mode=mode,
        math_mode=math_mode, language=language, page_ranges=page_ranges,
        render_mode=render_mode, glossary_id=glossary_id, workers=workers,
        batch_size=batch_size, compile_workers=compile_workers,
        timeout_seconds=timeout_seconds, artifact_job_id=artifact_job_id,
    )


@mcp.tool()
async def retainpdf_list_jobs(limit: int = 20, offset: int = 0, status: str = "", workflow: str = "", provider: str = "") -> Any:
    """List recent RetainPDF jobs, optionally filtered by status/workflow/provider."""
    params: dict[str, Any] = {"limit": max(1, min(limit, 100)), "offset": max(0, offset)}
    for key, value in (("status", status), ("workflow", workflow), ("provider", provider)):
        if value:
            params[key] = value
    return await _json("GET", "/api/v1/jobs", params=params)


@mcp.tool()
async def retainpdf_get_job(job_id: str) -> Any:
    """Read the full status and runtime details for one job."""
    return await _job(job_id)


@mcp.tool()
async def retainpdf_wait_for_job(job_id: str, timeout_seconds: int = 3600, poll_interval_seconds: float = 5) -> Any:
    """Poll a job until it succeeds, fails, is canceled, or the timeout expires."""
    return await _wait(job_id, timeout_seconds, poll_interval_seconds)


@mcp.tool()
async def retainpdf_get_job_events(job_id: str, limit: int = 200, offset: int = 0) -> Any:
    """Read the canonical event stream for a job."""
    return await _json("GET", f"/api/v1/jobs/{_path(job_id)}/events", params={"limit": max(1, min(limit, 1000)), "offset": max(0, offset)})


@mcp.tool()
async def retainpdf_get_artifacts_manifest(job_id: str) -> Any:
    """List the published artifacts and readiness state for a job."""
    return await _json("GET", f"/api/v1/jobs/{_path(job_id)}/artifacts-manifest")


async def _download(job_id: str, artifact: str, output_path: str = "") -> dict[str, Any]:
    s = _get_settings()
    endpoints = {
        "pdf": (f"/api/v1/jobs/{_path(job_id)}/pdf", ".pdf"),
        "markdown": (f"/api/v1/jobs/{_path(job_id)}/markdown?raw=true", ".md"),
        "download": (f"/api/v1/jobs/{_path(job_id)}/download", ".zip"),
        "normalized-document": (f"/api/v1/jobs/{_path(job_id)}/normalized-document", ".json"),
        "normalization-report": (f"/api/v1/jobs/{_path(job_id)}/normalization-report", ".json"),
    }
    endpoint, suffix = endpoints.get(artifact, (f"/api/v1/jobs/{_path(job_id)}/artifacts/{_path(artifact)}", ""))
    destination = Path(output_path).expanduser().resolve() if output_path else s.download_dir / f"{job_id}-{artifact.replace('/', '_')}{suffix}"
    destination.parent.mkdir(parents=True, exist_ok=True)

    async def _stream_once(client: httpx.AsyncClient) -> int:
        async with client.stream("GET", endpoint) as response:
            if response.status_code >= 400:
                body = (await response.aread()).decode("utf-8", "replace")[:300]
                raise RuntimeError(f"RetainPDF download HTTP {response.status_code}: {body}")
            written = 0
            with destination.open("wb") as handle:
                async for chunk in response.aiter_bytes():
                    handle.write(chunk)
                    written += len(chunk)
            return written

    client = await _get_client()
    try:
        size = await _stream_once(client)
    except _TRANSPORT_RETRY_ERRORS:
        if not await _rediscover_api_base():
            raise
        client = await _get_client()
        size = await _stream_once(client)
    return {"job_id": job_id, "artifact": artifact, "path": str(destination), "bytes": size}


@mcp.tool()
async def retainpdf_download_artifact(job_id: str, artifact: str = "download", output_path: str = "") -> dict[str, Any]:
    """Download a job artifact to the local filesystem.

    artifact can be pdf, markdown, download, normalized-document,
    normalization-report, or an artifact registry key.
    """
    return await _download(job_id, artifact, output_path)


@mcp.tool()
async def retainpdf_read_markdown(job_id: str, max_chars: int = 50000) -> dict[str, Any]:
    """Read the raw translated Markdown for a completed job."""
    response = await _request("GET", f"/api/v1/jobs/{_path(job_id)}/markdown", params={"raw": "true"})
    if response.status_code >= 400:
        _unwrap(response)
    text = response.text
    limit = max(1, min(max_chars, 500000))
    return {"job_id": job_id, "content": text[:limit], "truncated": len(text) > limit, "characters": len(text)}


@mcp.tool()
async def retainpdf_cancel_job(job_id: str) -> Any:
    """Cancel a queued or running RetainPDF job."""
    return await _json("POST", f"/api/v1/jobs/{_path(job_id)}/cancel")


@mcp.tool()
async def retainpdf_list_ocr_providers() -> Any:
    """List OCR providers supported by the connected local RetainPDF desktop service."""
    return await _json("GET", "/api/v1/providers/ocr")


@mcp.tool()
async def retainpdf_list_documents(
    limit: int = 20,
    offset: int = 0,
    query: str = "",
    reading_status: str = "",
    tag: str = "",
) -> Any:
    """List documents in the local desktop library, optionally filtered by text, reading status, or tag."""
    params: dict[str, Any] = {"limit": max(1, min(limit, 100)), "offset": max(0, offset)}
    for key, value in (("q", query), ("reading_status", reading_status), ("tag", tag)):
        if value:
            params[key] = value
    return await _json("GET", "/api/v1/documents", params=params)


@mcp.tool()
async def retainpdf_get_document(document_id: str) -> Any:
    """Read a document and its active RetainPDF job metadata from the local desktop library."""
    normalized_document_id = str(document_id or "").strip()
    if not normalized_document_id:
        raise RuntimeError("document_id is required")
    return await _json("GET", f"/api/v1/documents/{_path(normalized_document_id)}")


@mcp.tool()
async def retainpdf_list_glossaries() -> Any:
    """List translation glossaries stored by the connected local desktop service."""
    return await _json("GET", "/api/v1/glossaries")


@mcp.tool()
async def retainpdf_get_glossary(glossary_id: str) -> Any:
    """Read one translation glossary and its entries from the local desktop service."""
    normalized_glossary_id = str(glossary_id or "").strip()
    if not normalized_glossary_id:
        raise RuntimeError("glossary_id is required")
    return await _json("GET", f"/api/v1/glossaries/{_path(normalized_glossary_id)}")


@mcp.tool()
async def retainpdf_list_library_books(limit: int = 20, offset: int = 0, query: str = "") -> Any:
    """List processed books in the RetainPDF library."""
    params: dict[str, Any] = {"limit": max(1, min(limit, 100)), "offset": max(0, offset)}
    if query:
        params["q"] = query
    return await _json("GET", "/api/v1/library/books", params=params)


@mcp.tool()
async def retainpdf_reader_chat(
    job_id: str = "",
    message: str = "",
    page: int | None = None,
    history: list[dict[str, Any]] | None = None,
    document_id: str = "",
    conversation_id: str = "",
) -> Any:
    """Ask a question about a translated document via /api/v1/ai/ask.

    Pass job_id or document_id to scope to one document, and conversation_id to
    continue a multi-turn thread (the legacy `history` parameter is kept for
    call-site compatibility).
    """
    del history  # Multi-turn history is persisted server-side via conversation_id on /api/v1/ai/ask.
    s = _get_settings()
    question = str(message or "").strip()
    if not question:
        raise RuntimeError("message is required")
    if page is not None and page > 0:
        question = f"（参考第 {page} 页）\n{question}"
    body: dict[str, Any] = {
        "question": question,
        "stream": False,
        "llm_model": s.deepseek_model,
        "llm_api_key": s.deepseek_api_key,
        "llm_base_url": s.deepseek_base_url,
    }
    normalized_job_id = str(job_id or "").strip()
    normalized_document_id = str(document_id or "").strip()
    normalized_conversation_id = str(conversation_id or "").strip()
    if normalized_job_id:
        body["job_id"] = normalized_job_id
    if normalized_document_id:
        body["document_id"] = normalized_document_id
    if normalized_conversation_id:
        body["conversation_id"] = normalized_conversation_id
    return await _json("POST", "/api/v1/ai/ask", json=body)


if __name__ == "__main__":
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    _get_settings()
    mcp.run("stdio")
