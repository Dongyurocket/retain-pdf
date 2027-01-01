from __future__ import annotations

import ast
import gzip
import json
import os
import subprocess
import sys
import time
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import fitz
import pikepdf
import pytest

REPO_SCRIPTS_ROOT = Path(__file__).resolve().parents[2] / "scripts"
if str(REPO_SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_SCRIPTS_ROOT))

from devtools.architecture_checks.rendering import find_function_attribute_state_violations
from foundation.config import fonts
from foundation.config import layout
from foundation.shared.job_dirs import ensure_job_dirs
from foundation.shared.job_dirs import resolve_job_dirs
from foundation.shared.stage_specs import BOOK_STAGE_SCHEMA_VERSION
from foundation.shared.stage_specs import BookStageSpec
from foundation.shared.stage_specs import DOMAIN_PREWARM_STAGE_SCHEMA_VERSION
from foundation.shared.stage_specs import DomainPrewarmStageSpec
from foundation.shared.stage_specs import NORMALIZE_STAGE_SCHEMA_VERSION
from foundation.shared.stage_specs import NormalizeStageSpec
from foundation.shared.stage_specs import PROVIDER_STAGE_SCHEMA_VERSION
from foundation.shared.stage_specs import ProviderStageSpec
from foundation.shared.stage_specs import RENDER_STAGE_SCHEMA_VERSION
from foundation.shared.stage_specs import RenderStageSpec
from foundation.shared.stage_specs import TRANSLATE_STAGE_SCHEMA_VERSION
from foundation.shared.stage_specs import TranslateStageSpec
from services.rendering.document.link_relocation import relocate_translated_links
from services.rendering.document.page_map import RenderPageMap
from services.rendering.output.rpr.engine_cli import RprEngineFailed
from services.rendering.output.rpr.engine_cli import RprEngineRun
from services.rendering.output.rpr.engine_cli import RprEngineRuntime
from services.rendering.output.rpr_fit import renderer as rpr_fit_renderer
from services.rendering.output.rpr_fit.reader_layout import READER_LAYOUT_MANIFEST
from services.rendering.output.rpr_fit.reader_layout import add_reader_layout_toc
from services.rendering.output.rpr_fit.reader_layout import page_file_name
from services.rendering.output.rpr_fit.reader_layout import reader_layout_dir
from services.rendering.output.rpr_fit.reader_layout import reader_layout_previous_absent_path
from services.rendering.output.rpr_fit.reader_layout import reader_layout_previous_dir
from services.rendering.output.rpr_fit.reader_layout import save_reader_layout
from services.rendering.output.toc_replace import apply as toc_replace_apply
from services.rendering.output.toc_replace.apply import apply_toc_replace
from services.rendering.output.toc_replace.plan import EntryPlan
from services.rendering.output.toc_replace.plan import LinePlan
from services.rendering.output.toc_replace.plan import PagePlan
from services.rendering.output.toc_replace.plan import TocReplacePlan
from services.rendering.output.toc_replace.text import page_chars
from services.rendering.source.prewarm_manifest_io import try_load_render_payload_prewarm
from services.rendering.source.render_source import RenderSourcePdf
from services.rendering.source_cleanup.pdf import document as cleanup_document
from services.rendering.source_cleanup.pdf.hit_test import RectIndex
from services.rendering.source_cleanup.pdf.stream_engine import strip_bbox_text_from_stream
from services.rendering.source_cleanup.pdf.text_ops import FontMetricsInfo
from services.rendering.source_cleanup.pdf.text_ops import TextState
from services.rendering.source_cleanup.pdf.text_removal import decide_text_show_rewrite
from services.rendering.workflow import engine_dispatch
from services.rendering.workflow import executor as render_executor
from services.rendering.workflow import render_only
from services.rendering.workflow.prewarm_cache import UNSET
from services.rendering.workflow.prewarm_cache import persist_sync_render_source_prewarm

REPO_ROOT = Path(__file__).resolve().parents[3]
CJK_FONT = REPO_ROOT / "backend" / "fonts" / "SourceHanSerifSC-Regular.otf"


def _make_pdf(path: Path, page_texts: list[str], *, width: float = 400, height: float = 200) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with fitz.open() as doc:
        for text in page_texts:
            page = doc.new_page(width=width, height=height)
            if text:
                page.insert_text((30, 60), text, fontsize=12)
        doc.save(path)
    return path


# ---- P0-06 (P0-R2): Layered cache disk reload must NOT force UNSET or inherit stale geometry/overlay ----


def test_p0_06_executor_visual_only_hit_never_writes_stale_geometry_or_overlay_into_new_fingerprint(
    monkeypatch, tmp_path: Path
) -> None:
    """Reproduces the exact Codex P0-06 counterexample:
    pikepdf_text_strip + default font -> typst_fill + SimSun with fresh empty geometry/overlay.
    """
    source_pdf = _make_pdf(tmp_path / "source.pdf", ["Hello world"])
    cleaned_pdf = _make_pdf(tmp_path / "artifacts" / "render_prewarm" / "cleaned.pdf", [""])
    manifest_path = tmp_path / "artifacts" / "render_prewarm" / "render_source_prewarm_manifest.json"
    visual_profile = manifest_path.parent / "visual_profile.v1.json"
    visual_profile.write_text(json.dumps({"schema": "visual_profile_v1", "pages": {}}), encoding="utf-8")
    translations_dir = tmp_path / "translated"
    translations_dir.mkdir(parents=True, exist_ok=True)
    output_pdf = tmp_path / "rendered" / "book.pdf"

    translated_pages = {
        0: [
            {
                "item_id": "p001-b001",
                "page_idx": 0,
                "block_kind": "text",
                "bbox": [20, 20, 200, 60],
                "source_text": "Hello world",
                "translated_text": "你好世界",
                "should_translate": True,
            }
        ]
    }
    old_prepared = RenderSourcePdf(
        path=cleaned_pdf,
        temp_paths=[],
        image_compressed=False,
        bbox_text_stripped_page_indices=frozenset({0}),
        bbox_text_strip_skipped_page_indices=frozenset(),
        source_text_precleaned_page_indices=frozenset({0}),
    )

    assert persist_sync_render_source_prewarm(
        manifest_path=manifest_path,
        prepared=old_prepared,
        source_pdf_path=source_pdf,
        translated_pages=translated_pages,
        effective_render_mode="typst",
        start_page=0,
        end_page=0,
        pdf_compress_dpi=150,
        source_cleanup_strategy="pikepdf_text_strip",
        elapsed=0.1,
        payload_prewarm={
            "effective_inner_bbox_by_item_id": {"p001-b001": [22.0, 22.0, 198.0, 58.0]},
            "prepared_overlay_pages": {"0": [{"item_id": "p001-b001", "translated_text": "STALE_OVERLAY"}]},
            "background_render_page_specs": [{"page_index": 0, "stale": True}],
            "visual_profile_path": "visual_profile.v1.json",
            "render_color_profile": {"p001-b001": {"text_rgb": [0.0, 0.0, 0.0]}},
        },
        typst_font_family=fonts.TYPST_DEFAULT_FONT_FAMILY,
    )

    # Confirm visual_only tier hits when switching to typst_fill + SimSun
    pre_hit = try_load_render_payload_prewarm(
        manifest_path=manifest_path,
        source_pdf_path=source_pdf,
        translated_pages=translated_pages,
        effective_render_mode="typst",
        start_page=0,
        end_page=0,
        pdf_compress_dpi=150,
        source_cleanup_strategy="typst_fill",
        typst_font_family="SimSun",
    )
    assert pre_hit is not None
    assert pre_hit.cache_tier == "visual_only"

    # Producer returns fresh EMPTY geometry & overlay, and leaves visual_profile_path UNSET to test tier inheritance
    def _fresh_payload_prewarm(**_kwargs):
        return {
            "effective_inner_bbox_by_item_id": {},
            "prepared_overlay_pages": {},
            "background_render_page_specs": UNSET,  # visual_only MUST NOT inherit stale specs!
            "visual_profile_path": UNSET,  # visual_only MAY inherit visual_profile_path
        }

    plan = SimpleNamespace(
        render_inputs=SimpleNamespace(source_pdf_path=source_pdf, translations_dir=translations_dir),
        selected_pages=translated_pages,
        effective_render_mode="typst",
    )
    monkeypatch.setattr(render_executor, "build_full_sync_payload_prewarm", _fresh_payload_prewarm)
    monkeypatch.setattr(
        render_executor,
        "build_render_source_pdf",
        lambda **kwargs: RenderSourcePdf(
            path=source_pdf,
            temp_paths=[],
            image_compressed=False,
        ),
    )

    def _fake_dispatch(*, mode, source_pdf_path, translated_pages, context, extract_selected_pages, typst_dispatch, defer_reader_layout_cleanup=False):
        _make_pdf(context.output_pdf_path, ["NEW"])
        return 1, {"mode": "typst", "render_engine": "typst"}

    monkeypatch.setattr(render_executor, "dispatch_with_render_engine", _fake_dispatch)
    monkeypatch.setattr(render_executor, "relocate_translated_links", lambda *_a, **_kw: {"moved": 0})

    pages, diagnostics = render_executor.execute_render_plan_with_diagnostics(
        render_plan=plan,
        output_pdf_path=output_pdf,
        start_page=0,
        end_page=0,
        pdf_compress_dpi=150,
        source_cleanup_strategy="typst_fill",
        typst_font_family="SimSun",
        render_prewarm_manifest_path=manifest_path,
    )
    assert pages == 1
    assert diagnostics["render_source_sync_cache_written"] is True

    # Reload from disk and verify new fingerprint has fresh EMPTY geometry & overlay, never stale ones!
    reloaded = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert reloaded["fingerprint"]["source_cleanup_strategy"] == "typst_fill"
    assert reloaded["fingerprint"]["layout_tuning"]["typst_font_family"] == "SimSun"
    persisted_payload = reloaded["payload_prewarm"]
    assert persisted_payload["effective_inner_bbox_by_item_id"] == {}
    assert persisted_payload["prepared_overlay_pages"] == {}
    assert "background_render_page_specs" not in persisted_payload
    assert persisted_payload["visual_profile_path"] == "visual_profile.v1.json"


