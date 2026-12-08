from __future__ import annotations

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from services.translation.core.ocr.json_extractor import extract_text_items
from services.translation.core.text_rules import structure_style_hint
from services.translation.services.terms import symbol_terms_from_translations


def _block(index: int, text: str, *, role: str, metadata: dict | None = None) -> dict:
    bbox = [10.0, 10.0 + index * 30, 190.0, 30.0 + index * 30]
    return {
        "block_id": f"p001-b{index:04d}",
        "page_index": 0,
        "order": index,
        "reading_order": index,
        "type": "text",
        "sub_type": "nomenclature" if role == "symbol_entry" else "body",
        "bbox": bbox,
        "geometry": {"bbox": bbox},
        "text": text,
        "lines": [],
        "segments": [],
        "content": {"kind": "text", "text": text},
        "layout_role": "list_item" if role == "symbol_entry" else "paragraph",
        "semantic_role": "unknown" if role == "symbol_entry" else "body",
        "structure_role": role,
        "policy": {"translate": True, "translate_reason": "test"},
        "provenance": {
            "provider": "test",
            "raw_label": "text",
            "raw_sub_type": "",
            "raw_bbox": bbox,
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
        "metadata": dict(metadata or {}),
        "source": {"provider": "test"},
    }


def _document() -> dict:
    return {
        "schema": "normalized_document_v1",
        "schema_version": "1.1",
        "document_id": "symbol-terms-test",
        "source": {"provider": "test"},
        "page_count": 1,
        "pages": [
            {
                "page_index": 0,
                "page": 1,
                "width": 200.0,
                "height": 200.0,
                "unit": "pt",
                "blocks": [
                    _block(
                        0,
                        "drag coefficient",
                        role="symbol_entry",
                        metadata={
                            "symbol_entry_kind": "symbol",
                            "symbol_entry_symbol": "C_D",
                            "symbol_entry_description": "drag coefficient",
                            "symbol_entry_unit": "",
                            "fixed_translation_term_source": "drag coefficient",
                        },
                    ),
                    _block(
                        1,
                        "Reynolds number",
                        role="symbol_entry",
                        metadata={
                            "symbol_entry_kind": "symbol",
                            "symbol_entry_symbol": "Re",
                            "symbol_entry_description": "Reynolds number",
                            "symbol_entry_unit": "",
                            "fixed_translation_term_source": "Reynolds number",
                        },
                    ),
                    _block(
                        2,
                        "Subscripts",
                        role="symbol_entry",
                        metadata={
                            "symbol_entry_kind": "group",
                            "symbol_entry_description": "Subscripts",
                        },
                    ),
                    _block(3, "body", role="body"),
                ],
            }
        ],
        "derived": {},
        "markers": {},
    }


def test_symbol_entry_extraction_translates_only_descriptions_and_bridges_metadata():
    document = _document()
    items = extract_text_items(document, 0)
    symbol_items = [item for item in items if item.structure_role == "symbol_entry"]
    assert [item.text for item in symbol_items] == ["drag coefficient", "Reynolds number", "Subscripts"]
    assert symbol_items[0].metadata["symbol_entry_symbol"] == "C_D"
    assert symbol_items[0].metadata["symbol_entry_description"] == "drag coefficient"
    assert symbol_items[0].metadata["symbol_entry_unit"] == ""
    assert symbol_items[0].metadata["fixed_translation_term_source"] == "drag coefficient"
    assert "Translate only the concise definition" in structure_style_hint(
        {"structure_role": "symbol_entry"}
    )


def test_translated_symbol_descriptions_become_terms_and_skip_degenerate_entries():
    translated_pages = {
        0: [
            {
                "item_id": "p001-b000",
                "structure_role": "symbol_entry",
                "source_text": "drag coefficient",
                "translated_text": "阻力系数。",
                "final_status": "translated",
                "metadata": {
                    "symbol_entry_kind": "symbol",
                    "symbol_entry_description": "drag coefficient",
                    "fixed_translation_term_source": "drag coefficient",
                },
            },
            {
                "item_id": "p001-b001",
                "structure_role": "symbol_entry",
                "source_text": "Reynolds number",
                "translated_text": "雷诺数",
                "final_status": "translated",
                "metadata": {
                    "symbol_entry_kind": "symbol",
                    "symbol_entry_description": "Reynolds number",
                    "fixed_translation_term_source": "Reynolds number",
                },
            },
            {
                "item_id": "p001-b002",
                "structure_role": "symbol_entry",
                "source_text": "Subscripts",
                "translated_text": "下标",
                "final_status": "translated",
                "metadata": {"symbol_entry_kind": "group"},
            },
            {
                "item_id": "p001-b003",
                "structure_role": "symbol_entry",
                "source_text": "Re",
                "translated_text": "雷诺数",
                "final_status": "translated",
                "metadata": {
                    "symbol_entry_kind": "symbol",
                    "fixed_translation_term_source": "Re",
                },
            },
            {
                "item_id": "p001-b004",
                "structure_role": "symbol_entry",
                "source_text": "",
                "translated_text": "空",
                "final_status": "translated",
                "metadata": {"symbol_entry_kind": "symbol"},
            },
            {
                "item_id": "p001-b005",
                "structure_role": "symbol_entry",
                "source_text": "reference area",
                "translated_text": "",
                "final_status": "kept_origin",
                "metadata": {"symbol_entry_kind": "symbol"},
            },
        ]
    }

    terms = symbol_terms_from_translations(
        translated_pages,
        glossary_entries=[{"source": "Reynolds number", "target": "雷诺数"}],
    )
    assert terms == [
        {
            "source": "drag coefficient",
            "target": "阻力系数",
            "level": "preferred",
            "match_mode": "case_insensitive",
            "note": "symbol table description",
        }
    ]


def test_symbol_terms_deduplicate_sources_and_ignore_unchanged_translations():
    translated_pages = {
        0: [
            {
                "structure_role": "symbol_entry",
                "source_text": "angle of attack",
                "translated_text": "攻角",
                "final_status": "translated",
                "metadata": {"symbol_entry_kind": "symbol"},
            },
            {
                "structure_role": "symbol_entry",
                "source_text": "Angle of attack",
                "translated_text": "迎角",
                "final_status": "translated",
                "metadata": {"symbol_entry_kind": "symbol"},
            },
            {
                "structure_role": "symbol_entry",
                "source_text": "speed of light",
                "translated_text": "speed of light",
                "final_status": "translated",
                "metadata": {"symbol_entry_kind": "symbol"},
            },
        ]
    }
    terms = symbol_terms_from_translations(translated_pages)
    assert [(term["source"], term["target"]) for term in terms] == [("angle of attack", "攻角")]
