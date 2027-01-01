from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_SCRIPTS_ROOT = Path(__file__).resolve().parents[2] / "scripts"
if str(REPO_SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_SCRIPTS_ROOT))

from foundation.shared.structured_errors import TranslationUnresolvedItemsError
from runtime.pipeline import book_pipeline
from services.document_schema.adapters import adapt_payload_to_document_v1
from services.document_schema.providers import PROVIDER_MINERU
from services.document_schema.providers import PROVIDER_MINERU_CONTENT_LIST_V2
from services.rendering.policy.cleanup_policy import item_is_marked_non_translated
from services.rendering.policy.cleanup_policy import item_will_render_translated_overlay
from services.translation.artifacts.status import blocking_untranslated_items
from services.translation.artifacts.status import is_allowed_untranslated
from services.translation.artifacts.status import is_blocking_untranslated
from services.translation.llm.result_payload import result_entry
from services.translation.llm.shared import cache as translation_cache
from services.translation.llm.shared.control_context import EngineProfile
from services.translation.llm.shared.control_context import FallbackPolicy
from services.translation.llm.shared.control_context import build_translation_control_context
from services.translation.llm.shared.orchestration.batched_plain import translate_items_plain_text
from services.translation.llm.shared.orchestration.batched_plain_single import (
    _run_non_transport_tail_item,
    _translate_uncached_items_single_sequential,
    retry_deferred_transport_items,
    translate_uncached_items_single,
)
from services.translation.llm.shared.orchestration.direct_typst_long_text import (
    translate_direct_typst_long_text_chunks,
)
from services.translation.llm.shared.orchestration.metadata import attach_result_metadata
from services.translation.llm.shared.orchestration.metadata import should_store_translation_result
from services.translation.llm.shared.provider_runtime import active_llm_config_scope
from services.translation.services.agents.tables_stage import translate_tables
from services.translation.services.terms import GlossaryEntry


# ---- P0-T2 + P0-X1 + P0-T5 ----


def test_dead_letter_is_never_allowed_untranslated_even_with_stale_keep_origin_flags() -> None:
    item = {
        "item_id": "p001-b001",
        "page_idx": 0,
        "block_kind": "text",
        "should_translate": False,
        "skip_reason": "keep_origin",
        "classification_label": "skip_model_keep_origin",
        "final_status": "kept_origin",
        "translation_diagnostics": {
            "dead_letter": True,
            "final_status": "kept_origin",
            "degradation_reason": "final_untranslated_recovery_failed",
        },
    }

    assert is_allowed_untranslated(item) is False
    assert is_allowed_untranslated(item, {"dead_letter": True}) is False
    assert is_blocking_untranslated(item) is True


def test_partially_translated_blocks_chunk_origin_fallback_only() -> None:
    blocking_partial = {
        "item_id": "p001-b010",
        "page_idx": 0,
        "block_kind": "text",
        "should_translate": True,
        "final_status": "partially_translated",
        "translated_text": "部分译文 Remaining English sentence.",
        "translation_diagnostics": {
            "final_status": "partially_translated",
            "degradation_reason": "partial_chunk_origin_fallback",
            "degraded_chunk_count": 1,
        },
    }
    legacy_blocking_partial = {
        **blocking_partial,
        "item_id": "p001-b011",
        "translation_diagnostics": {
            "final_status": "partially_translated",
            "degradation_reason": "direct_typst_long_text_split_partial",
            "degraded_chunk_count": 1,
        },
    }
    salvaged_cleanup = {
        "item_id": "p001-b012",
        "page_idx": 0,
        "block_kind": "text",
        "should_translate": True,
        "final_status": "partially_translated",
        "translated_text": "已清洗的中文译文。",
        "translation_diagnostics": {
            "final_status": "partially_translated",
            "degradation_reason": "reasoning_leak_salvaged",
        },
    }
    trimmed_neighbor = {
        "item_id": "p001-b013",
        "page_idx": 0,
        "block_kind": "text",
        "should_translate": True,
        "final_status": "partially_translated",
        "translated_text": "已裁剪邻段泄漏的中文译文。",
        "translation_diagnostics": {
            "final_status": "partially_translated",
            "degradation_reason": "neighbor_continuation_leak_trimmed",
        },
    }

    assert is_blocking_untranslated(blocking_partial) is True
    assert is_blocking_untranslated(legacy_blocking_partial) is True
    assert is_blocking_untranslated(salvaged_cleanup) is False
    assert is_blocking_untranslated(trimmed_neighbor) is False


