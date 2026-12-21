from __future__ import annotations

from dataclasses import dataclass

from services.rendering.layout.payload.metrics import VERTICAL_COLLISION_GAP_PT


VERTICAL_COLLISION_MIN_WIDTH_OVERLAP_RATIO = 0.6
VERTICAL_COLLISION_OBSTACLE_MIN_WIDTH_OVERLAP_RATIO = 0.3
VERTICAL_COLLISION_OBSTACLE_MIN_OVERLAP_PT = 12.0
VERTICAL_COLLISION_SOURCE_GAP_TRIGGER_PT = 3.0
VERTICAL_COLLISION_SAFETY_PAD_PT = 2.2
VERTICAL_COLLISION_TIGHT_SOURCE_GAP_PT = 0.8
VERTICAL_COLLISION_FORMULA_SAFETY_PAD_PT = 6.8


@dataclass(frozen=True)
class AdjacentCollisionContext:
    max_height_pt: float
    source_gap_pt: float


def collision_safety_pad_pt(payload: dict, source_gap: float) -> float:
    safety_pad = VERTICAL_COLLISION_SAFETY_PAD_PT
    if source_gap <= VERTICAL_COLLISION_TIGHT_SOURCE_GAP_PT:
        safety_pad = max(safety_pad, 3.4)
    if payload.get("formula_map") or "$" in str(payload.get("translated_text", "") or ""):
        safety_pad = max(safety_pad, VERTICAL_COLLISION_FORMULA_SAFETY_PAD_PT)
    return safety_pad


def boxes_share_column(
    current_bbox: list[float],
    other_bbox: list[float],
    *,
    min_overlap_ratio: float = VERTICAL_COLLISION_MIN_WIDTH_OVERLAP_RATIO,
    min_overlap_pt: float = 0.0,
) -> bool:
    current_left, _current_top, current_right, _current_bottom = current_bbox
    other_left, _other_top, other_right, _other_bottom = other_bbox
    overlap_width = max(0.0, min(current_right, other_right) - max(current_left, other_left))
    if overlap_width <= 0.0:
        return False
    min_width = max(1.0, min(current_right - current_left, other_right - other_left))
    if overlap_width / min_width >= min_overlap_ratio:
        return True
    return min_overlap_pt > 0.0 and overlap_width >= min_overlap_pt


def adjacent_collision_context_for_bbox(
    current: dict,
    next_bbox: list[float],
    *,
    min_overlap_ratio: float = VERTICAL_COLLISION_MIN_WIDTH_OVERLAP_RATIO,
    min_overlap_pt: float = 0.0,
) -> AdjacentCollisionContext | None:
    current_bbox = current["inner_bbox"]
    if not boxes_share_column(
        current_bbox,
        next_bbox,
        min_overlap_ratio=min_overlap_ratio,
        min_overlap_pt=min_overlap_pt,
    ):
        return None

    current_top = float(current_bbox[1])
    current_bottom = float(current_bbox[3])
    next_top = float(next_bbox[1])
    if next_top < current_top:
        return None

    source_gap = next_top - current_bottom
    if source_gap > VERTICAL_COLLISION_SOURCE_GAP_TRIGGER_PT:
        return None

    max_height_pt = next_top - current_top - VERTICAL_COLLISION_GAP_PT - collision_safety_pad_pt(current, source_gap)
    if max_height_pt <= 0:
        return None
    return AdjacentCollisionContext(max_height_pt=max_height_pt, source_gap_pt=source_gap)


def adjacent_collision_context(current: dict, nxt: dict) -> AdjacentCollisionContext | None:
    return adjacent_collision_context_for_bbox(current, nxt["inner_bbox"])


def collision_fit_item(payload: dict) -> dict:
    return {
        **payload["item"],
        "_render_inner_bbox": payload["inner_bbox"],
        "_is_body_text_candidate": payload["is_body"],
        "_dense_small_box": payload["dense_small_box"],
        "_heavy_dense_small_box": payload["heavy_dense_small_box"],
        "_short_body_inherited_font_floor_pt": payload.get("_short_body_inherited_font_floor_pt", 0.0),
    }