# ---- P0-08: TOC erase-check failure reflows held entries into main render ----


def test_p0_08_toc_erase_check_failure_reflows_entry_back_into_main_render(
    monkeypatch, tmp_path: Path
) -> None:
    source_pdf = _make_pdf(tmp_path / "source.pdf", ["Chapter 1 .... 1\nBody text"])
    translations_dir = tmp_path / "translated"
    translations_dir.mkdir(parents=True, exist_ok=True)
    output_pdf = tmp_path / "rendered" / "book.pdf"

    toc_item = {
        "item_id": "p001-b001",
        "page_idx": 0,
        "block_kind": "text",
        "structure_role": "toc_entry",
        "bbox": [20, 20, 200, 45],
        "source_text": "Chapter 1 .... 1",
        "translated_text": "第一章 .... 1",
    }
    body_item = {
        "item_id": "p001-b002",
        "page_idx": 0,
        "block_kind": "text",
        "structure_role": "body",
        "bbox": [20, 60, 200, 90],
        "source_text": "Body text",
        "translated_text": "正文内容",
    }
    entry = EntryPlan(block_id="p001-b001", status="placed", role="toc_entry", source_title="Chapter 1", title="第一章")
    toc_plan = TocReplacePlan(
        font_path=CJK_FONT,
        pages={0: PagePlan(page_index=0, mode="text", entries=[entry], held_ids={"p001-b001"})},
    )
    plan = SimpleNamespace(
        render_inputs=SimpleNamespace(source_pdf_path=source_pdf, translations_dir=translations_dir),
        selected_pages={0: [toc_item, body_item]},
        effective_render_mode="typst",
    )

    seen_dispatched_item_ids: list[list[str]] = []

    def _fake_dispatch(*, mode, source_pdf_path, translated_pages, context, extract_selected_pages, typst_dispatch, defer_reader_layout_cleanup=False):
        seen_dispatched_item_ids.append([item["item_id"] for item in translated_pages[0]])
        _make_pdf(context.output_pdf_path, [f"attempt-{len(seen_dispatched_item_ids)}"])
        return 1, {"mode": "typst", "render_engine": "typst"}

    toc_calls = {"n": 0}

    def _failing_erase_check_apply(**_kwargs):
        toc_calls["n"] += 1
        return {
            "mode": "replace",
            "checks": {"0": {"failed": 1, "failed_entries": {"p001-b001": "kept_erase_residual"}}},
            "placed_ids": {"0": []},
            "failed_entries": {"0": {"p001-b001": "kept_erase_residual"}},
            "needs_reflow_entries": {0: {"p001-b001": "kept_erase_residual"}},
            "page_replacements": {},
        }

    monkeypatch.setattr(render_executor, "resolve_toc_mode", lambda: "replace")
    monkeypatch.setattr(render_executor, "plan_in_place_replacements", lambda *_a, **_kw: toc_plan)
    monkeypatch.setattr(
        render_executor,
        "build_render_source_pdf",
        lambda **kwargs: RenderSourcePdf(path=source_pdf, temp_paths=[]),
    )
    monkeypatch.setattr(render_executor, "dispatch_with_render_engine", _fake_dispatch)
    monkeypatch.setattr(render_executor, "apply_toc_replace", _failing_erase_check_apply)
    monkeypatch.setattr(render_executor, "relocate_translated_links", lambda *_a, **_kw: {"moved": 0})

    pages, diagnostics = render_executor.execute_render_plan_with_diagnostics(
        render_plan=plan,
        output_pdf_path=output_pdf,
        start_page=0,
        end_page=0,
    )
    assert pages == 1
    assert toc_calls["n"] == 1
    # Pass 1 held p001-b001 out; Pass 2 reflowed p001-b001 BACK into main rendering!
    assert seen_dispatched_item_ids == [["p001-b002"], ["p001-b001", "p001-b002"]]
    assert diagnostics["toc_replace"]["reflowed_entries"] == {"0": {"p001-b001": "kept_erase_residual"}}
    assert output_pdf.is_file()


# ---- P0-08: reader-layout separates source_page_index vs output_page_index & preserves target_page_index ----


