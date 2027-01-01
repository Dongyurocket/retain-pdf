from __future__ import annotations

import json
import os
import shutil
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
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
from services.rendering.output.rpr_fit.reader_layout import reader_layout_dir
from services.rendering.output.rpr_fit.reader_layout import reader_layout_previous_absent_path
from services.rendering.output.rpr_fit.reader_layout import reader_layout_previous_dir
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


@dataclass
class StagedRenderTarget:
    staging_dir: Path
    output_pdf_path: Path
    clear_reader_layout_on_commit: bool = False


def _remove_dir_strict(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


def _preserve_previous_reader_layout_for_rust(
    *,
    output_pdf_path: Path,
    layout_backup: Path | None,
    had_layout: bool,
    published_layout: bool,
) -> None:
    """Keep the previous generation's reader-layout state until Rust confirms Succeeded.

    - If a previous ``rendered/reader-layout`` existed, move its backup to
      ``rendered/reader-layout.previous`` (covers both ``rpr_fit -> rpr_fit`` and
      ``rpr_fit -> typst``) and remove any stale absent marker.
    - If no previous ``rendered/reader-layout`` existed and this generation published a
      new one (``typst -> rpr_fit``), write ``rendered/reader-layout.previous.absent`` so
      post-publish rollback removes the newly created layout directory.
    """
    previous_layout = reader_layout_previous_dir(output_pdf_path)
    previous_absent = reader_layout_previous_absent_path(output_pdf_path)
    if had_layout and layout_backup is not None and layout_backup.is_dir():
        previous_absent.unlink(missing_ok=True)
        _remove_dir_strict(previous_layout)
        os.replace(layout_backup, previous_layout)
    elif not had_layout and published_layout:
        _remove_dir_strict(previous_layout)
        previous_absent.write_text("absent\n", encoding="utf-8")


def _restore_staged_backups(
    *,
    live_pdf: Path,
    live_layout: Path,
    pdf_backup: Path | None,
    layout_backup: Path | None,
    had_pdf: bool,
    had_layout: bool,
) -> list[str]:
    """Restore moved/backed-up artifacts without deleting backups on failure."""
    restore_errors: list[str] = []
    if pdf_backup is not None and pdf_backup.is_file():
        try:
            os.replace(pdf_backup, live_pdf)
        except OSError as exc:
            restore_errors.append(f"pdf restore failed (backup preserved at {pdf_backup}): {exc}")
    elif not had_pdf and live_pdf.exists():
        try:
            live_pdf.unlink(missing_ok=True)
        except OSError as exc:
            restore_errors.append(f"cleanup new pdf failed ({live_pdf}): {exc}")

    if layout_backup is not None and layout_backup.is_dir():
        try:
            if live_layout.exists():
                _remove_dir_strict(live_layout)
            os.replace(layout_backup, live_layout)
        except OSError as exc:
            restore_errors.append(f"reader-layout restore failed (backup preserved at {layout_backup}): {exc}")
    elif not had_layout and live_layout.exists():
        try:
            _remove_dir_strict(live_layout)
        except OSError as exc:
            restore_errors.append(f"cleanup new reader-layout failed ({live_layout}): {exc}")
    return restore_errors


@contextmanager
def staged_render_publish(output_pdf_path: Path):
    """Build all outputs in a single-generation staging directory and publish atomically.

    Live ``output_pdf_path`` and ``reader-layout/`` remain untouched during render and
    post-processing (avoiding redundant full-book copies). Only after the block exits
    cleanly are the staged PDF and reader-layout swapped into place together. If swap
    or rollback fails, restore errors are never swallowed and backups are preserved.
    """
    live_pdf = Path(output_pdf_path)
    live_pdf.parent.mkdir(parents=True, exist_ok=True)
    live_layout = reader_layout_dir(live_pdf)
    stamp = f"{os.getpid()}-{time.time_ns()}-{uuid.uuid4().hex[:8]}"
    staging_dir = live_pdf.parent / f".render-stage-{stamp}"
    staging_dir.mkdir(parents=True, exist_ok=True)
    staged_pdf = staging_dir / live_pdf.name
    staged_layout = reader_layout_dir(staged_pdf)
    target = StagedRenderTarget(staging_dir=staging_dir, output_pdf_path=staged_pdf)
    try:
        yield target
    except Exception:
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise

    if not staged_pdf.is_file():
        shutil.rmtree(staging_dir, ignore_errors=True)
        return

    pdf_backup: Path | None = None
    layout_backup: Path | None = None
    had_pdf = live_pdf.is_file()
    had_layout = live_layout.is_dir()
    should_publish_layout = staged_layout.is_dir() and not target.clear_reader_layout_on_commit
    try:
        if had_pdf:
            pdf_backup = live_pdf.with_name(f".{live_pdf.name}.prev-{stamp}")
            os.replace(live_pdf, pdf_backup)
        if had_layout:
            layout_backup = live_layout.parent / f".{live_layout.name}.prev-{stamp}"
            os.replace(live_layout, layout_backup)
        os.replace(staged_pdf, live_pdf)
        if should_publish_layout:
            os.replace(staged_layout, live_layout)
        _preserve_previous_reader_layout_for_rust(
            output_pdf_path=live_pdf,
            layout_backup=layout_backup,
            had_layout=had_layout,
            published_layout=should_publish_layout,
        )
    except Exception as exc:
        restore_errors = _restore_staged_backups(
            live_pdf=live_pdf,
            live_layout=live_layout,
            pdf_backup=pdf_backup,
            layout_backup=layout_backup,
            had_pdf=had_pdf,
            had_layout=had_layout,
        )
        shutil.rmtree(staging_dir, ignore_errors=True)
        if restore_errors:
            raise RuntimeError(
                f"Atomic render publish failed ({type(exc).__name__}: {exc}); "
                f"rollback incomplete — {'; '.join(restore_errors)}"
            ) from exc
        raise
    else:
        if pdf_backup is not None and pdf_backup.exists():
            pdf_backup.unlink(missing_ok=True)
        shutil.rmtree(staging_dir, ignore_errors=True)


@contextmanager
def preserve_render_artifacts_on_failure(output_pdf_path: Path):
    """Snapshot existing output PDF and reader-layout/ so any failure restores both atomically.

    Never swallows restore failures and never deletes sole backups if restoration fails.
    """
    target = Path(output_pdf_path)
    layout_dir = reader_layout_dir(target)
    stamp = f"{os.getpid()}-{time.time_ns()}-{uuid.uuid4().hex[:8]}"
    pdf_backup: Path | None = None
    layout_backup: Path | None = None
    had_pdf = target.is_file()
    had_layout = layout_dir.is_dir()
    if had_pdf:
        pdf_backup = target.with_name(f".{target.name}.prev-{stamp}")
        shutil.copy2(target, pdf_backup)
    if had_layout:
        layout_backup = layout_dir.parent / f".{layout_dir.name}.prev-{stamp}"
        shutil.copytree(layout_dir, layout_backup)
    try:
        yield
    except Exception as exc:
        restore_errors = _restore_staged_backups(
            live_pdf=target,
            live_layout=layout_dir,
            pdf_backup=pdf_backup,
            layout_backup=layout_backup,
            had_pdf=had_pdf,
            had_layout=had_layout,
        )
        if restore_errors:
            raise RuntimeError(
                f"Render failed ({type(exc).__name__}: {exc}); "
                f"artifact rollback incomplete — {'; '.join(restore_errors)}"
            ) from exc
        raise
    else:
        if pdf_backup is not None and pdf_backup.exists():
            pdf_backup.unlink(missing_ok=True)
        if layout_backup is not None and layout_backup.exists():
            shutil.rmtree(layout_backup, ignore_errors=True)


@contextmanager
def _preserve_output_pdf_on_failure(output_pdf_path: Path):
    with preserve_render_artifacts_on_failure(output_pdf_path):
        yield


@contextmanager
def _noop_context():
    yield


def _clean_partial_staged_outputs(output_pdf_path: Path) -> None:
    Path(output_pdf_path).unlink(missing_ok=True)
    clear_reader_layout(output_pdf_path)


def dispatch_with_render_engine(
    *,
    mode: str,
    source_pdf_path: Path,
    translated_pages: dict[int, list[dict]],
    context: RenderExecutionContext,
    extract_selected_pages: bool,
    typst_dispatch: TypstDispatch,
    defer_reader_layout_cleanup: bool = False,
) -> tuple[int, dict[str, object]]:
    requested = normalize_render_engine(context.render_engine)
    # When defer_reader_layout_cleanup=True, the workflow executor owns single-generation
    # staging/atomic publish, so skip redundant inner full-book backup copies.
    guard = _noop_context() if defer_reader_layout_cleanup else preserve_render_artifacts_on_failure(context.output_pdf_path)
    if requested == RENDER_ENGINE_TYPST:
        with guard:
            pages, diagnostics = typst_dispatch()
        if not defer_reader_layout_cleanup:
            # Clear any previous RPR reader-layout only after the Typst render succeeds.
            clear_reader_layout(context.output_pdf_path)
        result = dict(diagnostics)
        result.update({"render_engine_requested": requested, "render_engine": RENDER_ENGINE_TYPST, "fallback_reason": ""})
        if defer_reader_layout_cleanup:
            result["_clear_reader_layout_on_commit"] = True
        result["render_engine_metadata"] = render_engine_summary(requested=requested, diagnostics=result)
        return pages, result

    started = time.perf_counter()
    code, message = _precheck(mode=mode, context=context, extract_selected_pages=extract_selected_pages)
    if not code and requested != RENDER_ENGINE_RPR_FIT:
        code, message = "engine_unsupported", f"render engine {requested!r} is not supported"
    with guard:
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
                    font_family=context.typst_font_family or fonts.TYPST_DEFAULT_FONT_FAMILY,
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

        if defer_reader_layout_cleanup:
            _clean_partial_staged_outputs(context.output_pdf_path)
        warning = f"{requested} unavailable ({code}); falling back to Typst: {message}"
        print(warning, flush=True)
        elapsed = round(time.perf_counter() - started, 3)
        pages, diagnostics = typst_dispatch()
    if not defer_reader_layout_cleanup:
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
    if defer_reader_layout_cleanup:
        result["_clear_reader_layout_on_commit"] = True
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


__all__ = [
    "RPR_SUPPORTED_FONT_FAMILIES",
    "StagedRenderTarget",
    "dispatch_with_render_engine",
    "preserve_render_artifacts_on_failure",
    "render_engine_summary",
    "staged_render_publish",
]
