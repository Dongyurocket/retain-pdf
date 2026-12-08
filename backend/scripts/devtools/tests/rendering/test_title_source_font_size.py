import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import fitz

from services.rendering.layout.title_binary_fit import solve_title_fit
from services.rendering.layout.title_fit_limits import resolve_title_fill_max_font_size_pt
from services.rendering.layout.title_source_size import annotate_title_source_font_sizes


def _title(bbox, text, **extra):
    return {
        "item_id": "p001-b001",
        "layout_role": "heading",
        "structure_role": "heading",
        "bbox": list(bbox),
        "source_text": text,
        "translated_text": "结果",
        "protected_translated_text": "结果",
        **extra,
    }


def test_title_fit_shrinks_overflowing_chinese_but_stays_under_source_size() -> None:
    title = _title(
        [20, 40, 105, 58],
        "An unusually long source heading",
        source_font_size_pt=16.0,
    )
    fit = solve_title_fit(
        title,
        "这是一个非常非常长的中文章节标题",
        [],
        base_font_size_pt=10.0,
        base_leading_em=0.34,
        max_font_size_pt=resolve_title_fill_max_font_size_pt(title, 10.0),
    )

    assert fit is not None
    assert 5.2 <= fit.font_size_pt < 16.0
    assert fit.fit_max_font_size_pt <= 16.0


def test_short_chinese_title_is_never_enlarged_above_source_size() -> None:
    title = _title(
        [20, 40, 380, 72],
        "A source title",
        source_font_size_pt=11.25,
    )
    fit = solve_title_fit(
        title,
        "结果",
        [],
        base_font_size_pt=8.0,
        base_leading_em=0.34,
        max_font_size_pt=resolve_title_fill_max_font_size_pt(title, 8.0),
    )

    assert fit is not None
    assert fit.font_size_pt == 11.25
    assert fit.fit_max_font_size_pt == 11.25


def test_render_plan_measurement_uses_source_pdf_title_font_size(tmp_path: Path) -> None:
    source_pdf = tmp_path / "source.pdf"
    with fitz.open() as document:
        page = document.new_page(width=420, height=300)
        page.insert_text((24, 62), "Source title", fontsize=17)
        document.save(source_pdf)

    title = _title(
        [20, 40, 180, 70],
        "Source title",
    )
    stats = annotate_title_source_font_sizes({0: [title]}, source_pdf)

    assert stats == {"pdf": 1, "fit": 0, "none": 0}
    assert title["source_font_size_pt"] == 17.0
    assert title["source_font_size_from"] == "pdf"
