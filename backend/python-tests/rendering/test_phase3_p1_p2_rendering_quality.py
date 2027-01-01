from __future__ import annotations

import ast
import inspect
from pathlib import Path
from unittest import mock

import fitz
import pikepdf
import pytest

from foundation.config import layout as layout_config
from runtime.pipeline.render_inputs import RenderInputs
from runtime.pipeline.render_plan import build_render_plan
from runtime.pipeline import render_stage
from services.rendering.layout.chinese_body_fit import (
    ChineseBodyFitConfig,
    estimate_chinese_body_lines,
    tokenize_chinese_body_text,
)
from services.rendering.layout.inline_content.core.inline_math import (
    collapse_doubled_command_backslashes,
    sanitize_direct_typst_inline_math,
)
from services.rendering.layout.inline_content.fallback.latex_normalizer import (
    normalize_formula_for_latex_math,
)
from services.rendering.layout.leading_fit import estimate_leading_em
from services.rendering.layout.model.block_view import layout_block_to_render_block
from services.rendering.layout.model.models import RenderBlock, RenderLayoutBlock, RenderPageSpec, RenderTocEntry
from services.rendering.layout.payload.collision import mark_adjacent_collision_risk
from services.rendering.output.typst import book_support, overlay_book, overlay_ops, page_compile, sanitize
from services.rendering.output.typst.block_renderer import build_typst_block
from services.rendering.output.typst.color_adapt import apply_adaptive_overlay_colors
from services.rendering.output.typst.emitter import build_typst_source_from_page_specs
from services.rendering.output.typst.sanitize_steps import (
    find_bad_item_indices,
    latex_to_unicode_plain_text,
    replace_item_math_tokens_with_plain_text,
)
from services.rendering.output.typst.shared import (
    resolve_typst_asset_relpath,
    typst_font_family_expr,
)
from services.rendering.output.typst.source_pages import (
    append_background_page_source,
    typst_book_prelude,
)
from services.rendering.source.background.fill import _dominant_nonwhite_fill_from_pixels
from services.rendering.source.background.stage import build_clean_background_pdf
from services.rendering.source_cleanup.pdf import document as cleanup_document
from services.rendering.source_cleanup.pdf.hit_test import RectIndex
from services.rendering.source_cleanup.pdf.path_removal import decide_path_paint_rewrite
from services.rendering.source_cleanup.pdf.stream_engine import strip_bbox_text_from_stream
from services.rendering.source_cleanup.pdf.text_ops import (
    FontMetricsInfo,
    TextState,
    estimated_user_text_geometry,
    text_operand_metrics,
)
from services.rendering.source_cleanup.pdf.text_removal import decide_text_show_rewrite
from services.rendering.source_cleanup.planning.drawing_classifier import rect_is_text_like_fill_path
from services.rendering.source_cleanup.planning.formula_classifier import first_formula_cleanup_class
from services.rendering.source_cleanup.planning.planner import _plan_form_xobject_page
from services.rendering.source_cleanup.types import BBOX_TEXT_STRIP_PAGE_SKIP_VISUAL_BACKGROUND
from services.rendering.workflow import engine_dispatch, modes
from services.rendering.workflow.context import RenderExecutionContext


# ---- P1-R0: preserve_line_breaks multiline markdown rendering + prefix escape ----


def test_p1_r0_preserve_line_breaks_multiline_uses_cmarker_fit_and_escapes_prefixes() -> None:
    block = RenderBlock(
        block_id="list1",
        bbox=[10, 20, 210, 120],
        cover_bbox=[10, 20, 210, 120],
        inner_bbox=[10, 20, 210, 120],
        markdown_text="- 第一项 $x + y$\n1. 第二项 $\\alpha$\n# 标题样式行",
        plain_text="",
        render_kind="markdown",
        font_size_pt=10.0,
        leading_em=0.5,
        preserve_line_breaks=True,
    )
    source = build_typst_block("list1", block)
    assert "pdftr_fit_preserved_lines(" in source
    assert r"\\- 第一项" in source
    assert r"1\\. 第二项" in source
    assert r"\\# 标题样式行" in source