def test_p0_08_reader_layout_toc_separates_source_and_output_page_indices_and_preserves_target_page_index(
    tmp_path: Path,
) -> None:
    # 6-page source PDF; subset rendered pages are [2, 5] -> output indices [0, 1]
    source_pdf = _make_pdf(
        tmp_path / "source.pdf",
        ["P0", "P1", "P2", "P3", "P4", "Chapter 5 .... 55"],
        width=400,
        height=200,
    )
    output_pdf = _make_pdf(
        tmp_path / "rendered" / "subset.pdf",
        ["P2", "Chapter 5 .... 55"],
        width=400,
        height=200,
    )
    layout_json = tmp_path / "engine-out" / "layout.json"
    layout_json.parent.mkdir(parents=True, exist_ok=True)
    layout_json.write_text(
        json.dumps(
            {
                "schema": "rpr_layout_v1",
                "fonts": [],
                "pages": [
                    {"index": 2, "width": 400.0, "height": 200.0, "covers": [], "blocks": []},
                    {"index": 5, "width": 400.0, "height": 200.0, "covers": [], "blocks": []},
                ],
            }
        ),
        encoding="utf-8",
    )
    page_map = RenderPageMap.from_source_page_indices([2, 5])
    save_reader_layout(
        layout_path=layout_json,
        output_pdf_path=output_pdf,
        engine_version="1.0",
        engine_commit="abc",
        source_pdf_path=source_pdf,
        original_pdf_path=source_pdf,
        page_map=page_map,
    )

    with fitz.open(output_pdf) as doc:
        rect = doc[1].search_for("Chapter 5")[0]
        title_keys = [
            ch.key()
            for ch in page_chars(doc[1])
            if not ch.c.isspace() and rect.x0 - 1 <= ch.cx <= rect.x1 + 1
        ]
    line = LinePlan(
        text="第五章",
        x=rect.x0,
        baseline=rect.y1 - 1,
        size=11.0,
        width=36.0,
        items=[(rect.x0, "第"), (rect.x0 + 12, "五"), (rect.x0 + 24, "章")],
    )
    entry = EntryPlan(
        block_id="p006-b001",
        status="placed",
        role="toc_entry",
        source_title="Chapter 5",
        title="第五章",
        src_lines=1,
        size=11.0,
        scale=1.0,
        erase="cover",
        title_rects=[[rect.x0, rect.y0, rect.x1, rect.y1]],
        probes=[[rect.x0, rect.y0, rect.x1, rect.y1]],
        covers=[{"rect": [rect.x0 - 1, rect.y0 - 1, rect.x1 + 1, rect.y1 + 1], "fill": [1.0, 1.0, 1.0]}],
        title_keys=title_keys,
        lines=[line],
    )
    plan = TocReplacePlan(
        font_path=CJK_FONT,
        pages={5: PagePlan(page_index=5, mode="scan", entries=[entry], held_ids={"p006-b001"})},
    )

    report = apply_toc_replace(
        output_pdf_path=output_pdf,
        source_pdf_path=source_pdf,
        plan=plan,
        page_indices=[2, 5],
        extract_selected_pages=False,
        page_map=page_map,
    )
    assert report["placed_ids"]["5"] == ["p006-b001"]
    assert report["reader_layout_toc"]["pages"] == [5]
    assert report["reader_layout_toc"]["output_pages"] == [1]

    layout_dir = reader_layout_dir(output_pdf)
    manifest = json.loads((layout_dir / READER_LAYOUT_MANIFEST).read_text(encoding="utf-8"))
    by_idx = {entry["index"]: entry for entry in manifest["pages"]}
    assert sorted(by_idx) == [2, 5]
    assert by_idx[2]["target_page_index"] == 0
    assert by_idx[5]["target_page_index"] == 1
    assert not (layout_dir / page_file_name(1)).exists()
    page5 = json.loads(gzip.decompress((layout_dir / page_file_name(5)).read_bytes()).decode("utf-8"))
    assert [blk["id"] for blk in page5["blocks"]] == ["p006-b001"]


# ---- P0-08: Restore failure MUST NOT swallow exception or delete sole backup ----


def test_p0_08_restore_failure_propagates_and_preserves_sole_backup(monkeypatch, tmp_path: Path) -> None:
    live_pdf = _make_pdf(tmp_path / "rendered" / "book.pdf", ["GOOD"])
    live_layout = reader_layout_dir(live_pdf)
    live_layout.mkdir(parents=True, exist_ok=True)
    (live_layout / READER_LAYOUT_MANIFEST).write_text('{"tag":"old"}', encoding="utf-8")

    real_replace = os.replace
    calls = {"n": 0}

    def _fail_on_restore(src, dst):
        calls["n"] += 1
        # Allow moving live_pdf/live_layout to backups (calls 1 & 2); fail publishing staged_pdf (call 3)
        # AND fail restoring pdf_backup (call 4)!
        if calls["n"] in (3, 4):
            raise PermissionError("simulated Windows file lock")
        return real_replace(src, dst)

    monkeypatch.setattr(engine_dispatch.os, "replace", _fail_on_restore)

    with pytest.raises(RuntimeError, match="rollback incomplete"):
        with engine_dispatch.staged_render_publish(live_pdf) as staged:
            _make_pdf(staged.output_pdf_path, ["NEW"])

    # Sole PDF backup MUST still be preserved on disk (never deleted in finally)!
    backups = list(live_pdf.parent.glob(f".{live_pdf.name}.prev-*"))
    assert len(backups) == 1
    assert backups[0].stat().st_size > 0


# ---- P0-R1: Dual-mode link relocation offsets `to` x-coordinate and keeps left-column copy ----


def test_p0_r1_dual_mode_links_offset_destination_x_and_preserve_left_column_annotations(
    tmp_path: Path,
) -> None:
    source_pdf = tmp_path / "source.pdf"
    dual_pdf = tmp_path / "dual.pdf"
    with fitz.open() as doc:
        doc.new_page(width=400, height=200).insert_text((30, 50), "Figure 1", fontsize=12)
        doc.new_page(width=400, height=200).insert_text((30, 50), "Target Figure", fontsize=12)
        p0 = doc[0]
        p0.insert_link(
            {
                "kind": fitz.LINK_GOTO,
                "from": p0.search_for("Figure 1")[0],
                "page": 1,
                "to": fitz.Point(30, 50),
            }
        )
        doc.save(source_pdf)

    # Dual PDF: width = 800 (left [0..400] original, right [400..800] translated)
    with fitz.open() as doc:
        dp0 = doc.new_page(width=800, height=200)
        dp0.insert_text((30, 50), "Figure 1", fontsize=12)
        dp0.insert_text((430, 120), "图 1", fontsize=12, fontfile=str(CJK_FONT), fontname="SourceHan")
        dp1 = doc.new_page(width=800, height=200)
        dp1.insert_text((30, 50), "Target Figure", fontsize=12)
        dp1.insert_text((430, 50), "目标图", fontsize=12, fontfile=str(CJK_FONT), fontname="SourceHan")
        doc.save(dual_pdf)

    result = relocate_translated_links(
        dual_pdf,
        source_pdf,
        {
            0: [
                {
                    "item_id": "p001-b001",
                    "bbox": [20, 20, 200, 160],
                    "source_text": "Figure 1",
                    "translated_text": "图 1",
                    "should_translate": True,
                }
            ],
            1: [],
        },
        dual_mode=True,
    )
    assert result["moved"] == 1
    with fitz.open(dual_pdf) as doc:
        links = sorted(doc[0].get_links(), key=lambda lk: lk["from"].x0)
        assert len(links) == 2
        left_link, right_link = links[0], links[1]
        # Left column preserves original annotation and un-offset destination
        assert left_link["from"].x0 < 400
        assert left_link["page"] == 1
        assert left_link["to"].x == pytest.approx(30.0, abs=1.0)
        # Right column is relocated onto Chinese anchor and offsets `to.x` by +400
        assert right_link["from"].x0 >= 400
        assert right_link["page"] == 1
        assert right_link["to"].x == pytest.approx(430.0, abs=1.0)
        assert "图" in doc[0].get_textbox(right_link["from"])


# ---- P2-R5: rpr_fit formula reflow only reruns affected pages & document.py enforces unified deadline ----


