from __future__ import annotations

import json
from pathlib import Path
import shutil
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import fitz

from foundation.config import fonts
from foundation.config.toc_mode import TOC_MODE_REFLOW
from foundation.config.toc_mode import resolve_toc_mode
from services.document_schema.toc_pages import split_toc_blocks_with_text_layer
from services.document_schema.validator import validate_document_payload
from services.rendering.output.toc_replace import apply_toc_replace
from services.rendering.output.toc_replace import plan_toc_replace
from services.rendering.source_cleanup.protected_blocks import protected_pages_from_document
from services.translation.core.ocr.json_extractor import extract_text_items


def _parent_block() -> dict:
    box = [40.0, 75.0, 410.0, 285.0]
    return {
        "block_id": "p001-b0000",
        "page_index": 0,
        "order": 0,
        "reading_order": 0,
        "type": "text",
        "sub_type": "table_of_contents",
        "bbox": box,
        "geometry": {"bbox": list(box)},
        "text": "Original table of contents block",
        "lines": [],
        "segments": [],
        "content": {"kind": "text", "text": "Original table of contents block"},
        "layout_role": "toc",
        "semantic_role": "table_of_contents",
        "structure_role": "table_of_contents",
        "policy": {"translate": True, "translate_reason": "test_toc"},
        "provenance": {
            "provider": "test",
            "raw_label": "table_of_contents",
            "raw_sub_type": "table_of_contents",
            "raw_bbox": list(box),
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


def _document() -> dict:
    return {
        "schema": "normalized_document_v1",
        "schema_version": "1.1",
        "document_id": "toc-test",
        "source": {"provider": "test"},
        "page_count": 1,
        "pages": [
            {
                "page_index": 0,
                "page": 1,
                "width": 440.0,
                "height": 600.0,
                "unit": "pt",
                "blocks": [_parent_block()],
            }
        ],
        "derived": {},
        "markers": {},
    }


def _pdf(*, scanned: bool = False):
    document = fitz.open()
    page = document.new_page(width=440, height=600)
    rows = [
        ("1", "Introduction to the method", "1"),
        ("2", "Experimental validation", "8"),
        ("3", "Results and discussion", "14"),
        ("4", "Conclusions and outlook", "22"),
    ]
    for index, (number, title, label) in enumerate(rows):
        y = 110 + index * 38
        if index == 0:
            page.insert_text((60, y), f"{number} {title} " + "." * 27 + f" {label}", fontsize=10)
        else:
            page.insert_text((60, y), number, fontsize=10)
            page.insert_text((78, y), title, fontsize=10)
            page.insert_text((300, y), "." * 10, fontsize=10)
            page.insert_text((390, y), label, fontsize=10)
    if not scanned:
        return document
    pixmap = page.get_pixmap(dpi=180)
    scan = fitz.open()
    scan_page = scan.new_page(width=page.rect.width, height=page.rect.height)
    scan_page.insert_image(scan_page.rect, pixmap=pixmap)
    document.close()
    return scan


def _split(source_pdf: Path, document: dict, *, scanned: bool = False):
    with fitz.open(source_pdf) as pdf:
        if scanned:
            page = pdf[0]
            ocr_lines = []
            for index, text in enumerate(
                [
                    "1 Introduction to the method ..... 1",
                    "2 Experimental validation ..... 8",
                    "3 Results and discussion ..... 14",
                    "4 Conclusions and outlook ..... 22",
                ]
            ):
                box = [60.0, 100.0 + index * 38, 405.0, 114.0 + index * 38]
                ocr_lines.append(
                    {
                        "bbox": box,
                        "spans": [
                            {
                                "type": "text",
                                "raw_type": "ocr_text",
                                "text": text,
                                "bbox": box,
                            }
                        ],
                    }
                )
            document["pages"][0]["blocks"][0]["lines"] = ocr_lines
            document["pages"][0]["blocks"][0]["content"]["line_texts"] = [
                line["spans"][0]["text"] for line in ocr_lines
            ]
        assert split_toc_blocks_with_text_layer(document, pdf) == 1


def _translation_items(document: dict) -> dict[int, list[dict]]:
    translated: dict[int, list[dict]] = {}
    for page in document["pages"]:
        items = []
        for block_index, block in enumerate(page["blocks"]):
            role = block["structure_role"]
            if role not in {"toc_entry", "toc_page_label"}:
                continue
            metadata = dict(block.get("metadata") or {})
            item = {
                "item_id": block["block_id"],
                "block_idx": block_index,
                "page_idx": page["page_index"],
                "block_kind": "text",
                "block_type": "text",
                "structure_role": role,
                "layout_role": "toc",
                "semantic_role": "unknown",
                "policy_translate": block["policy"]["translate"],
                "source_text": block["text"],
                "bbox": block["bbox"],
                "metadata": metadata,
                "final_status": "translated" if role == "toc_entry" else "kept_origin",
                "translated_text": block["text"],
            }
            if role == "toc_entry":
                item["translated_text"] = "\u4e2d\u6587\u6807\u9898"
            items.append(item)
        translated[page["page_index"]] = items
    return translated


def _region_changed(before_path: Path, after_path: Path, box: list[float]) -> bool:
    with fitz.open(before_path) as before, fitz.open(after_path) as after:
        rect = fitz.Rect(*box)
        left = before[0].get_pixmap(clip=rect, alpha=False)
        right = after[0].get_pixmap(clip=rect, alpha=False)
        return left.samples != right.samples


def _erase_first_page_label(path: Path, document: dict) -> str:
    label = next(
        block
        for block in document["pages"][0]["blocks"]
        if block.get("structure_role") == "toc_page_label"
    )
    with fitz.open(path) as pdf:
        pdf[0].add_redact_annot(fitz.Rect(*label["bbox"]), fill=False)
        pdf[0].apply_redactions(
            images=fitz.PDF_REDACT_IMAGE_NONE,
            graphics=fitz.PDF_REDACT_LINE_ART_NONE,
            text=fitz.PDF_REDACT_TEXT_REMOVE,
        )
        temporary = path.with_name(f"{path.stem}.page-label-removed.pdf")
        pdf.save(temporary)
    temporary.replace(path)
    return label["block_id"]


def test_mode_defaults_to_reflow_and_extractor_keeps_legacy_parent(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.delenv("RETAIN_TOC_MODE", raising=False)
    assert resolve_toc_mode() == TOC_MODE_REFLOW

    source = tmp_path / "toc.pdf"
    with _pdf() as pdf:
        pdf.save(source)
    document = _document()
    _split(source, document)

    reflow_items = extract_text_items(document, 0, toc_mode="reflow")
    replace_items = extract_text_items(document, 0, toc_mode="replace")
    assert any(item.structure_role == "table_of_contents" for item in reflow_items)
    assert not any(item.structure_role == "toc_entry" for item in reflow_items)
    assert sum(item.structure_role == "toc_entry" for item in replace_items) == 4
    assert sum(item.structure_role == "toc_page_label" for item in replace_items) == 4
    monkeypatch.setenv("RETAIN_TOC_MODE", "replace")
    assert resolve_toc_mode() == "replace"
    assert sum(item.structure_role == "toc_entry" for item in extract_text_items(document, 0)) == 4
    assert len(protected_pages_from_document(document)[0]) == 4
    monkeypatch.setenv("RETAIN_TOC_MODE", "reflow")
    assert protected_pages_from_document(document) == {}


def test_unmatched_entry_is_not_held_or_erased(tmp_path: Path) -> None:
    source = tmp_path / "source.pdf"
    document = _document()
    with _pdf() as pdf:
        pdf.save(source)
    _split(source, document)
    document_path = tmp_path / "document.v1.json"
    document_path.write_text(json.dumps(document), encoding="utf-8")
    items = _translation_items(document)
    for item in items[0]:
        if item["structure_role"] == "toc_entry":
            item["metadata"].pop("toc_entry_title_lines", None)
            document_block = next(
                block
                for block in document["pages"][0]["blocks"]
                if block["block_id"] == item["item_id"]
            )
            document_block["metadata"].pop("toc_entry_title_lines", None)
    document_path.write_text(json.dumps(document), encoding="utf-8")

    plan = plan_toc_replace(
        items,
        source_pdf_path=source,
        document_path=document_path,
        font_path=fonts.SOURCE_HAN_SERIF_SC_REGULAR_FONT_PATH,
    )
    assert plan.pages[0].replaced() == []
    assert plan.pages[0].held_ids == set()
    assert all(entry.status == "kept_no_title" for entry in plan.pages[0].entries)


def test_replace_erases_only_title_and_preserves_number_leader_and_page_label(tmp_path: Path) -> None:
    source = tmp_path / "source.pdf"
    output = tmp_path / "output.pdf"
    document = _document()
    with _pdf() as pdf:
        pdf.save(source)
    _split(source, document)
    validate_document_payload(document)
    document_path = tmp_path / "document.v1.json"
    document_path.write_text(json.dumps(document), encoding="utf-8")
    shutil.copyfile(source, output)
    removed_label_id = _erase_first_page_label(output, document)

    items = _translation_items(document)
    font_path = fonts.SOURCE_HAN_SERIF_SC_REGULAR_FONT_PATH
    assert font_path.is_file()
    plan = plan_toc_replace(
        items,
        source_pdf_path=source,
        document_path=document_path,
        font_path=font_path,
    )
    assert plan.pages[0].replaced()
    diagnostics = apply_toc_replace(
        output_pdf_path=output,
        source_pdf_path=source,
        plan=plan,
        page_indices=[0],
    )

    assert diagnostics["mode"] == "replace"
    assert diagnostics["placed_ids"]["0"]
    assert removed_label_id in diagnostics["checks"]["0"]["page_labels_redrawn"]
    title_box = next(
        block["metadata"]["toc_entry_title_lines"][0]["bbox"]
        for block in document["pages"][0]["blocks"]
        if block.get("structure_role") == "toc_entry"
        and block["metadata"].get("toc_entry_title", "").startswith("Introduction")
    )
    assert _region_changed(source, output, title_box)
    with fitz.open(output) as pdf:
        text = pdf[0].get_text()
    # Source title text is removed; outlines render with the bundled OTF CFF
    # font and an invisible Unicode layer preserves search/copy behavior.
    assert "Introduction to the method" not in text
    assert "\u4e2d\u6587\u6807\u9898" in text
    assert "1" in text and "8" in text and "14" in text and "22" in text
    assert "." in text


def test_scanned_none_text_layer_uses_title_box_fallback_and_valid_document(tmp_path: Path) -> None:
    source = tmp_path / "scanned.pdf"
    output = tmp_path / "scanned-output.pdf"
    document = _document()
    with _pdf() as pdf:
        scan = _pdf(scanned=True)
        try:
            scan.save(source)
        finally:
            scan.close()
    _split(source, document, scanned=True)
    for block in document["pages"][0]["blocks"]:
        if block["structure_role"] == "toc_entry":
            block["metadata"]["toc_entry_text_layer"] = "none"
    validate_document_payload(document)
    document_path = tmp_path / "scanned-document.v1.json"
    document_path.write_text(json.dumps(document), encoding="utf-8")
    shutil.copyfile(source, output)

    plan = plan_toc_replace(
        _translation_items(document),
        source_pdf_path=source,
        document_path=document_path,
        font_path=fonts.SOURCE_HAN_SERIF_SC_REGULAR_FONT_PATH,
    )
    assert plan.pages[0].mode == "scan"
    assert plan.pages[0].replaced()
    result = apply_toc_replace(
        output_pdf_path=output,
        source_pdf_path=source,
        plan=plan,
        page_indices=[0],
    )
    assert result["placed_ids"]["0"]
    title_block = next(
        block
        for block in document["pages"][0]["blocks"]
        if block.get("structure_role") == "toc_entry"
        and block["metadata"].get("toc_entry_title", "").startswith("Introduction")
    )
    assert _region_changed(source, output, title_block["metadata"]["toc_entry_title_lines"][0]["bbox"])
    with fitz.open(output) as pdf:
        # The scan remains an image; vector ink and searchable hidden text are
        # added over the replaced title.
        assert "\u4e2d\u6587\u6807\u9898" in pdf[0].get_text()
        assert "Introduction to the method" not in pdf[0].get_text()
        assert len(pdf[0].get_images()) >= 1
