from __future__ import annotations

import os
from pathlib import Path
import time

from foundation.config import fonts
from foundation.config import layout
from foundation.config import runtime
from foundation.config.symbol_replace import resolve_symbol_replace_enabled
from foundation.config.toc_mode import TOC_MODE_REPLACE
from foundation.config.toc_mode import resolve_toc_mode
from runtime.pipeline.render_plan import RenderPlan
from services.rendering.workflow.context import RenderExecutionContext
from services.rendering.workflow.engine_dispatch import dispatch_with_render_engine
from services.rendering.workflow.cover_fallback import TypstCoverFallbackPlan
from services.rendering.workflow.document_analysis import document_analysis_diagnostics
from services.rendering.workflow.document_analysis import document_analysis_prewarm_hit
from services.rendering.workflow.document_analysis import build_sync_workflow_document_analysis
from services.rendering.workflow.document_analysis import resolve_cached_workflow_document_analysis
from services.rendering.workflow.modes import run_background_typst_render
from services.rendering.workflow.modes import run_dual_render
from services.rendering.workflow.modes import run_overlay_render
from services.rendering.workflow.modes import run_selected_pages_overlay_render
from services.rendering.workflow.prewarm_cache import build_full_sync_payload_prewarm
from services.rendering.workflow.prewarm_cache import build_sync_payload_prewarm
from services.rendering.workflow.prewarm_cache import has_material_payload_prewarm
from services.rendering.workflow.prewarm_cache import persist_sync_render_source_prewarm
from services.rendering.source.render_source import build_render_source_pdf
from services.rendering.source_cleanup.protected_blocks import protected_pages_from_document_path
from services.rendering.source.prewarm import try_load_prewarmed_render_source_pdf
from services.rendering.source.prewarm import try_load_render_payload_prewarm
from services.rendering.source.prewarm_manifest_io import render_payload_prewarm_from_manifest_payload
from services.rendering.source.prewarm_payload import ensure_pdf_structure_profile
from services.rendering.document.link_relocation import relocate_translated_links
from services.rendering.layout.title_source_size import annotate_title_source_font_sizes
from services.rendering.output.toc_replace import apply_toc_replace
from services.rendering.output.toc_replace import plan_toc_replace


def plan_in_place_replacements(
    selected_pages: dict[int, list[dict]],
    *,
    source_pdf_path: Path,
    document_path: Path,
    font_path: Path | None,
    toc_mode: str,
    symbol_replace_enabled: bool,
):
    """Plan TOC replacement by TOC mode and symbol replacement by its own toggle."""
    include_toc = toc_mode == TOC_MODE_REPLACE
    if not include_toc and not symbol_replace_enabled:
        return None
    return plan_toc_replace(
        selected_pages,
        source_pdf_path=source_pdf_path,
        document_path=document_path,
        font_path=font_path,
        include_toc=include_toc,
        include_symbols=symbol_replace_enabled,
    )


