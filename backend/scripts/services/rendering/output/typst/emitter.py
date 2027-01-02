from __future__ import annotations

from pathlib import Path

from foundation.config import fonts
from services.rendering.layout.model.block_view import layout_block_to_render_block
from services.rendering.layout.model.models import RenderPageSpec
from services.rendering.output.typst import block_config as typst_config
from services.rendering.output.typst.fit_helpers import page_spec_fit_helpers
from services.rendering.output.typst.block_renderer import build_typst_block
from services.rendering.output.typst.shared import escape_typst_string
from services.rendering.output.typst.shared import resolve_typst_asset_relpath
from services.rendering.output.typst.shared import typst_font_family_expr
from services.pipeline_shared.events import emit_render_page_progress


def build_typst_source_from_page_specs(
    *,
    background_pdf_path: Path,
    page_specs: list[RenderPageSpec],
    work_dir: Path,
    font_family: str = fonts.TYPST_DEFAULT_FONT_FAMILY,
    precleaned_background_page_indices: frozenset[int] | None = None,
) -> str:
    source_rel = escape_typst_string(resolve_typst_asset_relpath(background_pdf_path, work_dir))
    font_expr = typst_font_family_expr(font_family)
    lines = [
        f"#set text(font: {font_expr}, size: {fonts.DEFAULT_FONT_SIZE}pt)",
    ]
    lines.extend(typst_config.typst_package_imports())
    lines.extend(page_spec_fit_helpers())

    precleaned_pages = precleaned_background_page_indices or frozenset()
    total_pages = len(page_specs)
    for page_offset, spec in enumerate(page_specs):
        # Emit flat sibling #page(...)[...] elements rather than top-level #set page(...) + #pagebreak()
        # so multi-hundred-page books do not build an N-deep StyledElem recursion chain in Typst.
        lines.append(f"#page(width: {spec.page_width_pt}pt, height: {spec.page_height_pt}pt, margin: 0pt, fill: none)[")
        lines.append(
            f'#place(top + left, dx: 0pt, dy: 0pt, image("{source_rel}", page: {spec.page_index + 1}, width: {spec.page_width_pt}pt))'
        )
        page_precleaned = spec.page_index in precleaned_pages
        for block_index, block in enumerate(spec.blocks):
            block_id = f"rp{page_offset}_{block.block_id}_{block_index}"
            is_cover_fallback = bool(block.use_cover_fill) and str(block.skip_reason or "") in {
                "typst_cover_fallback",
                "typst_item_cover_fallback",
            }
            lines.append(
                build_typst_block(
                    block_id,
                    layout_block_to_render_block(block),
                    include_fill=False,
                    suppress_cover_fill=page_precleaned and not is_cover_fallback,
                )
            )
        lines.append("]")
        emit_render_page_progress(
            current=page_offset + 1,
            total=total_pages,
            message=f"正在生成 Typst 页面，第 {page_offset + 1}/{total_pages} 页",
            payload={
                "render_stage": "typst_source_build",
                "page_index": spec.page_index,
                "substage": "render_pages",
            },
        )
    return "\n".join(lines) + "\n"
