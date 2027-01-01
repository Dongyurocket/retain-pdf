from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import fitz
import pytest

REPO_SCRIPTS_ROOT = Path(__file__).resolve().parents[2] / "scripts"
if str(REPO_SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_SCRIPTS_ROOT))

from foundation.config import fonts
from foundation.config import layout
from services.rendering.document.link_relocation import relocate_translated_links
from services.rendering.document.page_map import RenderPageMap
from services.rendering.output.rpr_fit.reader_layout import READER_LAYOUT_MANIFEST
from services.rendering.output.rpr_fit.reader_layout import reader_layout_dir
from services.rendering.output.toc_replace.apply import apply_toc_replace
from services.rendering.output.toc_replace.plan import EntryPlan
from services.rendering.output.toc_replace.plan import LinePlan
from services.rendering.output.toc_replace.plan import PagePlan
from services.rendering.output.toc_replace.plan import TocReplacePlan
from services.rendering.output.toc_replace.text import page_chars
from services.rendering.output.typst import book_renderer
from services.rendering.output.typst.overlay_source_cache import overlay_source_fingerprint
from services.rendering.source.prewarm_manifest_io import load_matching_manifest
from services.rendering.source.prewarm_manifest_io import try_load_prewarmed_render_source_pdf
from services.rendering.source.prewarm_manifest_io import try_load_render_payload_prewarm
from services.rendering.source.render_source import RenderSourcePdf
from services.rendering.workflow import executor as render_executor
from services.rendering.workflow.prewarm_cache import UNSET
from services.rendering.workflow.prewarm_cache import merge_payload_prewarm
from services.rendering.workflow.prewarm_cache import persist_sync_render_source_prewarm

REPO_ROOT = Path(__file__).resolve().parents[3]
CJK_FONT = REPO_ROOT / "backend" / "fonts" / "SourceHanSerifSC-Regular.otf"


def _make_pdf(path: Path, page_texts: list[str], *, width: float = 300, height: float = 200) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with fitz.open() as doc:
        for text in page_texts:
            page = doc.new_page(width=width, height=height)
            if text:
                page.insert_text((30, 60), text, fontsize=12)
        doc.save(path)
    return path


# ---- P0-R1: Dual mode crash fix & uncleaned left / cleaned right ----


def test_build_dual_book_pdf_accepts_new_params_and_keeps_left_column_uncleaned(
    monkeypatch, tmp_path: Path
) -> None:
    original_pdf = _make_pdf(tmp_path / "original.pdf", ["ORIGINAL LEFT COLUMN"])
    cleaned_pdf = _make_pdf(tmp_path / "cleaned.pdf", [""])
    output_pdf = tmp_path / "dual.pdf"
    captured: dict[str, object] = {}

    def _fake_overlay(doc, translated_pages, **kwargs):
        captured.update(kwargs)
        doc[0].insert_text((30, 60), "TRANSLATED RIGHT", fontsize=12)
        return {"mode": "overlay"}

    monkeypatch.setattr(book_renderer, "overlay_translated_pages_on_doc", _fake_overlay)

    book_renderer.build_dual_book_pdf(
        source_pdf_path=cleaned_pdf,
        output_pdf_path=output_pdf,
        translated_pages={0: [{"item_id": "p001-b001", "translated_text": "译文"}]},
        start_page=0,
        end_page=0,
        fast_save=True,
        indent_detection_pdf_path=original_pdf,
        source_text_precleaned_page_indices=frozenset({0}),
        visual_profile_path=tmp_path / "visual.json",
        visual_cover_page_indices=frozenset({0}),
    )

    assert output_pdf.is_file()
    assert captured["source_text_precleaned_page_indices"] == frozenset({0})
    assert captured["visual_profile_path"] == tmp_path / "visual.json"
    assert captured["visual_cover_page_indices"] == frozenset({0})

    with fitz.open(output_pdf) as dual:
        assert len(dual) == 1
        page = dual[0]
        assert page.rect.width == pytest.approx(600.0)
        left_text = page.get_text("text", clip=fitz.Rect(0, 0, 300, 200))
        right_text = page.get_text("text", clip=fitz.Rect(300, 0, 600, 200))
        assert "ORIGINAL LEFT COLUMN" in left_text
        assert "TRANSLATED RIGHT" in right_text
        assert "ORIGINAL LEFT COLUMN" not in right_text


