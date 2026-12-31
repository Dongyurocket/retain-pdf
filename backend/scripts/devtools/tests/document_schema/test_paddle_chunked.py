from __future__ import annotations

import random
import string
import sys
from pathlib import Path

import fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from services.ocr_provider.paddle_chunked import merge_paddle_chunks
from services.ocr_provider.paddle_chunked import page_subset_bytes
from services.ocr_provider.paddle_chunked import request_chunks
from services.ocr_provider.paddle_chunked import should_chunk_pdf
from services.ocr_provider.paddle_chunked import split_pdf_bytes


def _write_pdf(path: Path, page_count: int, *, noisy: bool = False) -> None:
    document = fitz.open()
    for page_index in range(page_count):
        page = document.new_page(width=612, height=792)
        page.insert_text((40, 40), f"Page {page_index + 1}")
        if noisy:
            rng = random.Random(page_index)
            alphabet = string.ascii_letters + string.digits
            for line in range(60):
                text = "".join(rng.choice(alphabet) for _ in range(150))
                page.insert_text((40, 65 + line * 10), text, fontsize=5)
    document.set_metadata({"title": "noncanonical title", "author": "test"})
    document.save(path)
    document.close()


def test_page_subset_bytes_are_deterministic_across_calls(tmp_path: Path) -> None:
    source_path = tmp_path / "source.pdf"
    _write_pdf(source_path, 5)

    with fitz.open(source_path) as source:
        first = page_subset_bytes(source, [0, 2, 4])
        second = page_subset_bytes(source, [0, 2, 4])

    assert first == second


def test_multi_chunk_merge_remaps_page_indices_monotonically() -> None:
    first = {
        "layoutParsingResults": [
            {"pageIndex": 0, "prunedResult": {"parsing_res_list": [{"global_block_id": 1, "global_group_id": 2}]}},
            {"pageIndex": 1, "prunedResult": {"parsing_res_list": [{"global_block_id": 3, "global_group_id": 4}]}},
        ],
        "dataInfo": {"pages": [{"width": 10}, {"width": 10}]},
        "_meta": {},
    }
    second = {
        "layoutParsingResults": [
            {"pageIndex": 0, "prunedResult": {"parsing_res_list": [{"global_block_id": 5, "global_group_id": 6}]}},
            {"pageIndex": 1, "prunedResult": {"parsing_res_list": [{"global_block_id": 7, "global_group_id": 8}]}},
        ],
        "dataInfo": {"pages": [{"width": 20}, {"width": 20}]},
        "_meta": {},
    }

    merged = merge_paddle_chunks([(0, first), (2, second)])

    assert [page["pageIndex"] for page in merged["layoutParsingResults"]] == [0, 1, 2, 3]
    assert [
        page["prunedResult"]["parsing_res_list"][0]["global_block_id"]
        for page in merged["layoutParsingResults"]
    ] == [1, 3, 2005, 2007]
    assert merged["dataInfo"]["numPages"] == 4
    assert len(merged["dataInfo"]["pages"]) == 4


def test_chunk_requests_submit_multiple_tasks_and_merge_results(tmp_path: Path) -> None:
    submitted = []

    def submit(**kwargs):
        submitted.append(kwargs["file_path"].read_bytes())
        return f"job-{len(submitted)}", f"trace-{len(submitted)}"

    def query(*, token, job_id, base_url):
        return {
            "state": "done",
            "resultUrl": {"jsonUrl": f"https://example.test/{job_id}.jsonl"},
        }

    def download(*, jsonl_url):
        job_number = int(jsonl_url.rsplit("/", 1)[-1].split(".")[0].split("-")[1])
        return {
            "layoutParsingResults": [
                {"pageIndex": 0, "prunedResult": {"parsing_res_list": []}}
            ],
            "dataInfo": {"pages": [{"width": job_number}]},
            "_meta": {},
        }

    results = request_chunks(
        [(0, 1, b"first"), (1, 2, b"second")],
        token="test-token",
        model="PaddleOCR-VL-1.6",
        optional_payload={"useLayoutDeform": False},
        base_url="https://example.test",
        poll_timeout=10,
        raw_dir=tmp_path / "cache",
        submit=submit,
        query=query,
        download=download,
        workers=2,
        sleep=lambda _seconds: None,
    )
    merged = merge_paddle_chunks(results)

    assert submitted == [b"first", b"second"]
    assert [page["pageIndex"] for page in merged["layoutParsingResults"]] == [0, 1]


def test_small_pdf_stays_single_shot(tmp_path: Path) -> None:
    source_path = tmp_path / "small.pdf"
    _write_pdf(source_path, 3)

    assert should_chunk_pdf(source_path, pages_per_chunk=10, max_chunk_bytes=50 * 1024 * 1024) is False
    assert len(split_pdf_bytes(source_path, pages_per_chunk=10)) == 1


