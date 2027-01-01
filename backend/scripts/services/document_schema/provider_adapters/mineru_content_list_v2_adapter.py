from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from services.document_schema import default_block_derived
from services.document_schema.providers import PROVIDER_MINERU_CONTENT_LIST_V2
from services.document_schema.semantics import resolve_translate_academic_footnotes
from services.document_schema.provider_adapters.common import build_block_record
from services.document_schema.provider_adapters.common import build_document_record
from services.document_schema.provider_adapters.common import build_line_records
from services.document_schema.provider_adapters.common import build_page_record
from services.document_schema.provider_adapters.common import build_text_segments
from services.document_schema.provider_adapters.common import normalize_bbox
from services.document_schema.text_flow import classify_text_flow
from services.document_schema.text_flow import line_texts_from_lines
from services.mineru.contracts import MINERU_CONTENT_LIST_V2_FILE_NAME


TEXTUAL_BLOCK_TYPES = {
    "title",
    "paragraph",
    "text",
    "image_caption",
    "table_caption",
    "image_footnote",
    "table_footnote",
    "footnote",
    "page_footnote",
    "ref_text",
    "page_header",
    "page_footer",
    "page_number",
    "page_aside_text",
}


@dataclass(frozen=True)
class _ContentListV2RoleRule:
    layout_role: str = "unknown"
    semantic_role: str = "unknown"
    structure_role: str = ""
    translate: bool = False
    translate_reason: str = ""


_CONTENT_LIST_V2_ROLE_BY_SUBTYPE: dict[str, _ContentListV2RoleRule] = {
    "title": _ContentListV2RoleRule(
        layout_role="title",
        semantic_role="unknown",
        structure_role="title",
        translate=True,
        translate_reason="provider_title_candidate",
    ),
    "body": _ContentListV2RoleRule(
        layout_role="paragraph",
        semantic_role="body",
        structure_role="body",
        translate=True,
        translate_reason="provider_body_whitelist:body",
    ),
    "image_caption": _ContentListV2RoleRule(
        layout_role="caption",
        semantic_role="unknown",
        structure_role="image_caption",
        translate=True,
        translate_reason="provider_caption_whitelist:image_caption",
    ),
    "table_caption": _ContentListV2RoleRule(
        layout_role="caption",
        semantic_role="unknown",
        structure_role="table_caption",
        translate=True,
        translate_reason="provider_caption_whitelist:table_caption",
    ),
    "image_footnote": _ContentListV2RoleRule(
        layout_role="footnote",
        semantic_role="unknown",
        structure_role="footnote",
        translate=True,
        translate_reason="provider_footnote_whitelist:image_footnote",
    ),
    "table_footnote": _ContentListV2RoleRule(
        layout_role="footnote",
        semantic_role="unknown",
        structure_role="footnote",
        translate=True,
        translate_reason="provider_footnote_whitelist:table_footnote",
    ),
    "footnote": _ContentListV2RoleRule(
        layout_role="footnote",
        semantic_role="metadata",
        structure_role="footnote",
        translate=False,
        translate_reason="provider_non_body:footnote",
    ),
    "reference_entry": _ContentListV2RoleRule(
        layout_role="unknown",
        semantic_role="reference",
        structure_role="reference_entry",
        translate=False,
        translate_reason="provider_non_body:reference_entry",
    ),
    "header": _ContentListV2RoleRule(
        layout_role="header",
        semantic_role="metadata",
        structure_role="metadata",
        translate=False,
        translate_reason="provider_non_body:header",
    ),
    "footer": _ContentListV2RoleRule(
        layout_role="footer",
        semantic_role="metadata",
        structure_role="metadata",
        translate=False,
        translate_reason="provider_non_body:footer",
    ),
    "page_number": _ContentListV2RoleRule(
        layout_role="page_number",
        semantic_role="metadata",
        structure_role="metadata",
        translate=False,
        translate_reason="provider_non_body:page_number",
    ),
    "metadata": _ContentListV2RoleRule(
        layout_role="unknown",
        semantic_role="metadata",
        structure_role="metadata",
        translate=False,
        translate_reason="provider_non_body:metadata",
    ),
}


def _content_list_v2_role_rule(
    *,
    raw_type: str,
    block_type: str,
    sub_type: str,
    translate_academic_footnotes: bool = False,
) -> _ContentListV2RoleRule:
    if block_type != "text":
        return _ContentListV2RoleRule(
            translate=False,
            translate_reason=f"provider_non_text:{block_type or 'unknown'}",
        )
    if sub_type == "footnote" and translate_academic_footnotes:
        return _ContentListV2RoleRule(
            layout_role="footnote",
            semantic_role="body",
            structure_role="footnote",
            translate=True,
            translate_reason="provider_academic_footnote_enabled",
        )
    rule = _CONTENT_LIST_V2_ROLE_BY_SUBTYPE.get(sub_type)
    if rule is not None:
        return rule
    return _ContentListV2RoleRule(
        translate=False,
        translate_reason=f"provider_non_body:{sub_type or raw_type.strip().lower() or 'unknown'}",
    )


