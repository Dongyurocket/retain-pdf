from __future__ import annotations

import sys
from pathlib import Path
import threading
import time

import pytest


REPO_SCRIPTS_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_SCRIPTS_ROOT))

from services.translation.services.results.applier import TranslationResultApplier
from services.translation.workflow import batch_runner


class _FlushState:
    def __init__(self) -> None:
        self.dirty_pages: set[int] = set()
        self.progress: list[tuple[int, set[int], str]] = []
        self.flush_labels: list[str] = []
        self.final_flushed = False
        self.total_batches = 0

    def mark_dirty(self, pages: set[int]) -> None:
        self.dirty_pages.update(pages)

    def record_progress(self, completed: int, touched_pages: set[int], *, substage: str = "translation_batches") -> None:
        self.progress.append((completed, set(touched_pages), substage))

    def flush_if_due(self, _completed: int, *, label: str) -> None:
        self.flush_labels.append(label)

    def final_flush(self) -> None:
        self.final_flushed = True


@pytest.mark.parametrize("queue_name", ["batched_fast", "single_fast"])
@pytest.mark.parametrize("worker_count", [1, 2, 4])
def test_parallel_batch_runner_only_keeps_worker_count_futures_active(
    monkeypatch, queue_name: str, worker_count: int,
) -> None:
    batches = [[{"item_id": f"i{index}", "page_idx": index, "source_text": str(index)}] for index in range(6)]
    payload = [
        {"item_id": f"i{index}", "page_idx": index, "source_text": str(index), "translated_text": ""}
        for index in range(6)
    ]
    lock = threading.Lock()
    active = 0
    peak_active = 0

    def _translate(batch, **_kwargs):
        nonlocal active, peak_active
        with lock:
            active += 1
            peak_active = max(peak_active, active)
        time.sleep(0.01)
        with lock:
            active -= 1
        item_id = batch[0]["item_id"]
        return {item_id: {"decision": "translate", "translated_text": f"译{item_id}", "final_status": "translated"}}

    monkeypatch.setattr(batch_runner, "translate_batch", _translate)
    flush_state = _FlushState()
    applier = TranslationResultApplier(
        flat_payload=payload,
        item_to_page={item["item_id"]: item["page_idx"] for item in payload},
        duplicate_items_by_rep_id={},
        flush_state=flush_state,
        memory_store=None,
    )

    batch_runner.run_translation_batches_parallel(
        batched_fast_batches=batches if queue_name == "batched_fast" else [],
        single_fast_batches=batches if queue_name == "single_fast" else [],
        single_slow_batches=[],
        queue_workers={"batched_fast": 5, "single_fast": 5, "single_slow": 0, queue_name: worker_count},
        api_key="sk-test",
        model="deepseek-chat",
        base_url="https://example.test",
        domain_guidance="",
        mode="plain",
        translation_context=None,
        memory_store=None,
        result_applier=applier,
        flush_state=flush_state,
    )

    assert peak_active <= worker_count
    assert flush_state.progress[-1][0] == 6


def test_parallel_batch_runner_workers_keep_pulling_when_result_apply_is_slow(monkeypatch) -> None:
    batches = [[{"item_id": f"i{index}", "page_idx": index, "source_text": str(index)}] for index in range(20)]
    payload = [
        {"item_id": f"i{index}", "page_idx": index, "source_text": str(index), "translated_text": ""}
        for index in range(20)
    ]
    lock = threading.Lock()
    started = 0
    peak_started_before_apply = 0
    apply_count = 0

    def _translate(batch, **_kwargs):
        nonlocal started, peak_started_before_apply
        with lock:
            started += 1
            peak_started_before_apply = max(peak_started_before_apply, started - apply_count)
        time.sleep(0.002)
        item_id = batch[0]["item_id"]
        return {item_id: {"decision": "translate", "translated_text": f"译{item_id}", "final_status": "translated"}}

    monkeypatch.setattr(batch_runner, "translate_batch", _translate)
    flush_state = _FlushState()
    applier = TranslationResultApplier(
        flat_payload=payload,
        item_to_page={item["item_id"]: item["page_idx"] for item in payload},
        duplicate_items_by_rep_id={},
        flush_state=flush_state,
        memory_store=None,
    )
    original_apply_batches = applier.apply_batches

    def _slow_apply_batches(*args, **kwargs):
        nonlocal apply_count
        time.sleep(0.01)
        result = original_apply_batches(*args, **kwargs)
        with lock:
            apply_count += 1
        return result

    applier.apply_batches = _slow_apply_batches

    batch_runner.run_translation_batches_parallel(
        batched_fast_batches=[],
        single_fast_batches=batches,
        single_slow_batches=[],
        queue_workers={"batched_fast": 0, "single_fast": 4, "single_slow": 0},
        api_key="sk-test",
        model="deepseek-chat",
        base_url="https://example.test",
        domain_guidance="",
        mode="plain",
        translation_context=None,
        memory_store=None,
        result_applier=applier,
        flush_state=flush_state,
    )

    assert flush_state.progress[-1][0] == 20
    assert peak_started_before_apply > 4


