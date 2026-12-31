from __future__ import annotations

import sys
from pathlib import Path


REPO_SCRIPTS_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_SCRIPTS_ROOT))

from services.translation.services.results import flush as flush_module
from services.translation.services.results.flush import TranslationFlushState


def test_translation_batch_flush_skips_full_unit_refresh(monkeypatch, tmp_path: Path) -> None:
    calls: list[dict] = []

    def _save_pages(page_payloads, translation_paths, page_indices=None, *, refresh_units=True):
        calls.append(
            {
                "page_indices": set(page_indices or []),
                "refresh_units": refresh_units,
            }
        )

    monkeypatch.setattr(flush_module, "save_pages", _save_pages)

    state = TranslationFlushState(
        page_payloads={0: [{"item_id": "p001-b001"}], 1: [{"item_id": "p002-b001"}]},
        translation_paths={0: tmp_path / "page-001.json", 1: tmp_path / "page-002.json"},
        flush_interval=1,
        total_batches=2,
    )
    state.mark_dirty({1})
    state.flush(label="test flush")

    assert calls == [{"page_indices": {1}, "refresh_units": False}]
    assert state.stats()["flush_count"] == 1
    assert state.stats()["flushed_page_total"] == 1
    assert state.stats()["max_flush_pages"] == 1
    assert state.stats()["flush_elapsed_ms"] >= 0


def test_tail_retry_flushes_checkpoints_by_applied_batches_across_sequential_parallel_and_early_drain(
    tmp_path: Path,
) -> None:
    import json
    import pytest
    from services.translation.llm.shared.control_context import build_translation_control_context
    from services.translation.llm.shared.tail_retry_queue import TranslationTailItem
    from services.translation.services.results.applier import TranslationResultApplier
    from services.translation.workflow.scheduling.tail_retry import _drain_translation_tail_queue

    for tail_workers, update_total_batches in ((1, True), (3, True), (2, False)):
        case_dir = tmp_path / f"w{tail_workers}_u{int(update_total_batches)}"
        case_dir.mkdir(parents=True, exist_ok=True)
        # Simulate 190 completed main batches followed by 30 tail items, flush_interval=4,
        # interrupted on the 9th tail item: first 8 tail items must already be checkpointed on disk.
        page_payloads: dict[int, list[dict]] = {}
        translation_paths: dict[int, Path] = {}
        for page_idx in range(30):
            page_payloads[page_idx] = [
                {
                    "item_id": f"tail-{page_idx + 1}",
                    "page_idx": page_idx,
                    "source_text": f"Source {page_idx + 1}",
                    "translated_text": "",
                    "should_translate": True,
                }
            ]
            translation_paths[page_idx] = case_dir / f"page-{page_idx + 1:04d}.json"

        state = TranslationFlushState(
            page_payloads=page_payloads,
            translation_paths=translation_paths,
            flush_interval=4,
            total_batches=190,
        )
        # Simulate 190 main batches having completed and flushed (so _last_flush_completed == 190).
        state._last_flush_completed = 190
        state._applied_batches_tracked = True
        state._applied_batches_since_flush = 0

        flat_payload = [items[0] for items in page_payloads.values()]
        item_to_page = {item["item_id"]: item["page_idx"] for item in flat_payload}
        applier = TranslationResultApplier(
            flat_payload=flat_payload,
            item_to_page=item_to_page,
            duplicate_items_by_rep_id={},
            flush_state=state,
            memory_store=None,
        )

        context = build_translation_control_context()
        processed = 0

        class _SimulatedInterrupt(BaseException):
            pass

        def _single_item_translator(item: dict, **_kwargs):
            return {
                item["item_id"]: {
                    "decision": "translate",
                    "translated_text": f"译文-{item['item_id']}",
                    "final_status": "translated",
                }
            }

        real_apply_batch = applier.apply_batch

        def _interrupt_on_ninth(batch, translated, **kwargs):
            nonlocal processed
            if processed >= 8:
                raise _SimulatedInterrupt("simulated crash on 9th tail item")
            result = real_apply_batch(batch, translated, **kwargs)
            processed += 1
            return result

        applier.apply_batch = _interrupt_on_ninth  # type: ignore[method-assign]

        for page_idx in range(30):
            context.translation_tail_queue.push(
                TranslationTailItem(
                    item=page_payloads[page_idx][0],
                    reason="transport",
                    priority=20,
                    attempt=1,
                    api_key="sk-test",
                    model="deepseek-chat",
                    base_url="https://example.test",
                    request_label=f"tail-{page_idx + 1}",
                    context=context,
                    diagnostics=None,
                    single_item_translator=_single_item_translator,
                    store_cached_batch_fn=lambda *_a, **_k: None,
                )
            )

        with pytest.raises(_SimulatedInterrupt):
            _drain_translation_tail_queue(
                translation_context=context,
                result_applier=applier,
                flush_state=state,
                tail_workers=tail_workers,
                update_total_batches=update_total_batches,
            )

        saved_files = sorted(case_dir.glob("page-*.json"))
        assert len(saved_files) == 8, f"expected 8 flushed tail checkpoints, got {len(saved_files)}"
        assert state.flush_count == 2
        for saved_path in saved_files:
            loaded = json.loads(saved_path.read_text(encoding="utf-8"))
            assert loaded[0]["translated_text"].startswith("译文-tail-")