# ---- P1-R1 & P2-R5: Unicode math fallback (no "x") + binary search bad items ----


def test_p1_r1_unicode_math_fallback_avoids_x_placeholder() -> None:
    degraded = latex_to_unicode_plain_text(r"\alpha + \beta \leq \frac{1}{2}\sqrt{x + 1} \times \infty")
    assert "α" in degraded
    assert "β" in degraded
    assert "≤" in degraded
    assert "√" in degraded
    assert "×" in degraded
    assert "∞" in degraded
    assert "xxx" not in degraded

    item = {"item_id": "p1-b1", "protected_translated_text": r"能量 $\alpha + \beta \leq \gamma$ 成立"}
    patched = replace_item_math_tokens_with_plain_text(item)
    assert "α" in patched["protected_translated_text"]
    assert "β" in patched["protected_translated_text"]
    assert "≤" in patched["protected_translated_text"]
    assert "γ" in patched["protected_translated_text"]


def test_p2_r5_find_bad_item_indices_uses_binary_search() -> None:
    items = [{"item_id": f"item-{idx}"} for idx in range(16)]
    bad_ids = {"item-3", "item-11"}
    compile_calls = 0

    def _fake_compile(_w, _h, subset, **_kwargs):
        nonlocal compile_calls
        compile_calls += 1
        if any(entry["item_id"] in bad_ids for entry in subset):
            raise RuntimeError("typst error")
        return Path("ok.pdf")

    details: list[dict] = []
    with mock.patch("services.rendering.output.typst.sanitize_steps.compile_typst_overlay_pdf", side_effect=_fake_compile):
        found = find_bad_item_indices(595.0, 842.0, items, stem="page-001", failure_details=details)

    assert found == [3, 11]
    assert [d["item_index"] for d in details] == [3, 11]
    assert compile_calls < len(items)


# ---- P1-R2 & P2-R3: POSIX paths, cross-drive staging, font fallback chain ----


def test_p1_r2_and_p2_r3_posix_paths_cross_drive_staging_and_font_array(tmp_path: Path) -> None:
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    bg_pdf = tmp_path / "dir_with_sub" / "bg.pdf"
    bg_pdf.parent.mkdir()
    doc = fitz.open()
    doc.new_page(width=200, height=300)
    doc.save(bg_pdf)
    doc.close()

    with mock.patch("services.rendering.output.typst.shared.os.path.relpath", side_effect=[ValueError("different drives"), "_staged_assets/staged.pdf"]):
        rel = resolve_typst_asset_relpath(bg_pdf, work_dir)
    assert "\\" not in rel
    assert rel.startswith("_staged_assets/")
    staged_files = list((work_dir / "_staged_assets").glob("*_bg.pdf"))
    assert len(staged_files) == 1

    lines: list[str] = []
    append_background_page_source(
        lines,
        page_index=0,
        page_count=1,
        source_page_idx=0,
        source_rel=r"..\sub\bg.pdf",
        page_width=200,
        page_height=300,
        translated_items=[],
        block_builder=lambda _bid, _b: "",
    )
    joined = "\n".join(lines)
    assert 'image("../sub/bg.pdf"' in joined

    font_expr = typst_font_family_expr('Custom "Serif" SC')
    assert font_expr.startswith("(") and font_expr.endswith(")")
    assert r'Custom \"Serif\" SC' in font_expr
    assert '"Source Han Serif SC"' in font_expr
    assert '"New Computer Modern Math"' in font_expr
    prelude = "\n".join(typst_book_prelude("Source Han Serif SC"))
    assert "#set text(font: (" in prelude


# ---- P1-R3 & P2-R5: fallback cover fill preserved, typst_fill visual cover, cleanup tmp ----


