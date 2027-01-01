"""Relocate preserved PDF link hit areas onto their translated text."""
from __future__ import annotations

from pathlib import Path
import re
import unicodedata

import fitz
import pikepdf

from services.document_schema.semantics import policy_translate
from services.rendering.document.page_map import RenderPageMap


def _inside(x: float, y: float, region) -> bool:
    return region[0] <= x < region[2] and region[1] <= y < region[3]


class _Char(tuple):
    """Character and source rectangle; line breaks use a ``None`` rectangle."""

    __slots__ = ()

    @property
    def center(self) -> tuple[float, float]:
        box = self[1]
        return ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)


def _characters(page: fitz.Page, regions) -> list[_Char]:
    normalized_regions = [tuple(region) for region in regions]
    chars: list[_Char] = []
    for block in page.get_text("rawdict").get("blocks", []):
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                for char in span.get("chars", []):
                    box = tuple(char["bbox"])
                    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
                    if any(_inside(cx, cy, region) for region in normalized_regions):
                        chars.append(_Char((char["c"], box)))
            chars.append(_Char(("\n", None)))
    return chars


def _in_rect(chars: list[_Char], rect: fitz.Rect) -> list[_Char]:
    region = tuple(rect)
    return [char for char in chars if char[1] and _inside(*char.center, region)]


def _anchor_pattern(text: str, destination: str) -> str:
    text = unicodedata.normalize("NFKC", text).strip()
    numbers = re.findall(r"\d+", text)
    short_figure = re.fullmatch(r"f(\d+)", destination, re.I)
    if short_figure:
        figure = re.fullmatch(r"(?:fig(?:ure)?s?\.?\s*)?(\d+)[a-z]?", text, re.I)
        if not figure or figure[1] != short_figure[1]:
            return r"(?P<anchor>(?!))"
        label = re.escape(figure[1])
        if text[0].isdigit():
            return r"图\s*(?P<anchor>" + label + r")(?!\d)"
        return r"(?P<anchor>图)\s*" + label + r"(?!\d)"
    if re.match(r"Fig(?:ure)?\.?", text, re.I) and numbers:
        return r"(?P<anchor>图)\s*" + re.escape(numbers[0]) + r"(?!\d)"
    if re.match(r"Tables?", text, re.I) and numbers:
        return r"(?P<anchor>表)\s*" + re.escape(numbers[0]) + r"(?!\d)"
    if destination.startswith(("fig", "tab")) and numbers:
        label = "图" if destination.startswith("fig") else "表"
        return label + r"\s*(?P<anchor>" + re.escape(numbers[0]) + r")(?!\d)"
    if text.startswith("Appendix"):
        return r"(?P<anchor>附录)"
    if text in {"∗", "*", "⋆"}:
        return r"(?P<anchor>[∗*⋆])"
    if destination.startswith(("figure.", "table.", "section.", "equation.")) and numbers:
        prefix = {
            "figure": r"(?:图|Fig(?:ure)?\.?)",
            "table": r"(?:表|Table)",
            "section": r"(?:第|节|§|Section)",
            "equation": r"(?:式|Eq(?:uation)?\.?)",
        }[destination.split(".", 1)[0]]
        return prefix + r"\s*[（(]?\s*(?P<anchor>" + re.escape(numbers[-1]) + r")(?!\d)"
    if destination.startswith("cite.") and numbers:
        return r"(?<!\d)(?P<anchor>" + re.escape(numbers[0]) + r")(?!\d)"
    return r"(?P<anchor>" + re.escape(text.strip()) + r")"


class _PageCharacters:
    """Read each page's text once and retain only a small page window."""

    def __init__(self, pdf: fitz.Document, page_number):
        self._pdf = pdf
        self._page_number = page_number
        self._cache: dict[int, list[_Char]] = {}

    def __getitem__(self, page_index: int) -> list[_Char]:
        if page_index not in self._cache:
            page = self._pdf[self._page_number(page_index)]
            self._cache[page_index] = _characters(page, [page.rect])
        return self._cache[page_index]

    def forget_before(self, page_index: int) -> None:
        for key in [key for key in self._cache if key < page_index]:
            del self._cache[key]