def test_executor_disables_in_place_toc_replace_for_dual_mode_before_removing_items(
    monkeypatch, tmp_path: Path
) -> None:
    source_pdf = _make_pdf(tmp_path / "source.pdf", ["Contents\n1 Intro .... 1"])
    translations_dir = tmp_path / "translated"
    translations_dir.mkdir(parents=True, exist_ok=True)
    output_pdf = tmp_path / "rendered" / "dual.pdf"
    toc_item = {
        "item_id": "p001-b001",
        "page_idx": 0,
        "block_kind": "text",
        "structure_role": "toc_entry",
        "bbox": [20, 20, 200, 60],
        "source_text": "1 Intro .... 1",
        "translated_text": "1 引言 .... 1",
    }
    plan = SimpleNamespace(
        render_inputs=SimpleNamespace(source_pdf_path=source_pdf, translations_dir=translations_dir),
        selected_pages={0: [toc_item]},
        effective_render_mode="dual",
    )

    def _fail_toc_plan(*_args, **_kwargs):
        raise AssertionError("plan_in_place_replacements must not run in dual mode")

    dispatched_items: list[dict] = []

    def _fake_dispatch(*, mode, source_pdf_path, translated_pages, context, extract_selected_pages, typst_dispatch, defer_reader_layout_cleanup=False):
        dispatched_items.extend(translated_pages[0])
        _make_pdf(context.output_pdf_path, ["dual"], width=600, height=200)
        return 1, {"mode": "dual", "render_engine": "typst"}

    monkeypatch.setattr(render_executor, "plan_in_place_replacements", _fail_toc_plan)
    monkeypatch.setattr(
        render_executor,
        "build_render_source_pdf",
        lambda **kwargs: RenderSourcePdf(
            path=source_pdf,
            temp_paths=[],
            image_compressed=False,
            bbox_text_stripped_page_indices=frozenset(),
            bbox_text_strip_skipped_page_indices=frozenset(),
            source_text_precleaned_page_indices=frozenset(),
        ),
    )
    monkeypatch.setattr(render_executor, "dispatch_with_render_engine", _fake_dispatch)
    monkeypatch.setattr(render_executor, "relocate_translated_links", lambda *_a, **_kw: {"moved": 0})

    pages, diagnostics = render_executor.execute_render_plan_with_diagnostics(
        render_plan=plan,
        output_pdf_path=output_pdf,
        start_page=0,
        end_page=0,
    )

    assert pages == 1
    assert [item["item_id"] for item in dispatched_items] == ["p001-b001"]
    assert diagnostics["toc_replace"]["skipped_reason"] == "dual_mode_disabled"


# ---- P0-R2: Layered prewarm cache invalidation + UNSET semantics ----