def test_cleanup_policy_erases_source_for_partial_export_marker_items() -> None:
    failed_without_marker = {
        "item_id": "p001-b001",
        "block_kind": "text",
        "final_status": "failed",
        "translated_text": "Original English",
    }
    failed_with_partial_marker = {
        **failed_without_marker,
        "translated_text": "Original English 〔未翻译〕",
        "partial_export_marker": True,
    }

    assert item_is_marked_non_translated(failed_without_marker) is True
    assert item_will_render_translated_overlay(failed_without_marker) is False

    assert item_is_marked_non_translated(failed_with_partial_marker) is False
    assert item_will_render_translated_overlay(failed_with_partial_marker) is True


def test_direct_typst_long_text_partial_failure_survives_metadata_and_blocks_cache_and_export() -> None:
    sentence = "This long technical paragraph describes the numerical quadrature rule carefully. "
    source = sentence * 70
    item = {
        "item_id": "p002-b001",
        "page_idx": 1,
        "block_type": "text",
        "block_kind": "text",
        "math_mode": "direct_typst",
        "protected_source_text": source,
        "translation_unit_protected_source_text": source,
        "metadata": {"structure_role": "body"},
    }
    calls = {"count": 0}

    def _translator(chunk_item, **_kwargs):
        calls["count"] += 1
        if calls["count"] == 2:
            raise RuntimeError("chunk failure")
        return {
            chunk_item["item_id"]: result_entry("translate", f"分块译文{calls['count']}。"),
        }

    context = build_translation_control_context()
    split_result = translate_direct_typst_long_text_chunks(
        item,
        api_key="sk-test",
        model="deepseek-chat",
        base_url="https://api.deepseek.com/v1",
        request_label="",
        context=context,
        diagnostics=None,
        translator=_translator,
    )
    assert split_result is not None
    enriched = attach_result_metadata(
        split_result,
        item=item,
        context=context,
        route_path=["block_level", "direct_typst", "long_text_split"],
        output_mode_path=["plain_text"],
        degradation_reason=split_result["p002-b001"]["translation_diagnostics"]["degradation_reason"],
    )
    payload = enriched["p002-b001"]

    assert payload["final_status"] == "partially_translated"
    assert payload["degradation_reason"] == "partial_chunk_origin_fallback"
    assert payload["translation_diagnostics"]["final_status"] == "partially_translated"
    assert payload["translation_diagnostics"]["degradation_reason"] == "partial_chunk_origin_fallback"
    assert payload["translation_diagnostics"]["degraded_chunk_count"] == 1
    assert should_store_translation_result(payload) is False
    # Even if final_status were somehow coerced, degraded_chunk_count > 0 must reject caching.
    assert should_store_translation_result(
        {
            "decision": "translate",
            "translated_text": "译文",
            "final_status": "translated",
            "translation_diagnostics": {"degraded_chunk_count": 1},
        }
    ) is False

    applied = {
        **item,
        "should_translate": True,
        "translated_text": payload["translated_text"],
        "final_status": payload["final_status"],
        "translation_diagnostics": payload["translation_diagnostics"],
    }
    assert [entry["item_id"] for entry in blocking_untranslated_items({1: [applied]})] == ["p002-b001"]


