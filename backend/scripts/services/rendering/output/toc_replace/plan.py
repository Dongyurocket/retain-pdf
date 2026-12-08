from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from services.rendering.output.toc_replace import page_ops
from services.rendering.output.toc_replace.text import MARKUP_RE
from services.rendering.output.toc_replace.text import Char
from services.rendering.output.toc_replace.text import chars_in
from services.rendering.output.toc_replace.text import description_translation
from services.rendering.output.toc_replace.text import has_cjk
from services.rendering.output.toc_replace.text import meaningful
from services.rendering.output.toc_replace.text import median
from services.rendering.output.toc_replace.text import missing_glyphs
from services.rendering.output.toc_replace.text import page_chars
from services.rendering.output.toc_replace.text import place
from services.rendering.output.toc_replace.text import split_by_lines
from services.rendering.output.toc_replace.text import split_to_lines
from services.rendering.output.toc_replace.text import title_translation
from services.rendering.output.toc_replace.text import visible_count
from services.rendering.policy.cleanup_policy import item_is_marked_non_translated
from services.rendering.policy.cleanup_policy import item_render_output_text

TOC_MODE_REFLOW = "reflow"
TOC_MODE_REPLACE = "replace"
TOC_ENTRY_ROLE = "toc_entry"
TOC_PAGE_LABEL_ROLE = "toc_page_label"
SYMBOL_ENTRY_ROLE = "symbol_entry"
REPLACEMENT_ROLES = frozenset({TOC_ENTRY_ROLE, SYMBOL_ENTRY_ROLE})
HELD_FLAG = "toc_replace_held"
MIN_SCALE = 0.8
SCALE_STEP = 0.02
RIGHT_GAP_EM = 0.3
SCAN_INVISIBLE_SHARE = 0.5


@dataclass
class LinePlan:
    text: str
    x: float
    baseline: float
    size: float
    width: float
    items: list[tuple[float, str]]
    markup: bool = False

    def rect(self) -> list[float]:
        return [self.x, self.baseline - 0.88 * self.size, self.x + self.width, self.baseline + 0.12 * self.size]


@dataclass
class EntryPlan:
    block_id: str
    status: str
    role: str = TOC_ENTRY_ROLE
    source_title: str = ""
    title: str = ""
    src_lines: int = 0
    size: float = 0.0
    scale: float = 1.0
    erase: str = "chars"
    title_rects: list[list[float]] = field(default_factory=list)
    probes: list[list[float]] = field(default_factory=list)
    covers: list[dict] = field(default_factory=list)
    title_keys: list[tuple] = field(default_factory=list)
    protected: list[list[float]] = field(default_factory=list)
    lines: list[LinePlan] = field(default_factory=list)
    split_mode: str = ""
    gap_src_em: float | None = None
    gap_new_em: float | None = None
    detail: str = ""
    text_layer: str = ""
    markup: bool = False

    @property
    def replaced(self) -> bool:
        return self.status in {"placed", "shrunk"}

    def summary(self) -> dict:
        result = {
            "block_id": self.block_id,
            "role": self.role,
            "status": self.status,
            "src_lines": self.src_lines,
        }
        if self.detail:
            result["detail"] = self.detail
        if self.replaced:
            result.update(scale=round(self.scale, 3), erase=self.erase)
        return result


@dataclass
class PagePlan:
    page_index: int
    mode: str
    entries: list[EntryPlan]
    held_ids: set[str]
    page_labels: list[dict] = field(default_factory=list)

    def replaced(self) -> list[EntryPlan]:
        return [entry for entry in self.entries if entry.replaced]


