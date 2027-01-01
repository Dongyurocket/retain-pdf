from __future__ import annotations

import re
import html

from services.document_schema.provider_adapters.common import classify_with_previous_anchor
from services.document_schema.provider_adapters.paddle.block_labels import map_block_kind


_PADDLE_METADATA_TEXT_RE = re.compile(
    r"(?:^doi:|^cite this article as:|submit your manuscript here|open access|copyright|"
    r"authors declare|competing interests?|competing financial interest|funded by|received:|accepted:|published:|"
    r"supporting information is available free of charge|e-mail:|orcid)",
    re.I,
)
_PADDLE_METADATA_BULLET_RE = re.compile(
    r"^[•▪◦]\s*(?:doi:|cite this article as:|submit your manuscript here|open access|copyright|"
    r"authors declare|competing interests?|competing financial interest|funded by|received:|accepted:|published:|"
    r"supporting information is available free of charge|e-mail:|orcid)",
    re.I,
)
_ASCII_WORD_RE = re.compile(r"[A-Za-z0-9]+(?:[-'][A-Za-z0-9]+)?")
_ANCILLARY_TAIL_HEADINGS = {
    "references", "reference", "references and notes", "bibliography", "works cited", "literature cited",
    "参考文献", "引用文献", "参考书目", "文献目录",
}
_STRICT_INTERIOR_METADATA_RE = re.compile(
    r"^(?:doi:|cite this article as:|submit your manuscript here|orcid)",
    re.I,
)
_REFERENCE_CAPTION_PREFIX_RE = re.compile(r"^(?:table\s+(?:\d+|[ivxlcdm]+)\b|таблица\s*\d+\b|表\s*\d+)", re.I)
_TABLE_WORD_RE = re.compile(r"\btables?\b", re.I)
_TABLE_PREFIX_RE = re.compile(r"^(?:table|tab\.)(?![a-z])", re.I)
_FIGURE_PREFIX_RE = re.compile(r"^(?:figure|fig\.)(?![a-z])", re.I)
_FIGURE_CAPTION_PREFIX_RE = re.compile(r"^(?:fig(?:ure)?\.?\s*(?:\d+|[ivxlcdm]+)\b|图\s*\d+|рис\.?\s*\d+)", re.I)
_TAG_RE = re.compile(r"<[^>]*>")
_FIGURE_WORD_RE = re.compile(r"\b(?:figures?|fig\.)(?![a-z])", re.I)
_LEADING_METADATA_RE = re.compile(
    r"^(?:doi:|cite this article as:|submit your manuscript here|open access|copyright|"
    r"authors declare|competing interests?|competing financial interest|funded by|received:|accepted:|published:|"
    r"supporting information is available free of charge|e-mail:|orcid)",
    re.I,
)


def classify_page_blocks(
    parsing_res_list: list[dict],
    *,
    page_index: int | None = 0,
    page_count: int | None = None,
    page_height: float = 0.0,
) -> list[tuple[str, str, list[str], dict]]:
    body_flow_start_order = _body_flow_start_order(parsing_res_list) if page_index == 0 else -1

    def resolver(block: dict, previous_anchor: tuple[str, int] | None) -> tuple[str, str, list[str], dict]:
        return _resolve_block_kind(
            block,
            previous_anchor,
            order=int(block["__rp_order__"]) if block.get("__rp_order__") is not None else -1,
            body_flow_start_order=body_flow_start_order,
            page_index=page_index,
            page_count=page_count,
            page_height=page_height,
        )

    enriched_blocks = [
        {
            **dict(block or {}),
            "__rp_order__": order,
        }
        for order, block in enumerate(parsing_res_list or [])
    ]
    return classify_with_previous_anchor(
        enriched_blocks,
        label_getter=lambda block: str(block.get("block_label", "") or ""),
        resolver=resolver,
        anchor_getter=lambda kind: (kind[0], kind[1]),
    )


