"""符号表拆条目（ocr/document_schema/symbol_pages.py，2026-11-29 用户定）：合成 PDF 现造。

覆盖：AIAA 样式（= 分隔、单位、上下标符号、希腊字母）、无分隔符只空开、说明折行和组名、两栏、缩写表（只隔一个空格）、
跨页没有标题的接续、说明中间夹公式的整条保留原文；不是符号表的（没有标题、普通段落）不拆。
"""

from __future__ import annotations

from pathlib import Path
import sys

import fitz
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from foundation.config import fonts
from services.document_schema.symbol_pages import ENTRY_STRUCTURE_ROLE
from services.document_schema.symbol_pages import split_symbol_blocks_with_text_layer
from services.document_schema.validator import validate_document_payload

FONT_FILE = fonts.SOURCE_HAN_SERIF_SC_REGULAR_FONT_PATH
pytestmark = pytest.mark.skipif(not FONT_FILE.is_file(), reason="bundled SourceHanSerifSC font is unavailable")
SIZE = 10.0
LEAD = 14.0


class _Page:
    def __init__(self, page) -> None:
        self.page = page

    def text(self, x: float, y: float, text: str, size: float = SIZE) -> float:
        self.page.insert_text((x, y), text, fontsize=size, fontname="F0", fontfile=str(FONT_FILE))
        return x + fitz.Font(fontfile=str(FONT_FILE)).text_length(text, fontsize=size)

    def symbol(self, x: float, y: float, base: str, sub: str = "", sup: str = "") -> None:
        end = self.text(x, y, base)
        if sub:
            self.text(end + 0.3, y + 2.2, sub, size=6.5)
        if sup:
            self.text(end + 0.3, y - 3.8, sup, size=6.5)