def test_p1_r3_emitter_preserves_fallback_cover_fill_on_precleaned_page(tmp_path: Path) -> None:
    bg_pdf = tmp_path / "bg.pdf"
    doc = fitz.open()
    doc.new_page(width=200, height=300)
    doc.save(bg_pdf)
    doc.close()

    spec = RenderPageSpec(
        page_index=0,
        page_width_pt=200.0,
        page_height_pt=300.0,
        background_pdf_path=bg_pdf,
        blocks=[
            RenderLayoutBlock(
                block_id="regular",
                page_index=0,
                background_rect=[10, 10, 100, 30],
                content_rect=[10, 10, 100, 30],
                content_kind="markdown",
                content_text="常规块",
                plain_text="常规块",
                math_map=[],
                font_size_pt=10.0,
                leading_em=0.5,
                use_cover_fill=True,
                cover_fill=(0.9, 0.9, 0.9),
                skip_reason="",
            ),
            RenderLayoutBlock(
                block_id="fallback",
                page_index=0,
                background_rect=[10, 50, 100, 70],
                content_rect=[10, 50, 100, 70],
                content_kind="markdown",
                content_text="兜底块",
                plain_text="兜底块",
                math_map=[],
                font_size_pt=10.0,
                leading_em=0.5,
                use_cover_fill=True,
                cover_fill=(0.95, 0.9, 0.8),
                skip_reason="typst_item_cover_fallback",
            ),
        ],
    )
    source = build_typst_source_from_page_specs(
        background_pdf_path=bg_pdf,
        page_specs=[spec],
        work_dir=tmp_path,
        precleaned_background_page_indices=frozenset({0}),
    )
    assert "rp0_regular_0_fill" not in source
    assert "rp0_fallback_1_fill" in source


def test_p1_r3_and_p2_r5_typst_fill_uses_visual_cover_and_cleans_working_pdf(tmp_path: Path) -> None:
    source_pdf = tmp_path / "src.pdf"
    out_pdf = tmp_path / "out.pdf"
    doc = fitz.open()
    page = doc.new_page(width=200, height=200)
    page.insert_text((30, 60), "Hello Source Text", fontsize=12)
    doc.save(source_pdf)
    doc.close()

    seen_strategies: list[str | None] = []
    with mock.patch(
        "services.rendering.source.background.stage.redact_source_text_areas",
        side_effect=lambda _p, _items, **kw: seen_strategies.append(kw.get("strategy")) or {},
    ):
        build_clean_background_pdf(
            source_pdf_path=source_pdf,
            translated_pages={0: [{"item_id": "p1-b1", "bbox": [20, 40, 160, 80], "translated_text": "译文"}]},
            output_pdf_path=out_pdf,
            source_cleanup_strategy="typst_fill",
        )
    assert seen_strategies == ["visual_cover"]
    assert not out_pdf.with_suffix(".background-source.pdf").exists()

    ctx = RenderExecutionContext(
        output_pdf_path=out_pdf,
        start_page=0,
        end_page=0,
        source_cleanup_strategy="typst_fill",
        source_image_compressed=True,
    )
    captured: dict[str, object] = {}

    def _fake_bg(**kwargs):
        captured.update(kwargs)
        return {}

    with mock.patch("services.rendering.workflow.modes.build_book_typst_background_pdf", side_effect=_fake_bg):
        modes.run_background_typst_render(
            source_pdf_path=source_pdf,
            translated_pages={0: []},
            context=ctx,
            visual_only_background=False,
        )
    assert captured["redaction_strategy"] == "visual_cover"


# ---- P1-R4: include_cover_rect & temp_root propagation ----


