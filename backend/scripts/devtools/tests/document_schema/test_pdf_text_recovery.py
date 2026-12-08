from __future__ import annotations

import sys
from pathlib import Path

import fitz


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from services.document_schema.adapters import adapt_payload_to_document_v1
from services.document_schema.providers import PROVIDER_GENERIC_FLAT_OCR
from services.document_schema.validator import validate_document_payload
from services.ocr_provider.paddle_normalize import post_rescale_rebuild_paddle_text_geometry
from services.ocr_provider.paddle_normalize import rescale_document_geometry_to_pdf


def _make_document(text: str) -> dict:
    bbox = [20.0, 45.0, 390.0, 66.0]
    payload = {
        "provider": PROVIDER_GENERIC_FLAT_OCR,
        "pages": [
            {
                "width": 400.0,
                "height": 300.0,
                "unit": "pt",
                "blocks": [
                    {
                        "type": "text",
                        "sub_type": "body",
                        "bbox": bbox,
                        "text": text,
                        "lines": [
                            {
                                "bbox": bbox,
                                "spans": [
                                    {
                                        "type": "text",
                                        "raw_type": "text",
                                        "text": text,
                                        "bbox": bbox,
                                        "score": None,
                                    }
                                ],
                            }
                        ],
                        "segments": [
                            {
                                "type": "text",
                                "raw_type": "text",
                                "text": text,
                                "bbox": bbox,
                                "score": None,
                            }
                        ],
                        "tags": [],
                        "metadata": {},
                    }
                ],
            }
        ],
    }
    return adapt_payload_to_document_v1(
        payload=payload,
        provider=PROVIDER_GENERIC_FLAT_OCR,
        document_id="pdf-text-recovery",
        source_json_path=Path("layout.json"),
    )


def _write_source_pdf(path: Path, text: str) -> None:
    with fitz.open() as pdf:
        page = pdf.new_page(width=400, height=300)
        page.insert_text((22, 60), text, fontsize=11)
        pdf.save(path)


def _normalize_against_pdf(document: dict, pdf_path: Path) -> dict:
    document = rescale_document_geometry_to_pdf(document, pdf_path)
    return post_rescale_rebuild_paddle_text_geometry(document, source_pdf_path=pdf_path)


def test_recovery_restores_exact_pdf_symbol_in_every_text_projection(tmp_path: Path) -> None:
    pdf_path = tmp_path / "source.pdf"
    expected = "The § symbol marks a section boundary in this example."
    _write_source_pdf(pdf_path, expected)
    document = _normalize_against_pdf(
        _make_document("The \ufffd symbol marks a section boundary in this example."),
        pdf_path,
    )

    block = document["pages"][0]["blocks"][0]
    assert block["text"] == expected
    assert block["content"]["text"] == expected
    assert block["content"]["line_texts"] == [expected]
    assert any(segment["text"] == expected for segment in block["segments"])
    assert block["lines"][0]["spans"][0]["text"] == expected
    assert block["metadata"]["pdf_text_recovered"] is True
    validate_document_payload(document)


def test_missing_pdf_glyph_does_not_count_deleting_replacement_as_recovery(tmp_path: Path) -> None:
    pdf_path = tmp_path / "source-without-symbol.pdf"
    _write_source_pdf(pdf_path, "The symbol marks a section boundary in this example.")
    document = _normalize_against_pdf(
        _make_document("The \ufffd symbol marks a section boundary in this example."),
        pdf_path,
    )

    block = document["pages"][0]["blocks"][0]
    assert "\ufffd" in block["text"]
    assert "\ufffd" in block["content"]["text"]
    assert any("\ufffd" in segment["text"] for segment in block["segments"])
    assert block["metadata"].get("pdf_text_recovered") is not True
    validate_document_payload(document)