def test_p2_r5_rpr_fit_formula_reflow_only_reruns_affected_pages(monkeypatch, tmp_path: Path) -> None:
    source_pdf = _make_pdf(tmp_path / "source.pdf", ["P0 orig", "P1 orig", "P2 orig"], width=300, height=200)
    output_pdf = tmp_path / "rendered" / "out.pdf"
    doc_json = tmp_path / "document.v1.json"
    doc_json.write_text(
        json.dumps(
            {
                "pages": [
                    {"page_index": idx, "width": 300, "height": 200, "blocks": []}
                    for idx in range(3)
                ]
            }
        ),
        encoding="utf-8",
    )
    translated_pages = {
        idx: [
            {
                "item_id": f"p00{idx + 1}-b001",
                "page_idx": idx,
                "block_idx": 0,
                "block_kind": "text",
                "bbox": [20, 40, 260, 80],
                "source_text": f"Source {idx}",
                "translated_text": r"公式 $\frac{1}{2}$" if idx == 1 else f"译文 {idx}",
                "policy_translate": True,
            }
        ]
        for idx in range(3)
    }

    seen_engine_pages: list[list[int]] = []

    def _fake_run_engine(_runtime, *, input_path: Path, out_dir: Path, **_kwargs) -> RprEngineRun:
        payload = json.loads(input_path.read_text(encoding="utf-8"))
        pages = list(payload["pages"])
        seen_engine_pages.append(pages)
        out_dir.mkdir(parents=True, exist_ok=True)
        overlay = out_dir / "overlay.pdf"
        with fitz.open() as doc:
            for p in pages:
                page = doc.new_page(width=300, height=200)
                if len(seen_engine_pages) == 1 and p == 1:
                    page.insert_text((30, 60), r"\frac{1}{2}", fontsize=10)
                else:
                    page.insert_text((30, 60), f"OK-{p}", fontsize=10)
            doc.save(overlay)
        layout_payload = {
            "schema": "rpr_layout_v1",
            "fonts": [],
            "pages": [
                {"index": p, "width": 300.0, "height": 200.0, "covers": [], "blocks": [{"id": f"pass-{len(seen_engine_pages)}-p{p}", "lines": []}]}
                for p in pages
            ],
        }
        (out_dir / "layout.json").write_text(json.dumps(layout_payload), encoding="utf-8")
        return RprEngineRun(
            overlay_pdf=overlay,
            report={"engine": {"version": "1.0", "commit": "abc"}, "math": {"failed": []}},
            elapsed_seconds=0.05,
        )

    monkeypatch.setattr(rpr_fit_renderer, "run_engine", _fake_run_engine)
    fake_runtime = RprEngineRuntime(
        engine_dir=tmp_path,
        entry=tmp_path / "engine" / "bin" / "rpr-fit.js",
        node="node",
        node_version="22.8.0",
        electron_as_node=False,
        engine_version="1.0",
    )
    diagnostics = rpr_fit_renderer.build_book_rpr_fit_pdf(
        mode="typst",
        runtime=fake_runtime,
        source_pdf_path=source_pdf,
        output_pdf_path=output_pdf,
        translated_pages=translated_pages,
        font_family=fonts.TYPST_DEFAULT_FONT_FAMILY,
        document_path=doc_json,
        original_pdf_path=source_pdf,
    )

    # First pass ran all 3 pages; second pass ONLY reran affected page [1]!
    assert seen_engine_pages == [[0, 1, 2], [1]]
    assert diagnostics["rpr_fit_formula_check"]["reflowed_pages"] == [1]
    assert [entry["item_id"] for entry in diagnostics["rpr_fit_formula_check"]["kept_origin"]] == ["p002-b001"]
    with fitz.open(output_pdf) as doc:
        assert len(doc) == 3
        assert "OK-0" in doc[0].get_text()
        assert r"\frac" not in doc[1].get_text()
        assert "P1 orig" in doc[1].get_text()
        assert "OK-2" in doc[2].get_text()


def test_p2_r5_document_parallel_strip_uses_unified_deadline_and_timeout(monkeypatch, tmp_path: Path) -> None:
    source_pdf = _make_pdf(tmp_path / "many.pdf", [f"Page {i}" for i in range(14)])
    submitted_deadlines: list[float | None] = []
    shutdown_calls: list[tuple[bool, bool]] = []

    class _SlowFakeExecutor:
        def __init__(self, max_workers: int):
            self.max_workers = max_workers

        def submit(self, fn, pdf_path, chunk, deadline_epoch):
            submitted_deadlines.append(deadline_epoch)
            fut: Future = Future()
            return fut

        def shutdown(self, wait: bool = True, cancel_futures: bool = False):
            shutdown_calls.append((wait, cancel_futures))

    monkeypatch.setattr(cleanup_document, "ProcessPoolExecutor", _SlowFakeExecutor)
    monkeypatch.setattr(cleanup_document, "_parallel_worker_count", lambda _n: 2)

    with pikepdf.Pdf.open(source_pdf) as pdf:
        deadline = time.perf_counter() + 0.05
        results, _elapsed, _skipped, _chunks = cleanup_document._strip_pages(
            source_pdf_path=source_pdf,
            pdf=pdf,
            page_rects={i: [fitz.Rect(10, 10, 100, 100)] for i in range(14)},
            page_protected_rects={},
            recurse_forms=False,
            skip_form_xobject_pages=False,
            deadline=deadline,
        )

    assert len(submitted_deadlines) == 2
    # All workers share ONE unified absolute epoch deadline (NOT relative budgets!)
    assert submitted_deadlines[0] == submitted_deadlines[1]
    assert submitted_deadlines[0] is not None and submitted_deadlines[0] > 1_000_000_000
    assert shutdown_calls == [(False, True)]
    assert len(results) == 14
    assert all(stream is None and removed == 0 for _, stream, removed, _ in results)


# ---- P1-R5: Uncertain CID width preserves operator and registers visual cover fallback ----


def test_p1_r5_uncertain_cid_text_extending_past_strip_rect_is_preserved_and_marked_for_cover_fallback() -> None:
    """Reproduces the exact Codex P1-R5 counterexample:
    Start x=21 inside strip rect [10, 40, 40, 70] (right edge x=40), text extends to x=291.
    """
    cid_uncertain = FontMetricsInfo(is_cid=True, avg_glyph_width_em=0.5, uncertain_width=True, bytes_per_glyph=None)
    cid_state = TextState(font_size=12.0, font_metrics=cid_uncertain)
    # 45 chars * 12pt * 0.5em = 270pt -> x goes from 21 to 291!
    operands = ["A" * 45]
    decision = decide_text_show_rewrite(
        operands=operands,
        ctm=(1, 0, 0, 1, 0, 0),
        text_matrix=(1, 0, 0, 1, 21, 55),
        text_state=cid_state,
        strip_index=RectIndex.build([fitz.Rect(10, 40, 40, 70)]),
        protected_index=RectIndex.build([]),
    )
    assert decision.user_point[0] == pytest.approx(21.0)
    assert decision.text_rect[2] == pytest.approx(291.0)
    assert decision.remove is False
    assert decision.needs_cover_fallback is True
    assert decision.matched_rect == (10.0, 40.0, 40.0, 70.0)

    # End-to-end content stream check: CID text op survives and cover_fallback_rects records the box!
    pdf = pikepdf.Pdf.new()
    page = pdf.add_blank_page(page_size=(400, 200))
    cid_font = pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/Type": pikepdf.Name("/Font"),
                "/Subtype": pikepdf.Name("/Type0"),
                "/BaseFont": pikepdf.Name("/UncertainCID"),
                "/Encoding": pikepdf.Name("/UniGB-UTF16-H"),
            }
        )
    )
    page.obj[pikepdf.Name("/Resources")] = pikepdf.Dictionary(
        {"/Font": pikepdf.Dictionary({"/F1": cid_font})}
    )
    long_text = "A" * 45
    page.obj[pikepdf.Name("/Contents")] = pdf.make_stream(
        f"BT /F1 12 Tf 1 0 0 1 21 55 Tm ({long_text}) Tj ET\n".encode("ascii")
    )
    fallback_rects: list[tuple[float, float, float, float]] = []
    rewritten, removed, _forms = strip_bbox_text_from_stream(
        page,
        [fitz.Rect(10, 40, 40, 70)],
        pdf=pdf,
        cover_fallback_rects=fallback_rects,
    )
    assert removed == 0
    assert rewritten is None
    assert fallback_rects == [(10.0, 40.0, 40.0, 70.0)]


