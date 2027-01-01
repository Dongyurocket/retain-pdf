from __future__ import annotations

from pathlib import Path
import re
from typing import Callable

from services.document_schema.formula_number_ocr import attach_formula_numbers_from_page_images
from services.document_schema.formula_numbers import attach_formula_numbers_from_pdf_text
from services.document_schema.formula_numbers import repair_formula_number_separators
from services.document_schema.overlap_dedup import deduplicate_overlapping_duplicate_blocks
from services.document_schema.toc import build_toc_entries


BuildLinesFn = Callable[..., list]
TightenBBoxFn = Callable[..., list[float]]


def _default_paddle_geometry_helpers() -> tuple[BuildLinesFn, TightenBBoxFn]:
    from services.document_schema.provider_adapters.paddle.content_extract import build_lines as build_paddle_lines
    from services.document_schema.provider_adapters.paddle.content_extract import (
        tighten_text_bbox as tighten_paddle_text_bbox,
    )

    return build_paddle_lines, tighten_paddle_text_bbox

REFERENCE_HEADING_SET = frozenset(
    {
        "reference",
        "references",
        "references and notes",
        "bibliography",
        "works cited",
        "literature cited",
        "参考文献",
        "引用文献",
        "参考书目",
        "文献目录",
    }
)


def normalize_reference_heading_text(text: str) -> str:
    lowered = " ".join((text or "").split()).lower().replace("&", " and ")
    lowered = re.sub(r"^\s*[\[(（【]?\s*\d+\s*[.)、:：）】]?\s*", "", lowered)
    return " ".join(
        re.sub(
            r"[^a-z\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U000323af ]+",
            " ",
            lowered,
        ).split()
    )


def looks_like_reference_heading_text(text: str) -> bool:
    normalized = normalize_reference_heading_text(text)
    return bool(normalized) and normalized in REFERENCE_HEADING_SET


def scale_bbox(value: list[float], scale_x: float, scale_y: float) -> list[float]:
    if not isinstance(value, list) or len(value) != 4:
        return value
    return [
        round(float(value[0]) * scale_x, 3),
        round(float(value[1]) * scale_y, 3),
        round(float(value[2]) * scale_x, 3),
        round(float(value[3]) * scale_y, 3),
    ]


def scale_point_list(value: list, scale_x: float, scale_y: float) -> list:
    if not isinstance(value, list):
        return value
    scaled = []
    for item in value:
        if isinstance(item, (list, tuple)) and len(item) == 2:
            scaled.append([round(float(item[0]) * scale_x, 3), round(float(item[1]) * scale_y, 3)])
        else:
            scaled.append(item)
    return scaled


def rescale_document_geometry_to_pdf(document: dict, source_pdf_path: Path) -> dict:
    import fitz

    pdf = fitz.open(source_pdf_path)
    try:
        pages = document.get("pages", []) or []
        for page_index, page in enumerate(pages):
            if page_index >= len(pdf):
                break
            pdf_page = pdf[page_index]
            pdf_w = float(pdf_page.rect.width)
            pdf_h = float(pdf_page.rect.height)
            raw_w = float(page.get("width", 0) or 0)
            raw_h = float(page.get("height", 0) or 0)
            if raw_w <= 0 or raw_h <= 0:
                page["width"] = pdf_w
                page["height"] = pdf_h
                continue
            scale_x = pdf_w / raw_w
            scale_y = pdf_h / raw_h
            page["width"] = pdf_w
            page["height"] = pdf_h
            for block in page.get("blocks", []) or []:
                block["bbox"] = scale_bbox(block.get("bbox", []), scale_x, scale_y)
                geometry = block.get("geometry")
                if isinstance(geometry, dict) and "bbox" in geometry:
                    geometry["bbox"] = scale_bbox(geometry["bbox"], scale_x, scale_y)
                for line in block.get("lines", []) or []:
                    line["bbox"] = scale_bbox(line.get("bbox", []), scale_x, scale_y)
                    for span in line.get("spans", []) or []:
                        span["bbox"] = scale_bbox(span.get("bbox", []), scale_x, scale_y)
                for segment in block.get("segments", []) or []:
                    if isinstance(segment, dict):
                        segment["bbox"] = scale_bbox(segment.get("bbox", []), scale_x, scale_y)
                source = block.get("source") or {}
                if source:
                    source["raw_bbox"] = scale_bbox(source.get("raw_bbox", []), scale_x, scale_y)
                metadata = block.get("metadata") or {}
                if metadata:
                    metadata["raw_polygon"] = scale_point_list(metadata.get("raw_polygon", []), scale_x, scale_y)
                    metadata["layout_det_polygon"] = scale_point_list(
                        metadata.get("layout_det_polygon", []),
                        scale_x,
                        scale_y,
                    )
        attach_formula_numbers_from_pdf_text(document, pdf)
        attach_formula_numbers_from_page_images(document, pdf)
        repair_formula_number_separators(document)
    finally:
        pdf.close()
    return document