@dataclass
class TocReplacePlan:
    font_path: Path | None
    pages: dict[int, PagePlan] = field(default_factory=dict)
    reflow_pages: dict[int, str] = field(default_factory=dict)

    def hold(self, pages: dict[int, list[dict]]) -> dict[int, list[dict]]:
        output: dict[int, list[dict]] = {}
        for page_index, items in pages.items():
            page_plan = self.pages.get(int(page_index))
            output[page_index] = (
                [
                    {**item, "metadata": {**(item.get("metadata") or {}), HELD_FLAG: True}}
                    if str(item.get("item_id") or "") in page_plan.held_ids
                    else item
                    for item in items
                ]
                if page_plan
                else items
            )
        return output

    def diagnostics(self) -> dict:
        statuses: dict[str, int] = {}
        roles: dict[str, dict[str, int]] = {}
        for page in self.pages.values():
            for entry in page.entries:
                statuses[entry.status] = statuses.get(entry.status, 0) + 1
                role_statuses = roles.setdefault(entry.role, {})
                role_statuses[entry.status] = role_statuses.get(entry.status, 0) + 1
        return {
            "mode": TOC_MODE_REPLACE,
            "font": self.font_path.name if self.font_path else "",
            "pages": sorted(self.pages),
            "reflow_pages": {str(index): reason for index, reason in sorted(self.reflow_pages.items())},
            "entries": statuses,
            "roles": roles,
        }

    def without_replaced_items(self, pages: dict[int, list[dict]]) -> dict[int, list[dict]]:
        """Keep successful replacements out of the normal overlay and cleanup path."""
        output: dict[int, list[dict]] = {}
        for page_index, items in pages.items():
            page_plan = self.pages.get(int(page_index))
            if page_plan is None or not page_plan.held_ids:
                output[page_index] = items
            else:
                output[page_index] = [
                    item for item in items if str(item.get("item_id") or "") not in page_plan.held_ids
                ]
        return output


def _box(value) -> list[float] | None:
    if isinstance(value, (list, tuple)) and len(value) == 4:
        try:
            return [float(part) for part in value]
        except (TypeError, ValueError):
            return None
    return None


def _document_blocks(document_path: Path | None) -> dict[tuple[int, str], dict]:
    if document_path is None or not Path(document_path).is_file():
        return {}
    data = json.loads(Path(document_path).read_text(encoding="utf-8"))
    found: dict[tuple[int, str], dict] = {}
    for page in data.get("pages") or []:
        page_index = int(page.get("page_index", -1))
        for position, block in enumerate(page.get("blocks") or []):
            if isinstance(block, dict) and str(block.get("structure_role") or "") in REPLACEMENT_ROLES:
                block_id = str(block.get("block_id") or "")
                found[(page_index, block_id)] = block
                found[(page_index, _canonical_block_id(block_id))] = block
                # Normalization uses four-digit IDs; translation items use three.
                # Position is the stable bridge after the splitter renumbers blocks.
                found[(page_index, f"#{position}")] = block
    return found


_BLOCK_ID_RE = re.compile(r"^(p\d+-b)(\d+)(.*)$")


def _canonical_block_id(value: str) -> str:
    match = _BLOCK_ID_RE.fullmatch(str(value or ""))
    if not match:
        return str(value or "")
    return f"{match.group(1)}{int(match.group(2))}{match.group(3)}"


def _item_metadata(item: dict, blocks: dict, page_index: int) -> dict:
    item_id = str(item.get("item_id") or "")
    block = blocks.get((page_index, item_id)) or blocks.get((page_index, _canonical_block_id(item_id)))
    if block is None:
        block_idx = item.get("block_idx")
        if isinstance(block_idx, int) and not isinstance(block_idx, bool):
            block = blocks.get((page_index, f"#{block_idx}"))
    return {**(item.get("metadata") or {}), **((block or {}).get("metadata") or {})}


def _item_role(item: dict) -> str:
    return str(item.get("structure_role") or "").strip().lower()


