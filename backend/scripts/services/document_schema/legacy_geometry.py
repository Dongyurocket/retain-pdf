from __future__ import annotations

from pathlib import Path
from typing import Any

from services.document_schema.validator import DocumentSchemaValidationError

LEGACY_GEOMETRY_BBOX_MIGRATION = "legacy_geometry_bbox_v1"

_BBOX_TOLERANCE = 1e-3
_BBOX_EQUAL_TOLERANCE = 1e-6
_GEOMETRY_ERROR_MARKERS = (
    "must stay within page bounds",
    "must match block.bbox",
)


def is_legacy_geometry_error(error: BaseException) -> bool:
    """Return True only for geometry-bound or geometry-consistency failures.

    Other schema errors (missing keys, wrong types, invalid roles, ...) must not
    trigger a geometry migration.
    """

    message = str(error)
    if ".geometry.bbox" not in message:
        return False
    return any(marker in message for marker in _GEOMETRY_ERROR_MARKERS)


def repair_legacy_geometry(
    data: dict,
    *,
    source_json_path: str | Path | None = None,
) -> tuple[dict, dict]:
    """Repair legacy ``geometry.bbox`` values in a normalized document in memory.

    A block is repaired only when ``block.bbox`` is within the page and
    ``geometry.bbox`` is either outside the page or inconsistent with
    ``block.bbox``. The original file is never written by this function.

    If ``block.bbox`` itself is outside the page, nothing is guessed: a
    ``DocumentSchemaValidationError`` carrying both bboxes is raised.
    """

    pages = data.get("pages")
    if not isinstance(pages, list):
        pages = []

    candidates: list[tuple[int, int, dict, dict, list[float], list[float], float, float]] = []
    blocks_scanned = 0
    for page_index, page in enumerate(pages):
        if not isinstance(page, dict):
            continue
        page_width = _as_float(page.get("width"))
        page_height = _as_float(page.get("height"))
        if page_width is None or page_height is None:
            continue
        blocks = page.get("blocks")
        if not isinstance(blocks, list):
            continue
        for block_index, block in enumerate(blocks):
            if not isinstance(block, dict):
                continue
            blocks_scanned += 1
            geometry = block.get("geometry")
            if not isinstance(geometry, dict):
                continue
            block_bbox = _as_bbox(block.get("bbox"))
            geometry_bbox = _as_bbox(geometry.get("bbox"))
            if block_bbox is None or geometry_bbox is None:
                continue
            if not (
                _bbox_outside_page(geometry_bbox, page_width, page_height)
                or not _bbox_matches(block_bbox, geometry_bbox)
            ):
                continue
            if _bbox_outside_page(block_bbox, page_width, page_height):
                block_id = str(block.get("block_id") or "")
                raise DocumentSchemaValidationError(
                    f"$.pages[{page_index}].blocks[{block_index}]"
                    f".geometry.bbox: cannot migrate legacy geometry for block '{block_id}': "
                    f"block.bbox={block_bbox} is outside page bounds "
                    f"[0, 0, {_number_for_error(page_width)}, {_number_for_error(page_height)}]; "
                    f"geometry.bbox={geometry_bbox}"
                )
            candidates.append(
                (
                    page_index,
                    block_index,
                    block,
                    dict(geometry),
                    block_bbox,
                    geometry_bbox,
                    page_width,
                    page_height,
                )
            )

    migrations: list[dict] = []
    for (
        page_index,
        block_index,
        block,
        geometry,
        block_bbox,
        geometry_bbox,
        page_width,
        page_height,
    ) in candidates:
        block["geometry"] = {**geometry, "bbox": list(block_bbox)}
        nested_rescaled = _rescale_out_of_page_nested_bboxes(
            block,
            old_geometry_bbox=geometry_bbox,
            new_geometry_bbox=block_bbox,
            page_width=page_width,
            page_height=page_height,
        )
        metadata = block.get("metadata")
        if not isinstance(metadata, dict):
            metadata = {}
            block["metadata"] = metadata
        schema_migrations = metadata.get("schema_migrations")
        if not isinstance(schema_migrations, list):
            schema_migrations = []
            metadata["schema_migrations"] = schema_migrations
        if LEGACY_GEOMETRY_BBOX_MIGRATION not in schema_migrations:
            schema_migrations.append(LEGACY_GEOMETRY_BBOX_MIGRATION)
        migrations.append(
            {
                "page_index": page_index,
                "block_index": block_index,
                "block_id": str(block.get("block_id") or ""),
                "geometry_bbox_before": list(geometry_bbox),
                "geometry_bbox_after": list(block_bbox),
                "block_bbox": list(block_bbox),
                "nested_bboxes_rescaled": nested_rescaled,
                "schema_migration": LEGACY_GEOMETRY_BBOX_MIGRATION,
            }
        )

    return data, _build_report(
        source_json_path=source_json_path,
        pages_scanned=len(pages),
        blocks_scanned=blocks_scanned,
        migrations=migrations,
    )


