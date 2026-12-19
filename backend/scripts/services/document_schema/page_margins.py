"""Document-wide classification of plain text at the physical page edges."""
import re
from collections import defaultdict

_MARK = re.compile(r"doi\.org/10\.|(?:doi\s*:?\s*)?10\.\d{4,9}/\S+|©\s*\d{4}|copyright\s+\d{4}", re.I)
_CAPTION = re.compile(r"^(?:fig(?:ure)?s?\.?|table|图|表|chapter|section)\s*[\dIVX]+", re.I)


def protect_page_margins(document: dict) -> None:
    pages = document.get("pages") or []
    groups = defaultdict(list)
    for index, page in enumerate(pages):
        width, height = page.get("width", 0), page.get("height", 0)
        if not width or not height:
            continue
        for block in page.get("blocks", []):
            if block.get("sub_type") not in {"body", "text", ""}:
                continue
            if block.get("structure_role") not in {"body", "paragraph", "", None}:
                continue
            text = " ".join((block.get("text") or "").casefold().split())
            box = block.get("bbox") or []
            if len(box) != 4 or not text or _CAPTION.match(text) or "$" in text:
                continue
            left, top, right, bottom = box
            if not (0 <= left < right <= width and 0 <= top < bottom <= height):
                continue
            side = right <= width * .09 or left >= width * .91
            if side and bottom - top > 4 * (right - left):
                if _MARK.search(text):
                    _protect(block, "margin_watermark")
                else:
                    block.setdefault("metadata", {})["margin_candidate"] = True
                continue
            if len(text) > 110 or bottom - top > .035 * height or right - left < .12 * width:
                continue
            edge = "header" if bottom <= .075 * height else "footer" if top >= .925 * height else ""
            if edge and len(text) >= 6 and not text.endswith(("。", "!", "?")):
                key = re.sub(r"^\d+\s+|\s+\d+$", "", text)
                groups[edge, key, round(top / height * 50)].append((index, block))

    for (edge, _, _), matches in groups.items():
        indices = {index for index, _ in matches}
        if len(indices) < 3:
            continue
        for index, block in matches:
            same_parity = sum(i % 2 == index % 2 for i in indices)
            if len(indices) >= .65 * len(pages) or (same_parity >= 3 and same_parity >= .4 * len(pages)):
                _protect(block, "repeated_" + edge)


def _protect(block: dict, reason: str) -> None:
    block.update(sub_type="metadata", semantic_role="metadata", structure_role="metadata")
    block.setdefault("policy", {}).update(translate=False, translate_reason=reason)
    block["tags"] = sorted(set(block.get("tags") or []) | {"metadata", "skip_translation"})
    block.setdefault("metadata", {}).update(semantic_role="metadata", structure_role="metadata", policy_translate=False)
    block.pop("continuation_hint", None)