def test_p1_r4_overlay_fallback_and_sanitize_propagate_include_cover_rect_and_temp_root(tmp_path: Path) -> None:
    sig_book = inspect.signature(overlay_book.overlay_pages_via_page_fallback)
    sig_san_book = inspect.signature(overlay_book.sanitize_overlay_page_specs)
    sig_page = inspect.signature(page_compile.compile_overlay_page_specs)
    sig_san = inspect.signature(sanitize.sanitize_page_specs_for_typst_book_overlay)
    assert "include_cover_rect" in sig_book.parameters
    assert "include_cover_rect" in sig_san_book.parameters
    assert "include_cover_rect" in sig_page.parameters
    assert "include_cover_rect" in sig_san.parameters

    seen_sanitize_kwargs: dict[str, object] = {}
    seen_fallback_kwargs: dict[str, object] = {}
    doc = fitz.open()
    doc.new_page(width=200, height=300)
    try:
        with mock.patch(
            "services.rendering.output.typst.overlay_ops.compile_book_overlay_pdf",
            side_effect=RuntimeError("boom"),
        ), mock.patch(
            "services.rendering.output.typst.overlay_ops.sanitize_overlay_page_specs",
            side_effect=lambda specs, **kw: (
                seen_sanitize_kwargs.update(kw),
                ([(w, h, items) for _, w, h, items, _ in specs], {0: specs[0][3]}, specs),
            )[1],
        ), mock.patch(
            "services.rendering.output.typst.overlay_ops.overlay_pages_via_page_fallback",
            side_effect=lambda *a, **kw: (seen_fallback_kwargs.update(kw), {"pages": []})[1],
        ):
            overlay_ops.overlay_translated_pages_on_doc(
                doc,
                {0: [{"item_id": "p1-b1", "bbox": [10, 10, 100, 40], "translated_text": "译文"}]},
                stem="test",
                temp_root=tmp_path / "job-temp",
                no_cache=True,
            )
    finally:
        doc.close()

    assert seen_sanitize_kwargs["include_cover_rect"] is True
    assert seen_sanitize_kwargs["temp_root"] == tmp_path / "job-temp"
    assert seen_fallback_kwargs["include_cover_rect"] is True


# ---- P1-R5: CTM scaling/rotation, CID conservative metrics, continuation bounds, q_depth==0 ----


def test_p1_r5_scaled_and_rotated_text_geometry_and_cid_safety() -> None:
    # 0.1 CTM with 100 Tf -> real 10pt height, NOT 100pt
    state = TextState(font_size=100.0)
    _pt, rect = estimated_user_text_geometry(
        (0.1, 0, 0, 0.1, 0, 0),
        (1, 0, 0, 1, 200, 400),
        state,
        text_length=4,
    )
    assert rect[3] - rect[1] == pytest.approx(14.0, abs=0.5)
    assert rect[2] - rect[0] == pytest.approx(20.0, abs=0.5)

    # 90-degree rotated text advances vertically along +y
    rot_state = TextState(font_size=12.0)
    _pt_r, rot_rect = estimated_user_text_geometry(
        (1, 0, 0, 1, 0, 0),
        (0, 1, -1, 0, 100, 200),
        rot_state,
        text_length=6,
    )
    assert rot_rect[3] - rot_rect[1] > rot_rect[2] - rot_rect[0]

    # Uncertain CID font does NOT halve character count blindly and refuses edge-only strip
    cid_uncertain = FontMetricsInfo(is_cid=True, avg_glyph_width_em=0.5, uncertain_width=True, bytes_per_glyph=None)
    assert text_operand_metrics(["ABCD"], font_metrics=cid_uncertain)[0] == 4
    cid_state = TextState(font_size=12.0, font_metrics=cid_uncertain)
    decision = decide_text_show_rewrite(
        operands=["ABCDEF"],
        ctm=(1, 0, 0, 1, 0, 0),
        text_matrix=(1, 0, 0, 1, 10, 50),
        text_state=cid_state,
        strip_index=RectIndex.build([fitz.Rect(20, 40, 100, 70)]),
        protected_index=RectIndex.build([]),
    )
    assert decision.remove is False


def test_p1_r5_continuation_does_not_cross_columns_and_tr7_at_q_depth_zero_preserves_paths() -> None:
    pdf = pikepdf.Pdf.new()
    page = pdf.add_blank_page(page_size=(600, 800))
    stream = (
        b"7 Tr\n"
        b"BT /F1 10 Tf 1 0 0 1 50 700 Tm (Col1 long text overflowing slightly) Tj ET\n"
        b"BT /F1 10 Tf 1 0 0 1 320 700 Tm (Col2 kept text) Tj ET\n"
        b"0 0 0 rg 100 500 200 100 re f\n"
    )
    page.obj[pikepdf.Name("/Contents")] = pdf.make_stream(stream)
    rewritten, removed, _forms = strip_bbox_text_from_stream(
        page,
        [fitz.Rect(45, 690, 200, 715)],
        pdf=pdf,
    )
    assert removed >= 1
    assert rewritten is not None
    # Column 2 text and top-level rectangle path (since q_depth==0) must BOTH survive!
    assert b"Col2 kept text" in rewritten
    assert b"100 500 200 100 re" in rewritten


