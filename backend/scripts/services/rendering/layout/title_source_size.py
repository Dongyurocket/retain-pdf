"""Measure source title sizes so translated titles only shrink to fit."""
from __future__ import annotations

from pathlib import Path
from statistics import median

import fitz

from services.rendering.layout.font_roles import is_title_like_block
from services.rendering.layout.payload.capacity import estimated_required_lines

SOURCE_FONT_SIZE_KEY = "source_font_size_pt"
SOURCE_FONT_SIZE_FROM_KEY = "source_font_size_from"
FALLBACK_LEADING_EM = 0.25
FALLBACK_MIN_PT = 3.0
FALLBACK_MAX_PT = 96.0
FALLBACK_ITERATIONS = 30
TEXT_LAYER_CHAR_RATIO_MIN = 0.5
TEXT_LAYER_CHAR_RATIO_MAX = 2.0


def _visible_chars(text: str) -> int:
    return sum(1 for char in str(text or "") if not char.isspace())


def _bbox(item: dict) -> list[float] | None:
    bbox = item.get("bbox")
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        return None
    try:
        values = [float(value) for value in bbox]
    except (TypeError, ValueError):
        return None
    if values[2] <= values[0] or values[3] <= values[1]:
        return None
    return values


def text_layer_font_size_pt(
    spans: list[tuple[list[float], float, str]],
    item: dict,
) -> float | None:
    """Use the character-weighted median size of source spans inside the OCR box."""
    bbox = _bbox(item)
    if bbox is None:
        return None
    weighted: list[float] = []
    for span_bbox, size, text in spans:
        if len(span_bbox) != 4 or size <= 0:
            continue
        cx = (span_bbox[0] + span_bbox[2]) / 2
        cy = (span_bbox[1] + span_bbox[3]) / 2
        if bbox[0] <= cx <= bbox[2] and bbox[1] <= cy <= bbox[3]:
            weighted.extend([size] * _visible_chars(text))
    source_chars = _visible_chars(item.get("source_text") or "")
    if not weighted or source_chars <= 0:
        return None
    ratio = len(weighted) / source_chars
    if not TEXT_LAYER_CHAR_RATIO_MIN <= ratio <= TEXT_LAYER_CHAR_RATIO_MAX:
        return None
    return round(float(median(weighted)), 2)


def fitted_source_font_size_pt(item: dict) -> float | None:
    """Estimate the source size from OCR text and its original bounding box."""
    bbox = _bbox(item)
    text = str(item.get("source_text") or "").strip()
    if bbox is None or not text:
        return None
    height = bbox[3] - bbox[1]
    low, high, best = FALLBACK_MIN_PT, FALLBACK_MAX_PT, None
    for _ in range(FALLBACK_ITERATIONS):
        mid = (low + high) / 2
        lines = estimated_required_lines(bbox, text, [], mid)
        needed = lines * mid + (lines - 1) * mid * FALLBACK_LEADING_EM
        if needed <= height:
            best, low = mid, mid
        else:
            high = mid
    return round(best, 2) if best is not None else None


def title_source_font_size_pt(item: dict) -> float | None:
    if not is_title_like_block(item):
        return None
    try:
        measured = float(item.get(SOURCE_FONT_SIZE_KEY) or 0.0)
    except (TypeError, ValueError):
        measured = 0.0
    if measured > 0:
        return measured
    return fitted_source_font_size_pt(item)


def _page_spans(page: fitz.Page) -> list[tuple[list[float], float, str]]:
    spans: list[tuple[list[float], float, str]] = []
    for block in page.get_text("dict").get("blocks", []):
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                text = str(span.get("text") or "")
                if text.strip():
                    spans.append(
                        (
                            list(span.get("bbox") or [0, 0, 0, 0]),
                            float(span.get("size") or 0.0),
                            text,
                        )
                    )
    return spans


def annotate_title_source_font_sizes(
    translated_pages: dict[int, list[dict]],
    source_pdf_path: Path | str | None,
) -> dict[str, int]:
    """Annotate selected title items from the PDF text layer, with a geometry fallback."""
    stats = {"pdf": 0, "fit": 0, "none": 0}
    title_pages = {
        int(page_idx): [
            item
            for item in items or []
            if isinstance(item, dict) and is_title_like_block(item)
        ]
        for page_idx, items in translated_pages.items()
    }
    title_pages = {page_idx: items for page_idx, items in title_pages.items() if items}
    if not title_pages:
        return stats

    document = None
    if source_pdf_path is not None and Path(source_pdf_path).is_file():
        try:
            document = fitz.open(source_pdf_path)
        except Exception as exc:  # noqa: BLE001 - use the geometry fallback
            print(
                f"title source font: cannot open {source_pdf_path}: "
                f"{type(exc).__name__}: {exc}",
                flush=True,
            )
    try:
        for page_idx, items in sorted(title_pages.items()):
            spans: list[tuple[list[float], float, str]] = []
            if document is not None and 0 <= page_idx < len(document):
                try:
                    spans = _page_spans(document[page_idx])
                except Exception as exc:  # noqa: BLE001 - use the geometry fallback
                    print(
                        f"title source font: page {page_idx + 1} text layer failed: "
                        f"{type(exc).__name__}: {exc}",
                        flush=True,
                    )
            for item in items:
                size = text_layer_font_size_pt(spans, item) if spans else None
                origin = "pdf"
                if size is None:
                    size, origin = fitted_source_font_size_pt(item), "fit"
                if size is None:
                    stats["none"] += 1
                    continue
                item[SOURCE_FONT_SIZE_KEY] = size
                item[SOURCE_FONT_SIZE_FROM_KEY] = origin
                stats[origin] += 1
    finally:
        if document is not None:
            document.close()
    return stats


__all__ = [
    "SOURCE_FONT_SIZE_FROM_KEY",
    "SOURCE_FONT_SIZE_KEY",
    "annotate_title_source_font_sizes",
    "fitted_source_font_size_pt",
    "text_layer_font_size_pt",
    "title_source_font_size_pt",
]