_KEEP_PAGES_BEHIND = 2
_TRANSLATION_TEXT_KEYS = (
    "render_protected_text",
    "protected_translated_text",
    "translated_text",
    "translation_unit_protected_translated_text",
    "translation_unit_translated_text",
    "group_protected_translated_text",
    "group_translated_text",
)


def _same_link(existing: dict, source_link: dict) -> bool:
    try:
        same_rect = sum(
            abs(a - b)
            for a, b in zip(existing["from"], source_link["from"])
        ) < 1
    except (KeyError, TypeError):
        return False
    if not same_rect or existing.get("kind") != source_link.get("kind"):
        return False
    for key in ("uri", "nameddest", "page"):
        if existing.get(key) != source_link.get(key):
            return False
    return True


def _copy_link_dict(
    source_link: dict,
    *,
    x_offset: float,
    destination_indices: dict[int, int],
    source_doc: fitz.Document,
    offset_destination_x: bool,
) -> dict | None:
    link = {
        key: value
        for key, value in source_link.items()
        if key in {"kind", "from", "uri", "page", "to", "zoom", "nameddest"}
    }
    if x_offset:
        rect = fitz.Rect(link["from"])
        link["from"] = fitz.Rect(rect.x0 + x_offset, rect.y0, rect.x1 + x_offset, rect.y1)
    if link.get("kind") == fitz.LINK_GOTO:
        destination = int(link.get("page", -1))
        if destination not in destination_indices:
            return None
        link["page"] = destination_indices[destination]
        if offset_destination_x and link.get("to") is not None:
            dest_x_offset = (
                float(source_doc[destination].rect.width)
                if 0 <= destination < len(source_doc)
                else x_offset
            )
            to_val = link["to"]
            try:
                to_pt = fitz.Point(to_val)
                link["to"] = fitz.Point(to_pt.x + dest_x_offset, to_pt.y)
            except (TypeError, ValueError):
                pass
    return link


def _restore_missing_source_links(
    output_pdf: Path,
    source_pdf: Path,
    output_indices: dict[int, int],
    destination_indices: dict[int, int],
    *,
    dual_mode: bool = False,
) -> None:
    """Restore source annotations removed by text cleanup before attempting relocation."""
    additions = 0
    temporary = output_pdf.with_name(output_pdf.stem + ".restore-links.pdf")
    try:
        with fitz.open(source_pdf) as source, fitz.open(output_pdf) as target:
            for source_index, output_index in output_indices.items():
                if source_index >= len(source) or output_index >= len(target):
                    continue
                source_links = source[source_index].get_links()
                if not source_links:
                    continue
                x_offset = float(source[source_index].rect.width) if dual_mode else 0.0
                page = target[output_index]
                existing_links = list(page.get_links())
                for source_link in source_links:
                    candidates: list[dict] = []
                    if dual_mode:
                        left_copy = _copy_link_dict(
                            source_link,
                            x_offset=0.0,
                            destination_indices=destination_indices,
                            source_doc=source,
                            offset_destination_x=False,
                        )
                        if left_copy is not None:
                            candidates.append(left_copy)
                        right_copy = _copy_link_dict(
                            source_link,
                            x_offset=x_offset,
                            destination_indices=destination_indices,
                            source_doc=source,
                            offset_destination_x=True,
                        )
                        if right_copy is not None:
                            candidates.append(right_copy)
                    else:
                        single_copy = _copy_link_dict(
                            source_link,
                            x_offset=0.0,
                            destination_indices=destination_indices,
                            source_doc=source,
                            offset_destination_x=False,
                        )
                        if single_copy is not None:
                            candidates.append(single_copy)
                    for link in candidates:
                        if any(_same_link(existing, link) for existing in existing_links):
                            continue
                        page.insert_link(link)
                        existing_links.append(link)
                        additions += 1
            if additions:
                target.save(temporary, garbage=4, deflate=True)
        if additions:
            temporary.replace(output_pdf)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def _has_translated_text(item: dict) -> bool:
    if item.get("should_translate") is False or policy_translate(item) is False:
        return False
    return any(str(item.get(key) or "").strip() for key in _TRANSLATION_TEXT_KEYS)


