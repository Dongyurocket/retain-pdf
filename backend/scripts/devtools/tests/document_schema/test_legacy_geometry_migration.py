from __future__ import annotations

import json
import sys
from copy import deepcopy
from pathlib import Path

import pytest


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from services.document_schema.adapters import adapt_payload_to_document_v1
from services.document_schema.legacy_geometry import LEGACY_GEOMETRY_BBOX_MIGRATION
from services.document_schema.legacy_geometry import is_legacy_geometry_error
from services.document_schema.legacy_geometry import repair_legacy_geometry
from services.document_schema.providers import PROVIDER_GENERIC_FLAT_OCR
from services.document_schema.validator import DocumentSchemaValidationError
from services.document_schema.validator import validate_document_payload
from services.translation.core.ocr.json_extractor import load_ocr_json
from services.translation.core.ocr.json_extractor import load_ocr_json_with_migration_report

LEGACY_TEXT = "NASA Document Number 20205000636"
LEGACY_BLOCK_BBOX = [70.0, 72.0, 322.5, 88.5]
LEGACY_GEOMETRY_BBOX = [140.0, 144.0, 645.0, 177.0]


def _legacy_document() -> dict:
    payload = {
        "provider": PROVIDER_GENERIC_FLAT_OCR,
        "pages": [
            {
                "width": 612.0,
                "height": 792.0,
                "unit": "pt",
                "blocks": [
                    {
                        "type": "text",
                        "sub_type": "header",
                        "bbox": list(LEGACY_BLOCK_BBOX),
                        "text": LEGACY_TEXT,
                        "lines": [
                            {
                                "bbox": list(LEGACY_BLOCK_BBOX),
                                "spans": [
                                    {
                                        "type": "text",
                                        "raw_type": "header",
                                        "text": LEGACY_TEXT,
                                        "bbox": [0.0, 0.0, 0.0, 0.0],
                                        "score": None,
                                    }
                                ],
                            }
                        ],
                        "segments": [
                            {
                                "type": "text",
                                "raw_type": "header",
                                "text": LEGACY_TEXT,
                                "bbox": [0.0, 0.0, 0.0, 0.0],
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
    document = adapt_payload_to_document_v1(
        payload=payload,
        provider=PROVIDER_GENERIC_FLAT_OCR,
        document_id="legacy-geometry-fixture",
        source_json_path=Path("document.v1.json"),
    )
    block = document["pages"][0]["blocks"][0]
    block["geometry"]["bbox"] = list(LEGACY_GEOMETRY_BBOX)
    return document


def _write_document(tmp_path: Path, document: dict) -> Path:
    path = tmp_path / "document.v1.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def test_load_migrates_legacy_geometry_and_keeps_source_file_unchanged(tmp_path: Path) -> None:
    document = _legacy_document()
    path = _write_document(tmp_path, document)
    source_before = path.read_bytes()

    with pytest.raises(DocumentSchemaValidationError, match="must stay within page bounds"):
        validate_document_payload(document)

    loaded, report = load_ocr_json_with_migration_report(path)

    block = loaded["pages"][0]["blocks"][0]
    assert block["geometry"]["bbox"] == block["bbox"] == LEGACY_BLOCK_BBOX
    assert block["metadata"]["schema_migrations"] == [LEGACY_GEOMETRY_BBOX_MIGRATION]
    validate_document_payload(loaded)

    assert report["status"] == "migrated"
    assert report["source_json_path"] == str(path)
    assert report["pages_scanned"] == 1
    assert report["blocks_scanned"] == 1
    assert report["blocks_repaired"] == 1
    assert len(report["migrations"]) == 1
    assert report["migrations"][0]["geometry_bbox_before"] == LEGACY_GEOMETRY_BBOX
    assert report["migrations"][0]["geometry_bbox_after"] == LEGACY_BLOCK_BBOX
    assert LEGACY_TEXT not in json.dumps(report)
    assert path.read_bytes() == source_before


def test_out_of_page_nested_bboxes_are_scaled_and_clamped() -> None:
    document = _legacy_document()
    block = document["pages"][0]["blocks"][0]
    nested_legacy_bbox = [1190.0, 1500.0, 1400.0, 1600.0]
    block["lines"][0]["bbox"] = list(nested_legacy_bbox)
    block["lines"][0]["spans"][0]["bbox"] = list(nested_legacy_bbox)
    block["segments"][0]["bbox"] = list(nested_legacy_bbox)

    fixed, report = repair_legacy_geometry(document)

    block = fixed["pages"][0]["blocks"][0]
    expected = [595.0, 750.0, 612.0, 792.0]
    assert block["lines"][0]["bbox"] == expected
    assert block["lines"][0]["spans"][0]["bbox"] == expected
    assert block["segments"][0]["bbox"] == expected
    assert report["migrations"][0]["nested_bboxes_rescaled"] == 3
    validate_document_payload(fixed)


def test_out_of_page_block_bbox_is_not_silently_repaired() -> None:
    document = _legacy_document()
    block = document["pages"][0]["blocks"][0]
    block["bbox"] = [700.0, 72.0, 800.0, 88.5]
    block["geometry"]["bbox"] = [1400.0, 144.0, 1600.0, 177.0]

    with pytest.raises(DocumentSchemaValidationError) as excinfo:
        repair_legacy_geometry(document)

    message = str(excinfo.value)
    assert "block.bbox=[700.0, 72.0, 800.0, 88.5]" in message
    assert "geometry.bbox=[1400.0, 144.0, 1600.0, 177.0]" in message
    assert block["geometry"]["bbox"] == [1400.0, 144.0, 1600.0, 177.0]
    assert "schema_migrations" not in block["metadata"]


def test_repair_is_idempotent() -> None:
    document = _legacy_document()

    first, first_report = repair_legacy_geometry(deepcopy(document))
    second, second_report = repair_legacy_geometry(first)

    assert first == second
    assert first_report["blocks_repaired"] == 1
    assert second_report["blocks_repaired"] == 0
    assert second_report["migrations"] == []
    assert second_report["status"] == "no_migration"


def test_normal_document_is_not_rewritten() -> None:
    document = _legacy_document()
    block = document["pages"][0]["blocks"][0]
    block["geometry"]["bbox"] = list(block["bbox"])
    validate_document_payload(document)
    before = deepcopy(document)

    fixed, report = repair_legacy_geometry(document)

    assert fixed == before
    assert report["blocks_repaired"] == 0
    assert report["migrations"] == []
    assert "schema_migrations" not in fixed["pages"][0]["blocks"][0]["metadata"]


def test_loader_leaves_new_document_untouched(tmp_path: Path) -> None:
    document = _legacy_document()
    block = document["pages"][0]["blocks"][0]
    block["geometry"]["bbox"] = list(block["bbox"])
    path = _write_document(tmp_path, document)

    loaded, report = load_ocr_json_with_migration_report(path)

    assert report["status"] == "no_migration"
    assert report["blocks_repaired"] == 0
    assert loaded == document
    assert "schema_migrations" not in loaded["pages"][0]["blocks"][0]["metadata"]


def test_sidecar_report_is_written_only_when_blocks_were_repaired(tmp_path: Path) -> None:
    from services.translation.entrypoints.translate_only_pipeline import _write_document_geometry_migration

    report = {
        "migration": LEGACY_GEOMETRY_BBOX_MIGRATION,
        "status": "migrated",
        "source_json_path": "document.v1.json",
        "pages_scanned": 1,
        "blocks_scanned": 1,
        "blocks_repaired": 1,
        "migrations": [
            {
                "block_id": "p001-b0000",
                "geometry_bbox_before": LEGACY_GEOMETRY_BBOX,
                "geometry_bbox_after": LEGACY_BLOCK_BBOX,
            }
        ],
    }
    sidecar_path = tmp_path / "artifacts" / "document_geometry_migration.json"

    assert _write_document_geometry_migration(sidecar_path, report, job_id="job-1") is True
    saved = json.loads(sidecar_path.read_text(encoding="utf-8"))
    assert saved["job_id"] == "job-1"
    assert saved["pages_scanned"] == 1
    assert saved["blocks_repaired"] == 1
    assert saved["source_json_path"] == "document.v1.json"
    assert LEGACY_TEXT not in sidecar_path.read_text(encoding="utf-8")

    no_migration_path = tmp_path / "artifacts" / "no_migration.json"
    assert (
        _write_document_geometry_migration(
            no_migration_path,
            {**report, "status": "no_migration", "blocks_repaired": 0, "migrations": []},
            job_id="job-2",
        )
        is False
    )
    assert not no_migration_path.exists()


def test_non_geometry_validation_errors_are_not_migrated(tmp_path: Path) -> None:
    document = _legacy_document()
    document["page_count"] = 2
    path = _write_document(tmp_path, document)

    with pytest.raises(DocumentSchemaValidationError, match=r"\$\.page_count"):
        load_ocr_json_with_migration_report(path)


def test_load_ocr_json_keeps_working_as_no_report_wrapper(tmp_path: Path) -> None:
    document = _legacy_document()
    path = _write_document(tmp_path, document)

    loaded = load_ocr_json(path)

    block = loaded["pages"][0]["blocks"][0]
    assert block["geometry"]["bbox"] == block["bbox"] == LEGACY_BLOCK_BBOX
    assert path.read_text(encoding="utf-8") == json.dumps(document)


def test_geometry_error_detection_is_narrow() -> None:
    assert is_legacy_geometry_error(
        DocumentSchemaValidationError("$.pages[0].blocks[0].geometry.bbox: must stay within page bounds")
    )
    assert is_legacy_geometry_error(
        DocumentSchemaValidationError("$.pages[0].blocks[0].geometry.bbox: must match block.bbox")
    )
    assert not is_legacy_geometry_error(DocumentSchemaValidationError("$.page_count: expected 1, got 2"))
    assert not is_legacy_geometry_error(
        DocumentSchemaValidationError("$.pages[0].blocks[0].geometry.bbox: expected list, got str")
    )
