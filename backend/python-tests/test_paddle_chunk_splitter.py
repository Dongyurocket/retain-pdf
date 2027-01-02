from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

import fitz
import pytest

from services.ocr_provider import paddle_chunk_splitter as splitter
from services.ocr_provider.paddle_chunked import page_subset_bytes


SCRIPTS_ROOT = Path(__file__).resolve().parents[1] / "scripts"
BOUNDARY_PAGES = (1, 9, 10, 11, 20, 21, 99, 100, 101, 998, 999, 1000, 1001, 1050, 1168, 1169)


@pytest.fixture
def small_pdf(tmp_path: Path) -> Path:
    path = tmp_path / "small.pdf"
    with fitz.open() as document:
        for number in range(1, 9):
            document.new_page().insert_text((40, 40), f"Page {number}")
        document.set_metadata({"title": "Metadata must be cleared"})
        document.save(path)
    return path


def _intervals(manifest: dict) -> list[tuple[int, int]]:
    return [(chunk["start_page"], chunk["end_page"]) for chunk in manifest["chunks"]]


def _canonical_size(source: fitz.Document, start: int, end: int) -> int:
    with fitz.open() as subset:
        subset.insert_pdf(source, from_page=start, to_page=end - 1)
        subset.set_metadata({})
        return len(subset.tobytes(garbage=4, deflate=True, no_new_id=True))


def test_1169_page_split_is_deterministic_and_preserves_boundaries(
    long_document_1169_pdf: Path, tmp_path: Path,
) -> None:
    first_dir, second_dir = tmp_path / "first", tmp_path / "second"
    first = splitter.split_pdf_to_chunk_files(long_document_1169_pdf, first_dir)
    second = splitter.split_pdf_to_chunk_files(long_document_1169_pdf, second_dir)
    assert first == second
    assert first["splitter_contract_version"] == splitter.SPLITTER_CONTRACT_VERSION == 1
    assert first["source_total_pages"] == 1169
    assert first["source_pdf_sha256"] == hashlib.sha256(long_document_1169_pdf.read_bytes()).hexdigest()
    assert first["pages_per_chunk"] == 20
    assert first["max_chunk_bytes"] == 50 * 1024 * 1024
    assert first["reserve_tail_bytes"] == 0
    assert len(first["chunks"]) == 59
    assert first["chunks"][-1]["page_count"] == 9
    assert _intervals(first) == [(start, min(start + 20, 1169)) for start in range(0, 1169, 20)]
    assert json.loads((first_dir / "chunks.manifest.json").read_text(encoding="utf-8")) == first
    for index, chunk in enumerate(first["chunks"]):
        assert chunk["chunk_index"] == index
        assert chunk["rel_path"] == f"tmp/chunk-{index:04d}.pdf"
        payload = (first_dir / chunk["rel_path"]).read_bytes()
        assert chunk["bytes"] == len(payload)
        assert chunk["pdf_sha256"] == hashlib.sha256(payload).hexdigest()
        with fitz.open(stream=payload, filetype="pdf") as document:
            assert document.page_count == chunk["page_count"]
            assert not document.metadata.get("title")
            for number in BOUNDARY_PAGES:
                if chunk["start_page"] <= number - 1 < chunk["end_page"]:
                    assert f"SOURCE_PAGE_{number:04d}" in document[number - 1 - chunk["start_page"]].get_text()


@pytest.mark.parametrize("reserve_tail_bytes", [0, 137])
def test_recursive_bisection_obeys_byte_limit_and_tail_reservation(
    small_pdf: Path, tmp_path: Path, reserve_tail_bytes: int,
) -> None:
    with fitz.open(small_pdf) as source:
        one_page_cap = max(_canonical_size(source, i, i + 1) for i in range(8))
        assert min(_canonical_size(source, i, i + 2) for i in range(0, 8, 2)) > one_page_cap
    cap = one_page_cap + reserve_tail_bytes
    result = splitter.split_pdf_to_chunk_files(
        small_pdf, tmp_path / "chunks", pages_per_chunk=8,
        max_chunk_bytes=cap, reserve_tail_bytes=reserve_tail_bytes,
    )
    assert _intervals(result) == [(i, i + 1) for i in range(8)]
    assert all(chunk["bytes"] + reserve_tail_bytes <= cap for chunk in result["chunks"])


