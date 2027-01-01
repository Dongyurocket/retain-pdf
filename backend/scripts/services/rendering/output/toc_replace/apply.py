from __future__ import annotations

from dataclasses import replace
import tempfile
from pathlib import Path

from foundation.config import fonts
from services.rendering.document.page_map import RenderPageMap
from services.rendering.output.rpr_fit.reader_layout import add_reader_layout_toc
from services.rendering.output.toc_replace import page_ops
from services.rendering.output.toc_replace.plan import TocReplacePlan
from services.rendering.output.toc_replace.text import has_cjk

FONT_NAME = "rpdftoc"


def _overlay_document(pages: list[tuple[float, float, list]], font_path: Path):
    import fitz
    from fontTools.pens.svgPathPen import SVGPathPen
    from fontTools.ttLib import TTFont

    typeface = TTFont(str(font_path), lazy=True)
    glyph_set = typeface.getGlyphSet()
    cmap = typeface.getBestCmap() or {}
    units_per_em = float(typeface["head"].unitsPerEm)
    rendered_pages = []
    for width, height, entries in pages:
        paths: list[str] = []
        for entry in entries:
            for line in entry.lines:
                for x, char in line.items:
                    glyph_name = cmap.get(ord(char))
                    if not glyph_name:
                        continue
                    pen = SVGPathPen(glyph_set)
                    glyph_set[glyph_name].draw(pen)
                    path = pen.getCommands()
                    if not path:
                        continue
                    scale = line.size / units_per_em
                    paths.append(
                        f'<path d="{path}" transform="translate({x:.4f} {line.baseline:.4f}) '
                        f'scale({scale:.8f} {-scale:.8f})"/>'
                    )
        svg = (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.4f}pt" '
            f'height="{height:.4f}pt" viewBox="0 0 {width:.4f} {height:.4f}">'
            f'<g fill="#000">{"".join(paths)}</g></svg>'
        )
        svg_document = fitz.open(stream=svg.encode("utf-8"), filetype="svg")
        try:
            vector_pdf = svg_document.convert_to_pdf()
        finally:
            svg_document.close()
        overlay_document = fitz.open(stream=vector_pdf, filetype="pdf")
        try:
            overlay_page = overlay_document[0]
            for entry in entries:
                for line in entry.lines:
                    for x, char in line.items:
                        overlay_page.insert_text(
                            (x, line.baseline),
                            char,
                            fontname="china-s",
                            fontsize=line.size,
                            render_mode=3,
                        )
            rendered_pages.append(overlay_document.tobytes(garbage=3, deflate=True))
        finally:
            overlay_document.close()
    typeface.close()

    overlay = fitz.open()
    for page_pdf in rendered_pages:
        overlay_page = fitz.open(stream=page_pdf, filetype="pdf")
        try:
            overlay.insert_pdf(overlay_page)
        finally:
            overlay_page.close()
    return overlay


def _line_blocks(entries: list) -> list[dict]:
    result = []
    for entry in entries:
        lines = []
        for line in entry.lines:
            items = []
            default_mode = not has_cjk(line.text)
            for x, text in line.items:
                item = {"x": x, "t": text}
                if default_mode:
                    item["mode"] = "dflt"
                items.append(item)
            lines.append(
                {
                    "text": line.text,
                    "x": line.x,
                    "baseline": line.baseline,
                    "width": round(line.width, 3),
                    "justified": False,
                    "items": items,
                }
            )
        result.append(
            {
                "id": entry.block_id,
                "fontSize": round(entry.lines[0].size, 3) if entry.lines else 0,
                "weight": "regular",
                "color": [0, 0, 0],
                "lines": lines,
            }
        )
    return result


