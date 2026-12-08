"""符号表原位替换（2026-11-29 用户定）：和目录同一套 render/output/toc_replace，只擦说明的字、在原位置原基线写中文，
符号、分隔符、单位留在原图上。合成 PDF 现造，按归一化（ocr/document_schema/symbol_pages.py）拆好的条目造译文条目。"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import unicodedata

import fitz
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from foundation.config import fonts
from foundation.config.symbol_replace import resolve_symbol_replace_enabled
from foundation.config.toc_mode import resolve_toc_mode
from services.document_schema.symbol_pages import split_symbol_blocks_with_text_layer
from services.rendering.output.toc_replace import apply_toc_replace
from services.rendering.output.toc_replace import plan_toc_replace
from services.rendering.output.toc_replace.plan import HELD_FLAG
from services.rendering.output.toc_replace.text import page_chars
from services.rendering.source_cleanup.protected_blocks import protected_pages_from_document
from services.rendering.workflow.executor import plan_in_place_replacements

FONT = fonts.SOURCE_HAN_SERIF_SC_REGULAR_FONT_PATH
pytestmark = pytest.mark.skipif(not FONT.is_file(), reason="bundled SourceHanSerifSC font is unavailable")

ROWS = [  # （符号, 说明, 单位上标）
    ("A", "vehicle reference area, m", "2"),
    ("C", "drag coefficient", ""),
    ("ρ", "reference density, kg/m", "3"),
    ("α", "angle of attack, deg", ""),
    ("δ", "Kronecker delta (δ = 1 for i = j)", ""),
]
TRANSLATIONS = {
    "vehicle reference area": "A = 飞行器参考面积，m²",  # 模型带上了符号和单位：剪掉
    "drag coefficient": "阻力系数",
    "reference density": "参考密度",
    "angle of attack": "攻角。",
}


def _pdf(tmp_path: Path) -> tuple[Path, Path, dict]:
    pdf = fitz.open()
    page = pdf.new_page(width=420, height=400)
    font = fitz.Font(fontfile=str(FONT))

    def text(x, y, value, size=10.0):
        page.insert_text((x, y), value, fontsize=size, fontname="F0", fontfile=str(FONT))
        return x + font.text_length(value, fontsize=size)

    text(170, 60, "Nomenclature", 12)
    y = 90.0
    for symbol, description, sup in ROWS:
        text(60, y, symbol)
        text(110, y, "=")
        end = text(125, y, description)
        if sup:
            text(end + 0.3, y - 3.8, sup, 6.5)
        y += 14
    source = tmp_path / "src.pdf"
    pdf.save(source)
    blocks = []
    for index, (sub_type, bbox, value, layout_role, structure_role, semantic_role) in enumerate(
        [
            ("heading", [165, 48, 250, 64], "Nomenclature", "heading", "heading", "unknown"),
            ("body", [55, 78, 390, y - 10], "list", "paragraph", "body", "body"),
        ]
    ):
        blocks.append(
            {
                "block_id": f"p001-b{index:04d}",
                "page_index": 0,
                "order": index,
                "reading_order": index,
                "type": "text",
                "sub_type": sub_type,
                "bbox": bbox,
                "geometry": {"bbox": list(bbox)},
                "text": value,
                "lines": [],
                "segments": [],
                "content": {"kind": "text", "text": value},
                "structure_role": structure_role,
                "layout_role": layout_role,
                "semantic_role": semantic_role,
                "policy": {"translate": True, "translate_reason": "test"},
                "provenance": {
                    "provider": "test",
                    "raw_label": "text",
                    "raw_sub_type": sub_type,
                    "raw_bbox": list(bbox),
                    "raw_path": f"$.pages[0].blocks[{index}]",
                },
                "continuation_hint": {
                    "source": "",
                    "group_id": "",
                    "role": "",
                    "scope": "",
                    "reading_order": -1,
                    "confidence": 0.0,
                },
                "metadata": {},
                "source": {"provider": "test"},
                "tags": [],
            }
        )
    document = {
        "schema": "normalized_document_v1",
        "schema_version": "1.1",
        "document_id": "symbol-replace-test",
        "source": {"provider": "test"},
        "page_count": 1,
        "pages": [
            {
                "page_index": 0,
                "page": 1,
                "width": 420.0,
                "height": 400.0,
                "unit": "pt",
                "blocks": blocks,
            }
        ],
        "derived": {},
        "markers": {},
    }
    with fitz.open(source) as reopened:
        assert split_symbol_blocks_with_text_layer(document, reopened) == len(ROWS)
    document_path = tmp_path / "document.v1.json"
    document_path.write_text(json.dumps(document), encoding="utf-8")
    items = []
    for index, block in enumerate(document["pages"][0]["blocks"]):
        # 和真实译文条目一样：条目号是三位块号（翻译包 json_extractor），元数据只有桥过来的几项（2026-11-29 发现原位替换
        # 以前只按块号找文档里的块，真实任务里对不上）
        item = {"item_id": f"p001-b{index:03d}", "block_idx": index, "page_idx": 0, "structure_role": block["structure_role"],
                "source_text": block["text"], "bbox": block["bbox"], "metadata": {},
                "final_status": "translated", "translated_text": TRANSLATIONS.get(block["text"], "")}
        if not item["translated_text"]:
            item["final_status"] = "kept_origin"
        items.append(item)
    return source, document_path, {0: items}


def _text(path: Path) -> str:
    with fitz.open(path) as doc:
        return unicodedata.normalize("NFKC", doc[0].get_text())


def test_symbol_entries_are_replaced_in_place_and_symbols_units_stay(tmp_path):
    source, document_path, pages = _pdf(tmp_path)
    plan = plan_toc_replace(pages, source_pdf_path=source, document_path=document_path, font_path=FONT)
    assert plan.reflow_pages == {}
    page_plan = plan.pages[0]
    statuses = {entry.source_title: entry.status for entry in page_plan.entries}
    assert {entry.role for entry in page_plan.entries} == {"symbol_entry"}
    assert statuses["vehicle reference area"] == "placed" and statuses["drag coefficient"] == "placed"
    assert [entry for entry in page_plan.entries if entry.status == "kept_original"][0].detail == "math_in_description"
    by_title = {entry.source_title: entry for entry in page_plan.entries}
    assert by_title["vehicle reference area"].title == "飞行器参考面积"  # 符号、等号、单位剪掉
    assert by_title["angle of attack"].title == "攻角"
    # 译文写在原说明首字的 x、原基线上
    line = by_title["drag coefficient"].lines[0]
    assert line.x == pytest.approx(125.0, abs=0.6) and line.size == pytest.approx(10.0)
    # 正文排版里这些条目当保留原文（排完再换字）
    held = plan.hold(pages)[0]
    replaced_ids = plan.pages[0].held_ids
    assert replaced_ids
    assert {
        item["item_id"]
        for item in held
        if (item.get("metadata") or {}).get(HELD_FLAG)
    } == replaced_ids
    # Broad legacy TOC strip rectangles must preserve all source-side symbol
    # components, even though only the definition itself is replaced.
    source_document = json.loads(document_path.read_text(encoding="utf-8"))
    protected_boxes = {
        tuple(item["bbox"])
        for item in protected_pages_from_document(source_document)[0]
        if "-symbol-component-" in str(item.get("item_id") or "")
    }
    symbol_blocks = [
        block
        for block in source_document["pages"][0]["blocks"]
        if block["structure_role"] == "symbol_entry"
    ]
    expected_component_boxes = {
        tuple(box)
        for block in symbol_blocks
        for key in (
            "symbol_entry_symbol_bbox",
            "symbol_entry_separator_bbox",
        )
        for box in [block["metadata"].get(key)]
        if isinstance(box, list) and len(box) == 4
    }
    expected_component_boxes.update(
        tuple(box)
        for block in symbol_blocks
        for key in ("symbol_entry_unit_bboxes", "symbol_entry_formula_bboxes")
        for box in block["metadata"].get(key, [])
    )
    assert expected_component_boxes <= protected_boxes
    with fitz.open(source) as doc:
        before = [c for c in page_chars(doc[0])]
    out = tmp_path / "out.pdf"
    out.write_bytes(source.read_bytes())
    result = apply_toc_replace(output_pdf_path=out, source_pdf_path=source, plan=plan, page_indices=[0])
    text = _text(out)
    for gone in ("vehicle reference area", "drag coefficient", "reference density", "angle of attack"):
        assert gone not in text
    for written in ("飞行器参考面积", "阻力系数", "参考密度", "攻角"):
        assert written in text
    assert "Kronecker delta" in text  # 夹着公式的那条原样不动
    with fitz.open(out) as doc:
        after = page_chars(doc[0])
    kept = lambda chars: sorted(c.c for c in chars if c.c in "AρCα=δ,23mkgde/" and not c.c.isspace())  # noqa: E731
    # 符号、等号、逗号、单位（m、kg/m、deg 和上标）一个不少
    assert kept([c for c in after if c.x0 < 124 or c.c in ",/23"]) == kept([c for c in before if c.x0 < 124 or c.c in ",/23"])
    assert "deg" in text and "kg/m" in text
    checks = result["checks"]["0"]
    assert checks["R1_title_chars_left"] == 0 and checks["R2_other_chars_lost"] == 0 and checks["R3_overlap_chars"] == 0
    assert checks["R7_text_mismatch"] == 0 and checks["R8_markup"] == 0
    assert result["roles"]["symbol_entry"]["placed"] == 4


def test_translation_written_up_to_the_unit(tmp_path):
    """说明后面有逗号和单位时，译文最多写到逗号前 0.3 个字；放不下缩字号（最低 0.8），再不行保留原文。"""
    source, document_path, pages = _pdf(tmp_path)
    plan = plan_toc_replace(pages, source_pdf_path=source, document_path=document_path, font_path=FONT)
    entry = next(entry for entry in plan.pages[0].entries if entry.source_title == "reference density")
    with fitz.open(source) as doc:
        comma = next(c for c in page_chars(doc[0]) if c.c == "," and abs(c.base - entry.lines[0].baseline) < 0.1)
    assert entry.lines[0].x + entry.lines[0].width <= comma.x0 - 0.3 * 10 + 0.01


def test_symbol_replacement_defaults_on_and_can_be_disabled_for_overlay(monkeypatch, tmp_path):
    monkeypatch.delenv("RETAIN_SYMBOL_REPLACE", raising=False)
    assert resolve_symbol_replace_enabled() is True
    source, document_path, pages = _pdf(tmp_path)

    enabled = plan_toc_replace(
        pages,
        source_pdf_path=source,
        document_path=document_path,
        font_path=FONT,
        include_toc=False,
        include_symbols=resolve_symbol_replace_enabled(),
    )
    assert enabled.pages[0].replaced()
    remaining_ids = {item["item_id"] for item in enabled.without_replaced_items(pages)[0]}
    assert not (remaining_ids & enabled.pages[0].held_ids)

    monkeypatch.setenv("RETAIN_SYMBOL_REPLACE", "0")
    assert resolve_symbol_replace_enabled() is False
    disabled = plan_toc_replace(
        pages,
        source_pdf_path=source,
        document_path=document_path,
        font_path=FONT,
        include_toc=False,
        include_symbols=resolve_symbol_replace_enabled(),
    )
    assert disabled.pages == {}
    assert disabled.without_replaced_items(pages) == pages
    assert plan_in_place_replacements(
        pages,
        source_pdf_path=source,
        document_path=document_path,
        font_path=FONT,
        toc_mode="reflow",
        symbol_replace_enabled=resolve_symbol_replace_enabled(),
    ) is None


@pytest.mark.parametrize("toc_mode", ["reflow", "replace"])
def test_symbol_replacement_is_independent_of_toc_mode(monkeypatch, tmp_path, toc_mode):
    source, document_path, pages = _pdf(tmp_path)
    monkeypatch.setenv("RETAIN_TOC_MODE", toc_mode)
    assert resolve_toc_mode() == toc_mode

    plan = plan_in_place_replacements(
        pages,
        source_pdf_path=source,
        document_path=document_path,
        font_path=FONT,
        toc_mode=resolve_toc_mode(),
        symbol_replace_enabled=True,
    )
    assert plan is not None
    assert plan.pages[0].replaced()
    assert {entry.role for entry in plan.pages[0].replaced()} == {"symbol_entry"}
    remaining_ids = {item["item_id"] for item in plan.without_replaced_items(pages)[0]}
    assert not (remaining_ids & plan.pages[0].held_ids)