# ---- P1-R6 & P2-R1: path_removal, drawing_classifier, formula_classifier, form xobject ----


def test_p1_r6_protects_thin_table_rules_partial_overlap_and_core_math_with_text() -> None:
    # Thin horizontal rule & fraction bar excluded
    assert rect_is_text_like_fill_path(fitz.Rect(10, 100, 310, 100.8)) is False
    assert rect_is_text_like_fill_path(fitz.Rect(10, 100, 80, 104)) is False  # w/h = 17.5 > 8
    # Thin vertical rule excluded
    assert rect_is_text_like_fill_path(fitz.Rect(100, 10, 100.8, 30)) is False
    # Normal glyph-like fill path accepted
    assert rect_is_text_like_fill_path(fitz.Rect(10, 10, 18, 20)) is True

    # Requires >= 60% area overlap inside strip rect
    strip_index = RectIndex.build([fitz.Rect(0, 0, 15, 25)])
    protected_index = RectIndex.build([])
    # Path [10..20, 10..20] has 50% inside [0..15] -> must NOT remove
    assert decide_path_paint_rewrite(
        op="f",
        path_rect=(10.0, 10.0, 20.0, 20.0),
        strip_index=strip_index,
        protected_index=protected_index,
    ).remove is False
    # Path [10..18, 10..20] has 62.5% inside [0..15] -> remove
    assert decide_path_paint_rewrite(
        op="f",
        path_rect=(10.0, 10.0, 18.0, 20.0),
        strip_index=strip_index,
        protected_index=protected_index,
    ).remove is True

    # Formula with core math + \text{...} English words stays protected
    for expr in (
        r"\text{total error} = \sum_{i=1}^n (y_i - \hat{y}_i)^2",
        r"\min_x f(x) \quad \text{subject to} \quad g(x) \leq 0",
    ):
        cls = first_formula_cleanup_class({"block_type": "formula", "source_text": expr})
        assert cls is not None and cls.name == "math_formula" and cls.protects_source is True


def test_p2_r1_form_xobject_planner_detects_background_image_and_unsafe_vectors(tmp_path: Path) -> None:
    from PIL import Image

    img_path = tmp_path / "bg.png"
    Image.new("RGB", (200, 300), (240, 235, 225)).save(img_path)
    doc = fitz.open()
    try:
        page_bg = doc.new_page(width=200, height=300)
        page_bg.insert_image(page_bg.rect, filename=str(img_path))
        plan_bg = _plan_form_xobject_page(
            page_bg,
            translated_items=[{"item_id": "p1-b1", "block_kind": "text", "bbox": [20, 20, 180, 60], "translated_text": "译文"}],
            strip_items=[{"item_id": "p1-b1", "block_kind": "text", "bbox": [20, 20, 180, 60], "translated_text": "译文"}],
        )
        assert plan_bg.skip_reason == BBOX_TEXT_STRIP_PAGE_SKIP_VISUAL_BACKGROUND

        page_vec = doc.new_page(width=200, height=300)
        shape = page_vec.new_shape()
        shape.draw_rect(fitz.Rect(20, 20, 180, 60))
        shape.finish(color=(0, 0, 0), width=1.0)
        shape.commit()
        item = {
            "item_id": "p2-b1",
            "block_kind": "text",
            "layout_role": "caption",
            "bbox": [20, 20, 180, 60],
            "translated_text": "译文",
        }
        plan_vec = _plan_form_xobject_page(page_vec, translated_items=[item], strip_items=[item])
        assert "p2-b1" in plan_vec.uncovered_unsafe_vector_item_ids
    finally:
        doc.close()