def test_layered_prewarm_invalidation_preserves_render_source_for_all_eight_layout_font_params(
    tmp_path: Path,
) -> None:
    source_pdf = _make_pdf(tmp_path / "source.pdf", ["Hello world"])
    cleaned_pdf = _make_pdf(tmp_path / "prewarm" / "cleaned.pdf", [""])
    manifest_path = tmp_path / "prewarm" / "render_source_prewarm_manifest.json"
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
    prepared = RenderSourcePdf(
        path=cleaned_pdf,
        temp_paths=[],
        image_compressed=False,
        bbox_text_stripped_page_indices=frozenset({0}),
        bbox_text_strip_skipped_page_indices=frozenset(),
        source_text_precleaned_page_indices=frozenset({0}),
    )
    baseline_tuning = {
        "body_font_size_factor": 0.95,
        "body_leading_factor": 1.08,
        "inner_bbox_shrink_x": 0.0,
        "inner_bbox_shrink_y": 0.0,
        "inner_bbox_dense_shrink_x": 0.0,
        "inner_bbox_dense_shrink_y": 0.0,
        "font_unify_mode": "role_min",
    }
    layout.apply_layout_tuning(**baseline_tuning)
    try:
        assert persist_sync_render_source_prewarm(
            manifest_path=manifest_path,
            prepared=prepared,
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
                "prepared_overlay_pages": {"0": translated_pages[0]},
                "render_color_profile": {},
            },
            typst_font_family=fonts.TYPST_DEFAULT_FONT_FAMILY,
        )
        book_specs = [(300.0, 200.0, translated_pages[0])]
        base_overlay_fp = overlay_source_fingerprint(book_specs, font_family=fonts.TYPST_DEFAULT_FONT_FAMILY)

        mutations = [
            ("body_font_size_factor", 0.85, fonts.TYPST_DEFAULT_FONT_FAMILY),
            ("body_leading_factor", 1.22, fonts.TYPST_DEFAULT_FONT_FAMILY),
            ("inner_bbox_shrink_x", 0.04, fonts.TYPST_DEFAULT_FONT_FAMILY),
            ("inner_bbox_shrink_y", 0.05, fonts.TYPST_DEFAULT_FONT_FAMILY),
            ("inner_bbox_dense_shrink_x", 0.06, fonts.TYPST_DEFAULT_FONT_FAMILY),
            ("inner_bbox_dense_shrink_y", 0.07, fonts.TYPST_DEFAULT_FONT_FAMILY),
            ("font_unify_mode", "off", fonts.TYPST_DEFAULT_FONT_FAMILY),
            (None, None, "SimSun"),
        ]
        for key, value, font_family in mutations:
            layout.apply_layout_tuning(**baseline_tuning)
            if key is not None:
                layout.apply_layout_tuning(**{key: value})

            # Layer 1 (render_source) MUST still HIT
            loaded_source = try_load_prewarmed_render_source_pdf(
                manifest_path=manifest_path,
                source_pdf_path=source_pdf,
                translated_pages=translated_pages,
                effective_render_mode="typst",
                start_page=0,
                end_page=0,
                pdf_compress_dpi=150,
                source_cleanup_strategy="pikepdf_text_strip",
                typst_font_family=font_family,
            )
            assert loaded_source is not None, f"render_source cache must NOT invalidate on {key or 'typst_font_family'}"

            # Layer 2 (full payload_prewarm) MUST MISS
            full_manifest = load_matching_manifest(
                manifest_path=manifest_path,
                source_pdf_path=source_pdf,
                translated_pages=translated_pages,
                effective_render_mode="typst",
                start_page=0,
                end_page=0,
                pdf_compress_dpi=150,
                source_cleanup_strategy="pikepdf_text_strip",
                typst_font_family=font_family,
                match_payload=True,
            )
            assert full_manifest is None, f"payload_prewarm must invalidate on {key or 'typst_font_family'}"

            # Visual-only fallback must NOT leak stale effective_inner_bbox or prepared_overlay_pages
            payload_prewarm = try_load_render_payload_prewarm(
                manifest_path=manifest_path,
                source_pdf_path=source_pdf,
                translated_pages=translated_pages,
                effective_render_mode="typst",
                start_page=0,
                end_page=0,
                pdf_compress_dpi=150,
                source_cleanup_strategy="pikepdf_text_strip",
                typst_font_family=font_family,
            )
            if payload_prewarm is not None:
                assert payload_prewarm.effective_inner_bbox_lookup == {}
                assert payload_prewarm.prepared_overlay_pages is None
                assert payload_prewarm.background_render_page_specs is None

            # Layer 2 overlay_source fingerprint MUST change
            mutated_overlay_fp = overlay_source_fingerprint(book_specs, font_family=font_family)
            assert mutated_overlay_fp != base_overlay_fp, f"overlay_source_fingerprint must change on {key or 'typst_font_family'}"
    finally:
        layout.apply_layout_tuning(**baseline_tuning)


def test_merge_payload_prewarm_distinguishes_unset_from_empty_and_prefers_fresh() -> None:
    existing = {
        "first_line_indent_by_item_id": {"p001-b001": 12.0},
        "effective_inner_bbox_by_item_id": {"p001-b001": [10.0, 10.0, 100.0, 50.0]},
        "background_render_page_specs": [{"page_index": 0}],
    }
    fresh = {
        "first_line_indent_by_item_id": UNSET,
        "effective_inner_bbox_by_item_id": {},
        "background_render_page_specs": [{"page_index": 0, "updated": True}],
    }
    merged = merge_payload_prewarm(existing, fresh)
    assert merged["first_line_indent_by_item_id"] == {"p001-b001": 12.0}
    assert merged["effective_inner_bbox_by_item_id"] == {}
    assert merged["background_render_page_specs"] == [{"page_index": 0, "updated": True}]