def test_book_pipeline_uses_run_export_gate_strict_and_partial(monkeypatch, tmp_path: Path) -> None:
    source_json = tmp_path / "document.v1.json"
    source_pdf = tmp_path / "source.pdf"
    output_dir = tmp_path / "translated"
    output_pdf = tmp_path / "rendered" / "out.pdf"
    source_json.write_text("{}", encoding="utf-8")
    source_pdf.write_bytes(b"%PDF-1.4\n")
    output_dir.mkdir(parents=True, exist_ok=True)

    def _make_failed_page():
        return {
            0: [
                {
                    "item_id": "p001-b001",
                    "page_idx": 0,
                    "block_kind": "text",
                    "source_text": "Unresolved sentence.",
                    "protected_source_text": "Unresolved sentence.",
                    "should_translate": True,
                    "final_status": "failed",
                    "translation_diagnostics": {
                        "final_status": "failed",
                        "degradation_reason": "final_untranslated_recovery_failed",
                        "dead_letter": True,
                    },
                }
            ]
        }

    class _FakePrewarmHandle:
        def wait(self):
            return tmp_path / "manifest.json"

    monkeypatch.setattr(book_pipeline, "write_translation_diagnostics", lambda *_a, **_kw: {})
    monkeypatch.setattr(book_pipeline, "write_translation_debug_index", lambda *_a, **_kw: None)
    monkeypatch.setattr(book_pipeline, "enforce_no_blocking_review_errors", lambda *_a, **_kw: None)
    monkeypatch.setattr(book_pipeline, "start_render_source_prewarm", lambda _spec: _FakePrewarmHandle())
    monkeypatch.setattr(
        book_pipeline,
        "run_render_stage",
        lambda **_kwargs: {
            "output_pdf_path": output_pdf,
            "effective_render_mode": "typst",
            "render_diagnostics": {},
        },
    )

    monkeypatch.setattr(
        book_pipeline,
        "translate_book_pipeline",
        lambda **_kwargs: {
            "page_count": 1,
            "translated_items": 0,
            "summaries": [{"page_idx": 0, "translated_items": 0, "total_items": 1}],
            "translated_pages_map": _make_failed_page(),
            "start_page": 0,
            "end_page": 0,
            "translation_review": {},
        },
    )

    with pytest.raises(TranslationUnresolvedItemsError):
        book_pipeline.run_book_pipeline(
            source_json_path=source_json,
            source_pdf_path=source_pdf,
            output_dir=output_dir,
            output_pdf_path=output_pdf,
            api_key="",
            start_page=0,
            end_page=0,
            batch_size=1,
            workers=1,
            model="model",
            base_url="",
            mode="fast",
            skip_title_translation=False,
            render_mode="typst",
            translation_options={},
        )

    pages_for_partial = _make_failed_page()
    monkeypatch.setattr(
        book_pipeline,
        "translate_book_pipeline",
        lambda **_kwargs: {
            "page_count": 1,
            "translated_items": 0,
            "summaries": [{"page_idx": 0, "translated_items": 0, "total_items": 1}],
            "translated_pages_map": pages_for_partial,
            "start_page": 0,
            "end_page": 0,
            "translation_review": {},
        },
    )
    summary = book_pipeline.run_book_pipeline(
        source_json_path=source_json,
        source_pdf_path=source_pdf,
        output_dir=output_dir,
        output_pdf_path=output_pdf,
        api_key="",
        start_page=0,
        end_page=0,
        batch_size=1,
        workers=1,
        model="model",
        base_url="",
        mode="fast",
        skip_title_translation=False,
        render_mode="typst",
        translation_options={"allow_partial_export": True},
    )
    assert summary["translation_partial_export"] is True
    assert Path(summary["translation_partial_export_path"]).is_file()
    assert pages_for_partial[0][0]["partial_export_marker"] is True


# ---- P0-T1: MinerU Normalization ----


def _mineru_layout_block(raw_type: str, text: str, *, sub_type: str = "") -> dict:
    block = {
        "type": raw_type,
        "bbox": [10, 10, 200, 30],
        "lines": [
            {
                "bbox": [10, 10, 200, 30],
                "spans": [{"type": "text", "content": text, "bbox": [10, 10, 200, 30]}],
            }
        ],
    }
    if sub_type:
        block["sub_type"] = sub_type
    return block


