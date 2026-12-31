from __future__ import annotations

import json
import os
import shutil
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Callable

import fitz

from foundation.config import fonts
from foundation.shared.stage_specs import RENDER_ENGINE_RPR_FIT
from foundation.shared.stage_specs import RENDER_ENGINE_TYPST
from foundation.shared.stage_specs import normalize_render_engine
from services.rendering.output.rpr.engine_cli import RprEngineFailed
from services.rendering.output.rpr.engine_cli import RprEngineUnavailable
from services.rendering.output.rpr.engine_cli import resolve_engine_runtime
from services.rendering.output.rpr_fit.obstacles import extract_drawings
from services.rendering.output.rpr_fit.reader_layout import clear_reader_layout
from services.rendering.output.rpr_fit.renderer import RPR_FIT_SUPPORTED_MODES
from services.rendering.output.rpr_fit.renderer import build_book_rpr_fit_pdf
from services.rendering.output.rpr_fit.report import note_fit_report_reason
from services.rendering.workflow.context import RenderExecutionContext

RPR_SUPPORTED_FONT_FAMILIES = frozenset({"source han serif sc", "noto serif cjk sc"})
TypstDispatch = Callable[[], tuple[int, dict[str, object]]]


def _precheck(*, mode: str, context: RenderExecutionContext, extract_selected_pages: bool) -> tuple[str, str]:
    if extract_selected_pages:
        return "selected_pages_unsupported", "selected-page extraction is not supported by rpr_fit"
    if mode == "dual":
        return "dual_unsupported", "dual rendering is not supported by rpr_fit"
    if mode not in RPR_FIT_SUPPORTED_MODES:
        return "mode_unsupported", f"render mode {mode!r} is not supported by rpr_fit"
    family = str(context.typst_font_family or "").strip()
    if family.lower() not in RPR_SUPPORTED_FONT_FAMILIES:
        return "font_unsupported", f"font family {family!r} has no rpr_fit width table"
    return "", ""


def _obstacle_drawings(context: RenderExecutionContext, translated_pages: dict[int, list[dict]]) -> dict[str, dict]:
    document_path = Path(context.document_path)
    normalized = json.loads(document_path.read_text(encoding="utf-8"))
    text_boxes: dict[int, list[list[float]]] = {}
    obstacle_boxes: dict[int, list[list[float]]] = {}
    page_indices = sorted(int(page) for page in translated_pages)
    for page in normalized.get("pages") or []:
        page_index = int(page.get("page_index", -1))
        if page_index not in page_indices:
            continue
        for block in page.get("blocks") or []:
            bbox = block.get("bbox") or []
            if len(bbox) != 4:
                continue
            target = text_boxes if block.get("type") == "text" else obstacle_boxes
            target.setdefault(page_index, []).append([float(value) for value in bbox])
    return extract_drawings(
        Path(context.indent_detection_pdf_path),
        page_indices,
        obstacle_boxes=obstacle_boxes,
        text_boxes=text_boxes,
    )


def _compress_final(context: RenderExecutionContext, _label: str) -> bool:
    if context.source_image_compressed:
        return False
    from services.rendering.source.compression.pdf_copy import compress_pdf_images_only

    return compress_pdf_images_only(context.output_pdf_path, dpi=context.pdf_compress_dpi)


@contextmanager
def _preserve_output_pdf_on_failure(output_pdf_path: Path):
    """Snapshot an existing output PDF so a failed re-render/fallback restores it alongside reader-layout."""
    target = Path(output_pdf_path)
    backup: Path | None = None
    if target.is_file():
        backup = target.with_name(f".{target.name}.prev-{os.getpid()}-{time.time_ns()}")
        shutil.copy2(target, backup)
    try:
        yield
    except Exception:
        if backup is not None and backup.is_file():
            try:
                os.replace(backup, target)
            except OSError:
                pass
        raise
    else:
        if backup is not None and backup.exists():
            backup.unlink(missing_ok=True)