# ---- P2-B2 + Architecture Guard + 6 Rust-format secret-free Stage Specs ----


def test_p2_b2_render_only_consumes_url_and_domain_prewarm_uses_stage_spec_loader(
    monkeypatch, tmp_path: Path
) -> None:
    from entrypoints import domain_prewarm

    job_root = tmp_path / "job-b2"
    ensure_job_dirs(resolve_job_dirs(job_root))
    source_pdf = _make_pdf(job_root / "source" / "doc.pdf", ["Hello"])
    translations_dir = job_root / "translated"
    translations_dir.mkdir(parents=True, exist_ok=True)
    render_spec_path = job_root / "specs" / "render.spec.json"
    render_spec_path.parent.mkdir(parents=True, exist_ok=True)
    render_spec_path.write_text(
        json.dumps(
            {
                "schema_version": RENDER_STAGE_SCHEMA_VERSION,
                "stage": "render",
                "job": {"job_id": "job-b2", "job_root": str(job_root), "workflow": "render"},
                "inputs": {"source_pdf": str(source_pdf), "translations_dir": str(translations_dir)},
                "params": {
                    "model": "deepseek-chat",
                    "base_url": "https://api.deepseek.com/v1",
                    "url": "https://custom.llm.endpoint/v1/chat/completions",
                    "credential_ref": "env:RETAIN_TRANSLATION_API_KEY",
                },
            }
        ),
        encoding="utf-8",
    )
    loaded_render = RenderStageSpec.load(render_spec_path)
    args = render_only._args_from_spec(loaded_render)
    assert args.url == "https://custom.llm.endpoint/v1/chat/completions"

    seen_urls: list[str] = []

    from contextlib import contextmanager

    @contextmanager
    def _fake_scope(*, url: str = "", **_kw):
        seen_urls.append(url)
        yield

    monkeypatch.setattr(render_only, "parse_args", lambda: SimpleNamespace(spec=str(render_spec_path), render_engine=None))
    monkeypatch.setattr(render_only, "active_llm_config_scope", _fake_scope)
    monkeypatch.setattr(render_only, "enable_job_log_capture", lambda *_a, **_kw: None)
    monkeypatch.setattr(
        render_only,
        "run_render_stage",
        lambda **kw: {
            "output_pdf_path": kw["output_pdf_path"],
            "pages_rendered": 1,
            "effective_render_mode": "typst",
            "render_diagnostics": {},
            "render_engine": {},
        },
    )
    render_only.main()
    assert seen_urls == ["https://custom.llm.endpoint/v1/chat/completions"]

    # domain_prewarm.main MUST use DomainPrewarmStageSpec.load()
    prewarm_spec_path = job_root / "specs" / "domain-prewarm.spec.json"
    prewarm_spec_path.write_text(
        json.dumps(
            {
                "schema_version": DOMAIN_PREWARM_STAGE_SCHEMA_VERSION,
                "stage": "domain_prewarm",
                "job": {"job_id": "job-b2", "job_root": str(job_root), "workflow": "book"},
                "inputs": {"source_pdf": str(source_pdf)},
                "params": {
                    "mode": "sci",
                    "model": "deepseek-chat",
                    "base_url": "https://api.deepseek.com/v1",
                    "url": "https://custom.llm.endpoint/v1/chat/completions",
                    "credential_ref": "env:RETAIN_TRANSLATION_API_KEY",
                    "no_cache": False,
                    "force_full_reprocess": False,
                },
            }
        ),
        encoding="utf-8",
    )
    loaded_specs: list[object] = []
    real_load = DomainPrewarmStageSpec.load

    def _spy_load(path: Path):
        loaded = real_load(path)
        loaded_specs.append(loaded)
        return loaded

    monkeypatch.setattr(domain_prewarm.DomainPrewarmStageSpec, "load", staticmethod(_spy_load))
    monkeypatch.setenv("RETAIN_TRANSLATION_API_KEY", "test-key")
    monkeypatch.setattr(domain_prewarm, "infer_domain_context", lambda **_kw: {"domain": "physics"})
    assert domain_prewarm.main(["--spec", str(prewarm_spec_path)]) == 0
    assert len(loaded_specs) == 1
    assert isinstance(loaded_specs[0], DomainPrewarmStageSpec)


def test_p2_b2_function_attr_architecture_guard_catches_setattr_and_nested_assignments() -> None:
    sample = """
def outer():
    def inner():
        pass
    inner.state = 1
    setattr(outer, "cached", True)
    outer.__dict__["leak"] = 2
    outer.count += 1
    outer.annotated: int = 3
"""
    tree = ast.parse(sample)
    violations = find_function_attribute_state_violations(tree, rel_path="runtime/pipeline/sample.py")
    assert len(violations) == 5
    joined = "\n".join(violations)
    assert "inner.state" in joined
    assert "outer.cached" in joined
    assert "outer.__dict__[...]" in joined
    assert "outer.count" in joined
    assert "outer.annotated" in joined


