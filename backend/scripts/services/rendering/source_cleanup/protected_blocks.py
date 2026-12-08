from __future__ import annotations

import json
from pathlib import Path

from foundation.config.toc_mode import TOC_MODE_REPLACE
from foundation.config.toc_mode import resolve_toc_mode
from services.document_schema.consumer_reader import block_bbox
from services.document_schema.consumer_reader import block_kind
from services.document_schema.consumer_reader import block_policy_translate
from services.document_schema.consumer_reader import block_text
from services.document_schema.consumer_reader import get_pages


def protected_pages_from_document_path(document_path: Path | None) -> dict[int, list[dict]]:
    if document_path is None or not Path(document_path).exists():
        return {}
    try:
        data = json.loads(Path(document_path).read_text(encoding="utf-8"))
    except Exception:
        return {}
    return protected_pages_from_document(data)


def protected_pages_from_document(data: dict) -> dict[int, list[dict]]:
    protected_pages: dict[int, list[dict]] = {}
    for page in get_pages(data):
        page_index = int(page.get("page_index", page.get("page", 1) - 1) or 0)
        protected_items: list[dict] = []
        for block in page.get("blocks", []) or []:
            if block_should_protect_source(block):
                item = protected_item_from_block(block)
                if item is not None:
                    protected_items.append(item)
            protected_items.extend(protected_symbol_components_from_block(block))
        if protected_items:
            protected_pages[page_index] = protected_items
    return protected_pages


def block_should_protect_source(block: dict) -> bool:
    if (
        str(block.get("structure_role") or "").strip().lower() == "toc_page_label"
        and resolve_toc_mode() != TOC_MODE_REPLACE
    ):
        return False
    if block_kind(block) != "text":
        return False
    if block_policy_translate(block) is not False:
        return False
    bbox = block_bbox(block)
    if len(bbox) != 4 or all(float(value or 0.0) == 0.0 for value in bbox):
        return False
    return bool(block_text(block).strip())


def protected_item_from_block(block: dict) -> dict | None:
    bbox = block_bbox(block)
    if len(bbox) != 4:
        return None
    return {
        "item_id": str(block.get("block_id") or ""),
        "block_kind": "text",
        "block_type": "text",
        "bbox": bbox,
        "source_text": block_text(block),
        "protected_source_text": block_text(block),
        "final_status": "kept_origin",
    }


def protected_symbol_components_from_block(block: dict) -> list[dict]:
    """Keep symbol, separator, formula, and unit glyphs outside description strips."""
    if str(block.get("structure_role") or "").strip().lower() != "symbol_entry":
        return []
    metadata = block.get("metadata") if isinstance(block.get("metadata"), dict) else {}
    raw_boxes = [
        metadata.get("symbol_entry_symbol_bbox"),
        metadata.get("symbol_entry_separator_bbox"),
        *(metadata.get("symbol_entry_formula_bboxes") or []),
        *(metadata.get("symbol_entry_unit_bboxes") or []),
    ]
    protected: list[dict] = []
    for index, box in enumerate(raw_boxes):
        if not isinstance(box, (list, tuple)) or len(box) != 4:
            continue
        if all(float(value or 0.0) == 0.0 for value in box):
            continue
        protected.append(
            {
                "item_id": f"{block.get('block_id', '')}-symbol-component-{index}",
                "block_kind": "text",
                "block_type": "text",
                "bbox": [float(value) for value in box],
                "source_text": "",
                "protected_source_text": "",
                "final_status": "kept_origin",
            }
        )
    return protected


__all__ = [
    "block_should_protect_source",
    "protected_symbol_components_from_block",
    "protected_pages_from_document",
    "protected_pages_from_document_path",
]