def test_high_page_and_oversized_pdf_splits_under_chunk_byte_limit(tmp_path: Path) -> None:
    source_path = tmp_path / "large.pdf"
    _write_pdf(source_path, 12, noisy=True)
    max_chunk_bytes = 30_000

    assert should_chunk_pdf(source_path, pages_per_chunk=10, max_chunk_bytes=max_chunk_bytes)
    chunks = split_pdf_bytes(
        source_path,
        pages_per_chunk=10,
        max_chunk_bytes=max_chunk_bytes,
    )

    assert len(chunks) > 1
    assert chunks[0][0] == 0
    assert chunks[-1][1] == 12
    assert all(start < end and len(payload) <= max_chunk_bytes for start, end, payload in chunks)
    assert [start for start, _end, _payload in chunks] == sorted(
        start for start, _end, _payload in chunks
    )


def test_chunk_cache_identity_includes_model_endpoint_and_options(tmp_path: Path) -> None:
    import pytest

    submissions: list[tuple[str, str, dict]] = []

    def submit(**kwargs):
        submissions.append((kwargs["model"], kwargs["base_url"], dict(kwargs["optional_payload"])))
        return f"job-{len(submissions)}", f"trace-{len(submissions)}"

    def query(*, token, job_id, base_url):
        return {"state": "done", "resultUrl": {"jsonUrl": f"https://example.test/{job_id}.jsonl"}}

    def download(*, jsonl_url):
        return {
            "layoutParsingResults": [{"pageIndex": 0, "prunedResult": {"parsing_res_list": []}}],
            "dataInfo": {"pages": [{"width": 600, "height": 800}]},
            "_meta": {},
        }

    raw_dir = tmp_path / "cache"
    common = dict(
        page_chunks=[(0, 1, b"same-pdf-bytes")],
        token="tok",
        poll_timeout=10,
        raw_dir=raw_dir,
        submit=submit,
        query=query,
        download=download,
        workers=1,
        sleep=lambda _s: None,
    )
    # First request misses cache
    request_chunks(model="PaddleOCR-VL-1.6", optional_payload={"mergeTables": False}, base_url="https://a.test", **common)
    assert len(submissions) == 1
    # Identical request hits cache
    request_chunks(model="PaddleOCR-VL-1.6", optional_payload={"mergeTables": False}, base_url="https://a.test", **common)
    assert len(submissions) == 1
    # Model change misses cache
    request_chunks(model="PaddleOCR-VL-1.8", optional_payload={"mergeTables": False}, base_url="https://a.test", **common)
    assert len(submissions) == 2
    # Endpoint change misses cache
    request_chunks(model="PaddleOCR-VL-1.6", optional_payload={"mergeTables": False}, base_url="https://b.test", **common)
    assert len(submissions) == 3
    # Option change misses cache
    request_chunks(model="PaddleOCR-VL-1.6", optional_payload={"mergeTables": True}, base_url="https://a.test", **common)
    assert len(submissions) == 4
    # Explicit no_cache bypasses cache
    request_chunks(model="PaddleOCR-VL-1.6", optional_payload={"mergeTables": False}, base_url="https://a.test", no_cache=True, **common)
    assert len(submissions) == 5

    # Missing pages inside chunk fails clearly with 1-based page range
    with pytest.raises(RuntimeError, match="pages 1-2 returned 1 pages, expected 2"):
        request_chunks(
            [(0, 2, b"two-pages")],
            token="tok",
            model="PaddleOCR-VL-1.6",
            optional_payload={},
            base_url="https://a.test",
            poll_timeout=10,
            raw_dir=tmp_path / "cache-missing",
            submit=submit,
            query=query,
            download=download,
            workers=1,
            sleep=lambda _s: None,
        )


def test_merge_paddle_chunks_keeps_blank_pages_and_prevents_datainfo_shift() -> None:
    chunk0 = {
        "layoutParsingResults": [
            {"pageIndex": 0, "prunedResult": {"parsing_res_list": []}},
            {"pageIndex": 1, "prunedResult": {"parsing_res_list": [{"global_block_id": 1}]}},
        ],
        "dataInfo": {},  # Missing page dims in chunk 0 must NOT shift chunk 1 dims onto pages 0-1
        "_meta": {},
    }
    chunk1 = {
        "layoutParsingResults": [
            {"pageIndex": 0, "prunedResult": {"parsing_res_list": [{"global_block_id": 2}]}},
        ],
        "dataInfo": {"pages": [{"width": 800, "height": 600}]},
        "_meta": {},
    }
    merged = merge_paddle_chunks([(0, chunk0), (2, chunk1)], expected_pages=3)
    assert [p["pageIndex"] for p in merged["layoutParsingResults"]] == [0, 1, 2]
    assert merged["layoutParsingResults"][0]["prunedResult"]["parsing_res_list"] == []
    assert merged["dataInfo"]["pages"] == [{}, {}, {"width": 800, "height": 600}]
    assert merged["_meta"]["dataInfoComplete"] is False