def _translated_title(item: dict, metadata: dict) -> str:
    if _item_role(item) == SYMBOL_ENTRY_ROLE:
        if item_is_marked_non_translated(item) or metadata.get("symbol_entry_keep_original"):
            return ""
        return description_translation(
            item_render_output_text(item),
            symbol=str(metadata.get("symbol_entry_symbol") or ""),
            separator=str(metadata.get("symbol_entry_separator") or ""),
            unit=str(metadata.get("symbol_entry_unit") or ""),
            source=str(metadata.get("symbol_entry_description") or item.get("source_text") or ""),
        )
    if item_is_marked_non_translated(item):
        return ""
    return title_translation(
        item_render_output_text(item),
        number=str(metadata.get("toc_entry_number") or ""),
        label=str(metadata.get("toc_entry_label") or ""),
        page_label=str(metadata.get("toc_entry_page_label") or ""),
        source_title=str(metadata.get("toc_entry_title") or item.get("source_text") or ""),
    )


def _title_chars_for_line(chars: list[Char], box: list[float]) -> list[Char]:
    return chars_in(chars, box)


def _row_neighbors(chars: list[Char], mine: set[int], baseline: float, size: float) -> list[Char]:
    return [
        char
        for char in chars
        if id(char) not in mine and not char.c.isspace() and abs(char.base - baseline) < size * 0.5
    ]


def _synthetic_scan_chars(entries: list[tuple[dict, dict]], chars: list[Char]) -> list[Char]:
    synthetic: list[Char] = []
    for item, metadata in entries:
        if _item_role(item) != TOC_ENTRY_ROLE:
            continue
        if str(metadata.get("toc_entry_text_layer") or "") != "none":
            continue
        for line in metadata.get("toc_entry_title_lines") or []:
            box = _box(line.get("bbox")) if isinstance(line, dict) else None
            if box and not chars_in(chars, box):
                size = float(line.get("size") or box[3] - box[1])
                baseline = float(line.get("baseline") or box[3])
                synthetic.append(
                    Char("\u25a0", *box, baseline, size, invisible=True)
                )
    return synthetic