def test_tail_reservation_alone_can_force_bisection(small_pdf: Path, tmp_path: Path) -> None:
    with fitz.open(small_pdf) as source:
        cap = _canonical_size(source, 0, 8)
    plain = splitter.split_pdf_to_chunk_files(small_pdf, tmp_path / "plain", pages_per_chunk=8, max_chunk_bytes=cap)
    reserved = splitter.split_pdf_to_chunk_files(
        small_pdf, tmp_path / "reserved", pages_per_chunk=8, max_chunk_bytes=cap, reserve_tail_bytes=1,
    )
    assert _intervals(plain) == [(0, 8)]
    assert _intervals(reserved) == [(0, 4), (4, 8)]


def test_single_page_limit_error_uses_one_based_page(small_pdf: Path, tmp_path: Path) -> None:
    with fitz.open(small_pdf) as source:
        size = _canonical_size(source, 0, 1)
    with pytest.raises(ValueError, match=rf"Paddle page 1 PDF chunk is {size} bytes \(\+ 1 reserved\); per-chunk limit is {size} bytes"):
        splitter.split_pdf_to_chunk_files(
            small_pdf, tmp_path / "too-small", max_chunk_bytes=size, reserve_tail_bytes=1,
        )


def test_reuse_preserves_bisected_boundaries_and_digests(small_pdf: Path, tmp_path: Path) -> None:
    with fitz.open(small_pdf) as source:
        cap = _canonical_size(source, 0, 8) - 1
    prior = splitter.split_pdf_to_chunk_files(small_pdf, tmp_path / "prior", pages_per_chunk=8, max_chunk_bytes=cap)
    assert _intervals(prior) == [(0, 4), (4, 8)]
    resumed = splitter.split_pdf_to_chunk_files(small_pdf, tmp_path / "resumed", reuse_intervals=_intervals(prior))
    assert resumed["chunks"] == prior["chunks"]
    stricter = splitter.split_pdf_to_chunk_files(
        small_pdf, tmp_path / "stricter", pages_per_chunk=3, reuse_intervals=_intervals(prior),
    )
    assert _intervals(stricter) == [(0, 3), (3, 4), (4, 7), (7, 8)]


def test_reuse_only_bisects_intervals_exceeding_new_byte_cap(small_pdf: Path, tmp_path: Path) -> None:
    intervals = [(0, 1), (1, 7), (7, 8)]
    with fitz.open(small_pdf) as source:
        cap = max(_canonical_size(source, start, end) for start, end in [(0, 1), (1, 4), (4, 7), (7, 8)])
    prior = splitter.split_pdf_to_chunk_files(small_pdf, tmp_path / "prior", reuse_intervals=intervals)
    result = splitter.split_pdf_to_chunk_files(small_pdf, tmp_path / "new", max_chunk_bytes=cap, reuse_intervals=intervals)
    assert _intervals(result) == [(0, 1), (1, 4), (4, 7), (7, 8)]
    assert result["chunks"][0] == prior["chunks"][0]
    assert result["chunks"][-1]["pdf_sha256"] == prior["chunks"][-1]["pdf_sha256"]


@pytest.mark.parametrize("intervals", [[(1, 8)], [(0, 3), (4, 8)], [(0, 5), (4, 8)], [(0, 0), (0, 8)], [(0, 9)], [(0, 7)]])
def test_invalid_reuse_intervals_are_rejected(small_pdf: Path, tmp_path: Path, intervals: list) -> None:
    with pytest.raises(ValueError, match="reuse_intervals"):
        splitter.split_pdf_to_chunk_files(small_pdf, tmp_path / "invalid", reuse_intervals=intervals)