def relocate_translated_links(
    output_pdf: Path,
    source_pdf: Path,
    translated_pages: dict[int, list[dict]],
    *,
    page_map: RenderPageMap | None = None,
    dual_mode: bool = False,
) -> dict:
    """Move matching source annotations onto translated anchors; preserve unmatched links."""
    moved = unchanged = 0
    unresolved = []
    updates = {}
    group_members: dict[str, list[tuple[int, dict]]] = {}
    for page_index, items in translated_pages.items():
        for item in items:
            group = item.get("continuation_group") or item.get("continuation_group_id")
            if group:
                group_members.setdefault(str(group), []).append((int(page_index), item))

    with fitz.open(source_pdf) as source, fitz.open(output_pdf) as target:
        resolved_page_map = page_map or RenderPageMap.for_rendered_pdf(
            source_page_count=len(source),
            output_page_count=len(target),
            selected_page_indices=sorted(int(index) for index in translated_pages),
            dual_mode=dual_mode,
        )
        output_indices = {
            int(index): target_index
            for index in translated_pages
            if (target_index := resolved_page_map.target_page_index_for_source(int(index))) is not None
        }
        destination_indices = {
            src_idx: target_idx
            for target_idx, src_idx in enumerate(resolved_page_map.source_page_indices)
        }
    _restore_missing_source_links(
        output_pdf,
        source_pdf,
        output_indices,
        destination_indices,
        dual_mode=dual_mode,
    )

    with fitz.open(source_pdf) as source, fitz.open(output_pdf) as target:
        target_chars = _PageCharacters(target, lambda index: output_indices[index])
        source_chars = _PageCharacters(source, lambda index: index)
        member_texts: dict[tuple, tuple[list[tuple[str, tuple]], str]] = {}

        def _page_x_offset(src_page_index: int) -> float:
            if not dual_mode or src_page_index < 0 or src_page_index >= len(source):
                return 0.0
            return float(source[src_page_index].rect.width)

        def member_text(member_page: int, members: list[tuple[int, dict]]):
            x_offset = _page_x_offset(member_page)
            regions_list = []
            for page_index, item in members:
                bbox = item.get("bbox")
                if page_index != member_page or not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
                    continue
                try:
                    x0, y0, x1, y1 = (float(value) for value in bbox)
                except (TypeError, ValueError):
                    continue
                regions_list.append((x0 + x_offset - 1, y0 - 1, x1 + x_offset + 1, y1 + 1))
            regions = tuple(regions_list)
            key = (member_page, regions)
            if key not in member_texts:
                chars = [
                    (char, rect)
                    for char, rect in target_chars[member_page]
                    if rect
                    and not char.isspace()
                    and any(
                        _inside((rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2, region)
                        for region in regions
                    )
                ]
                member_texts[key] = (chars, "".join(char for char, _rect in chars))
            return member_texts[key]

        for raw_page_index in sorted(translated_pages, key=int):
            page_index = int(raw_page_index)
            items = translated_pages[raw_page_index]
            if page_index not in output_indices or page_index >= len(source):
                continue
            output_page_index = output_indices[page_index]
            if output_page_index >= len(target):
                continue
            target_chars.forget_before(page_index - _KEEP_PAGES_BEHIND)
            member_texts = {
                key: value
                for key, value in member_texts.items()
                if key[0] >= page_index - _KEEP_PAGES_BEHIND
            }
            source_chars.forget_before(page_index)
            source_page = source[page_index]
            target_page = target[output_page_index]
            source_links = source_page.get_links()
            if not source_links:
                continue
            target_links = target_page.get_links()
            used = set()

            for link in source_links:
                rect = fitz.Rect(link["from"])
                intersecting = []
                for item in items:
                    try:
                        item_rect = fitz.Rect(item["bbox"])
                    except (KeyError, TypeError, ValueError):
                        continue
                    if item_rect.intersects(rect):
                        intersecting.append((item_rect, item))
                if not intersecting:
                    unchanged += 1
                    continue
                _owner_rect, owner = max(
                    intersecting,
                    key=lambda pair: (pair[0] & rect).width * (pair[0] & rect).height,
                )
                if not _has_translated_text(owner):
                    unchanged += 1
                    continue

                group = owner.get("continuation_group") or owner.get("continuation_group_id")
                members = group_members.get(str(group), []) if group else []
                members = members or [(page_index, owner)]
                original_chars = _in_rect(source_chars[page_index], rect)
                anchor = "".join(char for char, _box in original_chars).strip()
                if not anchor:
                    anchor = source_page.get_textbox(rect).strip()
                if not anchor:
                    unchanged += 1
                    continue
                anchor = unicodedata.normalize("NFKC", anchor)
                if re.fullmatch(r"Fig(?:ure)?s?\.?|Tables?", anchor, re.I):
                    nearby = [
                        (char, box)
                        for char, box in source_chars[page_index]
                        if box
                        and rect.x1 - 1 <= box[0] <= rect.x1 + 35
                        and abs((box[1] + box[3] - rect.y0 - rect.y1) / 2) < rect.height
                    ]
                    number = re.search(r"\d+", "".join(char for char, _box in nearby))
                    if number:
                        anchor += " " + number.group()

                destination = str(link.get("nameddest") or "")
                pattern = _anchor_pattern(anchor, destination)
                candidates = []
                member_pages = {
                    member_page
                    for member_page, _item in members
                    if member_page in output_indices
                }
                for member_page in member_pages:
                    chars, text = member_text(member_page, members)
                    for match in re.finditer(pattern, text, re.IGNORECASE):
                        boxes = [
                            fitz.Rect(box)
                            for _char, box in chars[match.start("anchor") : match.end("anchor")]
                        ]
                        if not boxes:
                            continue
                        line_boxes: list[fitz.Rect] = []
                        for box in boxes:
                            if line_boxes and abs(box.y0 - line_boxes[-1].y0) < box.height * 0.5:
                                line_boxes[-1] |= box
                            else:
                                line_boxes.append(fitz.Rect(box))
                        identity = (
                            member_page,
                            *(round(value, 2) for box in line_boxes for value in box),
                        )
                        if identity not in used:
                            candidates.append((member_page, line_boxes, identity))

                page_x_offset = _page_x_offset(page_index)
                target_link_rect = (
                    fitz.Rect(rect.x0 + page_x_offset, rect.y0, rect.x1 + page_x_offset, rect.y1)
                    if page_x_offset
                    else rect
                )
                old_links = [
                    entry
                    for entry in target_links
                    if sum(abs(a - b) for a, b in zip(entry["from"], target_link_rect)) < 1
                ]
                if not candidates or not old_links:
                    unresolved.append(
                        {
                            "page": page_index + 1,
                            "item_id": owner.get("item_id", ""),
                            "anchor": anchor,
                            "destination": destination,
                        }
                    )
                    unchanged += 1
                    continue

                new_page, boxes, identity = min(
                    candidates,
                    key=lambda candidate: (
                        candidate[0] != page_index,
                        abs(candidate[1][0].y0 - target_link_rect.y0)
                        + abs(candidate[1][0].x0 - target_link_rect.x0),
                    ),
                )
                used.add(identity)
                new_output_page = output_indices[new_page]
                updates[old_links[0]["xref"]] = (
                    new_output_page,
                    [
                        list(box * ~target[new_output_page].transformation_matrix)
                        for box in boxes
                    ],
                )
                moved += 1

    if not updates:
        return {"moved": moved, "unchanged": unchanged, "unresolved": unresolved}

    temporary = output_pdf.with_name(output_pdf.stem + ".links.pdf")
    try:
        with pikepdf.Pdf.open(output_pdf) as pdf:
            additions = {}
            for page in pdf.pages:
                retained = []
                for annotation in page.obj.get("/Annots", []):
                    replacement = updates.get(annotation.objgen[0])
                    if replacement is None:
                        retained.append(annotation)
                        continue
                    new_page, boxes = replacement
                    for box in boxes:
                        copied = pikepdf.Dictionary(annotation)
                        copied["/Rect"] = pikepdf.Array(box)
                        copied["/P"] = pdf.pages[new_page].obj
                        additions.setdefault(new_page, []).append(pdf.make_indirect(copied))
                if "/Annots" in page.obj:
                    page.obj["/Annots"] = pikepdf.Array(retained)
            for page_index, annotations in additions.items():
                page = pdf.pages[page_index]
                page.obj["/Annots"] = pikepdf.Array(
                    list(page.obj.get("/Annots", [])) + annotations
                )
            pdf.save(
                temporary,
                object_stream_mode=pikepdf.ObjectStreamMode.generate,
                compress_streams=True,
            )
        temporary.replace(output_pdf)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    return {"moved": moved, "unchanged": unchanged, "unresolved": unresolved}


__all__ = ["relocate_translated_links"]
