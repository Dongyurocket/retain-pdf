"""Convert the rpr_fit engine's measured report into pipeline diagnostics."""

from __future__ import annotations

import json
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from types import SimpleNamespace

_ACTIVE_FIT_REPORT_PATH: ContextVar[Path | None] = ContextVar("active_rpr_fit_report_path", default=None)

FIT_REPORT_MEASUREMENT_RPR_FIT = "rpr_fit_engine"
RPR_FIT_REPORT_SCHEMA = "fit_report_v1"
SHRUNK_SCALE_THRESHOLD = 0.995
OVERFLOW_TOLERANCE_PT = 0.5


def _float(value, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if number == number else default


def build_fit_entries(report: dict) -> list[dict]:
    entries = []
    for block in report.get("blocks") or []:
        final = _float(block.get("final_font_size"))
        base = _float(block.get("seed_font_size"), final) or final
        scale = round(final / base, 4) if base > 0 else 1.0
        overflow_pt = _float(block.get("overflow_pt"))
        overflow_right_pt = _float(block.get("overflow_right_pt"))
        overflow_vertical = overflow_pt > OVERFLOW_TOLERANCE_PT
        overflow_horizontal = overflow_right_pt > OVERFLOW_TOLERANCE_PT
        overflow_directions: list[str] = []
        if overflow_vertical:
            overflow_directions.append("vertical")
        if overflow_horizontal:
            overflow_directions.append("horizontal")
        overflow = overflow_vertical or overflow_horizontal
        entries.append({
            "item_id": str(block.get("item_id") or block.get("id") or ""),
            "page": int(_float(block.get("page"))) + 1,
            "block_id": str(block.get("id") or ""),
            "kind": str(block.get("kind") or ""),
            "measured": True,
            "base_font_size": round(base, 2),
            "final_font_size": round(final, 2),
            "scale": scale,
            "tier": "shrink" if scale < SHRUNK_SCALE_THRESHOLD else "base",
            "fit_mode": "measured",
            "overflow": overflow,
            "overflow_pt": round(overflow_pt, 3),
            "overflow_right_pt": round(overflow_right_pt, 3),
            "overflow_directions": overflow_directions,
            "lines": int(_float(block.get("lines"))),
            "stop_reason": block.get("stop_reason"),
        })
    return entries


def build_rpr_fit_fit_report_payload(report: dict, *, render_path: str, engine_elapsed_seconds: float) -> dict:
    entries = build_fit_entries(report)
    invariants = dict(report.get("invariants") or {})
    math_report = dict(report.get("math") or {})
    failed = list(math_report.get("failed") or [])
    overflow_entries = [entry for entry in entries if entry["overflow"]]
    overflow_ids = [entry["item_id"] for entry in overflow_entries]
    overflow_blocks = [
        {
            "block_id": entry["block_id"],
            "item_id": entry["item_id"],
            "page": entry["page"],
            "directions": list(entry["overflow_directions"]),
            "overflow_pt": entry["overflow_pt"],
            "overflow_right_pt": entry["overflow_right_pt"],
        }
        for entry in overflow_entries
    ]
    return {
        "schema": RPR_FIT_REPORT_SCHEMA,
        "status": "ok",
        "reason": "",
        "render_path": render_path,
        "source": {
            "measurement": FIT_REPORT_MEASUREMENT_RPR_FIT,
            "engine": dict(report.get("engine") or {}),
            "engine_report_schema": str(report.get("schema") or ""),
            "elapsed_seconds": engine_elapsed_seconds,
            "timings": dict(report.get("timings") or {}),
        },
        "blocks": entries,
        "collisions": list(report.get("collisions") or []),
        "math": {"formulas": int(_float(math_report.get("formulas"))), "failed": failed},
        "invariants": invariants,
        "body_font": dict(report.get("body_font") or {}),
        "summary": {
            "block_count": len(entries),
            "overflow_count": len(overflow_ids),
            "overflow_item_ids": overflow_ids,
            "overflow_blocks": overflow_blocks,
            "math_formulas": int(_float(math_report.get("formulas"))),
            "math_failed": len(failed),
            "text_collisions": int(_float(invariants.get("line_overlaps"))),
            "obstacle_collisions": int(_float(invariants.get("obstacle_hits"))) + int(_float(invariants.get("vector_hits"))),
        },
    }


@contextmanager
def fit_report_scope(path: Path):
    target = Path(path)
    token = _ACTIVE_FIT_REPORT_PATH.set(target)
    try:
        yield SimpleNamespace(recorded=False)
    finally:
        _ACTIVE_FIT_REPORT_PATH.reset(token)


def record_fit_report_payload(payload: dict, *, elapsed: float = 0.0) -> dict:
    del elapsed
    path = _ACTIVE_FIT_REPORT_PATH.get()
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"fit_report": payload, "fit_report_recorded": path is not None}


def note_fit_report_reason(reason: str) -> None:
    path = _ACTIVE_FIT_REPORT_PATH.get()
    if path is None or not path.is_file():
        return
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if isinstance(payload, dict):
        payload["reason"] = str(reason)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


__all__ = [
    "FIT_REPORT_MEASUREMENT_RPR_FIT",
    "RPR_FIT_REPORT_SCHEMA",
    "build_fit_entries",
    "build_rpr_fit_fit_report_payload",
    "fit_report_scope",
    "note_fit_report_reason",
    "record_fit_report_payload",
]