def render_no_cache_enabled() -> bool:
    return str(os.environ.get("RETAINPDF_RENDER_NO_CACHE") or "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def execute_render_plan(
    *,
    render_plan: RenderPlan,
    output_pdf_path: Path,
    start_page: int,
    end_page: int,
    compile_workers: int | None = None,
    extract_selected_pages: bool = False,
    render_engine: str | None = None,
    api_key: str = "",
    model: str = "",
    base_url: str = "",
    typst_font_family: str = fonts.TYPST_DEFAULT_FONT_FAMILY,
    pdf_compress_dpi: int = runtime.DEFAULT_PDF_COMPRESS_DPI,
    source_cleanup_strategy: str | None = None,
    render_prewarm_manifest_path: Path | None = None,
) -> int:
    toc_mode = resolve_toc_mode()
    selected_pages = render_plan.selected_pages
    toc_replace_plan = None
    symbol_replace_enabled = resolve_symbol_replace_enabled()
    symbol_replace_diagnostics: dict[str, object] = {
        "enabled": symbol_replace_enabled,
        "mode": "in_place" if symbol_replace_enabled else "overlay_fallback",
    }
    toc_replace_diagnostics: dict[str, object] = {
        "mode": toc_mode,
        "enabled": toc_mode == TOC_MODE_REPLACE,
    }
    document_path = (
        render_plan.render_inputs.translations_dir.parent
        / "ocr"
        / "normalized"
        / "document.v1.json"
    )
    toc_replace_plan = plan_in_place_replacements(
        render_plan.selected_pages,
        source_pdf_path=render_plan.render_inputs.source_pdf_path,
        document_path=document_path,
        font_path=fonts.SOURCE_HAN_SERIF_SC_REGULAR_FONT_PATH,
        toc_mode=toc_mode,
        symbol_replace_enabled=symbol_replace_enabled,
    )
    if toc_replace_plan is not None:
        all_replacement_diagnostics = toc_replace_plan.diagnostics()
        if toc_mode == TOC_MODE_REPLACE:
            toc_replace_diagnostics = all_replacement_diagnostics
        symbol_replace_diagnostics = {
            **symbol_replace_diagnostics,
            "pages": sorted(
                page_index
                for page_index, page in toc_replace_plan.pages.items()
                if any(entry.role == "symbol_entry" for entry in page.entries)
            ),
            "entries": all_replacement_diagnostics.get("roles", {}).get("symbol_entry", {}),
            "reflow_pages": {
                page_index: reason
                for page_index, reason in all_replacement_diagnostics.get("reflow_pages", {}).items()
                if any(
                    isinstance(item, dict) and str(item.get("structure_role") or "") == "symbol_entry"
                    for item in render_plan.selected_pages.get(int(page_index), [])
                )
            },
        }
        selected_pages = toc_replace_plan.without_replaced_items(render_plan.selected_pages)
        if toc_replace_plan.pages:
            # The render-source fingerprint does not include replacement plans yet.
            render_prewarm_manifest_path = None

    title_font_stats = annotate_title_source_font_sizes(
        selected_pages,
        render_plan.render_inputs.source_pdf_path,
    )
    if any(title_font_stats.values()):
        print(f"title source font sizes: {title_font_stats}", flush=True)
    start = max(0, start_page)
    stop = max(render_plan.selected_pages) if end_page < 0 else end_page
    cleanup_strategy = layout.normalize_source_cleanup_strategy(source_cleanup_strategy)
    no_cache = render_no_cache_enabled()
    if no_cache:
        render_prewarm_manifest_path = None
    render_source_pdf = (
        try_load_prewarmed_render_source_pdf(
            manifest_path=render_prewarm_manifest_path,
            source_pdf_path=render_plan.render_inputs.source_pdf_path,
            translated_pages=selected_pages,
            effective_render_mode=render_plan.effective_render_mode,
            start_page=start,
            end_page=stop,
            pdf_compress_dpi=pdf_compress_dpi,
            source_cleanup_strategy=cleanup_strategy,
        )
        if render_prewarm_manifest_path is not None
        else None
    )
    payload_prewarm = (
        try_load_render_payload_prewarm(
            manifest_path=render_prewarm_manifest_path,
            source_pdf_path=render_plan.render_inputs.source_pdf_path,
            translated_pages=selected_pages,
            effective_render_mode=render_plan.effective_render_mode,
            start_page=start,
            end_page=stop,
            pdf_compress_dpi=pdf_compress_dpi,
            source_cleanup_strategy=cleanup_strategy,
        )
        if render_prewarm_manifest_path is not None
        else None
    )
    render_source_prewarm_hit = render_source_pdf is not None
    render_document_analysis_hit = document_analysis_prewarm_hit(
        render_source_pdf=render_source_pdf,
        payload_prewarm=payload_prewarm,
    )
    document_analysis = resolve_cached_workflow_document_analysis(
        render_source_pdf=render_source_pdf,
        payload_prewarm=payload_prewarm,
    )
    if document_analysis is None:
        analysis_started = time.perf_counter()
        document_analysis = build_sync_workflow_document_analysis(
            source_pdf_path=render_plan.render_inputs.source_pdf_path,
            translated_pages=selected_pages,
            start_page=start,
            end_page=stop,
        )
        print(
            "render document analysis: "
            f"sync pages={len(document_analysis.pages)} elapsed={time.perf_counter() - analysis_started:.2f}s",
            flush=True,
        )
    protected_pages = _protected_pages_for_render(render_plan.render_inputs.translations_dir)
    render_source_sync_cache_written = False
    if render_source_pdf is None:
        sync_prepare_started = time.perf_counter()
        pdf_structure_profile_path = (
            payload_prewarm.pdf_structure_profile_path
            if payload_prewarm is not None
            else None
        )
        if pdf_structure_profile_path is None and render_prewarm_manifest_path is not None:
            pdf_structure_profile_path, _pdf_structure_profile = ensure_pdf_structure_profile(
                source_pdf_path=render_plan.render_inputs.source_pdf_path,
                translated_pages=selected_pages,
                manifest_path=render_prewarm_manifest_path,
            )
        render_source_pdf = build_render_source_pdf(
            source_pdf_path=render_plan.render_inputs.source_pdf_path,
            output_pdf_path=(
                render_prewarm_manifest_path.parent / output_pdf_path.name
                if render_prewarm_manifest_path is not None
                else output_pdf_path
            ),
            pdf_compress_dpi=pdf_compress_dpi,
            translated_pages=selected_pages,
            protected_pages=protected_pages,
            strip_hidden_text=render_plan.effective_render_mode != "overlay",
            start_page=start,
            end_page=stop,
            artifact_mode=render_prewarm_manifest_path is not None,
            bbox_text_strip_candidates=(
                payload_prewarm.bbox_text_strip_candidates
                if payload_prewarm is not None
                else None
            ),
            source_cleanup_strategy=cleanup_strategy,
            document_analysis=document_analysis,
            pdf_structure_profile_path=pdf_structure_profile_path,
        )
        sync_payload_prewarm = (
            {}
            if no_cache
            else build_full_sync_payload_prewarm(
                manifest_path=render_prewarm_manifest_path,
                prepared=render_source_pdf,
                source_pdf_path=render_plan.render_inputs.source_pdf_path,
                translated_pages=selected_pages,
                effective_render_mode=render_plan.effective_render_mode,
                source_cleanup_strategy=cleanup_strategy,
            )
        )
        merged_sync_payload_prewarm = (
            {}
            if no_cache
            else build_sync_payload_prewarm(
                manifest_path=render_prewarm_manifest_path,
                prepared=render_source_pdf,
                payload_prewarm=sync_payload_prewarm,
            )
        )
        render_source_sync_cache_written = (
            False
            if no_cache
            else persist_sync_render_source_prewarm(
                manifest_path=render_prewarm_manifest_path,
                prepared=render_source_pdf,
                source_pdf_path=render_plan.render_inputs.source_pdf_path,
                translated_pages=selected_pages,
                effective_render_mode=render_plan.effective_render_mode,
                start_page=start,
                end_page=stop,
                pdf_compress_dpi=pdf_compress_dpi,
                source_cleanup_strategy=cleanup_strategy,
                elapsed=time.perf_counter() - sync_prepare_started,
                payload_prewarm=merged_sync_payload_prewarm,
            )
        )
        if payload_prewarm is None and not no_cache:
            payload_prewarm = render_payload_prewarm_from_manifest_payload(
                merged_sync_payload_prewarm,
                document_analysis=getattr(render_source_pdf, "document_analysis", None),
            )
    elif payload_prewarm is None and not no_cache and render_prewarm_manifest_path is not None:
        sync_prepare_started = time.perf_counter()
        sync_payload_prewarm = build_full_sync_payload_prewarm(
            manifest_path=render_prewarm_manifest_path,
            prepared=render_source_pdf,
            source_pdf_path=render_plan.render_inputs.source_pdf_path,
            translated_pages=selected_pages,
            effective_render_mode=render_plan.effective_render_mode,
            source_cleanup_strategy=cleanup_strategy,
        )
        merged_sync_payload_prewarm = build_sync_payload_prewarm(
            manifest_path=render_prewarm_manifest_path,
            prepared=render_source_pdf,
            payload_prewarm=sync_payload_prewarm,
        )
        render_source_sync_cache_written = persist_sync_render_source_prewarm(
            manifest_path=render_prewarm_manifest_path,
            prepared=render_source_pdf,
            source_pdf_path=render_plan.render_inputs.source_pdf_path,
            translated_pages=selected_pages,
            effective_render_mode=render_plan.effective_render_mode,
            start_page=start,
            end_page=stop,
            pdf_compress_dpi=pdf_compress_dpi,
            source_cleanup_strategy=cleanup_strategy,
            elapsed=time.perf_counter() - sync_prepare_started,
            payload_prewarm=merged_sync_payload_prewarm,
        )
        payload_prewarm = render_payload_prewarm_from_manifest_payload(
            merged_sync_payload_prewarm,
            document_analysis=getattr(render_source_pdf, "document_analysis", None),
        )

    cover_fallback_plan = TypstCoverFallbackPlan.build(
        source_pdf_path=render_plan.render_inputs.source_pdf_path,
        translated_pages=selected_pages,
        cleanup_strategy=cleanup_strategy,
        precleaned_page_indices=render_source_pdf.source_text_precleaned_page_indices,
        skipped_page_indices=render_source_pdf.bbox_text_strip_skipped_page_indices,
        document_analysis=document_analysis,
        source_cleanup_cover_fallback_page_indices=render_source_pdf.source_cleanup_cover_fallback_page_indices,
        source_cleanup_item_fallback_ids=(
            render_source_pdf.bbox_text_strip_candidates.uncovered_unsafe_vector_item_ids
            if render_source_pdf.bbox_text_strip_candidates is not None
            else frozenset()
        ),
    )
    context = RenderExecutionContext(
        output_pdf_path=output_pdf_path,
        start_page=start,
        end_page=stop,
        compile_workers=compile_workers,
        api_key=api_key,
        model=model,
        base_url=base_url,
        typst_font_family=typst_font_family,
        pdf_compress_dpi=pdf_compress_dpi,
        source_image_compressed=render_source_pdf.image_compressed,
        indent_detection_pdf_path=render_plan.render_inputs.source_pdf_path,
        first_line_indent_lookup=(
            payload_prewarm.first_line_indent_lookup
            if payload_prewarm is not None
            else None
        ),
        effective_inner_bbox_lookup=(
            payload_prewarm.effective_inner_bbox_lookup
            if payload_prewarm is not None
            else None
        ),
        bbox_text_stripped_page_indices=render_source_pdf.bbox_text_stripped_page_indices,
        bbox_text_strip_skipped_page_indices=render_source_pdf.bbox_text_strip_skipped_page_indices,
        source_text_precleaned_page_indices=render_source_pdf.source_text_precleaned_page_indices,
        source_cleanup_strategy=cleanup_strategy,
        background_render_page_specs=(
            cover_fallback_plan.apply_to_page_specs(payload_prewarm.background_render_page_specs)
            if payload_prewarm is not None
            else None
        ),
        prepared_overlay_pages=(
            cover_fallback_plan.apply_to_translated_pages(payload_prewarm.prepared_overlay_pages)
            if payload_prewarm is not None and payload_prewarm.prepared_overlay_pages is not None
            else None
        ),
        render_colors_by_item_id=(
            payload_prewarm.render_colors_by_item_id
            if payload_prewarm is not None
            else None
        ),
        visual_profile_path=(
            payload_prewarm.visual_profile_path
            if payload_prewarm is not None
            else None
        ),
        pdf_structure_profile_path=(
            payload_prewarm.pdf_structure_profile_path
            if payload_prewarm is not None
            else None
        ),
        overlay_source_path=(
            payload_prewarm.overlay_source_path
            if payload_prewarm is not None and not no_cache
            else None
        ),
        no_cache=no_cache,
        page_routes_by_index=document_analysis.pages if document_analysis is not None else None,
        visual_cover_page_indices=cover_fallback_plan.page_indices,
        render_engine=render_engine,
        document_path=(
            render_plan.render_inputs.translations_dir.parent
            / "ocr"
            / "normalized"
            / "document.v1.json"
        ),
    )
    render_diagnostics: dict[str, object] = {}
    try:
        pages_rendered, render_diagnostics = dispatch_with_render_engine(
            mode=render_plan.effective_render_mode,
            source_pdf_path=render_source_pdf.path,
            translated_pages=cover_fallback_plan.apply_to_translated_pages(selected_pages),
            context=context,
            extract_selected_pages=extract_selected_pages,
            typst_dispatch=lambda: _dispatch_render_mode(
                mode=render_plan.effective_render_mode,
                source_pdf_path=render_source_pdf.path,
                translated_pages=cover_fallback_plan.apply_to_translated_pages(selected_pages),
                context=context,
                extract_selected_pages=extract_selected_pages,
            ),
        )
        if toc_replace_plan is not None and toc_replace_plan.pages:
            try:
                replacement_diagnostics = apply_toc_replace(
                    output_pdf_path=output_pdf_path,
                    source_pdf_path=render_plan.render_inputs.source_pdf_path,
                    plan=toc_replace_plan,
                    page_indices=sorted(render_plan.selected_pages),
                    extract_selected_pages=extract_selected_pages,
                    page_offset=start,
                )
            except Exception as exc:  # noqa: BLE001 - optional enhancement; preserve the rendered PDF
                replacement_diagnostics = {
                    **toc_replace_plan.diagnostics(),
                    "error": f"{type(exc).__name__}: {exc}"[:500],
                }
                render_diagnostics["toc_replace"] = replacement_diagnostics
                render_diagnostics["symbol_replace"] = {
                    **symbol_replace_diagnostics,
                    "error": replacement_diagnostics["error"],
                }
                raise RuntimeError(
                    "In-place replacement failed after source items were held; "
                    f"refusing to report an incomplete PDF as successful: {replacement_diagnostics['error']}"
                ) from exc
            if toc_mode == TOC_MODE_REPLACE:
                toc_replace_diagnostics = replacement_diagnostics
                render_diagnostics["toc_replace"] = replacement_diagnostics
                print(f"TOC in-place replacement: {replacement_diagnostics}", flush=True)
            symbol_replace_diagnostics = {
                **symbol_replace_diagnostics,
                "checks": replacement_diagnostics.get("checks", {}),
                "placed_ids": {
                    page_index: [
                        entry["block_id"]
                        for entry in entries
                        if entry.get("role") == "symbol_entry"
                    ]
                    for page_index, entries in replacement_diagnostics.get("page_replacements", {}).items()
                },
            }
            render_diagnostics["symbol_replace"] = symbol_replace_diagnostics
            print(f"Symbol in-place replacement: {symbol_replace_diagnostics}", flush=True)
        elif toc_replace_plan is None or toc_mode != TOC_MODE_REPLACE:
            render_diagnostics["symbol_replace"] = symbol_replace_diagnostics
        try:
            link_diagnostics = relocate_translated_links(
                output_pdf_path,
                render_plan.render_inputs.source_pdf_path,
                cover_fallback_plan.apply_to_translated_pages(selected_pages),
            )
        except Exception as exc:  # noqa: BLE001 - a link failure must not fail the rendered PDF
            link_diagnostics = {"error": f"{type(exc).__name__}: {exc}"}
        render_diagnostics["link_relocation"] = link_diagnostics
        print(f"link relocation: {link_diagnostics}", flush=True)
        return pages_rendered
    finally:
        execute_render_plan.last_render_diagnostics = {
            **render_diagnostics,
            "render_source_prewarm_hit": render_source_prewarm_hit,
            "render_payload_prewarm_hit": has_material_payload_prewarm(payload_prewarm),
            "render_document_analysis_hit": render_document_analysis_hit,
            "render_source_prewarm_manifest": str(render_prewarm_manifest_path or ""),
            "render_source_sync_cache_written": render_source_sync_cache_written,
            "render_no_cache": no_cache,
            "toc_mode": toc_mode,
            "toc_replace": toc_replace_diagnostics,
            "symbol_replace": symbol_replace_diagnostics,
            "source_cleanup_strategy": cleanup_strategy,
            "source_text_precleaned_pages": len(render_source_pdf.source_text_precleaned_page_indices),
            "bbox_text_stripped_pages": len(render_source_pdf.bbox_text_stripped_page_indices),
            "bbox_text_strip_skipped_pages": len(render_source_pdf.bbox_text_strip_skipped_page_indices),
            "bbox_text_strip_candidate_source": (
                render_source_pdf.bbox_text_strip_candidates.candidate_source
                if render_source_pdf.bbox_text_strip_candidates is not None
                else ""
            ),
            "bbox_text_strip_candidate_pages": (
                len(render_source_pdf.bbox_text_strip_candidates.page_rects)
                if render_source_pdf.bbox_text_strip_candidates is not None
                else 0
            ),
            **cover_fallback_plan.diagnostics(),
            **document_analysis_diagnostics(document_analysis),
        }
        for temp_source_path in render_source_pdf.temp_paths:
            temp_source_path.unlink(missing_ok=True)


