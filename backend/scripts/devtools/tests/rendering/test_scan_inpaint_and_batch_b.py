from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import fitz
import pytest
from PIL import Image
from PIL import ImageDraw

REPO_SCRIPTS_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_SCRIPTS_ROOT))

from foundation.config import layout as layout_config
from services.rendering.analysis.profile.builder import build_render_page_profile
from services.rendering.analysis.profile.image_background import ImageBackgroundProfile
from services.rendering.analysis.profile.kind import classify_profile_kind
from services.rendering.analysis.profile.text_layer import TextLayerProfile
from services.rendering.analysis.profile.vector_layer import VectorLayerProfile
from services.rendering.layout.model.models import RenderBlock
from services.rendering.layout.model.models import RenderLayoutBlock
from services.rendering.layout.model.models import RenderPageSpec
from services.rendering.layout.model.models import RenderTocEntry
from services.rendering.layout.payload.collision import mark_adjacent_collision_risk
from services.rendering.layout.typography.cover_geometry import expanded_cover_bbox
from services.rendering.output.rpr_fit.renderer import _engine_text_and_lines
from services.rendering.output.rpr_fit.renderer import _prepare_rpr_fit_visual_profile
from services.rendering.output.typst.block_renderer import build_typst_block
from services.rendering.output.typst.emitter import build_typst_source_from_page_specs
from services.rendering.output.typst.fit_helpers import page_spec_fit_helpers
from services.rendering.policy.formula_guard import expanded_formula_guard
from services.rendering.source.background.fill import estimate_page_background_rgb
from services.rendering.source.background.fill import medoid_rgb_from_pixels
from services.rendering.source.background.fill import sample_local_background_fill
from services.rendering.source.background.scan_inpaint import inpaint_patch_image
from services.rendering.source.background.scan_inpaint import inpaint_scanned_page_rects
from services.rendering.source.background.stage import build_clean_background_pdf
from services.rendering.source.cleanup.visual_cover_execution import apply_visual_cover_redaction
from services.rendering.source.rects import RECT_MERGE_MAX_AREA_GROWTH_RATIO
from services.rendering.source.rects import rects_should_merge
from services.rendering.visual_profile.sampler import build_page_visual_profile


def _draw_synthetic_text_strokes(draw: ImageDraw.ImageDraw, x0: int, y0: int, x1: int, y1: int, color=(20, 20, 20)) -> None:
    """Draw short character-like strokes (vertical stems, bars, descender hairlines) inside a box."""
    mid_y = (y0 + y1) // 2
    x = x0 + 6
    while x < x1 - 10:
        # Stem + crossbar + small serif/tail
        draw.rectangle([x, y0 + 5, x + 2, y1 - 6], fill=color)
        draw.rectangle([x, mid_y, x + 6, mid_y + 2], fill=color)
        draw.line([(x + 6, y0 + 6), (x + 8, y1 - 3)], fill=color, width=1)
        x += 13