def test_mineru_layout_v1_preserves_five_block_types_and_skips_ref_text_and_aside() -> None:
    payload = {
        "pdf_info": [
            {
                "page_size": [595.0, 842.0],
                "para_blocks": [
                    _mineru_layout_block("title", "1 Introduction"),
                    _mineru_layout_block("image_caption", "Figure 1. Overview of the architecture."),
                    _mineru_layout_block("table_caption", "Table 1. Benchmark results."),
                    _mineru_layout_block("image_footnote", "Note: shaded regions denote uncertainty."),
                    _mineru_layout_block("table_footnote", "All values are averaged over 5 runs."),
                    _mineru_layout_block("footnote", "1 Corresponding author email."),
                    _mineru_layout_block("text", "[1] A. Author, Journal 2024.", sub_type="ref_text"),
                    _mineru_layout_block("page_aside_text", "arXiv:2401.00001v1"),
                    _mineru_layout_block("text", "This is a regular body paragraph."),
                ],
            }
        ]
    }
    doc = adapt_payload_to_document_v1(
        payload=payload,
        provider=PROVIDER_MINERU,
        document_id="mineru-p0-t1",
        source_json_path=Path("layout.json"),
    )
    by_raw = {
        (b["source"]["raw_type"], b["source"].get("raw_sub_type", "")): b
        for b in doc["pages"][0]["blocks"]
    }

    assert by_raw[("title", "")]["layout_role"] == "title"
    assert by_raw[("title", "")]["policy"]["translate"] is True

    for cap_type in ("image_caption", "table_caption"):
        blk = by_raw[(cap_type, "")]
        assert blk["sub_type"] == cap_type
        assert blk["layout_role"] == "caption"
        assert blk["policy"]["translate"] is True

    for fn_type in ("image_footnote", "table_footnote"):
        blk = by_raw[(fn_type, "")]
        assert blk["sub_type"] == fn_type
        assert blk["layout_role"] == "footnote"
        assert blk["policy"]["translate"] is True

    # Ordinary academic footnote stays non-translated by default
    assert by_raw[("footnote", "")]["layout_role"] == "footnote"
    assert by_raw[("footnote", "")]["policy"]["translate"] is False

    # text with sub_type=ref_text must map to reference_entry and NOT be translated
    ref_blk = by_raw[("text", "ref_text")]
    assert ref_blk["sub_type"] == "reference_entry"
    assert ref_blk["semantic_role"] == "reference"
    assert ref_blk["policy"]["translate"] is False

    # page_aside_text must map to metadata and NOT be translated
    aside_blk = by_raw[("page_aside_text", "")]
    assert aside_blk["sub_type"] == "metadata"
    assert aside_blk["semantic_role"] == "metadata"
    assert aside_blk["policy"]["translate"] is False

    assert by_raw[("text", "")]["policy"]["translate"] is True


def test_mineru_content_list_v2_preserves_five_block_types_and_skips_ref_text_and_aside() -> None:
    payload = [
        [
            {"type": "title", "bbox": [10, 10, 400, 50], "content": {"title_content": [{"type": "text", "content": "Section Title"}]}},
            {"type": "image_caption", "bbox": [10, 60, 400, 90], "content": {"image_caption_content": [{"type": "text", "content": "Figure 1."}]}},
            {"type": "table_caption", "bbox": [10, 100, 400, 130], "content": {"table_caption_content": [{"type": "text", "content": "Table 1."}]}},
            {"type": "image_footnote", "bbox": [10, 140, 400, 170], "content": {"image_footnote_content": [{"type": "text", "content": "Fig note."}]}},
            {"type": "table_footnote", "bbox": [10, 180, 400, 210], "content": {"table_footnote_content": [{"type": "text", "content": "Table note."}]}},
            {"type": "footnote", "bbox": [10, 220, 400, 250], "content": {"footnote_content": [{"type": "text", "content": "Page footnote."}]}},
            {"type": "paragraph", "sub_type": "ref_text", "bbox": [10, 260, 400, 290], "content": {"paragraph_content": [{"type": "text", "content": "[1] Ref."}]}},
            {"type": "page_aside_text", "bbox": [10, 300, 400, 330], "content": {"page_aside_text_content": [{"type": "text", "content": "arXiv sidebar"}]}},
        ]
    ]
    doc = adapt_payload_to_document_v1(
        payload=payload,
        provider=PROVIDER_MINERU_CONTENT_LIST_V2,
        document_id="mineru-v2-p0-t1",
        source_json_path=Path("content_list_v2.json"),
    )
    by_raw = {
        (b["source"]["raw_type"], b["source"].get("raw_sub_type", "")): b
        for b in doc["pages"][0]["blocks"]
    }

    assert by_raw[("title", "")]["policy"]["translate"] is True
    assert by_raw[("image_caption", "")]["policy"]["translate"] is True
    assert by_raw[("table_caption", "")]["policy"]["translate"] is True
    assert by_raw[("image_footnote", "")]["policy"]["translate"] is True
    assert by_raw[("table_footnote", "")]["policy"]["translate"] is True
    assert by_raw[("footnote", "")]["policy"]["translate"] is False
    assert by_raw[("paragraph", "ref_text")]["sub_type"] == "reference_entry"
    assert by_raw[("paragraph", "ref_text")]["policy"]["translate"] is False
    assert by_raw[("page_aside_text", "")]["sub_type"] == "metadata"
    assert by_raw[("page_aside_text", "")]["policy"]["translate"] is False