def _rescale_out_of_page_nested_bboxes(
    block: dict,
    *,
    old_geometry_bbox: list[float],
    new_geometry_bbox: list[float],
    page_width: float,
    page_height: float,
) -> int:
    rescaled = 0

    lines = block.get("lines")
    if isinstance(lines, list):
        for line in lines:
            if not isinstance(line, dict):
                continue
            if "bbox" in line:
                migrated, changed = _migrate_nested_bbox(
                    line["bbox"],
                    old_geometry_bbox=old_geometry_bbox,
                    new_geometry_bbox=new_geometry_bbox,
                    page_width=page_width,
                    page_height=page_height,
                )
                if changed:
                    line["bbox"] = migrated
                    rescaled += 1
            spans = line.get("spans")
            if isinstance(spans, list):
                for span in spans:
                    if not isinstance(span, dict) or "bbox" not in span:
                        continue
                    migrated, changed = _migrate_nested_bbox(
                        span["bbox"],
                        old_geometry_bbox=old_geometry_bbox,
                        new_geometry_bbox=new_geometry_bbox,
                        page_width=page_width,
                        page_height=page_height,
                    )
                    if changed:
                        span["bbox"] = migrated
                        rescaled += 1

    segments = block.get("segments")
    if isinstance(segments, list):
        for segment in segments:
            if not isinstance(segment, dict) or "bbox" not in segment:
                continue
            migrated, changed = _migrate_nested_bbox(
                segment["bbox"],
                old_geometry_bbox=old_geometry_bbox,
                new_geometry_bbox=new_geometry_bbox,
                page_width=page_width,
                page_height=page_height,
            )
            if changed:
                segment["bbox"] = migrated
                rescaled += 1

    return rescaled


def _migrate_nested_bbox(
    value: Any,
    *,
    old_geometry_bbox: list[float],
    new_geometry_bbox: list[float],
    page_width: float,
    page_height: float,
) -> tuple[Any, bool]:
    bbox = _as_bbox(value)
    if bbox is None or not _bbox_outside_page(bbox, page_width, page_height):
        return value, False

    mapped = [
        _map_axis(bbox[0], old_geometry_bbox[0], old_geometry_bbox[2], new_geometry_bbox[0], new_geometry_bbox[2]),
        _map_axis(bbox[1], old_geometry_bbox[1], old_geometry_bbox[3], new_geometry_bbox[1], new_geometry_bbox[3]),
        _map_axis(bbox[2], old_geometry_bbox[0], old_geometry_bbox[2], new_geometry_bbox[0], new_geometry_bbox[2]),
        _map_axis(bbox[3], old_geometry_bbox[1], old_geometry_bbox[3], new_geometry_bbox[1], new_geometry_bbox[3]),
    ]
    return _clamp_bbox(mapped, page_width, page_height), True


def _map_axis(value: float, old_start: float, old_end: float, new_start: float, new_end: float) -> float:
    old_span = old_end - old_start
    if abs(old_span) <= _BBOX_EQUAL_TOLERANCE:
        return value
    scale = (new_end - new_start) / old_span
    return new_start + (value - old_start) * scale


def _clamp_bbox(bbox: list[float], page_width: float, page_height: float) -> list[float]:
    x0 = min(max(bbox[0], 0.0), page_width)
    y0 = min(max(bbox[1], 0.0), page_height)
    x1 = min(max(bbox[2], 0.0), page_width)
    y1 = min(max(bbox[3], 0.0), page_height)
    if x0 > x1:
        x0, x1 = x1, x0
    if y0 > y1:
        y0, y1 = y1, y0
    return [x0, y0, x1, y1]


def _bbox_outside_page(bbox: list[float], page_width: float, page_height: float) -> bool:
    return (
        bbox[0] < -_BBOX_TOLERANCE
        or bbox[1] < -_BBOX_TOLERANCE
        or bbox[2] > page_width + _BBOX_TOLERANCE
        or bbox[3] > page_height + _BBOX_TOLERANCE
    )


def _bbox_matches(left: list[float], right: list[float]) -> bool:
    return all(abs(a - b) <= _BBOX_EQUAL_TOLERANCE for a, b in zip(left, right))


def _as_bbox(value: Any) -> list[float] | None:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    try:
        return [float(item) for item in value]
    except (TypeError, ValueError):
        return None


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _build_report(
    *,
    source_json_path: str | Path | None,
    pages_scanned: int,
    blocks_scanned: int,
    migrations: list[dict],
) -> dict:
    return {
        "migration": LEGACY_GEOMETRY_BBOX_MIGRATION,
        "status": "migrated" if migrations else "no_migration",
        "source_json_path": str(source_json_path) if source_json_path is not None else "",
        "pages_scanned": pages_scanned,
        "blocks_scanned": blocks_scanned,
        "blocks_repaired": len(migrations),
        "migrations": migrations,
    }


def build_noop_geometry_report(
    data: dict,
    *,
    source_json_path: str | Path | None = None,
) -> dict:
    pages = data.get("pages")
    page_list = pages if isinstance(pages, list) else []
    blocks_scanned = 0
    for page in page_list:
        if not isinstance(page, dict):
            continue
        blocks = page.get("blocks")
        if isinstance(blocks, list):
            blocks_scanned += sum(1 for block in blocks if isinstance(block, dict))
    return _build_report(
        source_json_path=source_json_path,
        pages_scanned=len(page_list),
        blocks_scanned=blocks_scanned,
        migrations=[],
    )


def _number_for_error(value: float) -> str:
    return str(int(value)) if value.is_integer() else str(value)


__all__ = [
    "LEGACY_GEOMETRY_BBOX_MIGRATION",
    "build_noop_geometry_report",
    "is_legacy_geometry_error",
    "repair_legacy_geometry",
]