def test_tier1_inpaint_white_paper_removes_text_and_hairlines_cleanly() -> None:
    img = Image.new("RGB", (220, 90), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    inner = (16, 16, 204, 74)
    _draw_synthetic_text_strokes(draw, *inner, color=(15, 15, 15))
    # Residual hairline touching inner bottom edge
    draw.line([(40, 72), (48, 74)], fill=(35, 35, 35), width=2)

    out = inpaint_patch_image(img, inner)

    # Every pixel inside the text region should be smoothly restored close to white paper.
    min_lum = 255
    for y in range(inner[1] + 2, inner[3] - 2):
        for x in range(inner[0] + 2, inner[2] - 2):
            r, g, b = out.getpixel((x, y))
            min_lum = min(min_lum, min(r, g, b))
    assert min_lum >= 245, f"residual dark ink left behind: min_channel={min_lum}"


def test_tier1_inpaint_yellow_gradient_reconstructs_smooth_background() -> None:
    width, height = 240, 100
    base = Image.new("RGB", (width, height))
    for y in range(height):
        for x in range(width):
            # Horizontal spine shadow gradient + subtle vertical warm paper shift
            t_x = x / (width - 1)
            t_y = y / (height - 1)
            r = int(round(248 - 32 * t_x - 6 * t_y))
            g = int(round(238 - 34 * t_x - 8 * t_y))
            b = int(round(212 - 36 * t_x - 10 * t_y))
            base.putpixel((x, y), (r, g, b))

    with_text = base.copy()
    inner = (18, 18, 222, 82)
    _draw_synthetic_text_strokes(ImageDraw.Draw(with_text), *inner, color=(25, 22, 18))

    out = inpaint_patch_image(with_text, inner)

    # Compare every pixel inside inner box against the true underlying yellow gradient.
    max_err = 0
    total_err = 0
    count = 0
    for y in range(inner[1], inner[3]):
        for x in range(inner[0], inner[2]):
            or_, og, ob = out.getpixel((x, y))
            br, bg, bb = base.getpixel((x, y))
            err = max(abs(or_ - br), abs(og - bg), abs(ob - bb))
            max_err = max(max_err, err)
            total_err += err
            count += 1
    mean_err = total_err / max(1, count)
    assert mean_err < 3.5, f"gradient mismatch too high: mean_err={mean_err:.2f}"
    assert max_err <= 12, f"hard patch or step artifact detected: max_err={max_err}"

    # Verify gradient direction is preserved (left clearly brighter than right).
    left_r = out.getpixel((30, 50))[0]
    right_r = out.getpixel((210, 50))[0]
    assert left_r - right_r >= 18


def test_tier1_inpaint_gray_paper_preserves_horizontal_and_vertical_table_lines() -> None:
    width, height = 240, 110
    bg_rgb = (224, 226, 228)
    line_rgb = (30, 30, 30)
    img = Image.new("RGB", (width, height), bg_rgb)
    draw = ImageDraw.Draw(img)

    # Horizontal table rules at y=16 and y=92 (spanning full width)
    draw.rectangle([4, 15, width - 5, 17], fill=line_rgb)
    draw.rectangle([4, 91, width - 5, 93], fill=line_rgb)
    # Vertical table column divider at x=120 (spanning full height)
    draw.rectangle([119, 4, 121, height - 5], fill=line_rgb)

    # Text inside left and right cells
    inner = (12, 14, width - 12, height - 14)
    _draw_synthetic_text_strokes(draw, 18, 28, 110, 80, color=(20, 20, 20))
    _draw_synthetic_text_strokes(draw, 130, 28, 220, 80, color=(20, 20, 20))

    out = inpaint_patch_image(img, inner)

    # 1. Horizontal table rules must remain dark/intact across the patch.
    h_top_preserved = sum(1 for x in range(20, width - 20) if out.getpixel((x, 16))[0] < 70)
    h_bot_preserved = sum(1 for x in range(20, width - 20) if out.getpixel((x, 92))[0] < 70)
    assert h_top_preserved / (width - 40) >= 0.95
    assert h_bot_preserved / (width - 40) >= 0.95

    # 2. Vertical table divider must remain dark/intact.
    v_mid_preserved = sum(1 for y in range(22, height - 22) if out.getpixel((120, y))[0] < 70)
    assert v_mid_preserved / (height - 44) >= 0.95

    # 3. Text areas in both cells must be cleanly restored to gray background (no dark ink, no color patch).
    for cell_x0, cell_x1 in ((22, 108), (134, 218)):
        for y in range(30, 78):
            for x in range(cell_x0, cell_x1):
                r, g, b = out.getpixel((x, y))
                assert max(abs(r - bg_rgb[0]), abs(g - bg_rgb[1]), abs(b - bg_rgb[2])) <= 12


def test_tier1_inpaint_preserves_adjacent_figure_frame_and_removes_edge_text() -> None:
    width, height = 220, 100
    bg_rgb = (242, 238, 228)
    img = Image.new("RGB", (width, height), bg_rgb)
    draw = ImageDraw.Draw(img)

    # Outer box border right along the cover boundary
    draw.rectangle([10, 10, 209, 89], outline=(25, 25, 25), width=2)
    inner = (12, 12, 207, 87)
    _draw_synthetic_text_strokes(draw, 20, 22, 198, 76, color=(20, 20, 20))

    out = inpaint_patch_image(img, inner)

    # Frame border remains intact on all four sides
    assert out.getpixel((110, 10))[0] < 60
    assert out.getpixel((110, 88))[0] < 60
    assert out.getpixel((10, 50))[0] < 60
    assert out.getpixel((208, 50))[0] < 60

    # Text interior is smoothly erased to warm paper color
    for y in range(24, 74):
        for x in range(22, 196):
            r, g, b = out.getpixel((x, y))
            assert max(abs(r - bg_rgb[0]), abs(g - bg_rgb[1]), abs(b - bg_rgb[2])) <= 12


def test_tier1_inpaint_wired_into_visual_cover_and_background_stage_for_scanned_pdf(tmp_path: Path) -> None:
    # Build a synthetic scanned PDF with a yellowed gradient background, a horizontal table rule, and dark text.
    img_w, img_h = 400, 300
    scan_img = Image.new("RGB", (img_w, img_h))
    for y in range(img_h):
        for x in range(img_w):
            r = int(246 - 24 * (x / (img_w - 1)))
            g = int(236 - 24 * (x / (img_w - 1)))
            b = int(210 - 24 * (x / (img_w - 1)))
            scan_img.putpixel((x, y), (r, g, b))
    draw = ImageDraw.Draw(scan_img)
    # Horizontal table line across the page at y=90px (45pt)
    draw.rectangle([20, 89, 380, 91], fill=(20, 20, 20))
    # Dark text strokes in [40..360, 110..170]px = [20..180, 55..85]pt
    _draw_synthetic_text_strokes(draw, 44, 114, 356, 166, color=(15, 15, 15))
    scan_path = tmp_path / "scan.png"
    scan_img.save(scan_path)

    source_pdf = tmp_path / "source.pdf"
    cleaned_pdf = tmp_path / "cleaned.pdf"
    doc = fitz.open()
    page = doc.new_page(width=200, height=150)
    page.insert_image(page.rect, filename=str(scan_path))
    doc.save(source_pdf)
    doc.close()

    # Direct visual cover execution triggers Tier 1 scan inpainting.
    doc = fitz.open(source_pdf)
    try:
        diagnostics = apply_visual_cover_redaction(
            doc[0],
            [(fitz.Rect(20, 44, 180, 86), {"item_id": "p001-b001"}, "译文")],
        )
        assert diagnostics["scan_inpaint_rects"] == 1
        pix = doc[0].get_pixmap(matrix=fitz.Matrix(2, 2), colorspace=fitz.csRGB, alpha=False)
        rendered = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        # Table line at y=90px preserved
        assert rendered.getpixel((200, 90))[0] < 80
        # Text area at y=140px erased cleanly to local warm gradient
        r_left = rendered.getpixel((60, 140))[0]
        r_right = rendered.getpixel((340, 140))[0]
        assert r_left > 225 and r_right > 205
        assert r_left - r_right >= 10
    finally:
        doc.close()

    # Full build_clean_background_pdf succeeds end-to-end on scanned page.
    out_path = build_clean_background_pdf(
        source_pdf_path=source_pdf,
        translated_pages={
            0: [
                {
                    "item_id": "p001-b001",
                    "bbox": [20.0, 55.0, 180.0, 85.0],
                    "translated_text": "译文",
                    "protected_translated_text": "译文",
                }
            ]
        },
        output_pdf_path=cleaned_pdf,
        redaction_strategy="visual_cover",
    )
    assert out_path.exists()


def test_tiled_scan_page_profile_and_mixed_complex_kind(tmp_path: Path) -> None:
    strip_img = tmp_path / "strip.png"
    Image.new("RGB", (400, 40), (245, 240, 230)).save(strip_img)

    doc = fitz.open()
    page = doc.new_page(width=200, height=300)
    # 10 full-width strips covering 250/300 = 83% of the page (no single image >= 75%)
    for i in range(10):
        page.insert_image(fitz.Rect(0, i * 25, 200, (i + 1) * 25), filename=str(strip_img))
    try:
        profile = build_render_page_profile(page, ocr_items=[{"bbox": [10, 10, 190, 50]}])
        assert profile.image_background.has_large_background is True
        assert profile.image_background.coverage_ratio >= 0.65
        assert profile.kind == "scan_image"
    finally:
        doc.close()

    # mixed_complex is reachable for large background + vector_heavy without hidden text
    mixed_kind = classify_profile_kind(
        text_layer=TextLayerProfile(
            visible_traces=4,
            hidden_traces=0,
            has_visible_text=True,
            has_hidden_text=False,
            editable=True,
        ),
        image_background=ImageBackgroundProfile(
            has_large_background=True,
            coverage_ratio=0.95,
            xref=1,
            bbox=(0.0, 0.0, 200.0, 300.0),
        ),
        vector_layer=VectorLayerProfile(drawing_count=500, vector_heavy=True, cover_only_preferred=False),
    )
    assert mixed_kind == "mixed_complex"


def test_typst_block_renderer_preserves_expanded_cover_bbox_and_covers_toc_and_skips_precleaned_double_fill(
    tmp_path: Path,
) -> None:
    # 1. cover_bbox is NOT clipped back down to inner_bbox
    block = RenderBlock(
        block_id="b1",
        bbox=[20.0, 30.0, 120.0, 60.0],
        cover_bbox=[18.0, 28.0, 122.0, 62.0],
        inner_bbox=[20.0, 30.0, 120.0, 60.0],
        markdown_text="正文",
        plain_text="正文",
        render_kind="markdown",
        font_size_pt=10.0,
        leading_em=0.5,
        use_cover_fill=True,
        cover_fill=(0.95, 0.92, 0.85),
    )
    typst = build_typst_block("b1", block, include_fill=True)
    assert "width: 104.000pt, height: 34.000pt" in typst
    assert "dx: 18.0pt, dy: 28.0pt" in typst

    # 2. TOC entries receive a cover rect when include_fill/use_cover_fill is active
    toc_block = RenderBlock(
        block_id="toc1",
        bbox=[15.0, 20.0, 185.0, 60.0],
        cover_bbox=[13.0, 18.0, 187.0, 62.0],
        inner_bbox=[15.0, 20.0, 185.0, 60.0],
        markdown_text="",
        plain_text="",
        render_kind="markdown",
        font_size_pt=10.0,
        leading_em=0.5,
        use_cover_fill=True,
        toc_entries=[RenderTocEntry(title="引言", page_label="1", bbox=[15.0, 20.0, 185.0, 35.0])],
    )
    toc_typst = build_typst_block("toc1", toc_block, include_fill=True)
    assert "toc1_toc_cover" in toc_typst
    assert "width: 174.000pt, height: 44.000pt" in toc_typst

    # 3. Emitter suppresses duplicate cover fill on precleaned background pages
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
                block_id="b1",
                page_index=0,
                background_rect=[18.0, 28.0, 122.0, 62.0],
                content_rect=[20.0, 30.0, 120.0, 60.0],
                content_kind="markdown",
                content_text="正文",
                plain_text="正文",
                math_map=[],
                font_size_pt=10.0,
                leading_em=0.5,
                use_cover_fill=True,
                cover_fill=(0.95, 0.92, 0.85),
            )
        ],
    )
    source_precleaned = build_typst_source_from_page_specs(
        background_pdf_path=bg_pdf,
        page_specs=[spec],
        work_dir=tmp_path,
        precleaned_background_page_indices=frozenset({0}),
    )
    assert "_fill = rect(" not in source_precleaned
    assert "fill: rgb(242, 234, 216)" not in source_precleaned