def _plan_entry(item: dict, metadata: dict, chars: list[Char], font, page) -> EntryPlan:
    item_id = str(item.get("item_id") or "")
    role = _item_role(item)
    is_symbol = role == SYMBOL_ENTRY_ROLE
    lines_key = "symbol_entry_description_lines" if is_symbol else "toc_entry_title_lines"
    source_key = "symbol_entry_description" if is_symbol else "toc_entry_title"
    title_lines = [
        line
        for line in metadata.get(lines_key) or []
        if isinstance(line, dict) and _box(line.get("bbox"))
    ]
    entry = EntryPlan(
        block_id=item_id,
        status="kept_no_title",
        role=role or TOC_ENTRY_ROLE,
        source_title=str(metadata.get(source_key) or item.get("source_text") or ""),
        src_lines=len(title_lines),
        text_layer=str(metadata.get("toc_entry_text_layer") or ""),
    )
    if is_symbol and metadata.get("symbol_entry_keep_original"):
        entry.status = "kept_original"
        entry.detail = str(metadata.get("symbol_entry_keep_reason") or "symbol_entry_keep_original")
        return entry
    if not title_lines:
        return entry
    line_chars = [_title_chars_for_line(chars, line["bbox"]) for line in title_lines]
    if not any(line_chars) and entry.text_layer != "none":
        return entry
    raw_translation = _translated_title(item, metadata)
    if not raw_translation:
        entry.status = "kept_no_translation"
        return entry
    if meaningful(raw_translation) in {
        meaningful(entry.source_title),
        meaningful(str(item.get("source_text") or "")),
    }:
        entry.status = "kept_same_as_source"
        return entry
    if not has_cjk(raw_translation) and not has_cjk(entry.source_title):
        entry.status = "kept_same_as_source"
        entry.detail = "no_cjk"
        return entry
    if MARKUP_RE.search(raw_translation) or "\n" in raw_translation:
        entry.status = "kept_markup"
        return entry
    missing = missing_glyphs(raw_translation, font)
    if missing:
        entry.status = "kept_missing_glyph"
        entry.detail = "".join(missing[:10])
        return entry

    entry.title = raw_translation
    entry.size = float(title_lines[0].get("size") or median(char.size for char in (line_chars[0] or line_chars[-1])))
    specs: list[dict] = []
    for line, line_chars_for_title in zip(title_lines, line_chars):
        if line_chars_for_title:
            baseline = float(line.get("baseline") or median(char.base for char in line_chars_for_title))
            start = line_chars_for_title[0].x0
            end = line_chars_for_title[-1].x1
            mine = {id(char) for char in line_chars_for_title}
            right_candidates = [
                char.x0
                for char in _row_neighbors(chars, mine, baseline, entry.size)
                if char.x0 >= end - 0.01
            ]
            right_candidates.extend(
                box[0]
                for key in ("toc_entry_number_bbox", "toc_entry_label_bbox", "toc_entry_page_bbox")
                if (box := _box(metadata.get(key))) is not None
                and box[0] >= end - 0.01
                and box[1] < baseline
                and box[3] > baseline - 0.7 * entry.size
            )
            if is_symbol:
                right_candidates.extend(
                    box[0]
                    for raw_box in metadata.get("symbol_entry_unit_bboxes") or []
                    if (box := _box(raw_box)) is not None
                    and box[0] >= end - 0.01
                    and box[1] < baseline
                    and box[3] > baseline - 0.7 * entry.size
                )
            next_start = min(right_candidates) if right_candidates else float(page.rect.width)
            edge = (
                float(metadata.get("symbol_entry_right_limit") or page.rect.width)
                if is_symbol
                else float(page.rect.width)
            )
            specs.append(
                {
                    "x0": start,
                    "baseline": baseline,
                    "end": end,
                    "limit": (
                        next_start - RIGHT_GAP_EM * entry.size
                        if right_candidates
                        else (max(edge, end) if is_symbol else page.rect.width - RIGHT_GAP_EM * entry.size)
                    ),
                }
            )
        elif entry.text_layer == "none":
            box = _box(line.get("bbox"))
            if box:
                specs.append(
                    {
                        "x0": box[0],
                        "baseline": float(line.get("baseline") or box[3]),
                        "end": box[2],
                        "limit": box[2],
                    }
                )
    if not specs:
        entry.status = "kept_no_title"
        return entry
    widths = [spec["limit"] - spec["x0"] for spec in specs]
    source_widths = [max(spec["end"] - spec["x0"], 1.0) for spec in specs]
    scale = 1.0
    placed_lines = None
    while scale >= MIN_SCALE - 1e-9:
        size = entry.size * scale
        candidate = (
            split_by_lines(entry.title, font, size, widths, source_widths)
            if len(specs) > 1 and visible_count(entry.title) >= 2 * len(specs)
            else split_to_lines(entry.title, font, size, [widths[-1]])
        )
        if candidate:
            placed_lines = candidate
            break
        scale = round(scale - SCALE_STEP, 4)
    if not placed_lines:
        entry.status = "kept_does_not_fit"
        return entry
    used_specs = specs if len(placed_lines) == len(specs) else [specs[-1]]
    entry.lines = []
    for text, spec in zip(placed_lines, used_specs):
        offsets, width = place(text, font, entry.size * scale)
        items = [(spec["x0"] + offset, char) for offset, char in offsets]
        entry.lines.append(
            LinePlan(text, spec["x0"], spec["baseline"], entry.size * scale, width, items)
        )
    entry.title_rects = [_box(line["bbox"]) for line in title_lines if _box(line.get("bbox"))]
    entry.title_keys = [char.key() for chars_for_line in line_chars for char in chars_for_line if char.c != "\u25a0"]
    protected_keys = (
        (
            metadata.get("symbol_entry_symbol_bbox"),
            metadata.get("symbol_entry_separator_bbox"),
            *(metadata.get("symbol_entry_unit_bboxes") or []),
            *(metadata.get("symbol_entry_formula_bboxes") or []),
        )
        if is_symbol
        else tuple(
            metadata.get(key)
            for key in ("toc_entry_number_bbox", "toc_entry_label_bbox", "toc_entry_page_bbox")
        )
    )
    entry.protected = [box for box in (_box(value) for value in protected_keys) if box]
    entry.erase = "cover" if entry.text_layer == "none" or any(
        char.invisible for chars_for_line in line_chars for char in chars_for_line
    ) else "chars"
    if entry.erase == "cover":
        entry.covers = [
            {"rect": rect, "fill": page_ops.surrounding_fill(page, rect)}
            for rect in entry.title_rects
        ]
        entry.probes = []
    else:
        entry.probes = []
        for chars_for_line in line_chars:
            if not chars_for_line:
                continue
            center_y = median(char.cy for char in chars_for_line)
            entry.probes.append(
                [
                    chars_for_line[0].cx - 0.1,
                    center_y - 0.1,
                    chars_for_line[-1].cx + 0.1,
                    center_y + 0.1,
                ]
            )
    entry.scale = scale
    entry.split_mode = "by_lines" if len(placed_lines) > 1 else "single"
    entry.status = "placed" if scale > 0.999 else "shrunk"
    return entry


