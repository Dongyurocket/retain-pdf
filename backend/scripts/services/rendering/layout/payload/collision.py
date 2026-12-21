from __future__ import annotations

from services.rendering.layout.payload.collision_context import AdjacentCollisionContext
from services.rendering.layout.payload.collision_context import VERTICAL_COLLISION_OBSTACLE_MIN_OVERLAP_PT
from services.rendering.layout.payload.collision_context import VERTICAL_COLLISION_OBSTACLE_MIN_WIDTH_OVERLAP_RATIO
from services.rendering.layout.payload.collision_context import adjacent_collision_context
from services.rendering.layout.payload.collision_context import adjacent_collision_context_for_bbox
from services.rendering.layout.payload.collision_context import boxes_share_column
from services.rendering.layout.payload.collision_context import collision_fit_item
from services.rendering.layout.payload.metrics import estimated_render_height_pt
from services.rendering.layout.payload.fit_vertical import fit_block_to_vertical_limit
from services.rendering.policy import typography_policy as typography


VERTICAL_COLLISION_TRIGGER_RATIO = 0.9


def _nearest_lower_column_context(
    index: int,
    ordered_payloads: list[dict],
    obstacle_bboxes: list[list[float]] | None = None,
) -> AdjacentCollisionContext | None:
    current = ordered_payloads[index]
    current_bbox = current["inner_bbox"]
    best: AdjacentCollisionContext | None = None
    for nxt in ordered_payloads[index + 1 :]:
        next_bbox = nxt["inner_bbox"]
        if not boxes_share_column(current_bbox, next_bbox):
            continue
        context = adjacent_collision_context(current, nxt)
        if context is not None and (best is None or context.max_height_pt < best.max_height_pt):
            best = context
        # First same-column block below `current` bounds it vertically.
        break
    for obstacle in obstacle_bboxes or []:
        if not isinstance(obstacle, (list, tuple)) or len(obstacle) != 4:
            continue
        if float(obstacle[1]) < float(current_bbox[1]):
            continue
        context = adjacent_collision_context_for_bbox(
            current,
            [float(v) for v in obstacle],
            min_overlap_ratio=VERTICAL_COLLISION_OBSTACLE_MIN_WIDTH_OVERLAP_RATIO,
            min_overlap_pt=VERTICAL_COLLISION_OBSTACLE_MIN_OVERLAP_PT,
        )
        if context is not None and (best is None or context.max_height_pt < best.max_height_pt):
            best = context
    return best


def mark_adjacent_collision_risk(
    ordered_payloads: list[dict],
    *,
    obstacle_bboxes: list[list[float]] | None = None,
) -> None:
    for index, current in enumerate(ordered_payloads):
        context = _nearest_lower_column_context(index, ordered_payloads, obstacle_bboxes=obstacle_bboxes)
        if context is None:
            continue

        estimated_height = estimated_render_height_pt(
            current["inner_bbox"],
            current["translated_text"],
            current["formula_map"],
            current["font_size_pt"],
            current["leading_em"],
        )
        if estimated_height <= context.max_height_pt * VERTICAL_COLLISION_TRIGGER_RATIO:
            continue

        if _has_unified_body_font(current):
            tightened_leading = round(
                max(typography.BODY_COLLISION_UNIFIED_MIN_LEADING_EM, min(float(current["leading_em"]), 0.56)),
                2,
            )
            current["leading_em"] = tightened_leading
            reestimated_height = estimated_render_height_pt(
                current["inner_bbox"],
                current["translated_text"],
                current["formula_map"],
                current["font_size_pt"],
                tightened_leading,
            )
            box_height = max(1.0, float(current["inner_bbox"][3]) - float(current["inner_bbox"][1]))
            severe_overflow = (
                reestimated_height > context.max_height_pt * 1.65
                or (
                    box_height < float(current["font_size_pt"]) * 1.15
                    and reestimated_height > context.max_height_pt * 1.25
                )
            )
            if not severe_overflow:
                current["_body_collision_leading_only"] = True
                continue

        current["adjacent_collision_risk"] = True
        fitted_font_size, fitted_leading = fit_block_to_vertical_limit(
            collision_fit_item(current),
            current["translated_text"],
            current["formula_map"],
            current["font_size_pt"],
            current["leading_em"],
            context.max_height_pt,
            page_body_font_size_pt=current["page_body_font_size_pt"],
        )
        current["font_size_pt"] = fitted_font_size
        current["leading_em"] = fitted_leading
        current["prefer_typst_fit"] = True
        _remember_adjacent_height_limit(current, context.max_height_pt)


def _has_unified_body_font(payload: dict) -> bool:
    if not payload.get("is_body"):
        return False
    page_font = float(payload.get("page_body_font_size_pt") or 0.0)
    font = float(payload.get("font_size_pt") or 0.0)
    return page_font > 0 and abs(font - page_font) <= typography.BODY_COLLISION_UNIFIED_FONT_TOLERANCE_PT


def _remember_adjacent_height_limit(payload: dict, max_height_pt: float) -> None:
    previous_limit = payload.get("adjacent_available_height_pt")
    if previous_limit is None or max_height_pt < previous_limit:
        payload["adjacent_available_height_pt"] = max(6.0, max_height_pt)