# ---- P1-R7: inline_math delimiters/tabular + latex_normalizer textbf/mbox/operator spacing ----


def test_p1_r7_inline_math_and_latex_normalizer() -> None:
    assert sanitize_direct_typst_inline_math(r"$\left\lfloor x \right\rfloor$") == "$⌊ x ⌋$"
    assert sanitize_direct_typst_inline_math(r"$\left\| v \right\|$") == "$‖ v ‖$"
    assert sanitize_direct_typst_inline_math(r"$\left\lvert a \right\rvert$") == "$| a |$"
    # Unbalanced exotic right delimiter must still stay balanced after sanitization
    exotic = sanitize_direct_typst_inline_math(r"$\left( x \right\unknown$")
    assert exotic.count(r"\left") == exotic.count(r"\right")

    tabular = r"\begin{tabular}{cc}a&b\\c&d\end{tabular}"
    assert collapse_doubled_command_backslashes(tabular) == tabular

    assert normalize_formula_for_latex_math(r"\textbf{x} + \mbox{if } a=b") == r"\mathbf{x} + \text{if } a = b"
    labeled = normalize_formula_for_latex_math(r"\label{eq:1}\mathrm{C=O} + \text{a:b} = c")
    assert r"\label{eq:1}" in labeled
    assert r"\mathrm{C=O}" in labeled
    assert r"\text{a:b}" in labeled


# ---- P1-R8: chinese_body_fit, TOC min_font_pt, title height expansion, plain fit, leading_fit, collision 1.18 ----


def test_p1_r8_layout_fitting_improvements(monkeypatch) -> None:
    # 1. chinese_body_fit: newlines, full/halfwidth punctuation, formula cap, first-line indent
    lines_nl, _ = estimate_chinese_body_lines(400.0, "第一行\n第二行\n第三行", None, 10.0)
    assert lines_nl == 3
    toks_full = tokenize_chinese_body_text("，")
    toks_half = tokenize_chinese_body_text(",")
    assert toks_full[0].units > toks_half[0].units
    assert ChineseBodyFitConfig().formula_max_width_em >= 10.0
    lines_no_indent, _ = estimate_chinese_body_lines(105.0, "一二三四五六七八九十", None, 10.0, first_line_indent_pt=0.0)
    lines_with_indent, _ = estimate_chinese_body_lines(105.0, "一二三四五六七八九十", None, 10.0, first_line_indent_pt=20.0)
    assert lines_with_indent > lines_no_indent

    # 2. TOC uses min_font_pt fit
    toc_block = RenderBlock(
        block_id="toc",
        bbox=[10, 10, 200, 30],
        cover_bbox=[10, 10, 200, 30],
        inner_bbox=[10, 10, 200, 30],
        markdown_text="",
        plain_text="",
        render_kind="markdown",
        font_size_pt=10.0,
        leading_em=0.5,
        toc_entries=[RenderTocEntry(title="非常长的目录章节标题用于测试自适应缩放", page_label="12", bbox=[10, 10, 200, 24])],
    )
    toc_src = build_typst_block("toc", toc_block)
    assert "pdftr_fit_size(" in toc_src

    # 3. Title fit keeps expanded fit_target_height_pt instead of truncating to content_fit_height
    title_block = RenderBlock(
        block_id="title1",
        bbox=[10, 20, 200, 40],
        cover_bbox=[10, 20, 200, 40],
        inner_bbox=[10, 20, 200, 40],
        markdown_text="章节标题",
        plain_text="章节标题",
        render_kind="markdown",
        font_size_pt=14.0,
        leading_em=0.4,
        fit_to_box=True,
        fit_single_line=True,
        fit_target_height_pt=26.0,
    )
    title_src = build_typst_block("title1", title_block)
    assert "fit_height: 26.0pt" in title_src

    # 4. Short plain text enforces minimum font floor
    short_plain = RenderBlock(
        block_id="p_short",
        bbox=[10, 10, 60, 24],
        cover_bbox=[10, 10, 60, 24],
        inner_bbox=[10, 10, 60, 24],
        markdown_text="",
        plain_text="短纯文本测试",
        render_kind="plain",
        font_size_pt=10.0,
        leading_em=0.5,
    )
    assert "calc.max(5.0pt," in build_typst_block("p_short", short_plain)

    # 5. leading_fit scales bounds with BODY_LEADING_FACTOR
    monkeypatch.setattr(layout_config, "BODY_LEADING_FACTOR", 1.5)
    expanded_leading = estimate_leading_em(
        {"_is_body_text_candidate": True, "bbox": [0, 0, 300, 100], "lines": []},
        page_line_pitch=16.0,
        font_size_pt=10.0,
    )
    assert expanded_leading > 0.68

    # 6. collision.py triggers shrink above 1.18x (previously 1.65x)
    current = {
        "inner_bbox": [45.0, 490.0, 384.0, 525.0],
        "translated_text": "这里乘积函数是一个新的高斯函数，中心位于某处，并包含多个较长说明。" * 3,
        "formula_map": [],
        "font_size_pt": 11.17,
        "page_body_font_size_pt": 11.17,
        "leading_em": 0.72,
        "dense_small_box": False,
        "heavy_dense_small_box": False,
        "is_body": True,
        "render_kind": "markdown",
        "prefer_typst_fit": False,
        "adjacent_collision_risk": False,
        "item": {"source_text": "body", "bbox": [45.0, 490.0, 384.0, 525.0], "lines": []},
    }
    nxt = {
        "inner_bbox": [45.0, 526.0, 384.0, 610.0],
        "translated_text": "下一段。",
        "formula_map": [],
        "font_size_pt": 11.17,
        "page_body_font_size_pt": 11.17,
        "leading_em": 0.72,
        "dense_small_box": False,
        "heavy_dense_small_box": False,
        "is_body": True,
        "render_kind": "markdown",
        "prefer_typst_fit": False,
        "adjacent_collision_risk": False,
        "item": {"source_text": "next", "bbox": [45.0, 526.0, 384.0, 610.0], "lines": []},
    }
    mark_adjacent_collision_risk([current, nxt])
    assert current["adjacent_collision_risk"] is True
    assert current["font_size_pt"] < 11.17


