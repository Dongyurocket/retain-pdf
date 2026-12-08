from __future__ import annotations

from services.document_schema.provider_adapters.common import normalize_polygon


def build_layout_box_lookup(layout_boxes: list[dict]) -> dict[tuple[float, float, float, float], dict]:
    lookup: dict[tuple[float, float, float, float], dict] = {}
    for box in layout_boxes or []:
        coordinate = box.get("coordinate")
        if not isinstance(coordinate, list) or len(coordinate) != 4:
            continue
        key = tuple(float(item or 0) for item in coordinate)
        lookup[key] = box
    return lookup


def attach_layout_trace(*, metadata: dict, bbox: list[float], layout_box_lookup: dict[tuple[float, float, float, float], dict]) -> dict:
    key = tuple(float(item or 0) for item in bbox)
    matched = layout_box_lookup.get(key)
    if not matched:
        candidates = list(layout_box_lookup.items())
        close = [(candidate, box) for candidate, box in candidates if max(abs(a-b) for a, b in zip(key, candidate)) <= 1.0]
        if close:
            matched = close[0][1]
        else:
            def iou(box):
                x1, y1, x2, y2 = key
                a1, b1, a2, b2 = box
                area = max(0, x2-x1)*max(0, y2-y1) + max(0, a2-a1)*max(0, b2-b1)
                iw, ih = max(0, min(x2,a2)-max(x1,a1)), max(0, min(y2,b2)-max(y1,b1))
                intersection = iw*ih
                return intersection / (area-intersection) if area > intersection else 0
            best = max(candidates, key=lambda pair: iou(pair[0]), default=None)
            if best and iou(best[0]) >= 0.98:
                matched = best[1]
    if not matched:
        metadata["layout_det_matched"] = False
        return metadata
    metadata["layout_det_matched"] = True
    metadata["layout_det_label"] = str(matched.get("label", "") or "")
    metadata["layout_det_cls_id"] = matched.get("cls_id")
    metadata["layout_det_score"] = matched.get("score")
    metadata["layout_det_order"] = matched.get("order")
    metadata["layout_det_polygon"] = normalize_polygon(matched.get("block_polygon_points") or matched.get("polygon_points") or matched.get("quad"))
    return metadata


def build_page_trace(
    *,
    page_payload: dict,
    pruned: dict,
    preprocessed_image: str,
    column_signals: dict | None = None,
    block_ids: list[str] | None = None,
) -> dict:
    markdown = page_payload.get("markdown") or {}
    layout_boxes = ((pruned.get("layout_det_res") or {}).get("boxes") or [])
    parsing_blocks = pruned.get("parsing_res_list") or []
    block_orders = [block.get("block_order") for block in parsing_blocks if isinstance(block, dict)]
    numeric_orders = [float(value) for value in block_orders if isinstance(value, (int, float)) and not isinstance(value, bool)]
    block_order_warning = bool(numeric_orders) and any(left > right for left, right in zip(numeric_orders, numeric_orders[1:]))
    column_signals = dict(column_signals or {})
    suspected_orders = list(column_signals.get("suspected_orders", []) or [])
    block_ids = list(block_ids or [])
    return {
        "input_image": str(page_payload.get("inputImage", "") or ""),
        "preprocessed_image": str(preprocessed_image or ""),
        "raw_unit": "px",
        "provider_page_count": int(pruned.get("page_count", 0) or 0),
        "model_settings": dict(pruned.get("model_settings", {}) or {}),
        "markdown": {
            "text": str(markdown.get("text", "") or ""),
            "text_length": len(str(markdown.get("text", "") or "")),
            "images": dict(markdown.get("images", {}) or {}),
        },
        "output_images": dict(page_payload.get("outputImages", {}) or {}),
        "column_layout_mode": str(column_signals.get("column_layout_mode", "") or "unknown"),
        "column_split_x": float(column_signals.get("split_x", 0.0) or 0.0),
        "suspected_cross_column_merge_block_count": int(column_signals.get("suspected_count", 0) or 0),
        "suspected_block_ids": [
            block_ids[order]
            for order in suspected_orders
            if isinstance(order, int) and 0 <= order < len(block_ids)
        ],
        "layout_det_res": {
            "warp_params": (pruned.get("layout_det_res") or {}).get("warp_params"),
            "box_count": len(layout_boxes),
            "boxes": [
                {
                    "label": str(box.get("label", "") or ""),
                    "cls_id": box.get("cls_id"),
                    "score": box.get("score"),
                    "order": box.get("order"),
                    "coordinate": [float(item or 0) for item in (box.get("coordinate") or [0, 0, 0, 0])][:4],
                    "polygon_points": normalize_polygon(box.get("block_polygon_points") or box.get("polygon_points") or box.get("quad")),
                }
                for box in layout_boxes
                if isinstance(box, dict)
            ],
        },
        "diagnostics": ([{"code": "non_monotonic_block_order", "severity": "warning", "message": "Paddle block_order fields are out of order; parsing_res_list order was retained."}] if block_order_warning else []),
    }


__all__ = [
    "attach_layout_trace",
    "build_layout_box_lookup",
    "build_page_trace",
]