def _caption_tags_and_derived(raw_type: str) -> tuple[list[str], dict]:
    normalized = raw_type.strip().lower()
    if normalized not in {"image_caption", "table_caption", "image_footnote", "table_footnote"}:
        return [], default_block_derived()
    return (
        ["caption", normalized],
        {
            "role": "caption",
            "by": "provider_rule",
            "confidence": 0.98,
        },
    )


def looks_like_mineru_content_list_v2(payload: dict | list) -> bool:
    if not isinstance(payload, list):
        return False
    if not payload:
        return True
    first_page = payload[0]
    if not isinstance(first_page, list):
        return False
    if not first_page:
        return True
    first_block = first_page[0]
    return isinstance(first_block, dict) and "type" in first_block and "content" in first_block


def build_mineru_content_list_v2_document(
    payload: list,
    document_id: str,
    source_json_path: Path,
    provider_version: str,
    *,
    translate_academic_footnotes: bool | None = None,
) -> dict:
    allow_academic_footnotes = resolve_translate_academic_footnotes(translate_academic_footnotes)
    pages = [
        build_page_spec(
            page,
            page_idx=page_idx,
            translate_academic_footnotes=allow_academic_footnotes,
        )
        for page_idx, page in enumerate(payload)
    ]
    return build_document_record(
        document_id=document_id,
        provider=PROVIDER_MINERU_CONTENT_LIST_V2,
        provider_version=provider_version,
        source_json_path=source_json_path,
        raw_file_key=MINERU_CONTENT_LIST_V2_FILE_NAME.removesuffix(".json"),
        pages=[build_page_record(page) for page in pages],
        notes="Adapted from MinerU content_list_v2 experimental payload.",
    )


MINERU_CONTENT_LIST_V2_NORMALIZED_CANVAS_SIZE = 1000.0


def build_page_spec(
    page: list,
    *,
    page_idx: int,
    translate_academic_footnotes: bool = False,
) -> dict:
    blocks = []
    x1_max = 0.0
    y1_max = 0.0
    for order, block in enumerate(page or []):
        record = build_block_record(
            build_block_spec(
                block,
                page_idx=page_idx,
                order=order,
                translate_academic_footnotes=translate_academic_footnotes,
            )
        )
        blocks.append(record)
        bbox = record["bbox"]
        if len(bbox) == 4:
            x1_max = max(x1_max, float(bbox[2]))
            y1_max = max(y1_max, float(bbox[3]))
    # content_list_v2 bboxes live in a normalized [0, 1000] page canvas rather than
    # tight block bounds; anchoring the canvas floor to 1000 prevents aspect/scale
    # stretching when blocks do not reach the bottom/right page edges.
    page_width = max(MINERU_CONTENT_LIST_V2_NORMALIZED_CANVAS_SIZE, x1_max) if blocks else 0.0
    page_height = max(MINERU_CONTENT_LIST_V2_NORMALIZED_CANVAS_SIZE, y1_max) if blocks else 0.0
    return {
        "page_index": page_idx,
        "width": page_width,
        "height": page_height,
        "unit": "pt",
        "blocks": blocks,
    }


def build_block_spec(
    block: dict,
    *,
    page_idx: int,
    order: int,
    translate_academic_footnotes: bool = False,
) -> dict:
    raw_type = str(block.get("type", "") or "")
    content = block.get("content") or {}
    raw_sub_type = str(
        block.get("sub_type", "")
        or (content.get("list_type", "") if isinstance(content, dict) else "")
        or ""
    )
    bbox = normalize_bbox(block.get("bbox"))
    block_type, sub_type = map_block_kind(raw_type, raw_sub_type=raw_sub_type)
    role_rule = _content_list_v2_role_rule(
        raw_type=raw_type,
        block_type=block_type,
        sub_type=sub_type,
        translate_academic_footnotes=translate_academic_footnotes,
    )
    lines, segments, text = extract_text_structure(block)
    explicit_line_texts = [line.strip() for line in text.splitlines() if line.strip()]
    line_texts = explicit_line_texts if len(explicit_line_texts) >= 2 else line_texts_from_lines(lines)
    text_flow = classify_text_flow(text=text, lines=lines)
    tags, derived = _caption_tags_and_derived(raw_type)
    policy = {
        "translate": role_rule.translate,
        "translate_reason": role_rule.translate_reason,
    }
    return {
        "block_id": f"p{page_idx + 1:03d}-b{order:04d}",
        "page_index": page_idx,
        "order": order,
        "block_type": block_type,
        "sub_type": sub_type,
        "layout_role": role_rule.layout_role,
        "semantic_role": role_rule.semantic_role,
        "structure_role": role_rule.structure_role,
        "policy": policy,
        "bbox": bbox,
        "content": {
            "kind": block_type,
            "text": text,
            **({"line_texts": line_texts, "text_flow": text_flow} if line_texts else {}),
        },
        "text": text,
        "lines": lines,
        "segments": segments,
        "tags": tags,
        "derived": derived,
        "metadata": {
            "raw_sub_type": raw_sub_type,
            "parent_block_id": "",
            "structure_role": role_rule.structure_role,
            "layout_role": role_rule.layout_role,
            "semantic_role": role_rule.semantic_role,
            "policy_translate": bool(policy["translate"]),
        },
        "source": {
            "provider": PROVIDER_MINERU_CONTENT_LIST_V2,
            "raw_page_index": page_idx,
            "raw_type": raw_type,
            "raw_sub_type": raw_sub_type,
            "raw_bbox": bbox,
            "raw_text_excerpt": text[:200],
        },
    }