def apply_toc_replace(
    *,
    output_pdf_path: Path,
    source_pdf_path: Path,
    plan: TocReplacePlan,
    page_indices: list[int] | tuple[int, ...] | None = None,
    extract_selected_pages: bool = False,
    page_offset: int = 0,
    page_map: RenderPageMap | None = None,
) -> dict:
    import fitz

    result = plan.diagnostics()
    if not plan.pages or plan.font_path is None:
        result["skipped"] = "no_planned_pages"
        return result
    selected = [int(index) for index in page_indices] if page_indices is not None else []
    checks: dict[str, dict] = {}
    placed_ids: dict[str, list[str]] = {}
    failed_entries_by_page: dict[int, dict[str, str]] = {}
    output_pdf_path = Path(output_pdf_path)
    with tempfile.TemporaryDirectory(prefix="toc-replace-", dir=str(output_pdf_path.parent)) as work:
        temporary = Path(work) / "toc-replaced.pdf"
        with fitz.open(output_pdf_path) as document, fitz.open(source_pdf_path) as source:
            resolved_page_map = page_map or RenderPageMap.for_rendered_pdf(
                source_page_count=len(source),
                output_page_count=len(document),
                selected_page_indices=selected if selected else list(range(len(document))),
                extract_selected_pages=extract_selected_pages,
                start_page=page_offset,
                end_page=max(selected) if selected else len(document) - 1,
            )
            targets = []
            reader_placements: list[dict] = []
            for source_index, page_plan in sorted(plan.pages.items()):
                output_index = resolved_page_map.target_page_index_for_source(source_index)
                if output_index is None or output_index < 0 or output_index >= len(document):
                    checks[str(source_index)] = {"skipped": "page_not_rendered"}
                    continue
                page = document[output_index]
                probe = fitz.open()
                try:
                    probe.insert_pdf(document, from_page=output_index, to_page=output_index)
                    report = page_ops.erase_and_check(probe[0], page_plan)
                finally:
                    probe.close()
                checks[str(source_index)] = {
                    **report["summary"],
                    "failed_entries": report["failed"],
                }
                if report["failed"]:
                    failed_entries_by_page[int(source_index)] = {
                        str(block_id): str(reason)
                        for block_id, reason in report["failed"].items()
                    }
                replacements = [
                    entry for entry in page_plan.replaced()
                    if entry.block_id not in report["failed"]
                ]
                if replacements:
                    accepted_plan = replace(page_plan, entries=replacements)
                    page_ops.erase(page, accepted_plan)
                    redrawn_labels = []
                    if page_plan.mode == "text":
                        for label in page_plan.page_labels:
                            bbox = label.get("bbox") or []
                            expected = "".join(str(label.get("text") or "").split())
                            if len(bbox) != 4 or not expected:
                                continue
                            label_rect = fitz.Rect(*bbox)
                            actual = "".join(page.get_text("text", clip=label_rect).split())
                            if actual == expected or source_index >= len(source):
                                continue
                            page.show_pdf_page(
                                label_rect,
                                source,
                                source_index,
                                clip=label_rect,
                                overlay=True,
                            )
                            redrawn_labels.append(label["item_id"])
                    checks[str(source_index)]["page_labels_redrawn"] = redrawn_labels
                    erase_regions = [
                        {"rect": list(cover["rect"]), "fill": list(cover["fill"])}
                        for entry in replacements
                        for cover in entry.covers
                    ] + [
                        {"rect": list(probe_rect), "fill": None}
                        for entry in replacements
                        for probe_rect in entry.probes
                    ]
                    reader_placements.append(
                        {
                            "source_page_index": int(source_index),
                            "output_page_index": int(output_index),
                            "page_index": int(source_index),
                            "blocks": _line_blocks(replacements),
                            "erase": erase_regions,
                        }
                    )
                placed_ids[str(source_index)] = [entry.block_id for entry in replacements]
                if replacements:
                    targets.append((page, replacements))
            if targets:
                overlay = _overlay_document(
                    [(page.rect.width, page.rect.height, entries) for page, entries in targets],
                    plan.font_path,
                )
                try:
                    for overlay_index, (page, _entries) in enumerate(targets):
                        page.show_pdf_page(page.rect, overlay, overlay_index, overlay=True)
                finally:
                    overlay.close()
            document.save(temporary, garbage=3, deflate=True)
        temporary.replace(output_pdf_path)
    if reader_placements:
        try:
            result["reader_layout_toc"] = add_reader_layout_toc(
                output_pdf_path=output_pdf_path,
                placements=reader_placements,
                original_pdf_path=source_pdf_path,
                font_dirs=fonts.typst_font_dirs(),
                font_file=plan.font_path,
            )
        except Exception as exc:
            raise RuntimeError(
                f"reader-layout TOC sync failed; aborting in-place TOC publish: {type(exc).__name__}: {exc}"
            ) from exc
    result["checks"] = checks
    result["placed_ids"] = placed_ids
    result["failed_entries"] = {
        str(page_index): dict(entries)
        for page_index, entries in sorted(failed_entries_by_page.items())
    }
    result["needs_reflow_entries"] = {
        int(page_index): dict(entries)
        for page_index, entries in sorted(failed_entries_by_page.items())
    }
    result["page_replacements"] = {
        str(page_index): [entry.summary() for entry in page.entries]
        for page_index, page in plan.pages.items()
    }
    return result


__all__ = ["apply_toc_replace"]