def _block(page_index: int, index: int, bbox, text: str, *, role: str = "body", type_: str = "text") -> dict:
    heading = role == "heading"
    return {
        "block_id": f"p{page_index + 1:03d}-b{index:04d}",
        "page_index": page_index,
        "order": index,
        "reading_order": index,
        "type": type_,
        "sub_type": "heading" if heading else ("table_html" if type_ == "table" else "body"),
        "bbox": list(bbox),
        "geometry": {"bbox": list(bbox)},
        "text": text,
        "layout_role": "heading" if heading else "paragraph",
        "semantic_role": "unknown" if heading else "body",
        "structure_role": role if type_ == "text" else "",
        "policy": {
            "translate": type_ == "text",
            "translate_reason": "provider_non_text:table" if type_ == "table" else "test",
        },
        "provenance": {
            "provider": "test",
            "raw_label": type_,
            "raw_sub_type": "",
            "raw_bbox": list(bbox),
            "raw_path": f"$.pages[{page_index}].blocks[{index}]",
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
        "lines": [],
        "segments": [],
        "content": {"kind": "text", "text": text},
    }


def _document(pages: list[list[dict]]) -> dict:
    return {
        "schema": "normalized_document_v1",
        "schema_version": "1.1",
        "document_id": "symbol-pages-test",
        "source": {"provider": "test"},
        "page_count": len(pages),
        "pages": [
            {
                "page_index": index,
                "page": index + 1,
                "width": 420.0,
                "height": 600.0,
                "unit": "pt",
                "blocks": blocks,
            }
            for index, blocks in enumerate(pages)
        ],
        "derived": {},
        "markers": {},
    }


def _entries(document: dict) -> list[dict]:
    return [block["metadata"] for page in document["pages"] for block in page["blocks"]
            if block.get("structure_role") == ENTRY_STRUCTURE_ROLE]


AIAA = [  # （符号, 下标, 上标, 说明, 单位上标）
    ("A", "", "", "vehicle reference area, m", "2"),
    ("C", "D", "", "drag coefficient", ""),
    ("ρ", "0", "", "reference density, kg/m", "3"),
    ("L/D", "", "", "lift-to-drag ratio", ""),
    ("α", "", "", "angle of attack, deg", ""),
    ("V", "", "*", "nondimensional velocity", ""),
]


def _aiaa_pdf(*, separator: str = "=", heading: str = "Nomenclature"):
    pdf = fitz.open()
    page = _Page(pdf.new_page(width=420, height=600))
    page.text(170, 80, heading, size=12)
    y = 110.0
    for base, sub, sup, description, unit_sup in AIAA:
        page.symbol(60, y, base, sub, sup)
        x = 120.0
        if separator:
            page.text(110, y, separator)
            x = 125.0
        end = page.text(x, y, description)
        if unit_sup:
            page.text(end + 0.3, y - 3.8, unit_sup, size=6.5)
        y += LEAD
    document = _document([[
        _block(0, 0, [165, 68, 240, 84], heading, role="heading"),
        _block(0, 1, [55, 98, 380, y - LEAD + 4], "\n".join(row[3] for row in AIAA)),
    ]])
    return pdf, document


def _split(pdf, document) -> int:
    data = pdf.tobytes()
    with fitz.open("pdf", data) as reopened:
        return split_symbol_blocks_with_text_layer(document, reopened)


def test_aiaa_style_entries_keep_symbol_separator_and_unit_out_of_the_description():
    pdf, document = _aiaa_pdf()
    assert _split(pdf, document) == len(AIAA)
    entries = _entries(document)
    assert [entry["symbol_entry_mode"] for entry in entries] == ["separator"] * len(AIAA)
    # 这份字体的文字层把「-」读成 U+2010
    assert [entry["symbol_entry_description"].replace("\u2010", "-") for entry in entries] == [
        "vehicle reference area", "drag coefficient", "reference density", "lift-to-drag ratio", "angle of attack",
        "nondimensional velocity"]
    assert [entry["symbol_entry_unit"] for entry in entries] == ["m2", "", "kg/m3", "", "deg", ""]
    assert [entry["symbol_entry_symbol"].replace("\u2010", "-") for entry in entries] == ["A", "CD", "ρ0", "L/D", "α", "V*"]
    assert all(entry["symbol_entry_separator"] == "=" for entry in entries)
    first = entries[0]
    # 说明的框只框说明的字：右边到「area」为止，不含逗号和单位；单位、符号、分隔符各有框
    line = first["symbol_entry_description_lines"][0]
    assert line["bbox"][0] == pytest.approx(125.0, abs=0.6)
    assert line["bbox"][2] < first["symbol_entry_unit_bboxes"][0][0]
    assert first["symbol_entry_symbol_bbox"][2] < first["symbol_entry_separator_bbox"][0] < line["bbox"][0]
    assert first["fixed_translation_term_source"] == "vehicle reference area"
    blocks = document["pages"][0]["blocks"]
    assert [block["block_id"] for block in blocks] == [f"p001-b{index:04d}" for index in range(len(blocks))]
    assert blocks[1]["text"] == "vehicle reference area" and blocks[1]["policy"]["translate"] is True
    assert blocks[1]["layout_role"] == "list_item"
    validate_document_payload(document)


def test_no_separator_only_a_gap():
    pdf, document = _aiaa_pdf(separator="")
    assert _split(pdf, document) == len(AIAA)
    entries = _entries(document)
    assert {entry["symbol_entry_mode"] for entry in entries} == {"gap"}
    assert entries[2]["symbol_entry_description"] == "reference density" and entries[2]["symbol_entry_unit"] == "kg/m3"


def test_english_nomenclature_chord_angle_and_reynolds_symbols():
    pdf = fitz.open()
    page = _Page(pdf.new_page(width=420, height=600))
    page.text(170, 80, "Nomenclature", size=12)
    rows = [
        ("c", "chord length [m]"),
        ("α", "angle of attack [deg]"),
        ("Re", "Reynolds number"),
    ]
    for index, (symbol, description) in enumerate(rows):
        y = 110 + index * LEAD
        page.text(60, y, symbol)
        page.text(100, y, "=")
        page.text(115, y, description)
    document = _document(
        [[
            _block(0, 0, [165, 68, 240, 84], "Nomenclature", role="heading"),
            _block(0, 1, [55, 98, 380, 152], "\n".join(description for _, description in rows)),
        ]]
    )
    assert _split(pdf, document) == 3
    entries = _entries(document)
    assert [entry["symbol_entry_symbol"] for entry in entries] == ["c", "α", "Re"]
    assert [entry["symbol_entry_description"] for entry in entries] == [
        "chord length",
        "angle of attack",
        "Reynolds number",
    ]
    assert [entry["symbol_entry_unit"] for entry in entries] == ["[m]", "[deg]", ""]
    validate_document_payload(document)
    pdf.close()


def test_wrapped_description_and_group_names():
    pdf = fitz.open()
    page = _Page(pdf.new_page(width=420, height=600))
    page.text(170, 80, "Notation", size=12)
    rows = [(110, 60, "P"), (110, 120, "Covariance matrix of the estimated"), (124, 120, "parameters of the filter"),
            (138, 60, "Q"), (138, 120, "Process noise covariance matrix"),
            (152, 60, "K"), (152, 120, "Kalman filter gain"),
            (166, 60, "Subscripts"),
            (180, 60, "c"), (180, 120, "Control parameter")]
    for y, x, text in rows:
        page.text(x, y, text)
    document = _document([[_block(0, 0, [165, 68, 240, 84], "Notation", role="heading"),
                           _block(0, 1, [55, 98, 380, 184], "list")]])
    assert _split(pdf, document) == 5
    entries = _entries(document)
    assert entries[0]["symbol_entry_description"] == "Covariance matrix of the estimated parameters of the filter"
    assert len(entries[0]["symbol_entry_description_lines"]) == 2
    assert [line["bbox"][0] for line in entries[0]["symbol_entry_description_lines"]] == pytest.approx([120.0, 120.0], abs=0.6)
    group = entries[3]
    assert group["symbol_entry_kind"] == "group" and group["symbol_entry_description"] == "Subscripts"
    assert "fixed_translation_term_source" not in group  # 组名不当术语


def test_two_column_nomenclature_is_split_per_column():
    pdf = fitz.open()
    page = _Page(pdf.new_page(width=560, height=600))
    page.text(240, 80, "Nomenclature", size=12)
    left = [("A", "System matrix"), ("B", "Input matrix"), ("C", "Output matrix"), ("K", "Kalman filter gain")]
    right = [("r", "Control setpoint"), ("u", "Actuator command vector"), ("v", "Measurement noise vector"), ("x", "State vector")]
    y = 110.0
    for (ls, ld), (rs, rd) in zip(left, right):
        page.text(60, y, ls)
        page.text(110, y, ld)
        page.text(300, y, rs)
        page.text(350, y, rd)
        y += LEAD
    document = _document([[_block(0, 0, [235, 68, 320, 84], "Nomenclature", role="heading"),
                           _block(0, 1, [55, 98, 520, y - LEAD + 4], "list")]])
    assert _split(pdf, document) == 8
    entries = _entries(document)
    assert [entry["symbol_entry_symbol"] for entry in entries] == ["A", "B", "C", "K", "r", "u", "v", "x"]
    assert entries[0]["symbol_entry_description"] == "System matrix"
    assert entries[4]["symbol_entry_description"] == "Control setpoint"
    # 左栏的说明最多写到栏线（右栏的符号前面）
    assert entries[0]["symbol_entry_right_limit"] < 300 < entries[4]["symbol_entry_right_limit"]


def test_abbreviation_list_with_only_a_space():
    pdf = fitz.open()
    page = _Page(pdf.new_page(width=420, height=600))
    page.text(60, 80, "ABBREVIATIONS", size=11)
    rows = ["AFM atomic force microscope", "CCC critical coagulation concentration", "DLVO Derjaguin, Landau, Verwey, and Overbeek",
            "SAM self-assembled monolayer"]
    for index, text in enumerate(rows):
        page.text(60, 110 + index * LEAD, text)
    document = _document([[_block(0, 0, [55, 68, 160, 84], "ABBREVIATIONS", role="heading"),
                           _block(0, 1, [55, 98, 380, 110 + 3 * LEAD + 4], "list")]])
    assert _split(pdf, document) == 4
    entries = _entries(document)
    assert {entry["symbol_entry_mode"] for entry in entries} == {"inline"}
    assert [entry["symbol_entry_symbol"] for entry in entries] == ["AFM", "CCC", "DLVO", "SAM"]
    assert entries[2]["symbol_entry_description"] == "Derjaguin, Landau, Verwey, and Overbeek"
    assert entries[3]["symbol_entry_description"].replace("\u2010", "-") == "self-assembled monolayer"
    assert all(not entry["symbol_entry_unit"] for entry in entries)


def test_continued_on_the_next_page_without_a_heading():
    pdf, document = _aiaa_pdf()
    page = _Page(pdf.new_page(width=420, height=600))
    for index, (symbol, description) in enumerate([("T", "temperature, K"), ("t", "time, s"), ("u", "axial velocity, m/s")]):
        page.text(60, 80 + index * LEAD, symbol)
        page.text(110, 80 + index * LEAD, "=")
        page.text(125, 80 + index * LEAD, description)
    document["pages"].append({"page_index": 1, "blocks": [_block(1, 0, [55, 68, 380, 80 + 2 * LEAD + 4], "continued")]})
    assert _split(pdf, document) == len(AIAA) + 3
    second = [block["metadata"] for block in document["pages"][1]["blocks"]]
    assert [entry["symbol_entry_unit"] for entry in second] == ["K", "s", "m/s"]


def test_formula_inside_the_description_keeps_the_entry_original():
    pdf = fitz.open()
    page = _Page(pdf.new_page(width=420, height=600))
    page.text(170, 80, "Notation", size=12)
    rows = [("δ", "Kronecker delta (δ = 1 for i = j)"), ("c", "speed of light"), ("e", "elementary charge"), ("h", "Planck constant")]
    for index, (symbol, description) in enumerate(rows):
        page.text(60, 110 + index * LEAD, symbol)
        page.text(120, 110 + index * LEAD, description)
    document = _document([[_block(0, 0, [165, 68, 240, 84], "Notation", role="heading"),
                           _block(0, 1, [55, 98, 380, 110 + 3 * LEAD + 4], "list")]])
    assert _split(pdf, document) == 4
    entries = _entries(document)
    assert entries[0]["symbol_entry_keep_original"] is True and entries[0]["symbol_entry_keep_reason"] == "math_in_description"
    assert "fixed_translation_term_source" not in entries[0]
    assert document["pages"][0]["blocks"][1]["policy"]["translate"] is False
    assert entries[1]["symbol_entry_keep_original"] is False


def test_table_block_after_the_heading_is_split_and_translated():
    """OCR 常把符号表标成表格（3bfb0b 的 Notation）：表格块默认不翻，拆出来的条目要翻。"""
    pdf, document = _aiaa_pdf(separator="")
    table = document["pages"][0]["blocks"][1]
    table.update(type="table", sub_type="table_html", structure_role="", policy={"translate": False, "translate_reason": "provider_non_text:table"})
    assert _split(pdf, document) == len(AIAA)
    assert all(block["policy"]["translate"] for block in document["pages"][0]["blocks"][1:])


def test_lists_that_are_not_symbol_tables_are_left_alone():
    # 没有符号表的标题：同样的排版也不拆
    pdf, document = _aiaa_pdf(heading="Results")
    assert _split(pdf, document) == 0
    assert len(document["pages"][0]["blocks"]) == 2
    # 有标题，但后面是普通段落
    pdf = fitz.open()
    page = _Page(pdf.new_page(width=420, height=600))
    page.text(170, 80, "Nomenclature", size=12)
    for index, text in enumerate(["The symbols used in this paper follow the usual", "conventions of the field and are defined where",
                                  "they first appear in the text below."]):
        page.text(60, 110 + index * LEAD, text)
    document = _document([[_block(0, 0, [165, 68, 260, 84], "Nomenclature", role="heading"),
                           _block(0, 1, [55, 98, 380, 110 + 2 * LEAD + 4], "prose")]])
    assert _split(pdf, document) == 0
    assert document["pages"][0]["blocks"][1]["structure_role"] == "body"


def test_a_block_with_an_unreadable_line_stays_whole():
    pdf, document = _aiaa_pdf()
    page = _Page(pdf[0])
    page.text(60, 110 + len(AIAA) * LEAD, "This sentence is not an entry of the list at all and runs long.")
    document["pages"][0]["blocks"][1]["bbox"][3] = 110 + len(AIAA) * LEAD + 4
    assert _split(pdf, document) == 0


def test_scanned_nomenclature_without_a_text_layer_is_not_split():
    pdf, document = _aiaa_pdf()
    source_page = pdf[0]
    pixmap = source_page.get_pixmap(dpi=160)
    scanned = fitz.open()
    scanned_page = scanned.new_page(width=source_page.rect.width, height=source_page.rect.height)
    scanned_page.insert_image(scanned_page.rect, pixmap=pixmap)
    try:
        assert split_symbol_blocks_with_text_layer(document, scanned) == 0
        assert all(block["structure_role"] != ENTRY_STRUCTURE_ROLE for block in document["pages"][0]["blocks"])
    finally:
        scanned.close()
        pdf.close()


def test_toc_page_title_and_rows_are_not_misclassified_as_a_symbol_table():
    pdf = fitz.open()
    page = _Page(pdf.new_page(width=420, height=600))
    page.text(60, 80, "Table of Contents", size=12)
    page.text(60, 110, "List of Symbols", size=10)
    page.text(300, 110, "12", size=10)
    for index, (symbol, description) in enumerate(
        [("c", "chord length"), ("alpha", "angle of attack"), ("Re", "Reynolds number")]
    ):
        y = 160 + index * LEAD
        page.text(60, y, symbol)
        page.text(110, y, "=")
        page.text(125, y, description)
    boxes = [
        _block(0, 0, [55, 64, 220, 86], "Table of Contents", role="heading"),
        _block(0, 1, [55, 96, 380, 122], "List of Symbols ..... 12", role="toc_entry"),
        _block(0, 2, [55, 142, 380, 202], "c = chord length\nalpha = angle of attack\nRe = Reynolds number"),
    ]
    document = _document([boxes])
    assert split_symbol_blocks_with_text_layer(document, pdf) == 0
    assert [block["structure_role"] for block in document["pages"][0]["blocks"]] == [
        "heading",
        "toc_entry",
        "body",
    ]
    pdf.close()
