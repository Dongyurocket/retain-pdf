from __future__ import annotations

from dataclasses import replace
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
from services.rendering.workflow.engine_dispatch import preserve_render_artifacts_on_failure
from services.rendering.workflow.engine_dispatch import staged_render_publish
from services.rendering.output.rpr_fit.reader_layout import clear_reader_layout
from services.rendering.workflow.cover_fallback import TypstCoverFallbackPlan
from services.rendering.workflow.document_analysis import document_analysis_diagnostics
from services.rendering.workflow.document_analysis import document_analysis_prewarm_hit
from services.rendering.workflow.document_analysis import build_sync_workflow_document_analysis
from services.rendering.workflow.document_analysis import resolve_cached_workflow_document_analysis
from services.rendering.workflow.modes import run_background_typst_render
from services.rendering.workflow.modes import run_dual_render
from services.rendering.workflow.modes import run_overlay_render
from services.rendering.workflow.modes import run_selected_pages_overlay_render
from services.rendering.workflow.prewarm_cache import UNSET
from services.rendering.workflow.prewarm_cache import build_full_sync_payload_prewarm
from services.rendering.workflow.prewarm_cache import build_sync_payload_prewarm
from services.rendering.workflow.prewarm_cache import existing_payload_prewarm
from services.rendering.workflow.prewarm_cache import has_material_payload_prewarm
from services.rendering.workflow.prewarm_cache import persist_sync_render_source_prewarm
from services.rendering.source.render_source import build_render_source_pdf
from services.rendering.source_cleanup.protected_blocks import protected_pages_from_document_path
from services.rendering.source.prewarm import try_load_prewarmed_render_source_pdf
from services.rendering.source.prewarm import try_load_render_payload_prewarm
from services.rendering.source.prewarm_manifest_io import inheritable_payload_keys_for_tier
from services.rendering.source.prewarm_manifest_io import render_payload_prewarm_from_manifest_payload
from services.rendering.source.prewarm_payload import ensure_pdf_structure_profile
from services.rendering.document.link_relocation import relocate_translated_links
from services.rendering.document.page_map import RenderPageMap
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
    pages_rendered, _diagnostics = execute_render_plan_with_diagnostics(
        render_plan=render_plan,
        output_pdf_path=output_pdf_path,
        start_page=start_page,
        end_page=end_page,
        compile_workers=compile_workers,
        extract_selected_pages=extract_selected_pages,
        render_engine=render_engine,
        api_key=api_key,
        model=model,
        base_url=base_url,
        typst_font_family=typst_font_family,
        pdf_compress_dpi=pdf_compress_dpi,
        source_cleanup_strategy=source_cleanup_strategy,
        render_prewarm_manifest_path=render_prewarm_manifest_path,
    )
    return pages_rendered


