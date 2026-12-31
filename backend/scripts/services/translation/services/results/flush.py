from __future__ import annotations

import time
from pathlib import Path
from typing import Callable

from services.translation.services.results.page_io import save_pages


class TranslationFlushState:
    def __init__(
        self,
        *,
        page_payloads: dict[int, list[dict]],
        translation_paths: dict[int, Path],
        flush_interval: int,
        total_batches: int,
        progress_callback: Callable[[int, int, set[int], str], None] | None = None,
        flush_callback: Callable[[set[int]], None] | None = None,
    ) -> None:
        self.page_payloads = page_payloads
        self.translation_paths = translation_paths
        self.flush_interval = max(1, flush_interval)
        self.total_batches = total_batches
        self.progress_callback = progress_callback
        self.flush_callback = flush_callback
        self.dirty_pages: set[int] = set()
        self._last_progress_emit_at = 0.0
        self._last_progress_emit_completed = 0
        self._last_flush_completed = 0
        self._applied_batches_since_flush = 0
        self._applied_batches_tracked = False
        self.applied_batches_total = 0
        self.flush_count = 0
        self.flushed_page_total = 0
        self.flush_elapsed_ms = 0
        self.max_flush_pages = 0

    def mark_dirty(self, pages: set[int]) -> None:
        self.dirty_pages.update(pages)

    def record_applied_batches(self, count: int = 1) -> None:
        increment = max(0, int(count))
        self._applied_batches_tracked = True
        self._applied_batches_since_flush += increment
        self.applied_batches_total += increment

    def record_progress(self, completed: int, touched_pages: set[int], *, substage: str = "translation_batches") -> None:
        if self.progress_callback is not None:
            now = time.perf_counter()
            if (
                completed < self.total_batches
                and completed - self._last_progress_emit_completed < 20
                and now - self._last_progress_emit_at < 1.0
            ):
                return
            self._last_progress_emit_at = now
            self._last_progress_emit_completed = completed
            self.progress_callback(completed, self.total_batches, touched_pages, substage)

    def flush_if_due(
        self,
        completed: int | None = None,
        *,
        label: str,
        applied_batches: int | None = None,
    ) -> bool:
        if applied_batches is not None:
            self.record_applied_batches(applied_batches)
        if self._applied_batches_tracked:
            due_by_count = self._applied_batches_since_flush >= self.flush_interval
        elif completed is not None:
            due_by_count = completed - self._last_flush_completed >= self.flush_interval
        else:
            due_by_count = False
        due_by_end = completed is not None and completed >= self.total_batches
        if not (due_by_count or due_by_end):
            return False
        flushed = self.flush(label=label)
        if completed is not None:
            self._last_flush_completed = completed
        self._applied_batches_since_flush = 0
        return flushed

    def flush(self, *, label: str) -> bool:
        if not self.dirty_pages:
            self._applied_batches_since_flush = 0
            return False
        save_started = time.perf_counter()
        flushed_pages = set(self.dirty_pages)
        page_count = len(flushed_pages)
        save_pages(self.page_payloads, self.translation_paths, flushed_pages, refresh_units=False)
        elapsed_ms = int(round((time.perf_counter() - save_started) * 1000))
        self.flush_count += 1
        self.flushed_page_total += page_count
        self.flush_elapsed_ms += max(0, elapsed_ms)
        self.max_flush_pages = max(self.max_flush_pages, page_count)
        print(
            f"book: {label} pages={page_count} in {time.perf_counter() - save_started:.2f}s",
            flush=True,
        )
        if self.flush_callback is not None:
            self.flush_callback(flushed_pages)
        self.dirty_pages.clear()
        self._applied_batches_since_flush = 0
        return True

    def final_flush(self) -> None:
        self.flush(label="final flush")

    def stats(self) -> dict[str, int]:
        return {
            "flush_count": self.flush_count,
            "flushed_page_total": self.flushed_page_total,
            "flush_elapsed_ms": self.flush_elapsed_ms,
            "max_flush_pages": self.max_flush_pages,
        }


__all__ = ["TranslationFlushState"]
