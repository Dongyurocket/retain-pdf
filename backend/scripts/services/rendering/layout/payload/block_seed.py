from __future__ import annotations

from services.rendering.layout.payload.block_seed_body_policy import relax_wide_aspect_body_leading
from services.rendering.layout.payload.block_seed_metrics import collect_page_seed_metrics
from services.rendering.layout.payload.block_seed_payload_factory import build_seed_payload_for_item
from services.rendering.layout.payload.shared import get_render_protected_text


_relax_wide_aspect_body_leading = relax_wide_aspect_body_leading
_collect_page_seed_metrics = collect_page_seed_metrics


def collect_non_translated_obstacle_bboxes(translated_items: list[dict]) -> list[list[float]]:
    obstacles: list[list[float]] = []
    for item in translated_items or []:
        if not isinstance(item, dict):
            continue
        bbox = item.get("bbox", [])
        if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
            continue
        if get_render_protected_text(item):
            continue
        x0, y0, x1, y1 = (float(value) for value in bbox)
        if x1 > x0 and y1 > y0:
            obstacles.append([x0, y0, x1, y1])
    return obstacles


def build_block_payloads(
    translated_items: list[dict],
    *,
    page_width: float | None = None,
    page_height: float | None = None,
) -> tuple[list[dict], float]:
    metrics = collect_page_seed_metrics(translated_items, page_width=page_width)
    obstacle_bboxes = collect_non_translated_obstacle_bboxes(translated_items)
    block_payloads: list[dict] = []
    for index, item in enumerate(translated_items):
        payload = build_seed_payload_for_item(
            index=index,
            item=item,
            metrics=metrics,
            page_width=page_width,
            page_height=page_height,
            obstacle_rects=obstacle_bboxes,
        )
        if payload is not None:
            block_payloads.append(payload)
    return block_payloads, metrics.page_text_width_med