def dispatch_with_render_engine(
    *,
    mode: str,
    source_pdf_path: Path,
    translated_pages: dict[int, list[dict]],
    context: RenderExecutionContext,
    extract_selected_pages: bool,
    typst_dispatch: TypstDispatch,
) -> tuple[int, dict[str, object]]:
    requested = normalize_render_engine(context.render_engine)
    if requested == RENDER_ENGINE_TYPST:
        with _preserve_output_pdf_on_failure(context.output_pdf_path):
            pages, diagnostics = typst_dispatch()
        # Clear any previous RPR reader-layout only after the Typst render succeeds.
        clear_reader_layout(context.output_pdf_path)
        result = dict(diagnostics)
        result.update({"render_engine_requested": requested, "render_engine": RENDER_ENGINE_TYPST, "fallback_reason": ""})
        result["render_engine_metadata"] = render_engine_summary(requested=requested, diagnostics=result)
        return pages, result

    started = time.perf_counter()
    code, message = _precheck(mode=mode, context=context, extract_selected_pages=extract_selected_pages)
    if not code and requested != RENDER_ENGINE_RPR_FIT:
        code, message = "engine_unsupported", f"render engine {requested!r} is not supported"
    with _preserve_output_pdf_on_failure(context.output_pdf_path):
        if not code:
            try:
                runtime = resolve_engine_runtime("rpr-fit.js")
                if context.document_path is None or not Path(context.document_path).is_file():
                    raise RprEngineFailed("document_missing", f"rpr_fit requires normalized document.v1.json: {context.document_path}")
                if context.indent_detection_pdf_path is None or not Path(context.indent_detection_pdf_path).is_file():
                    raise RprEngineFailed("source_missing", "rpr_fit requires the original source PDF")
                drawings = _obstacle_drawings(context, translated_pages)
                diagnostics = build_book_rpr_fit_pdf(
                    mode=mode,
                    runtime=runtime,
                    source_pdf_path=source_pdf_path,
                    output_pdf_path=context.output_pdf_path,
                    translated_pages=translated_pages,
                    font_family=fonts.TYPST_DEFAULT_FONT_FAMILY,
                    document_path=context.document_path,
                    visual_profile_path=context.visual_profile_path,
                    obstacle_scan=drawings,
                    first_line_indents=context.first_line_indent_lookup,
                    original_pdf_path=context.indent_detection_pdf_path,
                )
                diagnostics["render_engine_requested"] = requested
                diagnostics["render_engine"] = RENDER_ENGINE_RPR_FIT
                diagnostics["render_engine_elapsed_seconds"] = round(time.perf_counter() - started, 3)
                diagnostics["render_engine_fallback_reason"] = ""
                diagnostics["render_engine_fallback_message"] = ""
                diagnostics["fallback_reason"] = ""
                diagnostics["final_image_compressed"] = _compress_final(context, f"rpr_fit_{mode}")
                diagnostics["render_engine_metadata"] = render_engine_summary(requested=requested, diagnostics=diagnostics)
                print(
                    f"rpr_fit render completed: mode={mode}, pages={diagnostics.get('rpr_pages')}, "
                    f"version={diagnostics.get('rpr_engine_version', '')}",
                    flush=True,
                )
                return len(translated_pages), diagnostics
            except (RprEngineUnavailable, RprEngineFailed) as exc:
                code, message = exc.code, str(exc)
            except Exception as exc:  # noqa: BLE001 - optional engine failures use the stable Typst route
                code, message = "engine_failed", f"{type(exc).__name__}: {exc}"

        warning = f"{requested} unavailable ({code}); falling back to Typst: {message}"
        print(warning, flush=True)
        elapsed = round(time.perf_counter() - started, 3)
        pages, diagnostics = typst_dispatch()
    # Swap/clear previous RPR reader-layout only after the Typst fallback has succeeded.
    clear_reader_layout(context.output_pdf_path)
    result = dict(diagnostics)
    result.update(
        {
            "render_engine_requested": requested,
            "render_engine": RENDER_ENGINE_TYPST,
            "render_engine_fallback_reason": code,
            "fallback_reason": code,
            "render_engine_fallback_message": message[:1000],
            "render_engine_warnings": [warning[:1000]],
            "render_engine_rpr_attempt_elapsed_seconds": elapsed,
        }
    )
    note_fit_report_reason(f"rpr_fallback:{code}")
    fit_report = result.get("fit_report")
    if isinstance(fit_report, dict):
        fit_report["reason"] = f"rpr_fallback:{code}"
    result["render_engine_metadata"] = render_engine_summary(requested=requested, diagnostics=result)
    return pages, result


def render_engine_summary(*, requested: str | None, diagnostics: dict) -> dict[str, object]:
    requested_engine = normalize_render_engine(requested)
    effective = str(diagnostics.get("render_engine") or RENDER_ENGINE_TYPST)
    summary: dict[str, object] = {"requested": requested_engine, "effective": effective}
    if effective == RENDER_ENGINE_RPR_FIT:
        summary.update(
            {
                "version": diagnostics.get("rpr_engine_version", ""),
                "commit": diagnostics.get("rpr_engine_commit", ""),
                "node_version": diagnostics.get("rpr_node_version", ""),
                "elapsed_seconds": diagnostics.get("render_engine_elapsed_seconds"),
                "engine_elapsed_seconds": diagnostics.get("rpr_engine_elapsed_seconds"),
                "timings": diagnostics.get("rpr_engine_timings", {}),
                "input_stats": diagnostics.get("rpr_fit_summary", {}),
            }
        )
    if effective == RENDER_ENGINE_RPR_FIT:
        summary.update(
            {
                "invariants": diagnostics.get("rpr_fit_invariants", {}),
                "body_font": diagnostics.get("rpr_fit_body_font", {}),
            }
        )
    if diagnostics.get("render_engine_fallback_reason"):
        summary["fallback_reason"] = diagnostics["render_engine_fallback_reason"]
        summary["fallback_message"] = diagnostics.get("render_engine_fallback_message", "")
        summary["warnings"] = list(diagnostics.get("render_engine_warnings") or [])
    return summary


__all__ = ["RPR_SUPPORTED_FONT_FAMILIES", "dispatch_with_render_engine", "render_engine_summary"]