def test_parallel_batch_runner_fast_workers_share_batched_and_single_tail(monkeypatch) -> None:
    batched = [[{"item_id": f"b{index}", "page_idx": index, "source_text": str(index)}] for index in range(2)]
    singles = [[{"item_id": f"s{index}", "page_idx": index + 10, "source_text": str(index)}] for index in range(12)]
    payload = [
        {"item_id": f"b{index}", "page_idx": index, "source_text": str(index), "translated_text": ""}
        for index in range(2)
    ]
    payload.extend(
        {"item_id": f"s{index}", "page_idx": index + 10, "source_text": str(index), "translated_text": ""}
        for index in range(12)
    )
    lock = threading.Lock()
    active = 0
    peak_active = 0

    def _translate(batch, **_kwargs):
        nonlocal active, peak_active
        with lock:
            active += 1
            peak_active = max(peak_active, active)
        time.sleep(0.01)
        with lock:
            active -= 1
        item_id = batch[0]["item_id"]
        return {item_id: {"decision": "translate", "translated_text": f"译{item_id}", "final_status": "translated"}}

    monkeypatch.setattr(batch_runner, "translate_batch", _translate)
    flush_state = _FlushState()
    applier = TranslationResultApplier(
        flat_payload=payload,
        item_to_page={item["item_id"]: item["page_idx"] for item in payload},
        duplicate_items_by_rep_id={},
        flush_state=flush_state,
        memory_store=None,
    )

    batch_runner.run_translation_batches_parallel(
        batched_fast_batches=batched,
        single_fast_batches=singles,
        single_slow_batches=[],
        queue_workers={"batched_fast": 10, "single_fast": 2, "single_slow": 0},
        api_key="sk-test",
        model="deepseek-chat",
        base_url="https://example.test",
        domain_guidance="",
        mode="plain",
        translation_context=None,
        memory_store=None,
        result_applier=applier,
        flush_state=flush_state,
    )

    assert flush_state.progress[-1][0] == 14
    assert peak_active > 2


def test_parallel_batch_runner_keeps_single_fast_workers_separate_from_batched_fast(monkeypatch) -> None:
    batched = [[{"item_id": f"b{index}", "page_idx": index, "source_text": str(index)}] for index in range(8)]
    singles = [[{"item_id": "s0", "page_idx": 20, "source_text": "single"}]]
    payload = [
        {"item_id": f"b{index}", "page_idx": index, "source_text": str(index), "translated_text": ""}
        for index in range(8)
    ]
    payload.append({"item_id": "s0", "page_idx": 20, "source_text": "single", "translated_text": ""})
    started: list[str] = []
    lock = threading.Lock()

    def _translate(batch, **_kwargs):
        item_id = batch[0]["item_id"]
        with lock:
            started.append(item_id)
        if item_id.startswith("b"):
            time.sleep(0.03)
        return {item_id: {"decision": "translate", "translated_text": f"译{item_id}", "final_status": "translated"}}

    monkeypatch.setattr(batch_runner, "translate_batch", _translate)
    flush_state = _FlushState()
    applier = TranslationResultApplier(
        flat_payload=payload,
        item_to_page={item["item_id"]: item["page_idx"] for item in payload},
        duplicate_items_by_rep_id={},
        flush_state=flush_state,
        memory_store=None,
    )

    batch_runner.run_translation_batches_parallel(
        batched_fast_batches=batched,
        single_fast_batches=singles,
        single_slow_batches=[],
        queue_workers={"batched_fast": 1, "single_fast": 1, "single_slow": 0},
        api_key="sk-test",
        model="deepseek-chat",
        base_url="https://example.test",
        domain_guidance="",
        mode="plain",
        translation_context=None,
        memory_store=None,
        result_applier=applier,
        flush_state=flush_state,
    )

    assert "s0" in started[:3]
    assert payload[-1]["translated_text"] == "译s0"