def _scanned_page_indices_for_pdf(source_pdf_path: Path | None) -> set[int]:
    if source_pdf_path is None or not Path(source_pdf_path).is_file():
        return set()
    try:
        import fitz
    except Exception:
        return set()
    scanned: set[int] = set()
    try:
        with fitz.open(source_pdf_path) as pdf:
            for page_idx in range(len(pdf)):
                page = pdf[page_idx]
                if not page.get_text("words"):
                    scanned.add(page_idx)
                    continue
                page_area = max(float(page.rect.width) * float(page.rect.height), 1.0)
                page_width = max(float(page.rect.width), 1.0)
                try:
                    infos = list(page.get_image_info(hashes=False, xrefs=False))
                except Exception:
                    infos = []
                wide_rects: list[fitz.Rect] = []
                is_large = False
                for info in infos:
                    try:
                        rect = fitz.Rect(info.get("bbox")) & page.rect
                    except Exception:
                        continue
                    if rect.is_empty:
                        continue
                    area = max(0.0, rect.width) * max(0.0, rect.height)
                    if area / page_area >= 0.75:
                        is_large = True
                        break
                    if rect.width / page_width >= 0.60:
                        wide_rects.append(rect)
                if not is_large and len(wide_rects) >= 8:
                    merged: list[fitz.Rect] = []
                    for rect in sorted(wide_rects, key=lambda r: (round(r.y0, 3), round(r.x0, 3))):
                        if merged and rect.y0 <= merged[-1].y1 + 1.0:
                            merged[-1].include_rect(rect)
                        else:
                            merged.append(fitz.Rect(rect))
                    covered = sum(max(0.0, r.width) * max(0.0, r.height) for r in merged)
                    if covered / page_area >= 0.65:
                        is_large = True
                if is_large:
                    scanned.add(page_idx)
    except Exception:
        return set()
    return scanned


def post_rescale_rebuild_text_geometry(
    document: dict,
    *,
    build_lines: BuildLinesFn | None = None,
    tighten_text_bbox: TightenBBoxFn | None = None,
    source_pdf_path: Path | None = None,
) -> dict:
    if build_lines is None or tighten_text_bbox is None:
        default_build_lines, default_tighten_bbox = _default_paddle_geometry_helpers()
        if build_lines is None:
            build_lines = default_build_lines
        if tighten_text_bbox is None:
            tighten_text_bbox = default_tighten_bbox
    scanned_pages = _scanned_page_indices_for_pdf(source_pdf_path)
    for page_order, page in enumerate(document.get("pages", []) or []):
        page_index = int(page.get("page_index", page_order))
        is_scanned_page = page_index in scanned_pages
        for block in page.get("blocks", []) or []:
            block_type = str(block.get("type", "") or "")
            sub_type = str(block.get("sub_type", "") or "")
            text = str(block.get("text", "") or "")
            raw_label = str((block.get("source") or {}).get("raw_type", "") or "")
            original_bbox = list(block.get("bbox", []) or [])
            has_provider_segment_bbox = any(
                isinstance(segment, dict)
                and len(segment.get("bbox", []) or []) == 4
                and str(segment.get("bbox_precision", "") or "") == "provider_layout"
                for segment in block.get("segments", []) or []
            )
            has_provider_lines = any(
                isinstance(line, dict)
                and str(line.get("bbox_precision", "") or "") == "provider_layout"
                for line in block.get("lines", []) or []
            )
            if has_provider_segment_bbox or has_provider_lines or is_scanned_page:
                tightened_bbox = original_bbox
            else:
                tightened_bbox = tighten_text_bbox(
                    bbox=original_bbox,
                    text=text,
                    block_type=block_type,
                    sub_type=sub_type,
                )
            if tightened_bbox != original_bbox:
                block["bbox"] = tightened_bbox
                geometry = block.get("geometry")
                if isinstance(geometry, dict) and "bbox" in geometry:
                    geometry["bbox"] = list(tightened_bbox)
                source_payload = block.get("source") or {}
                if source_payload:
                    source_payload["raw_bbox"] = tightened_bbox
                metadata = block.get("metadata") or {}
                metadata["provider_bbox_tightened"] = True
                metadata["provider_bbox_original"] = original_bbox
                block["metadata"] = metadata
            if has_provider_lines:
                rebuilt_lines = [line for line in block.get("lines", []) or [] if isinstance(line, dict)]
            else:
                rebuilt_lines = build_lines(
                    bbox=block.get("bbox", []),
                    segments=block.get("segments", []) or [],
                    text=text,
                    raw_label=raw_label,
                    block_type=block_type,
                    sub_type=sub_type,
                )
            if rebuilt_lines:
                if not has_provider_lines:
                    block["lines"] = rebuilt_lines
                content = block.get("content") or {}
                if str(block.get("structure_role", "") or "").strip().lower() == "table_of_contents":
                    line_texts = content.get("line_texts") or []
                    if isinstance(line_texts, list):
                        toc_entries = build_toc_entries(
                            lines=rebuilt_lines,
                            line_texts=[str(line) for line in line_texts],
                        )
                        if toc_entries:
                            content["toc_entries"] = toc_entries
                            content["text_flow"] = "preserve_lines"
                            block["content"] = content
    if source_pdf_path is not None:
        import fitz

        from services.document_schema.empty_text import inspect_empty_body
        from services.document_schema.pdf_text_recovery import recover_corrupted_pdf_text
        from services.document_schema.symbol_pages import split_symbol_blocks_with_text_layer
        from services.document_schema.toc_pages import split_toc_blocks_with_text_layer

        pdf = fitz.open(source_pdf_path)
        try:
            recover_corrupted_pdf_text(document, pdf)
            inspect_empty_body(document, pdf)
            split_toc_blocks_with_text_layer(document, pdf)
            split_symbol_blocks_with_text_layer(document, pdf)
        finally:
            pdf.close()
    return document