def _plan_page(page, page_index: int, entries, label_items, font) -> PagePlan:
    chars = page_chars(page)
    chars.extend(_synthetic_scan_chars(entries, chars))
    planned = [
        _plan_entry(item, metadata, chars, font, page)
        for item, metadata in entries
    ]
    replaced_ids = {entry.block_id for entry in planned if entry.replaced}
    page_labels = [
        {
            "item_id": str(item.get("item_id") or ""),
            "entry_block_id": str(metadata.get("toc_page_label_entry_block_id") or ""),
            "bbox": list(item.get("bbox") or []),
            "text": str(item.get("source_text") or ""),
        }
        for item, metadata in label_items
        if str(metadata.get("toc_page_label_entry_block_id") or "") in replaced_ids
    ]
    held_ids = replaced_ids | {label["item_id"] for label in page_labels}
    invisible = sum(char.invisible for char in chars)
    mode = "scan" if chars and invisible / len(chars) >= SCAN_INVISIBLE_SHARE else "text"
    return PagePlan(
        page_index=page_index,
        mode=mode,
        entries=planned,
        held_ids=held_ids,
        page_labels=page_labels,
    )


def _outline_preflight(page, page_plan: PagePlan, font_path: Path) -> None:
    """Check CFF-to-vector conversion before the render plan omits TOC overlays."""
    import fitz
    from fontTools.pens.svgPathPen import SVGPathPen
    from fontTools.ttLib import TTFont

    typeface = TTFont(str(font_path), lazy=True)
    try:
        glyph_set = typeface.getGlyphSet()
        cmap = typeface.getBestCmap() or {}
        units_per_em = float(typeface["head"].unitsPerEm)
        paths: list[str] = []
        for entry in page_plan.replaced():
            for line in entry.lines:
                for x, char in line.items:
                    glyph_name = cmap.get(ord(char))
                    if not glyph_name:
                        raise ValueError(f"font has no mapping for U+{ord(char):04X}")
                    pen = SVGPathPen(glyph_set)
                    glyph_set[glyph_name].draw(pen)
                    path = pen.getCommands()
                    if path:
                        scale = line.size / units_per_em
                        paths.append(
                            f'<path d="{path}" transform="translate({x:.4f} {line.baseline:.4f}) '
                            f'scale({scale:.8f} {-scale:.8f})"/>'
                        )
        svg = (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{page.rect.width:.4f}pt" '
            f'height="{page.rect.height:.4f}pt" viewBox="0 0 {page.rect.width:.4f} {page.rect.height:.4f}">'
            f'<g fill="#000">{"".join(paths)}</g></svg>'
        )
        vector_page = fitz.open(stream=svg.encode("utf-8"), filetype="svg")
        try:
            vector_pdf = vector_page.convert_to_pdf()
        finally:
            vector_page.close()
        check = fitz.open(stream=vector_pdf, filetype="pdf")
        try:
            if len(check) != 1:
                raise ValueError("font outline overlay did not produce one PDF page")
            check[0].get_pixmap()
        finally:
            check.close()
    finally:
        typeface.close()