def _resolve_block_kind(
    block: dict,
    previous_anchor: tuple[str, int] | None,
    *,
    order: int,
    body_flow_start_order: int,
    page_index: int | None = 0,
    page_count: int | None = None,
    page_height: float = 0.0,
) -> tuple[str, str, list[str], dict]:
    raw_label = str(block.get("block_label", "") or "")
    text = str(block.get("block_content", "") or "").strip()
    label = raw_label.strip().lower()
    if label == "text" and body_flow_start_order >= 0 and 0 <= order < body_flow_start_order:
        return "text", "metadata", ["metadata", "skip_translation"], {"front_matter_text": True}
    if label == "text" and _looks_like_metadata_text(
        text,
        page_index=page_index,
        page_count=page_count,
        bbox=block.get("block_bbox"),
        page_height=page_height,
    ):
        return "text", "metadata", ["metadata", "skip_translation"], {"metadata_text_cue": True}
    if label == "paragraph_title" and _looks_like_ancillary_tail_heading(text):
        return (
            "text",
            "metadata",
            ["metadata", "reference_heading", "skip_translation"],
            {"ancillary_tail_heading": True, "structure_role": "reference_heading"},
        )
    if label == "figure_title":
        return resolve_figure_title(text=text, previous_anchor=previous_anchor)
    if label == "vision_footnote":
        return resolve_vision_footnote(text=text, previous_anchor=previous_anchor)
    return map_block_kind(raw_label, text=text)


def resolve_figure_title(
    *,
    text: str,
    previous_anchor: tuple[str, int] | None,
) -> tuple[str, str, list[str], dict]:
    if _REFERENCE_CAPTION_PREFIX_RE.match(text.strip()):
        return "text", "table_caption", ["caption", "table_caption"], {"caption_target": "table"}
    if _FIGURE_CAPTION_PREFIX_RE.match(text.strip()):
        return "text", "figure_caption", ["caption", "figure_caption"], {"caption_target": "figure"}
    if previous_anchor and previous_anchor[0] in {"table", "table_html"}:
        return "text", "table_caption", ["caption", "table_caption"], {"caption_target": "table"}
    return "text", "figure_caption", ["caption", "figure_caption"], {"caption_target": "figure"}


def resolve_vision_footnote(
    *,
    text: str,
    previous_anchor: tuple[str, int] | None,
) -> tuple[str, str, list[str], dict]:
    cleaned = html.unescape(_TAG_RE.sub("", text)).strip()
    lowered = cleaned.lower()
    if lowered.startswith("表注") or _TABLE_PREFIX_RE.match(lowered):
        return "text", "table_footnote", ["footnote", "table_footnote"], {"footnote_target": "table"}
    if lowered.startswith("图注") or _FIGURE_PREFIX_RE.match(lowered):
        return "text", "image_footnote", ["footnote", "image_footnote"], {"footnote_target": "image"}
    if previous_anchor:
        target = previous_anchor[0]
        if target in {"table_html", "table"}:
            return "text", "table_footnote", ["footnote", "table_footnote"], {"footnote_target": "table"}
        if target in {"image_body", "image"}:
            return "text", "image_footnote", ["footnote", "image_footnote"], {"footnote_target": "image"}
    if previous_anchor is None:
        if _TABLE_WORD_RE.search(lowered):
            return "text", "table_footnote", ["footnote", "table_footnote"], {"footnote_target": "table"}
        if _FIGURE_WORD_RE.search(lowered):
            return "text", "image_footnote", ["footnote", "image_footnote"], {"footnote_target": "image"}
    return "text", "footnote", ["footnote"], {"footnote_target": "unknown"}


