from __future__ import annotations

from pathlib import Path

from services.document_schema import default_block_derived
from services.document_schema.providers import PROVIDER_MINERU_CONTENT_LIST_V2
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
    "page_header",
    "page_footer",
    "page_number",
    "page_aside_text",
}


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
) -> dict:
    pages = [build_page_spec(page, page_idx=page_idx) for page_idx, page in enumerate(payload)]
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


def build_page_spec(page: list, *, page_idx: int) -> dict:
    blocks = []
    x1_max = 0.0
    y1_max = 0.0
    for order, block in enumerate(page or []):
        record = build_block_record(build_block_spec(block, page_idx=page_idx, order=order))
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


def build_block_spec(block: dict, *, page_idx: int, order: int) -> dict:
    raw_type = str(block.get("type", "") or "")
    bbox = normalize_bbox(block.get("bbox"))
    block_type, sub_type = map_block_kind(raw_type)
    lines, segments, text = extract_text_structure(block)
    explicit_line_texts = [line.strip() for line in text.splitlines() if line.strip()]
    line_texts = explicit_line_texts if len(explicit_line_texts) >= 2 else line_texts_from_lines(lines)
    text_flow = classify_text_flow(text=text, lines=lines)
    return {
        "block_id": f"p{page_idx + 1:03d}-b{order:04d}",
        "page_index": page_idx,
        "order": order,
        "block_type": block_type,
        "sub_type": sub_type,
        "bbox": bbox,
        "content": {
            "kind": block_type,
            "text": text,
            **({"line_texts": line_texts, "text_flow": text_flow} if line_texts else {}),
        },
        "text": text,
        "lines": lines,
        "segments": segments,
        "tags": [],
        "derived": default_block_derived(),
        "metadata": {
            "raw_sub_type": "",
            "parent_block_id": "",
        },
        "source": {
            "provider": PROVIDER_MINERU_CONTENT_LIST_V2,
            "raw_page_index": page_idx,
            "raw_type": raw_type,
            "raw_sub_type": "",
            "raw_bbox": bbox,
            "raw_text_excerpt": text[:200],
        },
    }


def map_block_kind(raw_type: str) -> tuple[str, str]:
    if raw_type == "title":
        return "text", "title"
    if raw_type in {"paragraph", "page_aside_text", "list"}:
        return "text", "body"
    if raw_type == "page_header":
        return "text", "header"
    if raw_type == "page_footer":
        return "text", "footer"
    if raw_type == "page_number":
        return "text", "page_number"
    if raw_type == "image":
        return "image", "figure"
    return "unknown", ""


def extract_text_structure(block: dict) -> tuple[list[dict], list[dict], str]:
    raw_type = str(block.get("type", "") or "")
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
        "page_header": "page_header_content",
        "page_footer": "page_footer_content",
        "page_number": "page_number_content",
        "page_aside_text": "page_aside_text_content",
    }
    raw_segments = content.get(key_map.get(raw_type, ""), []) if raw_type in TEXTUAL_BLOCK_TYPES else []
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
