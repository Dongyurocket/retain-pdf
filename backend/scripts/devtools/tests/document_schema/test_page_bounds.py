from __future__ import annotations

import sys
from pathlib import Path

import pytest


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from services.document_schema.adapters import adapt_payload_to_document_v1
from services.document_schema.providers import PROVIDER_GENERIC_FLAT_OCR
from services.document_schema.validator import DocumentSchemaValidationError
from services.document_schema.validator import validate_document_payload


def _document_for_bbox(bbox: list[float]) -> dict:
    text = "A short sample sentence."
    line = {
        "bbox": list(bbox),
        "spans": [
            {
                "type": "text",
                "raw_type": "text",
                "text": text,
                "bbox": list(bbox),
                "score": None,
            }
        ],
    }
    segment = {
        "type": "text",
        "raw_type": "text",
        "text": text,
        "bbox": list(bbox),
        "score": None,
    }
    payload = {
        "provider": PROVIDER_GENERIC_FLAT_OCR,
        "pages": [
            {
                "width": 100.0,
                "height": 200.0,
                "unit": "pt",
                "blocks": [
                    {
                        "type": "text",
                        "sub_type": "body",
                        "bbox": list(bbox),
                        "text": text,
                        "lines": [line],
                        "segments": [segment],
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
        document_id="overflow-regression",
        source_json_path=Path("overflow.json"),
    )


def test_half_percent_page_overflow_is_clamped_through_the_document_contract() -> None:
    document = _document_for_bbox([10.0, 10.0, 100.5, 30.0])

    validate_document_payload(document)
    block = document["pages"][0]["blocks"][0]

    assert block["bbox"] == [10.0, 10.0, 100.0, 30.0]
    assert block["geometry"]["bbox"] == block["bbox"]
    assert block["lines"][0]["bbox"] == [10.0, 10.0, 100.0, 30.0]
    assert block["lines"][0]["spans"][0]["bbox"] == [10.0, 10.0, 100.0, 30.0]
    assert block["segments"][0]["bbox"] == [10.0, 10.0, 100.0, 30.0]
    assert block["metadata"]["page_overflow_clamped"]["original_bbox"] == [10.0, 10.0, 100.5, 30.0]
    assert document["derived"]["page_overflow_clamped_block_count"] == 1


def test_five_percent_page_overflow_is_not_clamped_and_fails_validation() -> None:
    with pytest.raises(DocumentSchemaValidationError, match="must stay within page bounds"):
        _document_for_bbox([10.0, 10.0, 105.0, 30.0])