# ---- P0-T4: Protected cache storage, version bump, bypass_cache, extra_body/prompts, tables_stage ----


def test_hard_glossary_cache_stores_protected_tokens_and_restores_on_cache_hit(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(translation_cache.paths, "TRANSLATION_UNIT_CACHE_DIR", tmp_path / "unit-cache")
    monkeypatch.setattr(translation_cache, "_ENSURED_SHARD_DIRS", set())

    glossary = [
        GlossaryEntry(source="Hartree-Fock", target="Hartree-Fock", level="preserve"),
    ]
    context = build_translation_control_context(glossary_entries=glossary)
    item = {
        "item_id": "p001-b001",
        "page_idx": 0,
        "block_type": "text",
        "source_text": "Hartree-Fock orbitals provide the initial guess.",
        "protected_source_text": "Hartree-Fock orbitals provide the initial guess.",
        "translation_unit_protected_source_text": "Hartree-Fock orbitals provide the initial guess.",
        "should_translate": True,
    }
    captured_tokens: list[str] = []

    def _single_translator(working_item, **_kwargs):
        src = working_item["translation_unit_protected_source_text"]
        # Runtime hard glossary replaces Hartree-Fock with <t1-xxx/>
        token = next(part for part in src.split() if part.startswith("<t") and part.endswith("/>"))
        captured_tokens.append(token)
        from services.translation.llm.shared.orchestration.metadata import restore_runtime_term_tokens

        raw = {
            working_item["item_id"]: {
                "decision": "translate",
                "translated_text": f"{token} 轨道提供了初始猜测。",
                "final_status": "translated",
            }
        }
        return restore_runtime_term_tokens(raw, item=working_item)

    first = translate_items_plain_text(
        [dict(item)],
        api_key="sk-test",
        model="deepseek-chat",
        base_url="https://api.deepseek.com/v1",
        request_label="run-1",
        context=context,
        diagnostics=None,
        single_item_translator=_single_translator,
    )
    assert first["p001-b001"]["translated_text"] == "Hartree-Fock 轨道提供了初始猜测。"
    assert len(captured_tokens) == 1

    # Verify disk cache stores protected token (not restored text)
    cache_files = list((tmp_path / "unit-cache").rglob("*.json"))
    assert len(cache_files) == 1
    stored_payload = json.loads(cache_files[0].read_text(encoding="utf-8"))
    assert captured_tokens[0] in stored_payload["translated_text"]
    assert "Hartree-Fock" not in stored_payload["translated_text"]

    # Second run must hit cache without calling single_item_translator and restore the term cleanly
    def _fail_if_called(*_args, **_kwargs):
        raise AssertionError("expected cache hit without remote translation")

    second = translate_items_plain_text(
        [dict(item)],
        api_key="sk-test",
        model="deepseek-chat",
        base_url="https://api.deepseek.com/v1",
        request_label="run-2",
        context=context,
        diagnostics=None,
        single_item_translator=_fail_if_called,
    )
    assert second["p001-b001"]["translated_text"] == "Hartree-Fock 轨道提供了初始猜测。"


def test_batched_plain_single_forwards_bypass_cache_in_all_four_call_sites() -> None:
    context = build_translation_control_context(
        force_full_reprocess=True,
        engine_profile=EngineProfile(
            fallback_policy=FallbackPolicy(transport_tail_retry_passes=1),
        ),
    )
    seen_bypass_flags: list[bool] = []

    def _record_store(*_args, **kwargs):
        seen_bypass_flags.append(bool(kwargs.get("bypass_cache")))

    def _ok_translator(item, **_kwargs):
        return {
            item["item_id"]: {
                "decision": "translate",
                "translated_text": "已翻译。",
                "final_status": "translated",
            }
        }

    items_two = [
        {"item_id": "a", "page_idx": 0, "source_text": "Alpha sentence."},
        {"item_id": "b", "page_idx": 0, "source_text": "Beta sentence."},
    ]
    # 1) parallel path (len > 1)
    translate_uncached_items_single(
        items_two,
        api_key="sk-test",
        model="deepseek-chat",
        base_url="https://example.test",
        request_label="",
        context=context,
        diagnostics=None,
        single_item_translator=_ok_translator,
        store_cached_batch_fn=_record_store,
    )
    # 2) sequential path (len == 1)
    _translate_uncached_items_single_sequential(
        [items_two[0]],
        api_key="sk-test",
        model="deepseek-chat",
        base_url="https://example.test",
        request_label="",
        context=context,
        diagnostics=None,
        single_item_translator=_ok_translator,
        store_cached_batch_fn=_record_store,
    )
    # 3) deferred transport retry path
    retry_deferred_transport_items(
        [items_two[0]],
        api_key="sk-test",
        model="deepseek-chat",
        base_url="https://example.test",
        request_label="",
        context=context,
        diagnostics=None,
        single_item_translator=_ok_translator,
        store_cached_batch_fn=_record_store,
    )
    # 4) non-transport tail item path
    _run_non_transport_tail_item(
        items_two[0],
        reason="validation",
        api_key="sk-test",
        model="deepseek-chat",
        base_url="https://example.test",
        request_label="",
        context=context,
        diagnostics=None,
        single_item_translator=_ok_translator,
        store_cached_batch_fn=_record_store,
    )

    assert len(seen_bypass_flags) == 5
    assert all(flag is True for flag in seen_bypass_flags)


def test_cache_key_hashes_extra_body_and_all_prompts_with_v6_version() -> None:
    assert translation_cache.TRANSLATION_PROTOCOL_VERSION != "translation_control_v5_no_reasoning_content"
    assert "translation_sci_decision.txt" in translation_cache.TRANSLATION_PROMPT_FILES
    assert "translation_typst_repair.txt" in translation_cache.TRANSLATION_PROMPT_FILES

    item = {"item_id": "p001-b001", "source_text": "Energy conservation holds."}
    with active_llm_config_scope(extra_body={"presence_penalty": 0.0}):
        key_a = translation_cache.cache_key_for_item(item, model="m", base_url="https://example.test")
    with active_llm_config_scope(extra_body={"presence_penalty": 0.6}):
        key_b = translation_cache.cache_key_for_item(item, model="m", base_url="https://example.test")
    assert key_a != key_b


def test_tables_stage_cache_invalidates_on_glossary_change_and_force_full_reprocess(tmp_path: Path) -> None:
    document = {
        "pages": [
            {
                "page_index": 0,
                "blocks": [
                    {
                        "block_id": "p001-t001",
                        "type": "table",
                        "content": {
                            "html": "<table><tr><th>Metric</th><th>Score</th></tr><tr><td>Accuracy</td><td>95.2</td></tr></table>"
                        },
                    }
                ],
            }
        ]
    }
    calls = {"n": 0}

    def _fake_chat(messages, **_kwargs):
        calls["n"] += 1
        return json.dumps({"action": "submit", "cells": {"r0c0": "指标", "r0c1": "分数", "r1c0": "准确率"}})

    out_dir = tmp_path / "translated"
    g1 = [GlossaryEntry(source="Accuracy", target="准确率")]
    g2 = [GlossaryEntry(source="Accuracy", target="精确度")]

    # First run populates cache
    first = translate_tables(
        document=document,
        output_dir=out_dir,
        api_key="sk-test",
        model="demo",
        base_url="https://example.test",
        glossary_entries=g1,
        chat_fn=_fake_chat,
        mode="agent",
    )
    assert calls["n"] == 1
    assert first.get("cache_hits", 0) == 0

    # Same glossary hits cache
    second = translate_tables(
        document=document,
        output_dir=out_dir,
        api_key="sk-test",
        model="demo",
        base_url="https://example.test",
        glossary_entries=g1,
        chat_fn=_fake_chat,
        mode="agent",
    )
    assert calls["n"] == 1
    assert second.get("cache_hits") == 1

    # Different glossary invalidates cache
    third = translate_tables(
        document=document,
        output_dir=out_dir,
        api_key="sk-test",
        model="demo",
        base_url="https://example.test",
        glossary_entries=g2,
        chat_fn=_fake_chat,
        mode="agent",
    )
    assert calls["n"] == 2
    assert third.get("cache_hits", 0) == 0

    # force_full_reprocess bypasses cache even with identical glossary
    fourth = translate_tables(
        document=document,
        output_dir=out_dir,
        api_key="sk-test",
        model="demo",
        base_url="https://example.test",
        glossary_entries=g2,
        chat_fn=_fake_chat,
        mode="agent",
        force_full_reprocess=True,
    )
    assert calls["n"] == 3
    assert fourth.get("cache_hits", 0) == 0
