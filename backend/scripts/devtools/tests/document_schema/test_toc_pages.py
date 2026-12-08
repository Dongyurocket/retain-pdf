from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import fitz

from services.document_schema.toc_pages import split_toc_blocks_with_text_layer
from services.document_schema.toc_pages import split_toc_page


def _toc_pdf(*, unaligned_pages: bool = False):
    document = fitz.open()
    page = document.new_page(width=440, height=600)
    rows = [
        ("1", "Introduction to the method", "1"),
        ("4-2", "Aerodynamic characteristics", "8"),
        ("4.3", "Stability and control", "14"),
        ("5", "Experimental validation", "22"),
        ("", "Discussion of results", "31"),
        ("6", "Conclusions and outlook", "48"),
    ]
    for index, (number, title, label) in enumerate(rows):
        y = 100 + index * 24
        prefix = f"{number} " if number else ""
        if unaligned_pages:
            page.insert_text((60, y), f"{prefix}{title} {label}", fontsize=10)
        else:
            text = f"{prefix}{title}"
            if index == 0:
                text += " " + " ." * 19 + f" {label}"
                page.insert_text((60, y), text, fontsize=10)
            else:
                page.insert_text((60, y), text, fontsize=10)
                page.insert_text((360 - index * 9, y), "." * 5, fontsize=10)
                page.insert_text((390, y), label, fontsize=10)
    return document


def _block(block_id: str, bbox: list[float], *, role: str = "table_of_contents") -> dict:
    return {
        "block_id": block_id,
        "page_index": 0,
        "order": 0,
        "reading_order": 0,
        "type": "text",
        "sub_type": role,
        "bbox": bbox,
        "geometry": {"bbox": list(bbox)},
        "text": "table of contents",
        "lines": [],
        "segments": [],
        "content": {"kind": "text", "text": "table of contents"},
        "layout_role": "toc" if role == "table_of_contents" else "paragraph",
        "semantic_role": "table_of_contents" if role == "table_of_contents" else "body",
        "structure_role": role,
        "policy": {"translate": True, "translate_reason": "test"},
        "provenance": {
            "provider": "test",
            "raw_label": role,
            "raw_sub_type": role,
            "raw_bbox": list(bbox),
            "raw_path": "",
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
        "derived": {"role": "toc", "by": "test", "confidence": 1.0},
        "tags": ["toc"],
    }


def test_split_accepts_same_span_dot_leaders_and_hyphenated_section_number() -> None:
    with _toc_pdf() as pdf:
        result = split_toc_page(pdf[0], [45, 75, 420, 260])

    assert result is not None
    assert len(result.entries) >= 5
    assert result.entries[0].number == "1"
    assert result.entries[0].page_label == "1"
    assert any(entry.number == "4-2" and entry.title == "Aerodynamic characteristics" for entry in result.entries)
    assert all(entry.page_box is not None for entry in result.entries)
    assert all(entry.title_lines for entry in result.entries)


def test_split_accepts_unaligned_page_number_columns() -> None:
    with _toc_pdf(unaligned_pages=True) as pdf:
        result = split_toc_page(pdf[0], [45, 75, 420, 260])

    assert result is not None
    assert [entry.page_label for entry in result.entries[:4]] == ["1", "8", "14", "22"]


def test_non_toc_normal_page_is_not_split() -> None:
    with _toc_pdf() as pdf:
        document = {"pages": [{"blocks": [_block("p001-b0000", [45, 75, 420, 260], role="body")]}]}
        assert split_toc_blocks_with_text_layer(document, pdf) == 0
    assert document["pages"][0]["blocks"][0]["structure_role"] == "body"


def test_scanned_toc_uses_ocr_lines_and_marks_text_layer_none() -> None:
    pdf = fitz.open()
    pdf.new_page(width=440, height=600)
    lines = []
    for index, text in enumerate(
        [
            "1 Introduction to the method ..... 1",
            "2 Experimental validation ..... 8",
            "3 Results and discussion ..... 14",
            "4 Conclusions and outlook ..... 22",
        ]
    ):
        y = 100 + index * 24
        box = [60.0, y - 10.0, 400.0, y + 3.0]
        lines.append(
            {
                "bbox": box,
                "spans": [{"type": "text", "text": text, "bbox": box}],
            }
        )
    parent = _block("p001-b0000", [45, 75, 420, 220])
    parent["lines"] = lines
    parent["content"]["line_texts"] = [
        line["spans"][0]["text"] for line in lines
    ]
    document = {"pages": [{"page_index": 0, "blocks": [parent]}]}

    try:
        assert split_toc_blocks_with_text_layer(document, pdf) == 1
        entries = [
            block for block in document["pages"][0]["blocks"]
            if block.get("structure_role") == "toc_entry"
        ]
        assert len(entries) == 4
        assert all(block["metadata"]["toc_entry_text_layer"] == "none" for block in entries)
    finally:
        pdf.close()
