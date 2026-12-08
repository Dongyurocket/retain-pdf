from __future__ import annotations

import sys
from pathlib import Path

import pytest


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from services.rendering.output.typst import overlay_chunk_compile as chunks


@pytest.fixture(autouse=True)
def _clear_overlay_chunk_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "RETAIN_TYPST_OVERLAY_CHUNKED",
        "RETAIN_TYPST_OVERLAY_CHUNK_MIN_PAGES",
        "RETAIN_TYPST_OVERLAY_CHUNK_PAGES",
    ):
        monkeypatch.delenv(name, raising=False)


def test_two_thousand_page_books_auto_chunk_into_1024_page_parts() -> None:
    assert not chunks.should_use_chunked_overlay_compile(1999)
    assert chunks.should_use_chunked_overlay_compile(2000)
    assert chunks._chunk_page_count(1999) == chunks.DEFAULT_CHUNK_PAGE_COUNT
    assert chunks._chunk_page_count(2000) == 1024


def test_environment_switch_still_forces_chunking_for_smaller_books(monkeypatch) -> None:
    monkeypatch.setenv("RETAIN_TYPST_OVERLAY_CHUNKED", "1")

    assert chunks.should_use_chunked_overlay_compile(500)
    assert chunks._chunk_page_count(500) == chunks.DEFAULT_CHUNK_PAGE_COUNT

    monkeypatch.setenv("RETAIN_TYPST_OVERLAY_CHUNK_PAGES", "300")
    assert chunks._chunk_page_count(500) == 300