def map_block_kind(raw_type: str, *, raw_sub_type: str = "") -> tuple[str, str]:
    normalized_raw = raw_type.strip().lower()
    normalized_sub = raw_sub_type.strip().lower()
    if normalized_raw == "ref_text" or normalized_sub == "ref_text":
        return "text", "reference_entry"
    if normalized_raw == "title":
        return "text", "title"
    if normalized_raw == "image_caption":
        return "text", "image_caption"
    if normalized_raw == "table_caption":
        return "text", "table_caption"
    if normalized_raw == "image_footnote":
        return "text", "image_footnote"
    if normalized_raw == "table_footnote":
        return "text", "table_footnote"
    if normalized_raw in {"footnote", "page_footnote"}:
        return "text", "footnote"
    if normalized_raw == "page_aside_text":
        return "text", "metadata"
    if normalized_raw in {"paragraph", "text", "list"}:
        return "text", "body"
    if normalized_raw == "page_header":
        return "text", "header"
    if normalized_raw == "page_footer":
        return "text", "footer"
    if normalized_raw == "page_number":
        return "text", "page_number"
    if normalized_raw == "image":
        return "image", "figure"
    if normalized_raw == "table":
        return "table", "table_body"
    return "unknown", ""


def extract_text_structure(block: dict) -> tuple[list[dict], list[dict], str]:
    raw_type = str(block.get("type", "") or "").strip().lower()
    if raw_type == "list":
        items = (((block.get("content") or {}).get("list_items")) or [])
        segments = []
        for list_item in items:
            for seg in normalize_segments((list_item.get("item_content") or [])):
                segments.append(seg)
        text = " ".join(seg["text"] for seg in segments if seg["text"]).strip()
        line_bbox = normalize_bbox(block.get("bbox"))
        lines = build_line_records(line_bbox, segments)
        return lines, segments, text

    content = block.get("content") or {}
    key_map = {
        "title": "title_content",
        "paragraph": "paragraph_content",
        "text": "text_content",
        "image_caption": "image_caption_content",
        "table_caption": "table_caption_content",
        "image_footnote": "image_footnote_content",
        "table_footnote": "table_footnote_content",
        "footnote": "footnote_content",
        "page_footnote": "page_footnote_content",
        "ref_text": "ref_text_content",
        "page_header": "page_header_content",
        "page_footer": "page_footer_content",
        "page_number": "page_number_content",
        "page_aside_text": "page_aside_text_content",
    }
    raw_segments = []
    if raw_type in TEXTUAL_BLOCK_TYPES and isinstance(content, dict):
        primary_key = key_map.get(raw_type, "")
        raw_segments = (
            content.get(primary_key)
            or content.get("paragraph_content")
            or content.get("text_content")
            or []
        )
    segments = normalize_segments(raw_segments)
    text = " ".join(seg["text"] for seg in segments if seg["text"]).strip()
    line_bbox = normalize_bbox(block.get("bbox"))
    lines = build_line_records(line_bbox, segments)
    return lines, segments, text


def normalize_segments(raw_segments: list[dict]) -> list[dict]:
    segments = []
    for raw in raw_segments or []:
        if not isinstance(raw, dict):
            continue
        raw_type = str(raw.get("type", "") or "text")
        text = str(raw.get("content", "") or "").strip()
        if not text:
            continue
        seg_type = "formula" if raw_type == "equation_inline" else "text"
        segments.extend(build_text_segments(text, raw_type=raw_type, segment_type=seg_type))
    return segments


__all__ = [
    "build_mineru_content_list_v2_document",
    "looks_like_mineru_content_list_v2",
]