# ---- P1-R9: pale highlight boxes + light-bg title foreground color sampling ----


def test_p1_r9_preserves_pale_highlight_boxes_and_samples_light_bg_colored_title() -> None:
    # Light yellow, light blue, light pink must NOT be discarded as white
    for rgb_255 in ((255, 250, 205), (224, 242, 255), (255, 228, 235)):
        fill = _dominant_nonwhite_fill_from_pixels([rgb_255] * 40, page_background=(1.0, 1.0, 1.0))
        assert fill is not None
    # True near-white still returns None
    assert _dominant_nonwhite_fill_from_pixels([(252, 252, 250)] * 40, page_background=(1.0, 1.0, 1.0)) is None

    # Outlined/non-span blue title on white background is sampled as blue, not black
    doc = fitz.open()
    try:
        page = doc.new_page(width=200, height=100)
        shape = page.new_shape()
        shape.draw_rect(page.rect)
        shape.finish(color=None, fill=(1.0, 1.0, 1.0))
        shape.commit()
        # Draw small blue glyph-like strokes (no PDF text spans!)
        for x in range(25, 110, 12):
            stroke = page.new_shape()
            stroke.draw_rect(fitz.Rect(x, 28, x + 5, 44))
            stroke.finish(color=None, fill=(0.08, 0.25, 0.78))
            stroke.commit()
        items = [
            {
                "item_id": "title-1",
                "block_type": "title",
                "layout_role": "title",
                "bbox": [20.0, 20.0, 150.0, 52.0],
                "translated_text": "蓝色标题",
            }
        ]
        adapted = apply_adaptive_overlay_colors(page, items)
        r, g, b = adapted[0]["_render_text_color"]
        assert b > r + 0.35 and b > g + 0.25
    finally:
        doc.close()


# ---- P2-R2 / P2-R4 / P2-R5: font passthrough, block_view, dead code, deadline, empty dict, no func attrs ----