@pytest.mark.parametrize("backlog_queue", ["batched_fast", "single_fast"])
@pytest.mark.parametrize("slow_workers", [0, 1, 2])
def test_parallel_batch_runner_steals_fast_backlog_without_exceeding_caps(
    monkeypatch, backlog_queue: str, slow_workers: int,
) -> None:
    preferred_queue = "single_fast" if backlog_queue == "batched_fast" else "batched_fast"
    batches = {
        backlog_queue: [
            [{"item_id": f"backlog-{index}-{offset}", "page_idx": index, "source_text": str(index)}
             for offset in range(12 if backlog_queue == "batched_fast" else 1)]
            for index in range(8)
        ],
        preferred_queue: [
            [{"item_id": f"quick-{index}-{offset}", "page_idx": index + 10, "source_text": str(index)}
             for offset in range(12 if preferred_queue == "batched_fast" else 1)]
            for index in range(3)
        ],
        "single_slow": [
            [{"item_id": f"slow-{index}", "page_idx": index + 20, "source_text": str(index)}]
            for index in range(6 if slow_workers else 0)
        ],
    }
    payload = [dict(item, translated_text="") for queue in batches.values() for batch in queue for item in batch]
    lock = threading.Lock()
    backlog_barrier = threading.Barrier(4, timeout=2)
    fast_saturated = threading.Event()
    slow_saturated = threading.Event()
    active = {"fast": 0, "slow": 0, "backlog": 0}
    peaks = dict(active)
    seen: list[str] = []

    def _translate(batch, **_kwargs):
        item_id = batch[0]["item_id"]
        is_backlog = item_id.startswith("backlog")
        kind = "slow" if item_id.startswith("slow") else "fast"
        with lock:
            seen.append(item_id)
            active[kind] += 1
            peaks[kind] = max(peaks[kind], active[kind])
            if is_backlog:
                active["backlog"] += 1
                peaks["backlog"] = max(peaks["backlog"], active["backlog"])
                if active["backlog"] == 4:
                    fast_saturated.set()
            if kind == "slow" and active["slow"] == slow_workers:
                slow_saturated.set()
        try:
            if is_backlog:
                backlog_barrier.wait()
                if slow_workers:
                    assert slow_saturated.wait(2)
            elif kind == "slow":
                assert fast_saturated.wait(2)
                assert slow_saturated.wait(2)
            return {
                item["item_id"]: {
                    "decision": "translate", "translated_text": f"译{item['item_id']}", "final_status": "translated",
                }
                for item in batch
            }
        finally:
            with lock:
                active[kind] -= 1
                if is_backlog:
                    active["backlog"] -= 1

    monkeypatch.setattr(batch_runner, "translate_batch", _translate)
    flush_state = _FlushState()
    applier = TranslationResultApplier(
        flat_payload=payload,
        item_to_page={item["item_id"]: item["page_idx"] for item in payload},
        duplicate_items_by_rep_id={},
        flush_state=flush_state,
        memory_store=None,
    )
    batch_runner.run_translation_batches_parallel(
        batched_fast_batches=batches["batched_fast"],
        single_fast_batches=batches["single_fast"],
        single_slow_batches=batches["single_slow"],
        queue_workers={backlog_queue: 1, preferred_queue: 3, "single_slow": slow_workers},
        api_key="sk-test",
        model="deepseek-chat",
        base_url="https://example.test",
        domain_guidance="",
        mode="plain",
        translation_context=None,
        memory_store=None,
        result_applier=applier,
        flush_state=flush_state,
    )

    assert peaks["backlog"] == 4
    assert peaks["fast"] == 4
    assert peaks["slow"] == slow_workers
    total_batches = sum(len(queue) for queue in batches.values())
    assert len(seen) == len(set(seen)) == total_batches
    assert all(item["final_status"] == "translated" for item in payload)
    assert flush_state.progress[-1][0] == total_batches
    assert flush_state.final_flushed