def test_fill_sampling_medoid_page_anchor_and_no_yellow_paper_hijack() -> None:
    # 1. Medoid returns an actual observed pixel, never a synthetic false hue from channel-wise medians
    pixels = [(240, 200, 180), (200, 240, 180), (200, 200, 240)]
    medoid = medoid_rgb_from_pixels(pixels)
    assert medoid is not None
    medoid_255 = tuple(int(round(c * 255)) for c in medoid)
    assert medoid_255 in pixels

    # 2. Page background anchor detects yellowed paper instead of hardcoding (1, 1, 1)
    yellow = (242 / 255.0, 234 / 255.0, 212 / 255.0)
    doc = fitz.open()
    try:
        page = doc.new_page(width=200, height=200)
        shape = page.new_shape()
        shape.draw_rect(page.rect)
        shape.finish(color=None, fill=yellow)
        shape.commit()
        page.insert_text((30, 80), "Body text on yellowed scanned paper", fontsize=10, color=(0, 0, 0))

        anchor = estimate_page_background_rgb(page)
        assert all(abs(a - y) < 0.03 for a, y in zip(anchor, yellow))

        vp = build_page_visual_profile(
            page,
            0,
            [{"item_id": "p001-b001", "bbox": [25.0, 68.0, 175.0, 90.0], "translated_text": "译文"}],
        )
        assert all(abs(a - y) < 0.03 for a, y in zip(vp.background_rgb, yellow))

        sampled = sample_local_background_fill(page, fitz.Rect(25, 68, 175, 90))
        assert all(abs(a - y) < 0.03 for a, y in zip(sampled, yellow))
    finally:
        doc.close()