def test_p2_b2_rust_format_secret_free_six_stage_specs_pass_strict_and_real_loaders(
    tmp_path: Path,
) -> None:
    job_root = tmp_path / "rust-format-job"
    ensure_job_dirs(resolve_job_dirs(job_root))
    source_pdf = _make_pdf(job_root / "source" / "paper.pdf", ["Hello"])
    source_json = job_root / "ocr" / "normalized" / "document.v1.json"
    source_json.parent.mkdir(parents=True, exist_ok=True)
    source_json.write_text('{"pages":[]}', encoding="utf-8")
    translations_dir = job_root / "translated"
    translations_dir.mkdir(parents=True, exist_ok=True)
    specs_dir = job_root / "specs"
    specs_dir.mkdir(parents=True, exist_ok=True)

    # All 6 Rust-format Stage Specs using credential_ref only (zero plaintext secrets)
    specs_payloads = {
        "normalize.spec.json": {
            "schema_version": NORMALIZE_STAGE_SCHEMA_VERSION,
            "stage": "normalize",
            "job": {"job_id": "job-6", "job_root": str(job_root), "workflow": "book"},
            "inputs": {
                "provider": "paddle",
                "source_json": str(source_json),
                "source_pdf": str(source_pdf),
                "provider_version": "PaddleOCR-VL-1.5",
                "provider_result_json": str(source_json),
                "provider_zip": None,
                "provider_raw_dir": str(job_root / "ocr"),
            },
            "params": {},
        },
        "translate.spec.json": {
            "schema_version": TRANSLATE_STAGE_SCHEMA_VERSION,
            "stage": "translate",
            "job": {"job_id": "job-6", "job_root": str(job_root), "workflow": "translate"},
            "inputs": {"source_json": str(source_json), "source_pdf": str(source_pdf), "layout_json": None},
            "params": {
                "start_page": 0,
                "end_page": -1,
                "batch_size": 4,
                "workers": 2,
                "mode": "sci",
                "math_mode": "direct_typst",
                "skip_title_translation": False,
                "classify_batch_size": 12,
                "rule_profile_name": "general_sci",
                "custom_rules_text": "",
                "glossary_id": "",
                "glossary_name": "",
                "glossary_resource_entry_count": 0,
                "glossary_inline_entry_count": 0,
                "glossary_overridden_entry_count": 0,
                "glossary_entries": [],
                "context_mode": "needed",
                "glossary_mode": "matched",
                "memory_mode": "matched",
                "model": "deepseek-chat",
                "base_url": "https://api.deepseek.com/v1",
                "url": "https://api.deepseek.com/v1/chat/completions",
                "temperature": 0.2,
                "top_p": 0.9,
                "timeout_seconds": 60,
                "max_retries": 2,
                "reasoning_effort": "low",
                "options": {"bypass_cache": True},
                "credential_ref": "env:RETAIN_TRANSLATION_API_KEY",
                "render_prewarm_output_pdf_path": str(job_root / "rendered" / "paper-translated.pdf"),
                "render_prewarm_mode": "auto",
                "render_prewarm_pdf_compress_dpi": 150,
                "render_prewarm_source_cleanup_strategy": "pikepdf_text_strip",
                "toc_mode": "replace",
                "symbol_replace": True,
                "rpr_font_weight": 300,
            },
        },
        "render.spec.json": {
            "schema_version": RENDER_STAGE_SCHEMA_VERSION,
            "stage": "render",
            "job": {"job_id": "job-6", "job_root": str(job_root), "workflow": "render"},
            "inputs": {
                "source_pdf": str(source_pdf),
                "translations_dir": str(translations_dir),
                "translation_manifest": str(translations_dir / "translation-manifest.json"),
            },
            "params": {
                "start_page": 0,
                "end_page": -1,
                "render_mode": "auto",
                "engine": "rpr_fit",
                "compile_workers": 2,
                "typst_font_family": "Source Han Serif SC",
                "pdf_compress_dpi": 150,
                "translated_pdf_name": "paper-translated.pdf",
                "body_font_size_factor": 0.95,
                "body_leading_factor": 1.08,
                "inner_bbox_shrink_x": 0.0,
                "inner_bbox_shrink_y": 0.0,
                "inner_bbox_dense_shrink_x": 0.0,
                "inner_bbox_dense_shrink_y": 0.0,
                "font_unify_mode": "role_min",
                "source_cleanup_strategy": "pikepdf_text_strip",
                "toc_mode": "replace",
                "symbol_replace": True,
                "rpr_font_weight": 300,
                "model": "deepseek-chat",
                "base_url": "https://api.deepseek.com/v1",
                "url": "https://api.deepseek.com/v1/chat/completions",
                "credential_ref": "env:RETAIN_TRANSLATION_API_KEY",
            },
        },
        "provider.spec.json": {
            "schema_version": PROVIDER_STAGE_SCHEMA_VERSION,
            "stage": "provider",
            "job": {"job_id": "job-6", "job_root": str(job_root), "workflow": "provider"},
            "source": {"file_url": "", "file_path": str(source_pdf)},
            "ocr": {
                "provider": "paddle",
                "credential_ref": "env:PADDLE_OCR_TOKEN",
                "model_version": "vlm",
                "paddle_api_url": "https://paddle.example.test",
                "paddle_model": "PaddleOCR-VL-1.5",
                "is_ocr": False,
                "disable_formula": False,
                "disable_table": False,
                "language": "ch",
                "page_ranges": "",
                "data_id": "",
                "no_cache": False,
                "cache_tolerance": 900,
                "extra_formats": "",
                "poll_interval": 5,
                "poll_timeout": 1800,
                "options": {},
            },
            "translation": {
                "start_page": 0,
                "end_page": -1,
                "batch_size": 4,
                "workers": 2,
                "mode": "sci",
                "math_mode": "direct_typst",
                "skip_title_translation": False,
                "classify_batch_size": 12,
                "rule_profile_name": "general_sci",
                "custom_rules_text": "",
                "glossary_id": "",
                "glossary_name": "",
                "glossary_resource_entry_count": 0,
                "glossary_inline_entry_count": 0,
                "glossary_overridden_entry_count": 0,
                "glossary_entries": [],
                "context_mode": "needed",
                "glossary_mode": "matched",
                "memory_mode": "matched",
                "model": "deepseek-chat",
                "base_url": "https://api.deepseek.com/v1",
                "url": "https://api.deepseek.com/v1/chat/completions",
                "temperature": 0.2,
                "top_p": 0.9,
                "timeout_seconds": 60,
                "max_retries": 2,
                "reasoning_effort": "low",
                "options": {},
                "credential_ref": "env:RETAIN_TRANSLATION_API_KEY",
            },
            "render": {
                "render_mode": "auto",
                "engine": "rpr_fit",
                "compile_workers": 2,
                "typst_font_family": "Source Han Serif SC",
                "pdf_compress_dpi": 150,
                "translated_pdf_name": "paper-translated.pdf",
                "body_font_size_factor": 0.95,
                "body_leading_factor": 1.08,
                "inner_bbox_shrink_x": 0.0,
                "inner_bbox_shrink_y": 0.0,
                "inner_bbox_dense_shrink_x": 0.0,
                "inner_bbox_dense_shrink_y": 0.0,
                "font_unify_mode": "role_min",
                "source_cleanup_strategy": "pikepdf_text_strip",
                "toc_mode": "replace",
                "symbol_replace": True,
                "rpr_font_weight": 300,
            },
        },
        "domain-prewarm.spec.json": {
            "schema_version": DOMAIN_PREWARM_STAGE_SCHEMA_VERSION,
            "stage": "domain_prewarm",
            "job": {"job_id": "job-6", "job_root": str(job_root), "workflow": "book"},
            "inputs": {"source_pdf": str(source_pdf)},
            "params": {
                "mode": "sci",
                "model": "deepseek-chat",
                "base_url": "https://api.deepseek.com/v1",
                "url": "https://api.deepseek.com/v1/chat/completions",
                "credential_ref": "env:RETAIN_TRANSLATION_API_KEY",
                "no_cache": False,
                "force_full_reprocess": False,
            },
        },
        "book.spec.json": {
            "schema_version": BOOK_STAGE_SCHEMA_VERSION,
            "stage": "book",
            "job": {"job_id": "job-6", "job_root": str(job_root), "workflow": "book"},
            "inputs": {"source_json": str(source_json), "source_pdf": str(source_pdf), "layout_json": None},
            "translation": {
                "start_page": 0,
                "end_page": -1,
                "batch_size": 4,
                "workers": 2,
                "mode": "sci",
                "math_mode": "direct_typst",
                "skip_title_translation": False,
                "classify_batch_size": 12,
                "rule_profile_name": "general_sci",
                "custom_rules_text": "",
                "glossary_id": "",
                "glossary_name": "",
                "glossary_resource_entry_count": 0,
                "glossary_inline_entry_count": 0,
                "glossary_overridden_entry_count": 0,
                "glossary_entries": [],
                "context_mode": "needed",
                "glossary_mode": "matched",
                "memory_mode": "matched",
                "model": "deepseek-chat",
                "base_url": "https://api.deepseek.com/v1",
                "url": "https://api.deepseek.com/v1/chat/completions",
                "credential_ref": "env:RETAIN_TRANSLATION_API_KEY",
            },
            "render": {
                "render_mode": "auto",
                "engine": "typst",
                "compile_workers": 2,
                "typst_font_family": "Source Han Serif SC",
                "pdf_compress_dpi": 150,
                "translated_pdf_name": "paper-translated.pdf",
                "body_font_size_factor": 0.95,
                "body_leading_factor": 1.08,
                "inner_bbox_shrink_x": 0.0,
                "inner_bbox_shrink_y": 0.0,
                "inner_bbox_dense_shrink_x": 0.0,
                "inner_bbox_dense_shrink_y": 0.0,
                "font_unify_mode": "role_min",
                "source_cleanup_strategy": "pikepdf_text_strip",
                "toc_mode": "reflow",
                "symbol_replace": False,
                "rpr_font_weight": 400,
            },
        },
    }
    for filename, data in specs_payloads.items():
        text = json.dumps(data, ensure_ascii=False)
        assert "sk-" not in text
        (specs_dir / filename).write_text(text, encoding="utf-8")

    checker = REPO_SCRIPTS_ROOT / "devtools" / "check_stage_specs_contract.py"
    proc = subprocess.run(
        [sys.executable, str(checker), "--strict", str(specs_dir)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "checked=6 skipped=0" in proc.stdout

    # Real loader & consumer field verification across all 6 stages
    assert NormalizeStageSpec.load(specs_dir / "normalize.spec.json").inputs.provider == "paddle"
    assert TranslateStageSpec.load(specs_dir / "translate.spec.json").params.url == "https://api.deepseek.com/v1/chat/completions"
    loaded_render = RenderStageSpec.load(specs_dir / "render.spec.json")
    assert render_only._args_from_spec(loaded_render).url == "https://api.deepseek.com/v1/chat/completions"
    assert ProviderStageSpec.load(specs_dir / "provider.spec.json").ocr.credential_ref == "env:PADDLE_OCR_TOKEN"
    assert DomainPrewarmStageSpec.load(specs_dir / "domain-prewarm.spec.json").params.url == "https://api.deepseek.com/v1/chat/completions"
    assert BookStageSpec.load(specs_dir / "book.spec.json").render.rpr_font_weight == 400


# ---- Codex Re-audit #6 (P0-08 Python side): post-process failure propagation & reader-layout.previous ----


def test_p0_08_link_relocation_exception_triggers_staging_rollback(monkeypatch, tmp_path: Path) -> None:
    source_pdf = _make_pdf(tmp_path / "source.pdf", ["Hello world"])
    translations_dir = tmp_path / "translated"
    translations_dir.mkdir(parents=True, exist_ok=True)
    output_pdf = _make_pdf(tmp_path / "rendered" / "book.pdf", ["OLD-GEN-PDF"])
    live_layout = reader_layout_dir(output_pdf)
    live_layout.mkdir(parents=True, exist_ok=True)
    (live_layout / READER_LAYOUT_MANIFEST).write_text('{"gen":"old"}', encoding="utf-8")

    plan = SimpleNamespace(
        render_inputs=SimpleNamespace(source_pdf_path=source_pdf, translations_dir=translations_dir),
        selected_pages={
            0: [
                {
                    "item_id": "p001-b001",
                    "page_idx": 0,
                    "block_kind": "text",
                    "bbox": [20, 20, 200, 60],
                    "source_text": "Hello world",
                    "translated_text": "你好世界",
                }
            ]
        },
        effective_render_mode="typst",
    )
    monkeypatch.setattr(
        render_executor,
        "build_render_source_pdf",
        lambda **kwargs: RenderSourcePdf(path=source_pdf, temp_paths=[]),
    )

    def _fake_dispatch(*, context, **_kwargs):
        _make_pdf(context.output_pdf_path, ["NEW-GEN-PDF"])
        staged_layout = reader_layout_dir(context.output_pdf_path)
        staged_layout.mkdir(parents=True, exist_ok=True)
        (staged_layout / READER_LAYOUT_MANIFEST).write_text('{"gen":"new"}', encoding="utf-8")
        return 1, {"mode": "typst", "render_engine": "rpr_fit"}

    monkeypatch.setattr(render_executor, "dispatch_with_render_engine", _fake_dispatch)
    monkeypatch.setattr(
        render_executor,
        "relocate_translated_links",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("link relocation boom")),
    )

    with pytest.raises(RuntimeError, match="Link relocation failed"):
        render_executor.execute_render_plan_with_diagnostics(
            render_plan=plan,
            output_pdf_path=output_pdf,
            start_page=0,
            end_page=0,
        )

    # Prior generation PDF and reader-layout MUST remain completely untouched!
    with fitz.open(output_pdf) as doc:
        assert "OLD-GEN-PDF" in doc[0].get_text()
        assert "NEW-GEN-PDF" not in doc[0].get_text()
    assert json.loads((live_layout / READER_LAYOUT_MANIFEST).read_text(encoding="utf-8")) == {"gen": "old"}
    assert not list(output_pdf.parent.glob(".render-stage-*"))


def test_p0_08_toc_reader_layout_sync_failure_triggers_staging_rollback(monkeypatch, tmp_path: Path) -> None:
    source_pdf = _make_pdf(tmp_path / "source.pdf", ["Chapter 1 .... 1"], width=400, height=200)
    translations_dir = tmp_path / "translated"
    translations_dir.mkdir(parents=True, exist_ok=True)
    output_pdf = _make_pdf(tmp_path / "rendered" / "book.pdf", ["OLD-GEN-PDF"], width=400, height=200)
    live_layout = reader_layout_dir(output_pdf)
    live_layout.mkdir(parents=True, exist_ok=True)
    (live_layout / READER_LAYOUT_MANIFEST).write_text('{"gen":"old"}', encoding="utf-8")

    with fitz.open(source_pdf) as doc:
        rect = doc[0].search_for("Chapter 1")[0]
        title_keys = [
            ch.key()
            for ch in page_chars(doc[0])
            if not ch.c.isspace() and rect.x0 - 1 <= ch.cx <= rect.x1 + 1
        ]
    line = LinePlan(
        text="第一章",
        x=rect.x0,
        baseline=rect.y1 - 1,
        size=11.0,
        width=36.0,
        items=[(rect.x0, "第"), (rect.x0 + 12, "一"), (rect.x0 + 24, "章")],
    )
    entry = EntryPlan(
        block_id="p001-b001",
        status="placed",
        role="toc_entry",
        source_title="Chapter 1",
        title="第一章",
        src_lines=1,
        size=11.0,
        scale=1.0,
        erase="cover",
        title_rects=[[rect.x0, rect.y0, rect.x1, rect.y1]],
        probes=[[rect.x0, rect.y0, rect.x1, rect.y1]],
        covers=[{"rect": [rect.x0 - 1, rect.y0 - 1, rect.x1 + 1, rect.y1 + 1], "fill": [1.0, 1.0, 1.0]}],
        title_keys=title_keys,
        lines=[line],
    )
    toc_plan = TocReplacePlan(
        font_path=CJK_FONT,
        pages={0: PagePlan(page_index=0, mode="scan", entries=[entry], held_ids={"p001-b001"})},
    )
    plan = SimpleNamespace(
        render_inputs=SimpleNamespace(source_pdf_path=source_pdf, translations_dir=translations_dir),
        selected_pages={
            0: [
                {
                    "item_id": "p001-b001",
                    "page_idx": 0,
                    "block_kind": "text",
                    "structure_role": "toc_entry",
                    "bbox": [20, 20, 200, 60],
                    "source_text": "Chapter 1 .... 1",
                    "translated_text": "第一章 .... 1",
                }
            ]
        },
        effective_render_mode="typst",
    )

    monkeypatch.setattr(render_executor, "resolve_toc_mode", lambda: "replace")
    monkeypatch.setattr(render_executor, "plan_in_place_replacements", lambda *_a, **_kw: toc_plan)
    monkeypatch.setattr(
        render_executor,
        "build_render_source_pdf",
        lambda **kwargs: RenderSourcePdf(path=source_pdf, temp_paths=[]),
    )

    def _fake_dispatch(*, context, **_kwargs):
        _make_pdf(context.output_pdf_path, ["Chapter 1 .... 1"], width=400, height=200)
        staged_layout = reader_layout_dir(context.output_pdf_path)
        staged_layout.mkdir(parents=True, exist_ok=True)
        (staged_layout / READER_LAYOUT_MANIFEST).write_text('{"gen":"new"}', encoding="utf-8")
        return 1, {"mode": "typst", "render_engine": "rpr_fit"}

    monkeypatch.setattr(render_executor, "dispatch_with_render_engine", _fake_dispatch)
    monkeypatch.setattr(
        toc_replace_apply,
        "add_reader_layout_toc",
        lambda **_kw: (_ for _ in ()).throw(OSError("simulated toc reader-layout sync failure")),
    )

    with pytest.raises(RuntimeError, match="In-place replacement failed"):
        render_executor.execute_render_plan_with_diagnostics(
            render_plan=plan,
            output_pdf_path=output_pdf,
            start_page=0,
            end_page=0,
        )

    # Prior generation PDF and reader-layout MUST remain untouched after staging rollback!
    with fitz.open(output_pdf) as doc:
        assert "OLD-GEN-PDF" in doc[0].get_text()
    assert json.loads((live_layout / READER_LAYOUT_MANIFEST).read_text(encoding="utf-8")) == {"gen": "old"}
    assert not list(output_pdf.parent.glob(".render-stage-*"))


def test_p0_08_rpr_fit_reader_layout_save_failure_raises_instead_of_returning_success(
    monkeypatch, tmp_path: Path
) -> None:
    source_pdf = _make_pdf(tmp_path / "source.pdf", ["P0 orig"], width=300, height=200)
    output_pdf = tmp_path / "rendered" / "out.pdf"
    doc_json = tmp_path / "document.v1.json"
    doc_json.write_text(
        json.dumps({"pages": [{"page_index": 0, "width": 300, "height": 200, "blocks": []}]}),
        encoding="utf-8",
    )
    translated_pages = {
        0: [
            {
                "item_id": "p001-b001",
                "page_idx": 0,
                "block_idx": 0,
                "block_kind": "text",
                "bbox": [20, 40, 260, 80],
                "source_text": "Source 0",
                "translated_text": "译文 0",
                "policy_translate": True,
            }
        ]
    }

    def _fake_run_engine(_runtime, *, input_path: Path, out_dir: Path, **_kwargs) -> RprEngineRun:
        out_dir.mkdir(parents=True, exist_ok=True)
        overlay = _make_pdf(out_dir / "overlay.pdf", ["OK-0"], width=300, height=200)
        (out_dir / "layout.json").write_text(
            json.dumps({"schema": "rpr_layout_v1", "fonts": [], "pages": [{"index": 0, "width": 300.0, "height": 200.0, "covers": [], "blocks": []}]}),
            encoding="utf-8",
        )
        return RprEngineRun(
            overlay_pdf=overlay,
            report={"engine": {"version": "1.0", "commit": "abc"}, "math": {"failed": []}},
            elapsed_seconds=0.02,
        )

    monkeypatch.setattr(rpr_fit_renderer, "run_engine", _fake_run_engine)
    monkeypatch.setattr(
        rpr_fit_renderer,
        "save_reader_layout",
        lambda **_kw: (_ for _ in ()).throw(OSError("simulated reader-layout disk write error")),
    )
    fake_runtime = RprEngineRuntime(
        engine_dir=tmp_path,
        entry=tmp_path / "engine" / "bin" / "rpr-fit.js",
        node="node",
        node_version="22.8.0",
        electron_as_node=False,
        engine_version="1.0",
    )

    with pytest.raises(RprEngineFailed) as exc_info:
        rpr_fit_renderer.build_book_rpr_fit_pdf(
            mode="typst",
            runtime=fake_runtime,
            source_pdf_path=source_pdf,
            output_pdf_path=output_pdf,
            translated_pages=translated_pages,
            font_family=fonts.TYPST_DEFAULT_FONT_FAMILY,
            document_path=doc_json,
            original_pdf_path=source_pdf,
        )
    assert exc_info.value.code == "reader_layout_save_failed"


def test_p0_08_staged_publish_preserves_reader_layout_previous_and_absent_marker(tmp_path: Path) -> None:
    live_pdf = _make_pdf(tmp_path / "rendered" / "book.pdf", ["GEN-1-TYPST"])
    live_layout = reader_layout_dir(live_pdf)
    prev_layout = reader_layout_previous_dir(live_pdf)
    prev_absent = reader_layout_previous_absent_path(live_pdf)

    # Transition 1: typst (no prior layout) -> rpr_fit (publishes layout) => writes .previous.absent
    with engine_dispatch.staged_render_publish(live_pdf) as staged:
        _make_pdf(staged.output_pdf_path, ["GEN-2-RPR"])
        staged_layout = reader_layout_dir(staged.output_pdf_path)
        staged_layout.mkdir(parents=True, exist_ok=True)
        (staged_layout / READER_LAYOUT_MANIFEST).write_text('{"gen":2}', encoding="utf-8")

    assert json.loads((live_layout / READER_LAYOUT_MANIFEST).read_text(encoding="utf-8")) == {"gen": 2}
    assert prev_absent.is_file()
    assert not prev_layout.exists()

    # Transition 2: rpr_fit (gen 2) -> rpr_fit (gen 3) => preserves gen 2 at rendered/reader-layout.previous
    with engine_dispatch.staged_render_publish(live_pdf) as staged:
        _make_pdf(staged.output_pdf_path, ["GEN-3-RPR"])
        staged_layout = reader_layout_dir(staged.output_pdf_path)
        staged_layout.mkdir(parents=True, exist_ok=True)
        (staged_layout / READER_LAYOUT_MANIFEST).write_text('{"gen":3}', encoding="utf-8")

    assert json.loads((live_layout / READER_LAYOUT_MANIFEST).read_text(encoding="utf-8")) == {"gen": 3}
    assert json.loads((prev_layout / READER_LAYOUT_MANIFEST).read_text(encoding="utf-8")) == {"gen": 2}
    assert not prev_absent.exists()

    # Transition 3: rpr_fit (gen 3) -> typst (clear_reader_layout_on_commit) => preserves gen 3 at rendered/reader-layout.previous
    with engine_dispatch.staged_render_publish(live_pdf) as staged:
        _make_pdf(staged.output_pdf_path, ["GEN-4-TYPST"])
        staged.clear_reader_layout_on_commit = True

    assert not live_layout.exists()
    assert json.loads((prev_layout / READER_LAYOUT_MANIFEST).read_text(encoding="utf-8")) == {"gen": 3}
    assert not prev_absent.exists()