def _block_is_reference_heading_candidate(block: dict) -> bool:
    structure_role = str(block.get("structure_role", "") or "").strip().lower()
    metadata = block.get("metadata") if isinstance(block.get("metadata"), dict) else {}
    if structure_role == "reference_heading":
        return True
    if bool(metadata.get("ancillary_tail_heading")):
        return True
    tags = {str(tag or "").strip().lower() for tag in (block.get("tags") or [])}
    if "reference_heading" in tags:
        return True
    text = str(block.get("text") or (block.get("content") or {}).get("text") or "").strip()
    if not looks_like_reference_heading_text(text):
        return False
    block_type = str(block.get("type", "") or "").strip().lower()
    sub_type = str(block.get("sub_type", "") or "").strip().lower()
    layout_role = str(block.get("layout_role", "") or "").strip().lower()
    raw_type = str(((block.get("source") or {}).get("raw_type") if isinstance(block.get("source"), dict) else "") or "").strip().lower()
    return (
        block_type == "title"
        or sub_type in {"title", "heading"}
        or layout_role in {"title", "heading"}
        or raw_type in {"title", "paragraph_title", "doc_title"}
    )


def attach_reference_heading_markers(document: dict) -> dict:
    """Preserve `structure_role='reference_heading'` on reference section headings and populate `markers.reference_start`."""
    markers = document.setdefault("markers", {})
    if not isinstance(markers, dict):
        markers = {}
        document["markers"] = markers
    reference_start = markers.get("reference_start")

    for page_order, page in enumerate(document.get("pages", []) or []):
        page_index = int(page.get("page_index", page_order))
        for block_order, block in enumerate(page.get("blocks", []) or []):
            if not isinstance(block, dict):
                continue
            if not _block_is_reference_heading_candidate(block):
                continue
            block["structure_role"] = "reference_heading"
            metadata = block.get("metadata")
            if isinstance(metadata, dict):
                metadata["structure_role"] = "reference_heading"
            tags = list(block.get("tags") or [])
            if "reference_heading" not in {str(tag).strip().lower() for tag in tags}:
                tags.append("reference_heading")
                block["tags"] = tags
            if reference_start is None:
                order_value = block.get("order", block_order)
                try:
                    order_int = int(order_value)
                except Exception:
                    order_int = block_order
                reference_start = {
                    "page_index": page_index,
                    "block_id": str(block.get("block_id") or f"p{page_index + 1:03d}-b{order_int:04d}"),
                    "order": order_int,
                }
                markers["reference_start"] = reference_start
    return document


def postprocess_normalized_document(
    document: dict,
    *,
    source_pdf_path: Path | None = None,
    build_lines: BuildLinesFn | None = None,
    tighten_text_bbox: TightenBBoxFn | None = None,
    deduplicate_overlaps: bool = True,
    attach_reference_markers: bool = True,
) -> dict:
    """Unified provider-agnostic postprocessing for normalized `document.v1` payloads."""
    if source_pdf_path is not None and Path(source_pdf_path).is_file():
        document = rescale_document_geometry_to_pdf(document, Path(source_pdf_path))
        document = post_rescale_rebuild_text_geometry(
            document,
            build_lines=build_lines,
            tighten_text_bbox=tighten_text_bbox,
            source_pdf_path=Path(source_pdf_path),
        )
    if deduplicate_overlaps:
        document = deduplicate_overlapping_duplicate_blocks(document)
    if attach_reference_markers:
        document = attach_reference_heading_markers(document)
    return document


__all__ = [
    "REFERENCE_HEADING_SET",
    "attach_reference_heading_markers",
    "looks_like_reference_heading_text",
    "normalize_reference_heading_text",
    "post_rescale_rebuild_text_geometry",
    "postprocess_normalized_document",
    "rescale_document_geometry_to_pdf",
    "scale_bbox",
    "scale_point_list",
]
