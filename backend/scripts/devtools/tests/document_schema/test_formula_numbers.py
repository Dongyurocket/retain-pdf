from __future__ import annotations

import sys
from pathlib import Path

import fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from services.document_schema.adapters import adapt_payload_to_document_v1
from services.document_schema.providers import PROVIDER_GENERIC_FLAT_OCR
from services.document_schema.validator import validate_document_payload
from services.ocr_provider.paddle_normalize import rescale_document_geometry_to_pdf


def _raw_block(block_type: str, sub_type: str, bbox: list[float], text: str) -> dict:
    return {
        "type": block_type,
        "sub_type": sub_type,
        "bbox": bbox,
        "text": text,
        "lines": [],
        "segments": [],
        "tags": [],
        "metadata": {},
    }


def _document(blocks: list[dict], *, width: float = 600, height: float = 400) -> dict:
    payload = {
        "provider": PROVIDER_GENERIC_FLAT_OCR,
        "pages": [{"width": width, "height": height, "unit": "pt", "blocks": blocks}],
    }
    return adapt_payload_to_document_v1(
        payload=payload,
        provider=PROVIDER_GENERIC_FLAT_OCR,
        document_id="formula-number-regression",
        source_json_path=Path("layout.json"),
    )


def test_aligned_formula_number_block_attaches_reciprocally_and_validates() -> None:
    document = _document(
        [
            _raw_block("formula", "display_formula", [150, 100, 350, 130], r"\sum_i x_i \tag{9}"),
            _raw_block("text", "formula_number", [370, 104, 405, 126], "(1)"),
        ]
    )
    formula, number = document["pages"][0]["blocks"]

    assert formula["content"]["formula_number"] == {
        "text": "(1)",
        "label": "1",
        "source": "layout_block",
        "in_latex": True,
        "block_id": number["block_id"],
    }
    assert number["content"]["number_of_block_id"] == formula["block_id"]
    assert formula["block_id"] in number["content"]["related_block_ids"]
    validate_document_payload(document)


def test_formula_number_pairing_rejects_distant_and_ambiguous_candidates() -> None:
    distant = _document(
        [
            _raw_block("formula", "display_formula", [100, 80, 280, 110], r"x+y"),
            _raw_block("text", "formula_number", [300, 250, 330, 270], "(2)"),
        ]
    )
    distant_formula = distant["pages"][0]["blocks"][0]
    assert "formula_number" not in distant_formula["content"]
    validate_document_payload(distant)

    ambiguous = _document(
        [
            _raw_block("formula", "display_formula", [100, 100, 182, 125], r"x+y"),
            _raw_block("formula", "display_formula", [280, 100, 360, 125], r"x-y"),
            _raw_block("text", "formula_number", [230, 101, 250, 124], "(3)"),
        ]
    )
    assert all("formula_number" not in block["content"] for block in ambiguous["pages"][0]["blocks"][:2])
    validate_document_payload(ambiguous)


def test_latex_tag_is_attached_when_no_number_block_is_available() -> None:
    document = _document([_raw_block("formula", "display_formula", [120, 100, 400, 140], r"$$E=mc^2 \tag{2.3}$$")])
    formula = document["pages"][0]["blocks"][0]

    assert formula["content"]["formula_number"] == {
        "text": "(2.3)",
        "label": "2.3",
        "source": "latex_tag",
        "in_latex": True,
    }
    validate_document_payload(document)


def test_conflicting_latex_tags_are_omitted_as_ambiguous() -> None:
    document = _document(
        [_raw_block("formula", "display_formula", [120, 100, 400, 140], r"$$E=mc^2 \tag{2}\tag{3}$$")]
    )

    assert "formula_number" not in document["pages"][0]["blocks"][0]["content"]
    validate_document_payload(document)


def test_pdf_text_layer_attaches_same_line_number_when_other_sources_are_absent(tmp_path: Path) -> None:
    pdf_path = tmp_path / "equation-number.pdf"
    with fitz.open() as pdf:
        page = pdf.new_page(width=600, height=400)
        page.insert_text((270, 120), "(3)", fontsize=12)
        pdf.save(pdf_path)

    document = _document([_raw_block("formula", "display_formula", [100, 100, 250, 130], r"x+y=z")])
    normalized = rescale_document_geometry_to_pdf(document, pdf_path)
    formula = normalized["pages"][0]["blocks"][0]

    assert formula["content"]["formula_number"]["text"] == "(3)"
    assert formula["content"]["formula_number"]["label"] == "3"
    assert formula["content"]["formula_number"]["source"] == "pdf_text_layer"
    validate_document_payload(normalized)
    assert normalized["derived"]["formula_numbers"]["numbered"]["ocr_crop"] == 0


def test_pdf_text_layer_ignores_unrelated_prose_numbers(tmp_path: Path) -> None:
    pdf_path = tmp_path / "prose-number.pdf"
    with fitz.open() as pdf:
        page = pdf.new_page(width=600, height=400)
        page.insert_text((270, 120), "Value (3) follows from the example.", fontsize=12)
        pdf.save(pdf_path)

    document = _document([_raw_block("formula", "display_formula", [100, 100, 250, 130], r"x+y=z")])
    normalized = rescale_document_geometry_to_pdf(document, pdf_path)

    assert "formula_number" not in normalized["pages"][0]["blocks"][0]["content"]
    validate_document_payload(normalized)
    assert normalized["derived"]["formula_numbers"]["numbered"]["ocr_crop"] == 0


def test_only_uniquely_paired_plain_numbers_are_protected():
    formula = _raw_block("formula", "display_formula", [150, 100, 350, 130], "x=y")
    number = _raw_block("text", "body", [370, 104, 405, 126], "(A2)")
    prose = _raw_block("text", "body", [50, 180, 90, 200], "(1)")
    document = _document([formula, number, prose])
    display, paired, free = document["pages"][0]["blocks"]
    assert display["content"]["formula_number"]["label"] == "A2"
    assert paired["policy"]["translate"] is False
    assert free["sub_type"] == "body"
    validate_document_payload(document)
    contested = _document([formula, number, dict(number)])
    assert all(b["sub_type"] == "body" for b in contested["pages"][0]["blocks"][1:])