def test_formula_guard_uses_text_rects_to_avoid_excavating_adjacent_body_text() -> None:
    formula = fitz.Rect(80, 100, 220, 130)
    text_above = fitz.Rect(40, 60, 260, 96)  # only 4pt above formula
    text_below = fitz.Rect(40, 135, 260, 170)  # only 5pt below formula

    guard = expanded_formula_guard(formula, [text_above, text_below])

    assert guard.y0 == pytest.approx(96.0)
    assert guard.y1 == pytest.approx(135.0)
    assert guard.y0 <= formula.y0 and guard.y1 >= formula.y1


def test_cover_bbox_obstacle_clamping_and_tightened_rect_merge_ratio() -> None:
    assert RECT_MERGE_MAX_AREA_GROWTH_RATIO == pytest.approx(1.35)
    # Two separated blocks whose union would bloat >1.35x must not merge
    left = fitz.Rect(10, 10, 40, 20)
    right = fitz.Rect(42, 15, 72, 25)
    assert rects_should_merge(left, right) is False

    # Cover bbox expansion stops before adjacent formula/table line obstacle
    item = {"block_kind": "text", "layout_role": "paragraph", "bbox": [20.0, 40.0, 220.0, 80.0]}
    obstacle_below = [20.0, 81.0, 220.0, 110.0]
    clamped = expanded_cover_bbox(item, [20.0, 40.0, 220.0, 80.0], obstacle_rects=[obstacle_below])
    assert clamped[3] <= 80.5
    assert clamped[1] < 40.0


