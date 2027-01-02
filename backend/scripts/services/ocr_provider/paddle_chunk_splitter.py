"""Split a local Paddle PDF in one source-document session, without uploading it."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any

import fitz


SPLITTER_CONTRACT_VERSION = 1
SPLIT_STAGE_SCHEMA_VERSION = "split-paddle-chunks.stage.v1"
DEFAULT_PAGES_PER_CHUNK = 20
DEFAULT_MAX_CHUNK_BYTES = 50 * 1024 * 1024


def _validate_limits(pages_per_chunk: int, max_chunk_bytes: int, reserve_tail_bytes: int) -> None:
    for name, value, minimum in (
        ("pages_per_chunk", pages_per_chunk, 1),
        ("max_chunk_bytes", max_chunk_bytes, 1),
        ("reserve_tail_bytes", reserve_tail_bytes, 0),
    ):
        if type(value) is not int or value < minimum:
            raise ValueError(f"{name} must be an integer >= {minimum}")
    if reserve_tail_bytes >= max_chunk_bytes:
        raise ValueError("reserve_tail_bytes must be less than max_chunk_bytes")


def _validate_interval_shape(reuse_intervals: list[tuple[int, int]] | None) -> None:
    if reuse_intervals is None:
        return
    if not isinstance(reuse_intervals, list):
        raise ValueError("reuse_intervals must be a list of [start, end) pairs")
    for interval in reuse_intervals:
        if (
            not isinstance(interval, (list, tuple))
            or len(interval) != 2
            or any(type(value) is not int for value in interval)
            or not 0 <= interval[0] < interval[1]
        ):
            raise ValueError("reuse_intervals must contain integer pairs with 0 <= start < end")


def _initial_intervals(
    total_pages: int, pages_per_chunk: int, reuse_intervals: list[tuple[int, int]] | None,
) -> list[tuple[int, int]]:
    _validate_interval_shape(reuse_intervals)
    intervals = reuse_intervals or [(0, total_pages)]
    cursor = 0
    for start, end in intervals:
        if start != cursor or end > total_pages:
            raise ValueError("reuse_intervals must cover the source contiguously from 0 to source.page_count")
        cursor = end
    if cursor != total_pages:
        raise ValueError("reuse_intervals must cover the source contiguously from 0 to source.page_count")
    return [
        (start, min(start + pages_per_chunk, end))
        for interval_start, end in intervals
        for start in range(interval_start, end, pages_per_chunk)
    ]


def _source_sha256(source_pdf: Path) -> str:
    digest = hashlib.sha256()
    with source_pdf.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def _atomic_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_path, path)
    finally:
        temporary_path.unlink(missing_ok=True)


def split_pdf_to_chunk_files(
    source_pdf: Path,
    output_dir: Path,
    *,
    manifest_path: Path | None = None,
    pages_per_chunk: int = DEFAULT_PAGES_PER_CHUNK,
    max_chunk_bytes: int = DEFAULT_MAX_CHUNK_BYTES,
    reserve_tail_bytes: int = 0,
    reuse_intervals: list[tuple[int, int]] | None = None,
) -> dict[str, Any]:
    """Write bounded canonical chunks and publish their manifest after completion.

    Intervals and page indices are zero-based and half-open. A reused interval
    keeps its boundary unless the current page or byte cap requires subdividing.
    Contract v1 uses one insert_pdf call per interval; legacy per-page extraction
    has the same content but is not guaranteed to have identical PDF bytes.
    """
    source_pdf, output_dir = Path(source_pdf), Path(output_dir)
    _validate_limits(pages_per_chunk, max_chunk_bytes, reserve_tail_bytes)
    if not source_pdf.is_file():
        raise FileNotFoundError(f"Paddle source PDF not found: {source_pdf}")
    chunks: list[dict[str, Any]] = []
    with fitz.open(source_pdf) as source:
        total_pages = source.page_count
        if total_pages < 1:
            raise ValueError("Paddle source PDF has no pages")
        intervals = _initial_intervals(total_pages, pages_per_chunk, reuse_intervals)
        source_digest = _source_sha256(source_pdf)

        def write_interval(start: int, end: int) -> None:
            with fitz.open() as subset:
                subset.insert_pdf(source, from_page=start, to_page=end - 1)
                subset.set_metadata({})
                payload = subset.tobytes(garbage=4, deflate=True, no_new_id=True)
            size = len(payload)
            if size + reserve_tail_bytes > max_chunk_bytes:
                del payload
                if end - start <= 1:
                    raise ValueError(
                        f"Paddle page {start + 1} PDF chunk is {size} bytes (+ {reserve_tail_bytes} reserved); "
                        f"per-chunk limit is {max_chunk_bytes} bytes"
                    )
                mid = start + (end - start) // 2
                write_interval(start, mid)
                write_interval(mid, end)
                return
            chunk_index = len(chunks)
            rel_path = f"tmp/chunk-{chunk_index:04d}.pdf"
            _atomic_write(output_dir / rel_path, payload)
            digest = hashlib.sha256(payload).hexdigest()
            del payload
            chunks.append({
                "chunk_index": chunk_index,
                "start_page": start,
                "end_page": end,
                "page_count": end - start,
                "rel_path": rel_path,
                "bytes": size,
                "pdf_sha256": digest,
            })

        for start, end in intervals:
            write_interval(start, end)

    manifest = {
        "splitter_contract_version": SPLITTER_CONTRACT_VERSION,
        "source_total_pages": total_pages,
        "source_pdf_sha256": source_digest,
        "pages_per_chunk": pages_per_chunk,
        "max_chunk_bytes": max_chunk_bytes,
        "reserve_tail_bytes": reserve_tail_bytes,
        "chunks": chunks,
    }
    target = Path(manifest_path) if manifest_path is not None else output_dir / "chunks.manifest.json"
    _atomic_write(target, (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    return manifest


def load_split_spec(spec_path: Path) -> dict[str, Any]:
    """Validate the split stage contract without opening a PDF or writing files."""
    with Path(spec_path).open("r", encoding="utf-8") as stream:
        spec = json.load(stream)
    if not isinstance(spec, dict) or spec.get("schema_version") != SPLIT_STAGE_SCHEMA_VERSION:
        raise ValueError(f"schema_version must be {SPLIT_STAGE_SCHEMA_VERSION!r}")
    sections = {}
    for name in ("inputs", "outputs", "params"):
        section = spec.get(name, {})
        if not isinstance(section, dict):
            raise ValueError(f"{name} must be an object")
        sections[name] = section

    def path_value(section: str, name: str, *, optional: bool = False) -> Path | None:
        raw = sections[section].get(name)
        if optional and raw is None:
            return None
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError(f"{section}.{name} must be a non-empty path")
        return Path(raw)

    params = sections["params"]
    arguments = {
        "source_pdf": path_value("inputs", "source_pdf"),
        "output_dir": path_value("outputs", "output_dir"),
        "manifest_path": path_value("outputs", "manifest_path", optional=True),
        "pages_per_chunk": params.get("pages_per_chunk", DEFAULT_PAGES_PER_CHUNK),
        "max_chunk_bytes": params.get("max_chunk_bytes", DEFAULT_MAX_CHUNK_BYTES),
        "reserve_tail_bytes": params.get("reserve_tail_bytes", 0),
        "reuse_intervals": params.get("reuse_intervals"),
    }
    _validate_limits(arguments["pages_per_chunk"], arguments["max_chunk_bytes"], arguments["reserve_tail_bytes"])
    _validate_interval_shape(arguments["reuse_intervals"])
    return arguments


def run_split_spec(spec_path: Path) -> dict[str, Any]:
    return split_pdf_to_chunk_files(**load_split_spec(spec_path))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Split a Paddle source PDF into bounded local chunk files.")
    parser.add_argument("--spec", type=Path, required=True)
    args = parser.parse_args(argv)
    run_split_spec(args.spec)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