@pytest.mark.parametrize("params", [
    {"pages_per_chunk": 0}, {"max_chunk_bytes": 0}, {"reserve_tail_bytes": -1},
    {"max_chunk_bytes": 10, "reserve_tail_bytes": 10},
    {"max_chunk_bytes": 10, "reserve_tail_bytes": 11},
])
def test_invalid_limits_are_rejected(small_pdf: Path, tmp_path: Path, params: dict) -> None:
    with pytest.raises(ValueError):
        splitter.split_pdf_to_chunk_files(small_pdf, tmp_path / "invalid", **params)


def test_missing_and_zero_page_source_are_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    missing = tmp_path / "missing.pdf"
    with pytest.raises(FileNotFoundError):
        splitter.split_pdf_to_chunk_files(missing, tmp_path / "out")
    missing.touch()
    empty = MagicMock()
    empty.__enter__.return_value.page_count = 0
    monkeypatch.setattr(splitter.fitz, "open", lambda *_args, **_kwargs: empty)
    with pytest.raises(ValueError, match="no pages"):
        splitter.split_pdf_to_chunk_files(missing, tmp_path / "out")


def test_source_opens_once_and_chunks_are_atomically_replaced(small_pdf: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real_open, real_replace = fitz.open, splitter.os.replace
    source_opens, replacements = [], []

    def track_open(*args, **kwargs):
        if args and args[0] == small_pdf:
            source_opens.append(args[0])
        return real_open(*args, **kwargs)

    def track_replace(source, destination):
        assert Path(source).parent == Path(destination).parent
        replacements.append(Path(destination))
        real_replace(source, destination)

    monkeypatch.setattr(splitter.fitz, "open", track_open)
    monkeypatch.setattr(splitter.os, "replace", track_replace)
    result = splitter.split_pdf_to_chunk_files(small_pdf, tmp_path / "out", pages_per_chunk=2)
    assert source_opens == [small_pdf]
    assert len(replacements) == len(result["chunks"]) + 1
    assert replacements[-1].name == "chunks.manifest.json"
    assert not list((tmp_path / "out").rglob("*.tmp"))


def test_source_digest_reads_fixed_one_mib_blocks(small_pdf: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real_open = Path.open
    read_sizes = []

    class HashReader:
        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.stream.close()

        def read(self, size):
            read_sizes.append(size)
            return self.stream.read(size)

    def track_open(path, *args, **kwargs):
        stream = real_open(path, *args, **kwargs)
        return HashReader(stream) if path == small_pdf else stream

    monkeypatch.setattr(Path, "open", track_open)
    splitter.split_pdf_to_chunk_files(small_pdf, tmp_path / "out")
    assert len(read_sizes) >= 2
    assert set(read_sizes) == {1024 * 1024}


def test_failed_atomic_write_removes_temporary_file(small_pdf: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def reject_replace(*_args):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(splitter.os, "replace", reject_replace)
    output_dir = tmp_path / "out"
    with pytest.raises(OSError, match="simulated replace failure"):
        splitter.split_pdf_to_chunk_files(small_pdf, output_dir)
    assert not list(output_dir.rglob("*.tmp"))
    assert not (output_dir / "chunks.manifest.json").exists()


def test_empty_reuse_intervals_use_default_page_chunks(small_pdf: Path, tmp_path: Path) -> None:
    result = splitter.split_pdf_to_chunk_files(small_pdf, tmp_path / "out", pages_per_chunk=3, reuse_intervals=[])
    assert _intervals(result) == [(0, 3), (3, 6), (6, 8)]


def test_legacy_subset_serialization_compatibility(small_pdf: Path, tmp_path: Path) -> None:
    result = splitter.split_pdf_to_chunk_files(small_pdf, tmp_path / "out", pages_per_chunk=4)
    with fitz.open(small_pdf) as source:
        for chunk in result["chunks"]:
            legacy = page_subset_bytes(source, list(range(chunk["start_page"], chunk["end_page"])))
            with fitz.open(stream=legacy, filetype="pdf") as old, fitz.open(tmp_path / "out" / chunk["rel_path"]) as new:
                assert [p.get_text() for p in old] == [p.get_text() for p in new]
                assert old.metadata == new.metadata
    single = splitter.split_pdf_to_chunk_files(small_pdf, tmp_path / "single", pages_per_chunk=1)
    with fitz.open(small_pdf) as source:
        assert (tmp_path / "single" / single["chunks"][0]["rel_path"]).read_bytes() == page_subset_bytes(source, [0])


def test_cli_non_ascii_spec_and_read_only_contract_checker(long_document_1169_pdf: Path, tmp_path: Path) -> None:
    root = tmp_path / "测试教材_1169页"
    root.mkdir()
    output_dir, manifest_path = root / "分片", root / "清单" / "manifest.json"
    spec_path = root / "split_paddle_chunks.spec.json"
    spec_path.write_text(json.dumps({
        "schema_version": splitter.SPLIT_STAGE_SCHEMA_VERSION,
        "inputs": {"source_pdf": str(long_document_1169_pdf)},
        "outputs": {"output_dir": str(output_dir), "manifest_path": str(manifest_path)},
        "params": {"pages_per_chunk": 20, "max_chunk_bytes": 52428800, "reserve_tail_bytes": 10, "reuse_intervals": [[0, 10], [10, 1169]]},
    }, ensure_ascii=False), encoding="utf-8")
    checked = subprocess.run(
        [sys.executable, str(SCRIPTS_ROOT / "devtools/check_stage_specs_contract.py"), "--strict", str(spec_path)],
        capture_output=True, text=True, encoding="utf-8", timeout=60,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    assert checked.returncode == 0, checked.stdout + checked.stderr
    assert "checked=1 skipped=0" in checked.stdout
    assert not output_dir.exists(), "Contract validation must not split the PDF"
    completed = subprocess.run(
        [sys.executable, str(SCRIPTS_ROOT / "entrypoints/run_split_paddle_chunks.py"), "--spec", str(spec_path)],
        capture_output=True, text=True, encoding="utf-8", timeout=60,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    result = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert result["source_total_pages"] == 1169
    assert result["reserve_tail_bytes"] == 10
    assert _intervals(result)[:2] == [(0, 10), (10, 30)]
    assert len(result["chunks"]) == 59


def test_spec_rejects_unknown_schema(tmp_path: Path) -> None:
    path = tmp_path / "split.spec.json"
    path.write_text('{"schema_version": "unknown"}', encoding="utf-8")
    with pytest.raises(ValueError, match="schema_version"):
        splitter.run_split_spec(path)


def test_cli_entrypoint_runs_without_requests_or_provider_pipeline(
    small_pdf: Path, tmp_path: Path,
) -> None:
    blocker_dir = tmp_path / "blocked_deps"
    blocker_dir.mkdir()
    (blocker_dir / "requests.py").write_text(
        'raise ModuleNotFoundError("No module named \'requests\'")\n',
        encoding="utf-8",
    )
    output_dir = tmp_path / "chunks_no_requests"
    manifest_path = output_dir / "chunks.manifest.json"
    spec_path = tmp_path / "split_no_requests.spec.json"
    spec_path.write_text(
        json.dumps(
            {
                "schema_version": splitter.SPLIT_STAGE_SCHEMA_VERSION,
                "inputs": {"source_pdf": str(small_pdf)},
                "outputs": {"output_dir": str(output_dir), "manifest_path": str(manifest_path)},
                "params": {"pages_per_chunk": 4, "max_chunk_bytes": 52428800, "reserve_tail_bytes": 0},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = str(blocker_dir) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env["PYTHONIOENCODING"] = "utf-8"
    completed = subprocess.run(
        [sys.executable, str(SCRIPTS_ROOT / "entrypoints/run_split_paddle_chunks.py"), "--spec", str(spec_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        env=env,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    result = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert result["source_total_pages"] == 8
    assert _intervals(result) == [(0, 4), (4, 8)]