def execute_render_plan_with_diagnostics(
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
) -> tuple[int, dict[str, object]]:
    toc_mode = resolve_toc_mode()
    selected_pages = render_plan.selected_pages
    toc_replace_plan = None
    is_dual_mode = str(render_plan.effective_render_mode or "").strip().lower() == "dual"
    symbol_replace_enabled = False if is_dual_mode else resolve_symbol_replace_enabled()
    symbol_replace_diagnostics: dict[str, object] = {
        "enabled": symbol_replace_enabled,
        "mode": "in_place" if symbol_replace_enabled else "overlay_fallback",
    }
    toc_replace_diagnostics: dict[str, object] = {
        "mode": toc_mode,
        "enabled": (not is_dual_mode) and toc_mode == TOC_MODE_REPLACE,
    }
    if is_dual_mode:
        toc_replace_diagnostics["skipped_reason"] = "dual_mode_disabled"
        symbol_replace_diagnostics["skipped_reason"] = "dual_mode_disabled"
    document_path = (
        render_plan.render_inputs.translations_dir.parent
        / "ocr"
        / "normalized"
        / "document.v1.json"
    )
    if not is_dual_mode:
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
    stop = (max(render_plan.selected_pages) if render_plan.selected_pages else 0) if end_page < 0 else end_page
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
            typst_font_family=typst_font_family,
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
            typst_font_family=typst_font_family,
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
        inheritable_keys = inheritable_payload_keys_for_tier(
            payload_prewarm.cache_tier if payload_prewarm is not None else None
        )
        # Only when the disk manifest is an exact FULL-fingerprint match (e.g. only
        # the cleaned source PDF file went missing while strategy/font/tuning/text are
        # identical) may already-persisted keys fill gaps without overwriting existing
        # exact-fingerprint entries. On partial hits (visual_only / layout_safe) or
        # cache misses, freshly computed values (including empty collections) MUST win.
        if (
            not no_cache
            and payload_prewarm is not None
            and payload_prewarm.cache_tier == "full"
            and render_prewarm_manifest_path is not None
        ):
            existing_prewarm = existing_payload_prewarm(render_prewarm_manifest_path)
            sync_payload_prewarm = {
                key: (UNSET if key in existing_prewarm else value)
                for key, value in sync_payload_prewarm.items()
            }
        merged_sync_payload_prewarm = (
            {}
            if no_cache
            else build_sync_payload_prewarm(
                manifest_path=render_prewarm_manifest_path,
                prepared=render_source_pdf,
                payload_prewarm=sync_payload_prewarm,
                inheritable_keys=inheritable_keys,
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
                typst_font_family=typst_font_family,
                inheritable_keys=inheritable_keys,
            )
        )
        if not no_cache and (payload_prewarm is None or payload_prewarm.cache_tier != "full"):
            refreshed_payload = dict(merged_sync_payload_prewarm)
            if render_prewarm_manifest_path is not None:
                refreshed_payload["_manifest_path"] = str(render_prewarm_manifest_path)
            payload_prewarm = render_payload_prewarm_from_manifest_payload(
                refreshed_payload,
                document_analysis=getattr(render_source_pdf, "document_analysis", None),
                cache_tier="full",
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
        inheritable_keys = inheritable_payload_keys_for_tier(None)
        merged_sync_payload_prewarm = build_sync_payload_prewarm(
            manifest_path=render_prewarm_manifest_path,
            prepared=render_source_pdf,
            payload_prewarm=sync_payload_prewarm,
            inheritable_keys=inheritable_keys,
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
            typst_font_family=typst_font_family,
            inheritable_keys=inheritable_keys,
        )
        refreshed_payload = dict(merged_sync_payload_prewarm)
        refreshed_payload["_manifest_path"] = str(render_prewarm_manifest_path)
        payload_prewarm = render_payload_prewarm_from_manifest_payload(
            refreshed_payload,
            document_analysis=getattr(render_source_pdf, "document_analysis", None),
            cache_tier="full",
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
    reflowed_toc_entries: dict[str, dict[str, str]] = {}
    try:
        with staged_render_publish(output_pdf_path) as staged:
            staged_context = replace(context, output_pdf_path=staged.output_pdf_path)
            for attempt in range(2):
                active_translated_pages = cover_fallback_plan.apply_to_translated_pages(selected_pages)
                pages_rendered, render_diagnostics = dispatch_with_render_engine(
                    mode=render_plan.effective_render_mode,
                    source_pdf_path=render_source_pdf.path,
                    translated_pages=active_translated_pages,
                    context=staged_context,
                    extract_selected_pages=extract_selected_pages,
                    defer_reader_layout_cleanup=True,
                    typst_dispatch=lambda _pages=active_translated_pages: _dispatch_render_mode(
                        mode=render_plan.effective_render_mode,
                        source_pdf_path=render_source_pdf.path,
                        translated_pages=_pages,
                        context=staged_context,
                        extract_selected_pages=extract_selected_pages,
                    ),
                )
                rendered_page_map = _build_rendered_page_map(
                    source_pdf_path=render_plan.render_inputs.source_pdf_path,
                    output_pdf_path=staged.output_pdf_path,
                    selected_page_indices=sorted(render_plan.selected_pages),
                    extract_selected_pages=extract_selected_pages,
                    start_page=start,
                    end_page=stop,
                    dual_mode=is_dual_mode,
                )
                has_active_toc_replacements = (
                    toc_replace_plan is not None
                    and bool(toc_replace_plan.pages)
                    and any(
                        (page_plan.replaced() if hasattr(page_plan, "replaced") else True)
                        for page_plan in toc_replace_plan.pages.values()
                    )
                )
                if not has_active_toc_replacements:
                    if toc_replace_plan is None or toc_mode != TOC_MODE_REPLACE:
                        render_diagnostics["symbol_replace"] = symbol_replace_diagnostics
                    break
                try:
                    replacement_diagnostics = apply_toc_replace(
                        output_pdf_path=staged.output_pdf_path,
                        source_pdf_path=render_plan.render_inputs.source_pdf_path,
                        plan=toc_replace_plan,
                        page_indices=sorted(render_plan.selected_pages),
                        extract_selected_pages=extract_selected_pages,
                        page_offset=start,
                        page_map=rendered_page_map,
                    )
                except Exception as exc:  # noqa: BLE001 - preserve prior output on failure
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

                needs_reflow = dict(replacement_diagnostics.get("needs_reflow_entries") or {})
                if needs_reflow:
                    if attempt == 0 and _unhold_failed_toc_entries(toc_replace_plan, needs_reflow):
                        for page_idx, entries in needs_reflow.items():
                            reflowed_toc_entries[str(page_idx)] = dict(entries)
                        selected_pages = toc_replace_plan.without_replaced_items(render_plan.selected_pages)
                        staged.output_pdf_path.unlink(missing_ok=True)
                        clear_reader_layout(staged.output_pdf_path)
                        print(
                            f"TOC in-place replacement erase-check failed; reflowing entries into main render: {needs_reflow}",
                            flush=True,
                        )
                        continue
                    raise RuntimeError(
                        "In-place replacement erase-check failed and could not reflow held entries: "
                        f"{needs_reflow}"
                    )

                if reflowed_toc_entries:
                    replacement_diagnostics["reflowed_entries"] = reflowed_toc_entries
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
                break

            if reflowed_toc_entries and "toc_replace" not in render_diagnostics:
                toc_replace_diagnostics = {
                    **toc_replace_diagnostics,
                    "reflowed_entries": reflowed_toc_entries,
                }
                render_diagnostics["toc_replace"] = toc_replace_diagnostics

            if staged.output_pdf_path.is_file():
                try:
                    link_diagnostics = relocate_translated_links(
                        staged.output_pdf_path,
                        render_plan.render_inputs.source_pdf_path,
                        cover_fallback_plan.apply_to_translated_pages(selected_pages),
                        page_map=rendered_page_map,
                        dual_mode=is_dual_mode,
                    )
                except Exception as exc:
                    render_diagnostics["link_relocation"] = {"error": f"{type(exc).__name__}: {exc}"}
                    raise RuntimeError(
                        "Link relocation failed during staged render post-processing; "
                        f"aborting publish to preserve prior artifacts: {type(exc).__name__}: {exc}"
                    ) from exc
            else:
                link_diagnostics = {"skipped": "no_staged_output_pdf"}
            render_diagnostics["link_relocation"] = link_diagnostics
            print(f"link relocation: {link_diagnostics}", flush=True)
            staged.clear_reader_layout_on_commit = bool(
                render_diagnostics.pop("_clear_reader_layout_on_commit", False)
            )
        combined_diagnostics = {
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
        return pages_rendered, combined_diagnostics
    finally:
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


def _build_rendered_page_map(
    *,
    source_pdf_path: Path,
    output_pdf_path: Path,
    selected_page_indices: list[int],
    extract_selected_pages: bool,
    start_page: int,
    end_page: int,
    dual_mode: bool,
) -> RenderPageMap | None:
    if not Path(source_pdf_path).is_file() or not Path(output_pdf_path).is_file():
        return None
    try:
        import fitz

        with fitz.open(source_pdf_path) as source_doc, fitz.open(output_pdf_path) as output_doc:
            return RenderPageMap.for_rendered_pdf(
                source_page_count=len(source_doc),
                output_page_count=len(output_doc),
                selected_page_indices=selected_page_indices,
                extract_selected_pages=extract_selected_pages,
                start_page=start_page,
                end_page=end_page,
                dual_mode=dual_mode,
            )
    except Exception:
        return None


def _unhold_failed_toc_entries(toc_replace_plan, failed_by_page: dict[int, dict[str, str]]) -> bool:
    """Release erase-check-failed entries back into main rendering so no block is silently dropped."""
    changed = False
    for raw_page_index, failed_map in failed_by_page.items():
        page_plan = toc_replace_plan.pages.get(int(raw_page_index))
        if page_plan is None or not failed_map:
            continue
        for entry in page_plan.entries:
            reason = failed_map.get(entry.block_id)
            if reason and entry.replaced:
                entry.status = str(reason)
                entry.detail = "erase_check_failed_reflowed"
                changed = True
        replaced_ids = {entry.block_id for entry in page_plan.replaced()}
        retained_labels = [
            label
            for label in page_plan.page_labels
            if str(label.get("entry_block_id") or "") in replaced_ids
        ]
        new_held_ids = replaced_ids | {
            str(label.get("item_id") or "")
            for label in retained_labels
            if str(label.get("item_id") or "")
        }
        if new_held_ids != page_plan.held_ids:
            page_plan.held_ids = new_held_ids
            page_plan.page_labels = retained_labels
            changed = True
    return changed


def _protected_pages_for_render(translations_dir: Path) -> dict[int, list[dict]]:
    return protected_pages_from_document_path(
        Path(translations_dir).parent / "ocr" / "normalized" / "document.v1.json"
    )