def _dispatch_render_mode(
    *,
    mode: str,
    source_pdf_path: Path,
    translated_pages: dict[int, list[dict]],
    context: RenderExecutionContext,
    extract_selected_pages: bool,
) -> tuple[int, dict[str, object]]:
    if mode == "dual":
        return run_dual_render(
            source_pdf_path=source_pdf_path,
            translated_pages=translated_pages,
            context=context,
        )

    if extract_selected_pages:
        return run_selected_pages_overlay_render(
            source_pdf_path=source_pdf_path,
            translated_pages=translated_pages,
            context=context,
        )

    if mode == "overlay":
        return run_overlay_render(
            source_pdf_path=source_pdf_path,
            translated_pages=translated_pages,
            context=context,
        )

    if mode in {"typst", "typst_visual"}:
        return run_background_typst_render(
            source_pdf_path=source_pdf_path,
            translated_pages=translated_pages,
            context=context,
            visual_only_background=mode == "typst_visual",
        )

    return run_overlay_render(
        source_pdf_path=source_pdf_path,
        translated_pages=translated_pages,
        context=context,
    )


def _protected_pages_for_render(translations_dir: Path) -> dict[int, list[dict]]:
    return protected_pages_from_document_path(
        Path(translations_dir).parent / "ocr" / "normalized" / "document.v1.json"
    )
