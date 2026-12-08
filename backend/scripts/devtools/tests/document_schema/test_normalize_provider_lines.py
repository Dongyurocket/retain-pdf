from __future__ import annotations

import sys
from pathlib import Path

import fitz


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from services.document_schema.adapters import adapt_payload_to_document_v1
from services.document_schema.providers import PROVIDER_MINERU
from services.document_schema.validator import validate_document_payload
from services.ocr_provider.paddle_normalize import post_rescale_rebuild_paddle_text_geometry
from services.ocr_provider.paddle_normalize import rescale_document_geometry_to_pdf


def _mineru_payload() -> dict:
    return {
        "pdf_info": [
            {
                "page_idx": 0,
                "page_size": [595.0, 842.0],
                "para_blocks": [
                    {
                        "type": "text",
                        "bbox": [60.0, 200.0, 535.0, 230.0],
                        "lines": [
                            {
                                "bbox": [60.0, 200.0, 535.0, 214.0],
                                "spans": [
                                    {
                                        "type": "text",
                                        "content": "The first native provider line.",
                                        "bbox": [60.0, 200.0, 535.0, 214.0],
                                        "score": 0.99,
                                    }
                                ],
                            },
                            {
                                "bbox": [60.0, 216.0, 535.0, 230.0],
                                "spans": [
                                    {
                                        "type": "text",
                                        "content": "The second line includes",
                                        "bbox": [60.0, 216.0, 250.0, 230.0],
                                        "score": 0.99,
                                    },
                                    {
                                        "type": "inline_equation",
                                        "content": "E=mc^2",
                                        "bbox": [252.0, 216.0, 310.0, 230.0],
                                        "score": 0.99,
                                    },
                                    {
                                        "type": "text",
                                        "content": "and keeps its span types.",
                                        "bbox": [312.0, 216.0, 535.0, 230.0],
                                        "score": 0.99,
                                    },
                                ],
                            },
                        ],
                    }
                ],
            }
        ]
    }


def test_mineru_native_provider_layout_lines_survive_rescale_and_rebuild(tmp_path: Path) -> None:
    pdf_path = tmp_path / "source.pdf"
    with fitz.open() as pdf:
        pdf.new_page(width=1190.0, height=1684.0)
        pdf.save(pdf_path)

    document = adapt_payload_to_document_v1(
        payload=_mineru_payload(),
        provider=PROVIDER_MINERU,
        document_id="provider-lines",
        source_json_path=tmp_path / "layout.json",
    )
    document = rescale_document_geometry_to_pdf(document, pdf_path)
    document = post_rescale_rebuild_paddle_text_geometry(document)
    validate_document_payload(document)

    block = document["pages"][0]["blocks"][0]
    assert len(block["lines"]) == 2
    assert all(line["bbox_precision"] == "provider_layout" for line in block["lines"])
    assert block["bbox"] == [120.0, 400.0, 1070.0, 460.0]
    assert [line["bbox"] for line in block["lines"]] == [
        [120.0, 400.0, 1070.0, 428.0],
        [120.0, 432.0, 1070.0, 460.0],
    ]
    assert [span["type"] for span in block["lines"][1]["spans"]] == ["text", "formula", "text"]
    assert all(segment["bbox_precision"] == "provider_layout" for segment in block["segments"])


def test_blocks_without_native_provider_lines_still_use_estimated_geometry() -> None:
    text = (
        "This paragraph has enough words to require several estimated lines and its provider did not "
        "supply per-line geometry for the normalized document."
    )
    block = {
        "type": "text",
        "sub_type": "body",
        "bbox": [10.0, 10.0, 310.0, 70.0],
        "text": text,
        "lines": [],
        "segments": [],
        "source": {},
        "metadata": {},
        "content": {"kind": "text", "text": text},
    }
    document = {"pages": [{"blocks": [block]}]}

    post_rescale_rebuild_paddle_text_geometry(document)

    assert len(block["lines"]) > 1
    assert all(line.get("bbox_precision") != "provider_layout" for line in block["lines"])