def test_page_spec_fit_helpers_has_emergency_shrink_and_leading_rebound() -> None:
    helpers_text = "\n".join(page_spec_fit_helpers())
    assert "pdftr_fit_leading" in helpers_text
    assert "4.2pt" in helpers_text
    assert "emergency_min_size" in helpers_text


def test_two_column_interleaved_collision_and_obstacle_boundary() -> None:
    def make_payload(item_id: str, bbox: list[float], text: str) -> dict:
        return {
            "inner_bbox": bbox,
            "translated_text": text,
            "formula_map": [],
            "font_size_pt": 11.0,
            "leading_em": 0.60,
            "page_body_font_size_pt": 10.0,
            "dense_small_box": False,
            "heavy_dense_small_box": False,
            "is_body": False,
            "item": {"item_id": item_id, "bbox": bbox, "source_text": "source"},
        }

    long_text = "这是一段很长的双栏测试文本用于触发同栏上下段碰撞检测并缩小字号避免压住下一段。" * 3
    l1 = make_payload("L1", [20.0, 40.0, 140.0, 70.0], long_text)
    r1 = make_payload("R1", [160.0, 42.0, 280.0, 72.0], long_text)
    l2 = make_payload("L2", [20.0, 71.0, 140.0, 100.0], "左栏下段")
    r2 = make_payload("R2", [160.0, 73.0, 280.0, 102.0], "右栏下段")

    # Sorted by (y0, x0) interleaves L1, R1, L2, R2
    mark_adjacent_collision_risk([l1, r1, l2, r2])
    assert l1.get("adjacent_collision_risk") is True
    assert r1.get("adjacent_collision_risk") is True

    # Non-translated display formula below a block also triggers vertical collision bound
    above_formula = make_payload("P1", [20.0, 120.0, 240.0, 150.0], long_text)
    mark_adjacent_collision_risk([above_formula], obstacle_bboxes=[[60.0, 151.0, 200.0, 185.0]])
    assert above_formula.get("adjacent_collision_risk") is True