def _body_flow_start_order(parsing_res_list: list[dict]) -> int:
    has_front_matter = False
    seen_abstract = False
    for order, block in enumerate(parsing_res_list or []):
        label = str((block.get("block_label", "") or "")).strip().lower()
        text = " ".join(str(block.get("block_content", "") or "").split()).strip().lower()
        if label in {"doc_title", "abstract"} or (label == "paragraph_title" and text == "abstract"):
            has_front_matter = True
            seen_abstract = seen_abstract or label == "abstract" or text == "abstract"
            continue
        long_prose = _ascii_word_count(text) > 40 or len(re.findall(r"[一-鿿]", text)) >= 60
        if not has_front_matter:
            if label in {"formula", "display_formula", "table", "figure", "image", "formula_number"}:
                return -1
            sentence = text.endswith((".", "!", "?", "。", "！", "？")) and (
                _ascii_word_count(text) >= 3 or len(re.findall(r"[一-鿿]", text)) >= 6
            )
            if label == "text" and (long_prose or sentence) and not _looks_like_metadata_text(text):
                return -1
            continue
        if label in {"", "header", "footer", "number"} or not text:
            continue
        if _looks_like_metadata_text(text):
            continue
        if label == "paragraph_title" and text and text != "abstract" and not _looks_like_ancillary_tail_heading(text):
            return order
        if label == "text" and text:
            if not seen_abstract and not long_prose:
                continue
            return order
        # Once body content begins, later title-like labels cannot extend front matter.
        if label not in {"doc_title", "abstract", "paragraph_title"}:
            return order
    return -1


def _is_metadata_eligible_position(
    *,
    page_index: int | None,
    page_count: int | None,
    bbox: list[float] | tuple[float, ...] | None,
    page_height: float,
) -> bool:
    if page_index is None or page_index <= 0:
        return True
    if page_count is not None and page_count > 0 and page_index >= page_count - 1:
        return True
    if isinstance(bbox, (list, tuple)) and len(bbox) == 4 and page_height > 0:
        try:
            y0 = float(bbox[1])
            y1 = float(bbox[3])
        except (TypeError, ValueError):
            y0 = y1 = -1.0
        if y0 >= 0 and y1 >= 0:
            if y1 <= page_height * 0.18 or y0 >= page_height * 0.80:
                return True
    return False


def _looks_like_metadata_text(
    text: str,
    *,
    page_index: int | None = None,
    page_count: int | None = None,
    bbox: list[float] | tuple[float, ...] | None = None,
    page_height: float = 0.0,
) -> bool:
    compact = " ".join((text or "").split()).strip()
    if not compact:
        return False
    position_eligible = _is_metadata_eligible_position(
        page_index=page_index,
        page_count=page_count,
        bbox=bbox,
        page_height=page_height,
    )
    if not position_eligible:
        # Interior page body bands should not lose normal prose that mentions "open access",
        # "funded by", or "copyright"; only allow unambiguous leading machine-metadata lines.
        return _ascii_word_count(compact) <= 40 and bool(_STRICT_INTERIOR_METADATA_RE.match(compact))
    if _is_short_metadata_bullet(compact):
        return True
    count = _ascii_word_count(compact)
    if _LEADING_METADATA_RE.match(compact):
        return count <= 80
    return count <= 40 and bool(_PADDLE_METADATA_TEXT_RE.search(compact))


def _looks_like_ancillary_tail_heading(text: str) -> bool:
    compact = " ".join((text or "").split()).strip().lower().replace("&", " and ")
    compact = re.sub(r"^\s*[\[(（【]?\s*\d+\s*[.)、:：）】]?\s*", "", compact).strip()
    return compact in _ANCILLARY_TAIL_HEADINGS


def _ascii_word_count(text: str) -> int:
    return len(_ASCII_WORD_RE.findall(text or ""))


def _is_short_metadata_bullet(text: str) -> bool:
    compact = " ".join((text or "").split()).strip()
    if not compact or not _PADDLE_METADATA_BULLET_RE.search(compact):
        return False
    return _ascii_word_count(compact) <= 24