# ---- P0-R4: Zero-based RenderPageMap, selected-page toc_replace/links, atomic rollback ----


def test_render_page_map_zero_based_vs_one_based_indices() -> None:
    page_map = RenderPageMap.for_rendered_pdf(
        source_page_count=10,
        output_page_count=3,
        selected_page_indices=[2, 5, 7],
        extract_selected_pages=False,
    )
    assert page_map.target_page_index_for_source(2) == 0
    assert page_map.target_page_index_for_source(5) == 1
    assert page_map.target_page_index_for_source(7) == 2
    assert page_map.target_page_index_for_source(0) is None
    assert page_map.target_page_for_source(5) == 2
    assert page_map.source_page_for_target_index(2) == 7


def test_apply_toc_replace_uses_zero_based_page_map_on_selected_subset_pdf(tmp_path: Path) -> None:
    source_pdf = _make_pdf(
        tmp_path / "source.pdf",
        ["Cover", "Preface", "Chapter 1 .... 1", "Body"],
        width=400,
        height=200,
    )
    # Subset output PDF contains ONLY source pages [1, 2] -> output indices [0, 1]
    output_pdf = _make_pdf(
        tmp_path / "subset.pdf",
        ["Preface", "Chapter 1 .... 1"],
        width=400,
        height=200,
    )
    with fitz.open(output_pdf) as doc:
        rect = doc[1].search_for("Chapter 1")[0]
        title_keys = [
            ch.key()
            for ch in page_chars(doc[1])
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
        block_id="p003-b001",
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
    plan = TocReplacePlan(
        font_path=CJK_FONT,
        pages={2: PagePlan(page_index=2, mode="scan", entries=[entry], held_ids={"p003-b001"})},
    )

    report = apply_toc_replace(
        output_pdf_path=output_pdf,
        source_pdf_path=source_pdf,
        plan=plan,
        page_indices=[1, 2],
        extract_selected_pages=False,
        page_map=RenderPageMap.from_source_page_indices([1, 2]),
    )

    assert report["placed_ids"]["2"] == ["p003-b001"]
    with fitz.open(output_pdf) as doc:
        assert "Preface" in doc[0].get_text("text")
        assert "第一章" in doc[1].get_text("text")


def test_relocate_translated_links_uses_zero_based_page_map_on_subset_pdf(tmp_path: Path) -> None:
    source_pdf = tmp_path / "source.pdf"
    target_pdf = tmp_path / "subset.pdf"
    with fitz.open() as doc:
        doc.new_page(width=400, height=200).insert_text((30, 50), "Page 0", fontsize=12)
        doc.new_page(width=400, height=200).insert_text((30, 50), "Figure 1", fontsize=12)
        doc.new_page(width=400, height=200).insert_text((30, 50), "Page 2", fontsize=12)
        doc.new_page(width=400, height=200).insert_text((30, 50), "Target Page 3", fontsize=12)
        p1 = doc[1]
        p1.insert_link(
            {
                "kind": fitz.LINK_GOTO,
                "from": p1.search_for("Figure 1")[0],
                "page": 3,
                "to": fitz.Point(30, 50),
            }
        )
        doc.save(source_pdf)

    # Subset output has source pages [1, 3] mapped to target indices [0, 1]
    with fitz.open() as doc:
        out0 = doc.new_page(width=400, height=200)
        out0.insert_text((30, 120), "图 1", fontsize=12, fontfile=str(CJK_FONT), fontname="SourceHan")
        doc.new_page(width=400, height=200).insert_text((30, 50), "目标页 3", fontsize=12, fontfile=str(CJK_FONT), fontname="SourceHan")
        doc.save(target_pdf)

    page_map = RenderPageMap.from_source_page_indices([1, 3])
    result = relocate_translated_links(
        target_pdf,
        source_pdf,
        {
            1: [
                {
                    "item_id": "p002-b001",
                    "bbox": [20, 20, 200, 160],
                    "source_text": "Figure 1",
                    "translated_text": "图 1",
                    "should_translate": True,
                }
            ],
            3: [],
        },
        page_map=page_map,
    )

    assert result["moved"] == 1
    with fitz.open(target_pdf) as doc:
        links = doc[0].get_links()
        assert len(links) == 1
        assert links[0]["page"] == 1
        assert "图" in doc[0].get_textbox(links[0]["from"])


def test_executor_atomic_rollback_and_deferred_reader_layout_cleanup(
    monkeypatch, tmp_path: Path
) -> None:
    source_pdf = _make_pdf(tmp_path / "source.pdf", ["Hello"])
    translations_dir = tmp_path / "translated"
    translations_dir.mkdir(parents=True, exist_ok=True)
    output_pdf = tmp_path / "rendered" / "book.pdf"
    _make_pdf(output_pdf, ["PREVIOUS GOOD PDF"])
    old_pdf_bytes = output_pdf.read_bytes()

    layout_dir = reader_layout_dir(output_pdf)
    layout_dir.mkdir(parents=True, exist_ok=True)
    manifest_file = layout_dir / READER_LAYOUT_MANIFEST
    manifest_file.write_text(json.dumps({"schema": "reader_layout_v1", "tag": "previous"}), encoding="utf-8")

    plan = SimpleNamespace(
        render_inputs=SimpleNamespace(source_pdf_path=source_pdf, translations_dir=translations_dir),
        selected_pages={
            0: [
                {
                    "item_id": "p001-b001",
                    "page_idx": 0,
                    "block_kind": "text",
                    "bbox": [20, 20, 200, 60],
                    "source_text": "Hello",
                    "translated_text": "你好",
                }
            ]
        },
        effective_render_mode="typst",
    )

    class _FakeTocPlan:
        pages = {0: SimpleNamespace(entries=[])}

        def diagnostics(self):
            return {"mode": "replace", "pages": [0]}

        def without_replaced_items(self, pages):
            return pages

    monkeypatch.setattr(render_executor, "resolve_toc_mode", lambda: "replace")
    monkeypatch.setattr(render_executor, "plan_in_place_replacements", lambda *_a, **_kw: _FakeTocPlan())
    monkeypatch.setattr(
        render_executor,
        "build_render_source_pdf",
        lambda **kwargs: RenderSourcePdf(
            path=source_pdf,
            temp_paths=[],
            image_compressed=False,
            bbox_text_stripped_page_indices=frozenset(),
            bbox_text_strip_skipped_page_indices=frozenset(),
            source_text_precleaned_page_indices=frozenset(),
        ),
    )

    def _fake_typst_render(*, mode, source_pdf_path, translated_pages, context, extract_selected_pages):
        _make_pdf(context.output_pdf_path, ["NEW TYPST PDF"])
        return 1, {"mode": "typst"}

    monkeypatch.setattr(render_executor, "_dispatch_render_mode", _fake_typst_render)

    # Case 1: apply_toc_replace fails -> BOTH output_pdf and reader-layout/ MUST roll back atomically!
    monkeypatch.setattr(render_executor, "apply_toc_replace", lambda **_kw: (_ for _ in ()).throw(ValueError("toc failed")))
    with pytest.raises(RuntimeError, match="In-place replacement failed"):
        render_executor.execute_render_plan(
            render_plan=plan,
            output_pdf_path=output_pdf,
            start_page=0,
            end_page=0,
            render_engine="typst",
        )
    assert output_pdf.read_bytes() == old_pdf_bytes
    assert manifest_file.is_file()
    assert json.loads(manifest_file.read_text(encoding="utf-8"))["tag"] == "previous"

    # Case 2: apply_toc_replace succeeds -> old reader-layout/ is STILL present during apply_toc_replace,
    # and cleared ONLY after post-processing commits!
    layout_existed_during_toc = {"value": False}

    def _succeed_toc(**_kw):
        layout_existed_during_toc["value"] = manifest_file.is_file()
        return {"checks": {}, "page_replacements": {}}

    monkeypatch.setattr(render_executor, "apply_toc_replace", _succeed_toc)
    monkeypatch.setattr(render_executor, "relocate_translated_links", lambda *_a, **_kw: {"moved": 0})

    render_executor.execute_render_plan(
        render_plan=plan,
        output_pdf_path=output_pdf,
        start_page=0,
        end_page=0,
        render_engine="typst",
    )
    assert layout_existed_during_toc["value"] is True
    assert not layout_dir.exists()
    with fitz.open(output_pdf) as doc:
        assert "NEW TYPST PDF" in doc[0].get_text("text")