def test_rpr_fit_preserves_full_latex_and_builds_clamped_anchored_visual_profile(tmp_path: Path) -> None:
    item = {
        "item_id": "p001-b001",
        "math_mode": "direct_typst",
        "translated_text": r"参考 [@smith2024]，设 $\mathscr{L} = \left(\varphi \otimes \hbar \frac{\partial}{\partial t}\right)$。",
        "source_text": "See [@smith2024].",
    }
    engine_text, _preserve = _engine_text_and_lines(item)
    assert r"\mathscr{L}" in engine_text
    assert r"\varphi" in engine_text
    assert r"\hbar" in engine_text
    assert r"\partial" in engine_text
    assert r"\otimes" in engine_text
    assert r"\left(" in engine_text and r"\right)" in engine_text
    assert r"[\@" not in engine_text

    # Visual profile enrichment supplies page paper anchor + obstacle-clamped cover boxes
    yellow = (240 / 255.0, 232 / 255.0, 210 / 255.0)
    pdf_path = tmp_path / "scan.pdf"
    doc = fitz.open()
    page = doc.new_page(width=240, height=200)
    shape = page.new_shape()
    shape.draw_rect(page.rect)
    shape.finish(color=None, fill=yellow)
    shape.commit()
    doc.save(pdf_path)
    doc.close()

    doc_path = tmp_path / "document.v1.json"
    doc_path.write_text(
        json.dumps(
            {
                "pages": [
                    {
                        "page_index": 0,
                        "blocks": [
                            {"block_id": "p001-b001", "type": "text", "bbox": [20, 40, 200, 70]},
                            {"block_id": "p001-b002", "type": "formula", "bbox": [20, 71, 200, 100]},
                        ],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    vp_path = _prepare_rpr_fit_visual_profile(
        engine_dir=tmp_path,
        document_path=doc_path,
        translated_pages={
            0: [{"item_id": "p001-b001", "bbox": [20, 40, 200, 70], "translated_text": "译文"}]
        },
        page_indices=[0],
        visual_profile_path=None,
        drawings={},
        anchor_pdf_path=pdf_path,
    )
    assert vp_path is not None and vp_path.is_file()
    vp_data = json.loads(vp_path.read_text(encoding="utf-8"))
    page_vp = vp_data["pages"]["0"]
    assert all(abs(c - y) < 0.04 for c, y in zip(page_vp["background_rgb"], yellow))
    item_vp = page_vp["items"]["p001-b001"]
    assert item_vp["bbox"][3] <= 70.5


def test_fill_sampling_no_spread_cliff_and_clean_neighbor_reachable() -> None:
    from services.rendering.source.background.fill import _resolve_ring_fill

    # 1. Smooth transition across spread=71 vs spread=73 (no cliff jump)
    ring_71 = [(230, 224, 210)] * 40 + [(159, 153, 139)] * 8
    ring_73 = [(230, 224, 210)] * 40 + [(157, 151, 137)] * 8
    fill_71 = _resolve_ring_fill(ring_71, clean_neighbor_fn=lambda: None, page_background=(1.0, 1.0, 1.0))
    fill_73 = _resolve_ring_fill(ring_73, clean_neighbor_fn=lambda: None, page_background=(1.0, 1.0, 1.0))
    assert max(abs(a - b) for a, b in zip(fill_71, fill_73)) <= 0.01

    # 2. Clean neighbor fallback is genuinely reachable when outer ring is heavily ink-contaminated
    neighbor_called = False

    def fake_clean_neighbor():
        nonlocal neighbor_called
        neighbor_called = True
        return (0.94, 0.91, 0.84)

    contaminated_ring = [(240, 232, 214)] * 25 + [(20, 20, 20)] * 25
    fill = _resolve_ring_fill(
        contaminated_ring,
        clean_neighbor_fn=fake_clean_neighbor,
        page_background=(1.0, 1.0, 1.0),
    )
    assert neighbor_called is True
    assert fill == (0.94, 0.91, 0.84)


def test_layout_defaults_aligned() -> None:
    assert layout_config.BODY_FONT_SIZE_FACTOR == pytest.approx(0.95)
    assert layout_config.BODY_LEADING_FACTOR == pytest.approx(1.08)
    assert layout_config.normalize_source_cleanup_strategy("") == "pikepdf_text_strip"
    assert layout_config.normalize_source_cleanup_strategy(None) == "pikepdf_text_strip"


def test_scan_inpaint_polluted_edge_bin_does_not_poison_background_or_leave_vertical_band() -> None:
    """Real-world regression (1998 Meng paper P7): ink in a single bottom edge bin must not flip polarity."""
    img = Image.new("RGB", (260, 220), (252, 252, 252))
    draw = ImageDraw.Draw(img)
    # Dense adjacent heading right inside the bottom 8px margin (x=120..200) -> >60% black in that edge bin
    draw.rectangle((120, 212, 200, 219), fill=(20, 20, 20))
    # Multi-line text strokes inside the inner box across the same x range
    for y in range(20, 200, 16):
        draw.rectangle((20, y, 240, y + 6), fill=(25, 25, 25))
    out = inpaint_patch_image(img, (8, 8, 252, 212), page_background_rgb=(1.0, 1.0, 1.0))
    # Every pixel in the inner region (especially x=120..200) must be cleanly erased back to white paper
    min_lum = min(sum(out.getpixel((x, y))) / 3.0 for y in range(16, 204, 4) for x in range(16, 244, 4))
    assert min_lum >= 240.0


def test_scan_inpaint_overlapping_adjacent_rects_do_not_resurrect_ink(tmp_path: Path) -> None:
    """Real-world regression (1998 Meng paper P2 Fig.1 / P6 Fig.7): overlapping patches must stay cleanly erased."""
    pdf_path = tmp_path / "overlap_scan.pdf"
    page_img = Image.new("RGB", (400, 240), (250, 249, 246))
    draw = ImageDraw.Draw(page_img)
    # Two closely stacked caption lines whose 4pt pads overlap
    draw.rectangle((60, 72, 200, 84), fill=(20, 20, 20))
    draw.rectangle((100, 88, 300, 102), fill=(20, 20, 20))
    buf = io.BytesIO()
    page_img.save(buf, format="PNG")

    doc = fitz.open()
    page = doc.new_page(width=200, height=120)
    page.insert_image(page.rect, stream=buf.getvalue())
    rects = [
        fitz.Rect(28.0, 34.0, 102.0, 44.0),
        fitz.Rect(48.0, 42.0, 152.0, 53.0),
    ]
    applied = inpaint_scanned_page_rects(page, rects, dpi=160, pad_pt=4.0, page_background_rgb=(1.0, 1.0, 1.0))
    assert applied == 2
    doc.save(pdf_path)
    doc.close()

    check_doc = fitz.open(pdf_path)
    pix = check_doc[0].get_pixmap(dpi=144, colorspace=fitz.csRGB, alpha=False)
    rendered = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    check_doc.close()
    # Sample across both caption lines (x=60..300 in 2x coords -> scale 144/72=2)
    min_lum = min(sum(rendered.getpixel((x, y))) / 3.0 for y in range(70, 104, 2) for x in range(60, 296, 4))
    assert min_lum >= 235.0


def test_align_paired_caption_subtitle_fonts_clamps_subtitle_and_ignores_subfigure_labels() -> None:
    from services.rendering.layout.payload.annotation_font_policy import align_paired_caption_subtitle_fonts

    payloads = [
        {
            "render_kind": "markdown",
            "inner_bbox": [53.0, 218.0, 135.5, 229.0],
            "font_size_pt": 6.85,
            "translated_text": "图 1 坐标系与符号",
            "item": {"source_text": "Fig. 1 座標系と符号", "layout_role": "caption", "structure_role": "figure_caption"},
        },
        {
            "render_kind": "markdown",
            "inner_bbox": [82.5, 227.0, 225.5, 239.5],
            "font_size_pt": 8.69,
            "translated_text": "（坐标系与符号说明）",
            "item": {"source_text": "(Coordinate system and notations)", "layout_role": "caption", "structure_role": "figure_caption"},
        },
        # Subfigure label '(a) Velocity profile' right below a caption MUST NOT be clamped
        {
            "render_kind": "markdown",
            "inner_bbox": [53.0, 300.0, 180.0, 311.0],
            "font_size_pt": 6.8,
            "translated_text": "图 2 速度分布",
            "item": {"source_text": "Fig. 2 Velocity", "layout_role": "caption", "structure_role": "figure_caption"},
        },
        {
            "render_kind": "markdown",
            "inner_bbox": [55.0, 313.0, 200.0, 325.0],
            "font_size_pt": 8.5,
            "translated_text": "(a) 平均速度分布（主视图）",
            "item": {"source_text": "(a) Mean velocity (side view)", "layout_role": "caption", "structure_role": "figure_caption"},
        },
    ]
    align_paired_caption_subtitle_fonts(payloads)
    assert payloads[1]["font_size_pt"] == pytest.approx(6.85)
    assert payloads[3]["font_size_pt"] == pytest.approx(8.5)


def test_unified_body_collision_falls_through_to_shrink_when_tightened_leading_still_overflows() -> None:
    # Single-line section heading mislabeled as body (11.5pt tall) given unified 13.14pt body font
    heading_as_body = {
        "inner_bbox": [44.0, 587.5, 226.0, 599.0],
        "translated_text": "3.2 $z/b = 0.125$ 平面内的测量结果",
        "formula_map": [],
        "font_size_pt": 13.14,
        "leading_em": 0.60,
        "page_body_font_size_pt": 13.14,
        "dense_small_box": False,
        "heavy_dense_small_box": False,
        "is_body": True,
        "item": {"item_id": "p007-b005", "bbox": [44.0, 587.5, 226.0, 599.0], "source_text": "3.2 heading"},
    }
    below_para = {
        "inner_bbox": [44.0, 601.5, 251.5, 685.0],
        "translated_text": "图9给出了平面内平均速度的测量结果。",
        "formula_map": [],
        "font_size_pt": 13.14,
        "leading_em": 0.60,
        "page_body_font_size_pt": 13.14,
        "dense_small_box": False,
        "heavy_dense_small_box": False,
        "is_body": True,
        "item": {"item_id": "p007-b006", "bbox": [44.0, 601.5, 251.5, 685.0], "source_text": "Fig. 9 body"},
    }
    mark_adjacent_collision_risk([heading_as_body, below_para])
    assert heading_as_body.get("adjacent_collision_risk") is True
    assert heading_as_body.get("prefer_typst_fit") is True
    assert heading_as_body["font_size_pt"] < 13.14


def test_caption_preserve_lines_disabled_for_oversized_synthetic_slots_but_kept_for_compact_slots() -> None:
    from services.rendering.layout.payload.line_structure import maybe_preserve_structured_line_breaks

    # Fig. 9: 5-visual-line caption (53.5pt tall) squashed into 2 synthetic 26.75pt slots -> disable preserve_lines
    fig9_item = {
        "layout_role": "caption",
        "structure_role": "figure_caption",
        "text_flow": "preserve_lines",
        "bbox": [59.5, 318.5, 234.0, 372.0],
        "lines": [
            {"text": "Fig. 9 z/b = 0.125 の平面内における平均速度のスパン方向分布", "bbox": [59.5, 318.5, 234.0, 345.25]},
            {"text": "(Lateral distributions of three mean velocity components)", "bbox": [59.5, 345.25, 234.0, 372.0]},
        ],
    }
    out_fig9 = maybe_preserve_structured_line_breaks(
        fig9_item,
        "Fig. 9 $z/b = 0.125$ 平面内平均速度的展向分布\n（$z/b = 0.125$ 平面内三个平均速度分量的横向分布）",
    )
    assert not fig9_item.get("_render_preserve_line_breaks")
    assert "\n" not in out_fig9

    # Compact 2-line caption (13.5pt slot height) -> keep preserve_lines intact
    fig2_item = {
        "layout_role": "caption",
        "structure_role": "figure_caption",
        "text_flow": "preserve_lines",
        "bbox": [52.5, 440.0, 227.0, 467.0],
        "lines": [
            {"text": "Fig. 2 接近流の平均速度の鉛直分布", "bbox": [52.5, 440.0, 227.0, 453.5]},
            {"text": "(Mean velocity profiles)", "bbox": [52.5, 453.5, 227.0, 467.0]},
        ],
    }
    out_fig2 = maybe_preserve_structured_line_breaks(
        fig2_item,
        "Fig. 2 来流平均速度的垂直分布\n（来流的平均速度廓线）",
    )
    assert fig2_item.get("_render_preserve_line_breaks") is True
    assert "\n" in out_fig2


def test_scan_inpaint_clusters_distant_boxes_on_wide_sheet_within_2400px_budget() -> None:
    from services.rendering.source.background.scan_inpaint import SCAN_INPAINT_MAX_UNION_DIM_PX
    from services.rendering.source.background.scan_inpaint import _cluster_inpaint_targets

    # 3600pt wide engineering sheet with two distant small text boxes and one overlapping pair.
    doc = fitz.open()
    try:
        page = doc.new_page(width=3600, height=1200)
        shape = page.new_shape()
        shape.draw_rect(page.rect)
        shape.finish(color=None, fill=(0.98, 0.98, 0.98))
        shape.commit()
        page.insert_text((30, 50), "LEFT CORNER", fontsize=12, color=(0.05, 0.05, 0.05))
        page.insert_text((3460, 50), "RIGHT CORNER", fontsize=12, color=(0.05, 0.05, 0.05))

        rects = [
            fitz.Rect(20, 32, 130, 62),
            fitz.Rect(3450, 32, 3570, 62),
        ]
        recorded_dims: list[tuple[int, int]] = []
        original_get_pixmap = page.get_pixmap

        def _spy_get_pixmap(*args, **kwargs):
            pix = original_get_pixmap(*args, **kwargs)
            recorded_dims.append((pix.width, pix.height))
            return pix

        page.get_pixmap = _spy_get_pixmap  # type: ignore[method-assign]
        applied = inpaint_scanned_page_rects(page, rects, dpi=160, pad_pt=4.0, page_background_rgb=(0.98, 0.98, 0.98))
        assert applied == 2
        # Two distant boxes must produce 2 separate local pixmaps instead of 1 giant 3600px union.
        assert len(recorded_dims) == 2
        assert all(max(w, h) <= 400 for w, h in recorded_dims), recorded_dims
        assert all(max(w, h) <= SCAN_INPAINT_MAX_UNION_DIM_PX for w, h in recorded_dims)

        # Single giant 3600pt box still stays <= 2400px budget.
        recorded_dims.clear()
        applied_wide = inpaint_scanned_page_rects(
            page,
            [fitz.Rect(10, 100, 3590, 160)],
            dpi=160,
            pad_pt=4.0,
            page_background_rgb=(0.98, 0.98, 0.98),
        )
        assert applied_wide == 1
        assert len(recorded_dims) == 1
        assert max(recorded_dims[0]) <= SCAN_INPAINT_MAX_UNION_DIM_PX

        # Verify helper clusters overlapping boxes together while keeping distant boxes separate.
        targets = [
            (fitz.Rect(20, 32, 130, 62), fitz.Rect(16, 28, 134, 66)),
            (fitz.Rect(100, 48, 200, 78), fitz.Rect(96, 44, 204, 82)),
            (fitz.Rect(3450, 32, 3570, 62), fitz.Rect(3446, 28, 3574, 66)),
        ]
        clusters = _cluster_inpaint_targets(targets, target_scale=160.0 / 72.0)
        assert len(clusters) == 2
        assert sorted(len(items) for _clip, items in clusters) == [1, 2]
    finally:
        doc.close()
