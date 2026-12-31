"""Deterministic, bounded page-chunk uploads for Paddle's local-file API."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import fitz

from services.ocr_provider import paddle_api

CHUNK_PAGES_ENV = "RETAIN_PADDLE_CHUNK_PAGES"
DEFAULT_CHUNK_PAGES = 10
DEFAULT_MAX_CHUNK_BYTES = 50 * 1024 * 1024
DEFAULT_WORKERS = 4
DEFAULT_HEDGE_SECONDS = 15.0
MAX_SUBMITS_PER_CHUNK = 3
POLL_SECONDS = 1.0
RAW_CHUNKS_DIR = "paddle_raw_chunks"
WORKERS_ENV = "RETAIN_PADDLE_CHUNK_WORKERS"
HEDGE_SECONDS_ENV = "RETAIN_PADDLE_HEDGE_SECONDS"


@dataclass
class _ChunkRun:
    start: int
    end: int
    path: Path
    digest: str
    jobs: list[tuple[str, str, float]] = field(default_factory=list)
    submits: int = 0
    hedged: bool = False
    progressed: bool = False
    payload: dict[str, Any] | None = None

    @property
    def pages(self) -> int:
        return self.end - self.start


def configured_chunk_pages() -> int:
    raw = os.environ.get(CHUNK_PAGES_ENV, "").strip()
    try:
        value = int(raw) if raw else DEFAULT_CHUNK_PAGES
    except ValueError:
        value = DEFAULT_CHUNK_PAGES
    return max(1, value)


def page_subset_bytes(source: fitz.Document, page_indices: list[int]) -> bytes:
    """Return canonical PDF bytes for the requested zero-based pages."""
    subset = fitz.open()
    try:
        for page_index in page_indices:
            subset.insert_pdf(source, from_page=page_index, to_page=page_index)
        subset.set_metadata({})
        return subset.tobytes(garbage=4, deflate=True, no_new_id=True)
    finally:
        subset.close()


def split_pdf_bytes(
    source_pdf: Path,
    *,
    pages_per_chunk: int | None = None,
    max_chunk_bytes: int = DEFAULT_MAX_CHUNK_BYTES,
) -> list[tuple[int, int, bytes]]:
    """Return ``(start_page, end_page_exclusive, bytes)`` chunks within the byte cap."""
    if max_chunk_bytes <= 0:
        raise ValueError("max_chunk_bytes must be positive")
    page_limit = pages_per_chunk or configured_chunk_pages()
    if page_limit <= 0:
        raise ValueError("pages_per_chunk must be positive")
    chunks: list[tuple[int, int, bytes]] = []
    with fitz.open(source_pdf) as source:
        if source.page_count == 0:
            raise ValueError("Paddle source PDF has no pages")

        def append_bounded(start: int, end: int) -> None:
            payload = page_subset_bytes(source, list(range(start, end)))
            if len(payload) > max_chunk_bytes:
                if end - start == 1:
                    raise ValueError(
                        f"Paddle page {start + 1} PDF chunk is {len(payload)} bytes; "
                        f"the per-chunk limit is {max_chunk_bytes} bytes"
                    )
                middle = start + (end - start) // 2
                append_bounded(start, middle)
                append_bounded(middle, end)
                return
            chunks.append((start, end, payload))

        for start in range(0, source.page_count, page_limit):
            append_bounded(start, min(start + page_limit, source.page_count))
    return chunks


def should_chunk_pdf(
    source_pdf: Path,
    *,
    pages_per_chunk: int | None = None,
    max_chunk_bytes: int = DEFAULT_MAX_CHUNK_BYTES,
) -> bool:
    with fitz.open(source_pdf) as source:
        return source.page_count > (pages_per_chunk or configured_chunk_pages()) or source_pdf.stat().st_size > max_chunk_bytes


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def chunk_cache_digest(
    payload: bytes,
    *,
    model: str,
    base_url: str,
    optional_payload: dict[str, Any] | None,
) -> str:
    """Compute cache identity from PDF chunk bytes, model, endpoint, and result-affecting options."""
    identity = {
        "pdf_sha256": _sha256(payload),
        "model": paddle_api.normalize_model_name(model or ""),
        "base_url": (base_url or paddle_api.PADDLE_BASE_URL).strip().rstrip("/").lower(),
        "optional_payload": optional_payload or {},
    }
    encoded = json.dumps(identity, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.tmp-{os.getpid()}-{time.time_ns()}")
    try:
        tmp_path.write_text(
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _env_number(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "") or default)
    except ValueError:
        return default


def _env_workers() -> int:
    try:
        return max(1, int(os.environ.get(WORKERS_ENV, "") or DEFAULT_WORKERS))
    except ValueError:
        return DEFAULT_WORKERS


def merge_paddle_chunks(
    chunks: list[tuple[int, dict[str, Any]]],
    *,
    expected_pages: int | None = None,
) -> dict[str, Any]:
    """Merge ordered chunk results and remap local page indices and block IDs globally."""
    ordered = sorted(chunks, key=lambda item: item[0])
    layout: list[dict[str, Any]] = []
    page_metadata: list[Any] = []
    chunk_metadata: list[dict[str, Any]] = []
    first_info: dict[str, Any] = {}
    all_page_meta_complete = True
    expected_next_start = 0
    for start_page, raw_payload in ordered:
        if start_page != expected_next_start:
            raise RuntimeError(
                f"Paddle chunk merge gap/overlap at page {expected_next_start + 1}: "
                f"next chunk starts at page {start_page + 1}"
            )
        payload = json.loads(json.dumps(raw_payload))
        if not first_info:
            first_info = dict(payload.get("dataInfo") or {})
        raw_pages = payload.get("layoutParsingResults") or []
        pages: list[dict[str, Any]] = []
        for local_index, page in enumerate(raw_pages):
            if not isinstance(page, dict):
                page = {}
            global_index = start_page + local_index
            for key in ("pageIndex", "page_index", "page_idx"):
                if key in page:
                    page[key] = global_index
            if "pageIndex" not in page and "page_index" not in page and "page_idx" not in page:
                page["pageIndex"] = global_index
            for key in ("pageNo", "page_no", "pageNumber"):
                if key in page:
                    page[key] = global_index + 1
            blocks = (((page.get("prunedResult") or {}).get("parsing_res_list")) or [])
            offset = start_page * 1000
            for block in blocks:
                if not isinstance(block, dict):
                    continue
                for key in ("global_block_id", "global_group_id"):
                    if isinstance(block.get(key), int):
                        block[key] += offset
            pages.append(page)
        layout.extend(pages)
        raw_chunk_pages_meta = (payload.get("dataInfo") or {}).get("pages") or []
        if isinstance(raw_chunk_pages_meta, list) and len(raw_chunk_pages_meta) == len(pages):
            page_metadata.extend(raw_chunk_pages_meta)
        else:
            all_page_meta_complete = False
            for idx in range(len(pages)):
                entry = (
                    raw_chunk_pages_meta[idx]
                    if isinstance(raw_chunk_pages_meta, list) and idx < len(raw_chunk_pages_meta) and isinstance(raw_chunk_pages_meta[idx], dict)
                    else {}
                )
                page_metadata.append(entry)
        chunk_metadata.append(dict(payload.get("_meta") or {}))
        expected_next_start = start_page + len(pages)

    if expected_pages is not None and len(layout) != expected_pages:
        raise RuntimeError(
            f"Paddle merged result is missing pages: received {len(layout)} of {expected_pages} pages"
        )

    first_info.pop("pages", None)
    first_info["numPages"] = len(layout)
    first_info["pages"] = page_metadata
    return {
        "layoutParsingResults": layout,
        "dataInfo": first_info,
        "_meta": {
            "source": "paddle_jsonl",
            "transport": "chunked_local_upload",
            "dataInfoComplete": all_page_meta_complete
            and len(page_metadata) == len(layout)
            and all(bool(entry) for entry in page_metadata)
            and all(meta.get("dataInfoComplete", True) for meta in chunk_metadata),
            "chunks": chunk_metadata,
        },
    }


def request_chunks(
    page_chunks: list[tuple[int, int, bytes]],
    *,
    token: str,
    model: str,
    optional_payload: dict[str, Any],
    base_url: str,
    poll_timeout: int,
    poll_interval: float = POLL_SECONDS,
    raw_dir: Path,
    no_cache: bool = False,
    submit: Callable[..., tuple[str, str]] = paddle_api.submit_local_file,
    query: Callable[..., dict[str, Any]] = paddle_api.query_job,
    download: Callable[..., dict[str, Any]] = paddle_api.download_jsonl_result,
    workers: int | None = None,
    hedge_seconds: float | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> list[tuple[int, dict[str, Any]]]:
    """Run up to ``workers`` Paddle tasks concurrently and retry stuck/failed chunks."""
    raw_dir.mkdir(parents=True, exist_ok=True)
    worker_limit = max(1, workers or _env_workers())
    hedge_delay = _env_number(HEDGE_SECONDS_ENV, DEFAULT_HEDGE_SECONDS) if hedge_seconds is None else hedge_seconds
    runs: list[_ChunkRun] = []
    with tempfile.TemporaryDirectory(prefix="retainpdf-paddle-chunks-") as temp_dir:
        for index, (start, end, payload) in enumerate(page_chunks):
            digest = chunk_cache_digest(
                payload,
                model=model,
                base_url=base_url,
                optional_payload=optional_payload,
            )
            chunk_path = Path(temp_dir) / f"chunk-{index:04d}.pdf"
            upload_bytes = (
                payload + f"\n% retain-pdf no-cache bust {time.time_ns()}-{index}\n".encode("ascii")
                if no_cache
                else payload
            )
            chunk_path.write_bytes(upload_bytes)
            run = _ChunkRun(start=start, end=end, path=chunk_path, digest=digest)
            cache_path = raw_dir / f"chunk-{digest}.json"
            if not no_cache:
                try:
                    candidate = json.loads(cache_path.read_text(encoding="utf-8"))
                    if len(candidate.get("layoutParsingResults") or []) == run.pages:
                        run.payload = candidate
                except (OSError, ValueError, AttributeError):
                    pass
            runs.append(run)

        def submit_chunk(chunk: _ChunkRun) -> None:
            chunk.submits += 1
            job_id, trace_id = submit(
                token=token,
                file_path=chunk.path,
                model=model,
                optional_payload=optional_payload,
                base_url=base_url,
            )
            chunk.jobs.append((job_id, trace_id, clock()))

        waiting = [chunk for chunk in runs if chunk.payload is None]
        while any(chunk.payload is None for chunk in runs):
            active = [chunk for chunk in runs if chunk.payload is None and chunk.jobs]
            while waiting and len(active) < worker_limit:
                chunk = waiting.pop(0)
                submit_chunk(chunk)
                active.append(chunk)

            for chunk in active:
                for job_id, trace_id, submitted_at in list(chunk.jobs):
                    if chunk.payload is not None:
                        break
                    if clock() - submitted_at > poll_timeout:
                        chunk.jobs.remove((job_id, trace_id, submitted_at))
                        if not chunk.jobs:
                            if chunk.submits >= MAX_SUBMITS_PER_CHUNK:
                                raise TimeoutError(
                                    f"Paddle chunk pages {chunk.start + 1}-{chunk.end} timed out "
                                    f"after {chunk.submits} submissions"
                                )
                            waiting.insert(0, chunk)
                        continue
                    task = query(token=token, job_id=job_id, base_url=base_url)
                    state = str(task.get("state", "") or "").strip().lower()
                    progress = task.get("extractProgress") or {}
                    if int(progress.get("extractedPages") or 0) > 0:
                        chunk.progressed = True
                    if state == "done":
                        result_url = task.get("resultUrl") or {}
                        jsonl_url = str(result_url.get("jsonUrl", "") or "").strip()
                        if not jsonl_url:
                            raise RuntimeError(
                                f"Paddle chunk pages {chunk.start + 1}-{chunk.end} "
                                "finished without a result URL"
                            )
                        payload = download(jsonl_url=jsonl_url)
                        actual_pages = len(payload.get("layoutParsingResults") or [])
                        if actual_pages != chunk.pages:
                            raise RuntimeError(
                                f"Paddle chunk pages {chunk.start + 1}-{chunk.end} "
                                f"returned {actual_pages} pages, expected {chunk.pages}"
                            )
                        meta = dict(payload.get("_meta") or {})
                        meta.update({"taskId": job_id, "traceId": trace_id})
                        payload["_meta"] = meta
                        chunk.payload = payload
                        chunk.jobs.clear()
                        if not no_cache:
                            _atomic_write_json(raw_dir / f"chunk-{chunk.digest}.json", payload)
                    elif state == "failed":
                        chunk.jobs.remove((job_id, trace_id, submitted_at))
                        if not chunk.jobs:
                            if chunk.submits >= MAX_SUBMITS_PER_CHUNK:
                                detail = str(task.get("errorMsg", task.get("msg", "")) or "")
                                raise RuntimeError(
                                    f"Paddle chunk pages {chunk.start + 1}-{chunk.end} "
                                    f"failed after {chunk.submits} submissions: {detail}"
                                )
                            waiting.insert(0, chunk)

            if not waiting:
                for chunk in runs:
                    if (
                        chunk.payload is None
                        and chunk.jobs
                        and not chunk.hedged
                        and not chunk.progressed
                        and chunk.submits < MAX_SUBMITS_PER_CHUNK
                        and clock() - chunk.jobs[0][2] >= hedge_delay
                    ):
                        chunk.hedged = True
                        submit_chunk(chunk)
            if any(chunk.payload is None for chunk in runs):
                sleep(max(0.1, poll_interval))

    return [(chunk.start, chunk.payload) for chunk in runs if chunk.payload is not None]


def run_paddle_chunked(
    source_pdf: Path,
    *,
    token: str,
    model: str,
    optional_payload: dict[str, Any],
    base_url: str,
    poll_interval: int,
    poll_timeout: int,
    raw_dir: Path,
    no_cache: bool = False,
    submit: Callable[..., tuple[str, str]] = paddle_api.submit_local_file,
    query: Callable[..., dict[str, Any]] = paddle_api.query_job,
    download: Callable[..., dict[str, Any]] = paddle_api.download_jsonl_result,
    pages_per_chunk: int | None = None,
    max_chunk_bytes: int = DEFAULT_MAX_CHUNK_BYTES,
    workers: int | None = None,
    hedge_seconds: float | None = None,
) -> dict[str, Any]:
    """Submit each bounded page PDF and reuse cached OCR results by deterministic bytes."""
    raw_dir.mkdir(parents=True, exist_ok=True)
    page_chunks = split_pdf_bytes(
        source_pdf,
        pages_per_chunk=pages_per_chunk,
        max_chunk_bytes=max_chunk_bytes,
    )
    results = request_chunks(
        page_chunks,
        token=token,
        model=model,
        optional_payload=optional_payload,
        base_url=base_url,
        poll_timeout=poll_timeout,
        poll_interval=poll_interval,
        raw_dir=raw_dir,
        no_cache=no_cache,
        submit=submit,
        query=query,
        download=download,
        workers=workers,
        hedge_seconds=hedge_seconds,
    )
    expected_pages = sum(end - start for start, end, _payload in page_chunks)
    return merge_paddle_chunks(results, expected_pages=expected_pages)


__all__ = [
    "DEFAULT_MAX_CHUNK_BYTES",
    "chunk_cache_digest",
    "configured_chunk_pages",
    "merge_paddle_chunks",
    "page_subset_bytes",
    "request_chunks",
    "run_paddle_chunked",
    "should_chunk_pdf",
    "split_pdf_bytes",
]