def test_p2_r2_r4_r5_misc_contracts(tmp_path: Path) -> None:
    # P2-R4: block_view preserves math_map and source_item_id; dead function removed
    layout_block = RenderLayoutBlock(
        block_id="item-p001-b001",
        page_index=0,
        background_rect=[0, 0, 100, 20],
        content_rect=[0, 0, 100, 20],
        content_kind="markdown",
        content_text="x",
        plain_text="x",
        math_map=[{"placeholder": "__F0__", "formula_text": "x^2"}],
        font_size_pt=10.0,
        leading_em=0.5,
        source_item_id="p001-b001",
    )
    rb = layout_block_to_render_block(layout_block)
    assert rb.math_map == [{"placeholder": "__F0__", "formula_text": "x^2"}]
    assert rb.source_item_id == "p001-b001"
    assert not hasattr(book_support, "compile_background_pdf_resilient")

    # P2-R2: engine_dispatch forwards context.typst_font_family
    src_pdf = tmp_path / "src.pdf"
    doc = fitz.open()
    doc.new_page(width=200, height=300)
    doc.save(src_pdf)
    doc.close()
    doc_json = tmp_path / "document.v1.json"
    doc_json.write_text('{"pages":[]}', encoding="utf-8")
    out_pdf = tmp_path / "out.pdf"
    ctx = RenderExecutionContext(
        output_pdf_path=out_pdf,
        start_page=0,
        end_page=0,
        render_engine="rpr_fit",
        typst_font_family="Noto Serif CJK SC",
        document_path=doc_json,
        indent_detection_pdf_path=src_pdf,
        source_image_compressed=True,
    )
    seen_font: list[str] = []
    with mock.patch("services.rendering.workflow.engine_dispatch.resolve_engine_runtime", return_value=object()), mock.patch(
        "services.rendering.workflow.engine_dispatch._obstacle_drawings", return_value={}
    ), mock.patch(
        "services.rendering.workflow.engine_dispatch.build_book_rpr_fit_pdf",
        side_effect=lambda **kw: (seen_font.append(kw["font_family"]), {"rpr_pages": 1})[1],
    ):
        engine_dispatch.dispatch_with_render_engine(
            mode="overlay",
            source_pdf_path=src_pdf,
            translated_pages={0: []},
            context=ctx,
            extract_selected_pages=False,
            typst_dispatch=lambda: (0, {}),
        )
    assert seen_font == ["Noto Serif CJK SC"]

    # P2-R5: render_plan empty dict does not crash on ValueError: max() arg is an empty sequence
    translations_dir = tmp_path / "translated"
    translations_dir.mkdir()
    with mock.patch(
        "runtime.pipeline.render_inputs.resolve_render_inputs",
        return_value=RenderInputs(source_pdf_path=src_pdf, translations_dir=translations_dir, translation_manifest_path=None),
    ):
        with pytest.raises(RuntimeError, match="No translated pages selected"):
            build_render_plan(
                source_pdf_path=src_pdf,
                output_pdf_path=out_pdf,
                translations_dir=translations_dir,
                start_page=0,
                end_page=-1,
                render_mode="overlay",
                translated_pages_map={},
            )

    # P2-R5: render_stage has no mutable function-attribute writes
    stage_tree = ast.parse(Path(render_stage.__file__).read_text(encoding="utf-8"))
    assert "last_render_diagnostics" not in Path(render_stage.__file__).read_text(encoding="utf-8")
    assert stage_tree is not None

    # P2-R5: document.py deadline skips work when already expired
    pdf_doc = pikepdf.Pdf.open(src_pdf)
    try:
        results, _elapsed, _skipped, _chunks = cleanup_document._strip_pages(
            source_pdf_path=src_pdf,
            pdf=pdf_doc,
            page_rects={0: [fitz.Rect(0, 0, 100, 100)]},
            page_protected_rects={},
            recurse_forms=False,
            skip_form_xobject_pages=False,
            deadline=0.0,
        )
    finally:
        pdf_doc.close()
    assert results == [(0, None, 0, 0)]
