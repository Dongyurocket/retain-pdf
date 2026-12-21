from __future__ import annotations

from difflib import SequenceMatcher
import re
from typing import Any


MIN_NORMALIZED_CHARS = 6
MIN_AREA_OVERLAP_RATIO = 0.50
MIN_HORIZONTAL_OVERLAP_RATIO = 0.70
MIN_VERTICAL_OVERLAP_RATIO = 0.45
MIN_PREFIX_SIMILARITY = 0.82
MIN_WINDOW_SIMILARITY = 0.85
MIN_CONTAINER_AREA_RATIO = 0.95

EXCLUDED_BLOCK_TYPES = frozenset({"formula", "formula_number", "table", "image", "figure"})
EXCLUDED_SUB_TYPES = frozenset(
    {
        "header",
        "footer",
        "page_number",
        "formula",
        "formula_number",
        "table",
        "toc",
        "toc_entry",
        "symbol_entry",
    }
)
_WHITESPACE_RE = re.compile(r"[\s\u3000]+")


def _normalize_text(text: str) -> str:
    return _WHITESPACE_RE.sub("", str(text or "")).lower()


def _valid_bbox(block: dict[str, Any]) -> list[float] | None:
    bbox = block.get("bbox")
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        return None
    try:
        x0, y0, x1, y1 = (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
    except (TypeError, ValueError):
        return None
    if (x1 - x0) <= 1.0 or (y1 - y0) <= 1.0:
        return None
    return [x0, y0, x1, y1]


def _is_dedup_eligible(block: dict[str, Any]) -> bool:
    if not isinstance(block, dict):
        return False
    policy = block.get("policy")
    if not isinstance(policy, dict) or policy.get("translate") is not True:
        return False
    block_type = str(block.get("type", "") or "").strip().lower()
    sub_type = str(block.get("sub_type", "") or "").strip().lower()
    if block_type in EXCLUDED_BLOCK_TYPES or sub_type in EXCLUDED_SUB_TYPES:
        return False
    metadata = block.get("metadata")
    if isinstance(metadata, dict):
        if metadata.get("toc_page") or metadata.get("symbol_page"):
            return False
    return _valid_bbox(block) is not None


def _is_strongly_overlapping(small_bbox: list[float], large_bbox: list[float]) -> bool:
    sx0, sy0, sx1, sy1 = small_bbox
    lx0, ly0, lx1, ly1 = large_bbox
    sw = sx1 - sx0
    sh = sy1 - sy0
    s_area = sw * sh
    l_area = (lx1 - lx0) * (ly1 - ly0)
    if s_area <= 0.0 or l_area < s_area * MIN_CONTAINER_AREA_RATIO:
        return False

    inter_w = min(sx1, lx1) - max(sx0, lx0)
    inter_h = min(sy1, ly1) - max(sy0, ly0)
    if inter_w <= 0.0 or inter_h <= 0.0:
        return False

    if (inter_w / sw) < MIN_HORIZONTAL_OVERLAP_RATIO:
        return False
    if (inter_h / sh) < MIN_VERTICAL_OVERLAP_RATIO:
        return False
    if ((inter_w * inter_h) / s_area) < MIN_AREA_OVERLAP_RATIO:
        return False
    return True


def _is_duplicate_text_contained(small_norm: str, large_norm: str) -> bool:
    if len(small_norm) < MIN_NORMALIZED_CHARS or len(large_norm) < len(small_norm):
        return False
    if small_norm in large_norm:
        return True
    prefix_window = large_norm[: min(len(large_norm), len(small_norm) + 4)]
    if SequenceMatcher(None, small_norm, prefix_window).ratio() >= MIN_PREFIX_SIMILARITY:
        return True
    if len(small_norm) >= 10:
        win = len(small_norm)
        step = max(1, win // 4)
        max_start = max(0, len(large_norm) - win)
        for start in range(0, max_start + 1, step):
            chunk = large_norm[start : start + win]
            if SequenceMatcher(None, small_norm, chunk).ratio() >= MIN_WINDOW_SIMILARITY:
                return True
        if max_start > 0:
            tail = large_norm[max_start : max_start + win]
            if SequenceMatcher(None, small_norm, tail).ratio() >= MIN_WINDOW_SIMILARITY:
                return True
    return False


def _union_bbox(a: list[float], b: list[float]) -> list[float]:
    return [
        round(min(a[0], b[0]), 4),
        round(min(a[1], b[1]), 4),
        round(max(a[2], b[2]), 4),
        round(max(a[3], b[3]), 4),
    ]


def _set_block_bbox(block: dict[str, Any], bbox: list[float]) -> None:
    block["bbox"] = list(bbox)
    geometry = block.get("geometry")
    if isinstance(geometry, dict) and "bbox" in geometry:
        geometry["bbox"] = list(bbox)
    source = block.get("source")
    if isinstance(source, dict) and "raw_bbox" in source:
        source["raw_bbox"] = list(bbox)


def _cleanup_page_references(page: dict[str, Any], dropped_to_kept: dict[str, str]) -> None:
    if not dropped_to_kept:
        return

    def _resolve(bid: str) -> str:
        seen: set[str] = set()
        cur = bid
        while cur in dropped_to_kept and cur not in seen:
            seen.add(cur)
            cur = dropped_to_kept[cur]
        return cur

    reading_order = page.get("reading_order")
    if isinstance(reading_order, list):
        cleaned_order: list[str] = []
        seen_ids: set[str] = set()
        for bid in reading_order:
            resolved = _resolve(str(bid))
            if resolved in dropped_to_kept or resolved in seen_ids:
                continue
            seen_ids.add(resolved)
            cleaned_order.append(resolved)
        page["reading_order"] = cleaned_order

    for block in page.get("blocks", []) or []:
        content = block.get("content")
        if isinstance(content, dict) and isinstance(content.get("related_block_ids"), list):
            updated_related: list[str] = []
            for bid in content["related_block_ids"]:
                resolved = _resolve(str(bid))
                if resolved != block.get("block_id") and resolved not in updated_related:
                    updated_related.append(resolved)
            content["related_block_ids"] = updated_related
        relations = block.get("relations")
        if isinstance(relations, list):
            new_relations = []
            for rel in relations:
                if not isinstance(rel, dict):
                    continue
                target = rel.get("target_block_id")
                if isinstance(target, str) and target in dropped_to_kept:
                    resolved = _resolve(target)
                    if resolved == block.get("block_id"):
                        continue
                    rel = dict(rel)
                    rel["target_block_id"] = resolved
                new_relations.append(rel)
            block["relations"] = new_relations


def deduplicate_overlapping_duplicate_blocks(document: dict[str, Any]) -> dict[str, Any]:
    """Remove redundant OCR sub-blocks strongly overlapping a fuller container block on the same page.

    Safety gates (all required):
    1. Both blocks are translatable non-formula/non-table/non-header/non-toc blocks.
    2. Small block has >= 6 non-whitespace chars.
    3. Strong physical overlap (>=50% area, >=70% width, >=45% height of small block).
    4. Small block text is contained in or >=82% similar to a prefix/window of the container block.
    """
    for page in document.get("pages", []) or []:
        blocks = page.get("blocks")
        if not isinstance(blocks, list) or len(blocks) < 2:
            continue

        eligible_indices: list[int] = []
        bboxes: dict[int, list[float]] = {}
        norms: dict[int, str] = {}
        for idx, block in enumerate(blocks):
            if not _is_dedup_eligible(block):
                continue
            bbox = _valid_bbox(block)
            if bbox is None:
                continue
            norm = _normalize_text(block.get("text", ""))
            if len(norm) < MIN_NORMALIZED_CHARS:
                continue
            eligible_indices.append(idx)
            bboxes[idx] = bbox
            norms[idx] = norm

        if len(eligible_indices) < 2:
            continue

        dropped: set[int] = set()
        dropped_to_kept: dict[str, str] = {}

        # Sort candidates from shortest text / smallest area upward so a sub-block merges into its fullest container.
        ordered_small = sorted(
            eligible_indices,
            key=lambda i: (len(norms[i]), (bboxes[i][2] - bboxes[i][0]) * (bboxes[i][3] - bboxes[i][1]), i),
        )
        for small_idx in ordered_small:
            if small_idx in dropped:
                continue
            small_bbox = bboxes[small_idx]
            small_norm = norms[small_idx]
            best_container: int | None = None
            best_score: tuple[int, float] = (-1, -1.0)
            for large_idx in eligible_indices:
                if large_idx == small_idx or large_idx in dropped:
                    continue
                large_norm = norms[large_idx]
                large_bbox = bboxes[large_idx]
                if len(large_norm) < len(small_norm):
                    continue
                if len(large_norm) == len(small_norm) and large_idx > small_idx:
                    continue
                if not _is_strongly_overlapping(small_bbox, large_bbox):
                    continue
                if not _is_duplicate_text_contained(small_norm, large_norm):
                    continue
                l_area = (large_bbox[2] - large_bbox[0]) * (large_bbox[3] - large_bbox[1])
                score = (len(large_norm), l_area)
                if score > best_score:
                    best_score = score
                    best_container = large_idx

            if best_container is None:
                continue

            dropped.add(small_idx)
            kept_block = blocks[best_container]
            small_block = blocks[small_idx]
            merged_bbox = _union_bbox(bboxes[best_container], small_bbox)
            bboxes[best_container] = merged_bbox
            _set_block_bbox(kept_block, merged_bbox)

            small_id = str(small_block.get("block_id") or "")
            kept_id = str(kept_block.get("block_id") or "")
            if small_id and kept_id:
                dropped_to_kept[small_id] = kept_id
                metadata = kept_block.get("metadata")
                if not isinstance(metadata, dict):
                    metadata = {}
                    kept_block["metadata"] = metadata
                prev = list(metadata.get("deduped_overlapping_block_ids") or [])
                if small_id not in prev:
                    prev.append(small_id)
                metadata["deduped_overlapping_block_ids"] = prev

        if dropped:
            page["blocks"] = [block for idx, block in enumerate(blocks) if idx not in dropped]
            _cleanup_page_references(page, dropped_to_kept)

    return document


__all__ = ["deduplicate_overlapping_duplicate_blocks"]