def plan_toc_replace(
    selected_pages: dict[int, list[dict]],
    *,
    source_pdf_path: Path,
    document_path: Path | None,
    font_path: Path | None,
    include_toc: bool = True,
    include_symbols: bool = True,
) -> TocReplacePlan:
    import fitz

    result = TocReplacePlan(font_path=font_path)
    replacement_pages = {
        int(page_index): items
        for page_index, items in selected_pages.items()
        if any(
            isinstance(item, dict)
            and (
                (include_toc and _item_role(item) == TOC_ENTRY_ROLE)
                or (include_symbols and _item_role(item) == SYMBOL_ENTRY_ROLE)
            )
            for item in items or []
        )
    }
    if not replacement_pages:
        return result
    if font_path is None or not Path(font_path).is_file():
        result.reflow_pages = {index: "font_missing" for index in replacement_pages}
        return result
    font = fitz.Font(fontfile=str(font_path))
    blocks = _document_blocks(document_path)
    with fitz.open(source_pdf_path) as source:
        for page_index, items in sorted(replacement_pages.items()):
            if page_index >= len(source):
                result.reflow_pages[page_index] = "page_missing"
                continue
            page = source[page_index]
            if page.rotation:
                result.reflow_pages[page_index] = "page_rotated"
                continue
            entries = [
                (item, _item_metadata(item, blocks, page_index))
                for item in items
                if isinstance(item, dict)
                and (
                    (include_toc and _item_role(item) == TOC_ENTRY_ROLE)
                    or (include_symbols and _item_role(item) == SYMBOL_ENTRY_ROLE)
                )
            ]
            label_items = [
                (item, dict(item.get("metadata") or {}))
                for item in items
                if include_toc and isinstance(item, dict) and _item_role(item) == TOC_PAGE_LABEL_ROLE
            ]
            try:
                page_plan = _plan_page(page, page_index, entries, label_items, font)
                if page_plan.replaced():
                    try:
                        _outline_preflight(page, page_plan, Path(font_path))
                    except Exception as exc:  # noqa: BLE001 - default to normal TOC overlay on unsupported fonts
                        for entry in page_plan.replaced():
                            entry.status = "kept_outline_unavailable"
                            entry.detail = f"{type(exc).__name__}: {exc}"[:160]
                        page_plan.held_ids.clear()
                        result.reflow_pages[page_index] = "font_outline_unavailable"

                if page_plan.replaced():
                    trial = fitz.open()
                    try:
                        trial.insert_pdf(source, from_page=page_index, to_page=page_index)
                        preflight = page_ops.erase_and_check(trial[0], page_plan)
                    finally:
                        trial.close()
                    for entry in page_plan.replaced():
                        reason = preflight["failed"].get(entry.block_id)
                        if reason:
                            entry.status = reason
                            entry.detail = "preflight_check_failed"
                    replaced_ids = {entry.block_id for entry in page_plan.replaced()}
                    page_plan.held_ids = replaced_ids | {
                        str(item.get("item_id") or "")
                        for item, metadata in label_items
                        if str(metadata.get("toc_page_label_entry_block_id") or "") in replaced_ids
                    }
                    page_plan.page_labels = [
                        label
                        for label in page_plan.page_labels
                        if label["entry_block_id"] in replaced_ids
                    ]
                result.pages[page_index] = page_plan
            except Exception as exc:  # noqa: BLE001 - a page-level fallback preserves output delivery
                result.reflow_pages[page_index] = f"error:{type(exc).__name__}: {exc}"[:240]
    return result


__all__ = [
    "HELD_FLAG",
    "REPLACEMENT_ROLES",
    "SYMBOL_ENTRY_ROLE",
    "TOC_ENTRY_ROLE",
    "TOC_MODE_REFLOW",
    "TOC_MODE_REPLACE",
    "TocReplacePlan",
    "plan_toc_replace",
]
