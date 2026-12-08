from __future__ import annotations

import re

from services.translation.core.ocr.normalized_reader import is_normalized_document
from services.translation.core.text_rules import looks_like_reference_entry_text


REFERENCE_HEADING_SET = {
    "reference",
    "references",
    "references and notes",
    "bibliography",
    "works cited",
    "literature cited",
    "参考文献", "引用文献", "参考书目", "文献目录",
}

YEAR_RE = re.compile(r"\b(?:18|19|20)\d{2}[a-z]?\b", re.I)
DOI_RE = re.compile(r"\bdoi\b|10\.\d{4,9}/|https?://", re.I)
JOURNAL_RE = re.compile(
    r"\b(?:j\.|journal|chem|phys|soc|rev\.?|lett\.?|commun\.?|proc\.?|science|nature|"
    r"acs|springer|elsevier|wiley|vol\.?|volume|pages?|pp\.?|issue|no\.?)\b",
    re.I,
)
PAGE_RANGE_RE = re.compile(r"\b\d{1,4}\s*[-–]\s*\d{1,5}\b")
REF_INDEX_RE = re.compile(r"^(?:\(?\[?\d{1,3}\]?\)?[.)]?\s+)")
AUTHOR_START_RE = re.compile(
    r"^(?:\(?\[?\d{1,3}\]?\)?[.)]?\s+)?"
    r"(?:[A-Z][A-Za-z'`.-]+,\s*(?:[A-Z]\.\s*)+"
    r"|[A-Z][A-Za-z'`.-]+(?:\s+[A-Z][A-Za-z'`.-]+){0,2}\s*,\s*(?:[A-Z]\.\s*)+)",
)
LOWER_CONTINUATION_RE = re.compile(r"^[a-z(\\[\"'`]")


def _normalize_spaces(text: str) -> str:
    return " ".join((text or "").split())


def normalize_reference_heading(text: str) -> str:
    lowered = _normalize_spaces(text).lower().replace("&", " and ")
    lowered = re.sub(r"^\s*[\[(（【]?\s*\d+\s*[.)、:：）】]?\s*", "", lowered)
    return " ".join(re.sub(r"[^a-z\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U000323af ]+", " ", lowered).split())


def looks_like_reference_heading(text: str) -> bool:
    normalized = normalize_reference_heading(text)
    if not normalized:
        return False
    return normalized in REFERENCE_HEADING_SET


def _block_text(block: dict) -> str:
    parts: list[str] = []
    for line in block.get("lines", []) or []:
        spans = line.get("spans", []) or line.get("segments", [])
        for span in spans:
            content = str(span.get("content", span.get("text", "")) or "").strip()
            if content:
                parts.append(content)
    if parts:
        return _normalize_spaces(" ".join(parts))
    child_parts = [_block_text(child) for child in block.get("blocks", []) or []]
    return _normalize_spaces(" ".join(part for part in child_parts if part))


def resolve_reference_cutoff(data: dict) -> tuple[int | None, int | None]:
    if not is_normalized_document(data):
        raise RuntimeError("resolve_reference_cutoff expects normalized_document_v1 data")

    marker = (data.get("markers", {}) or {}).get("reference_start")
    if marker:
        return marker.get("page_index"), marker.get("order")

    for page_idx, page in enumerate(data.get("pages", []) or []):
        for block_idx, block in enumerate(page.get("blocks", []) or []):
            stack = [block]
            while stack:
                current = stack.pop(0)
                current_type = str(current.get("type", "") or "")
                current_sub_type = str(current.get("sub_type", "") or "")
                if current_type == "title" or (current_type == "text" and current_sub_type in {"title", "heading"}):
                    if looks_like_reference_heading(_block_text(current)):
                        return page_idx, block_idx
                stack[0:0] = list(current.get("blocks", []) or [])
    return None, None


def looks_like_reference_continuation_text(text: str) -> bool:
    normalized = _normalize_spaces(text)
    if not normalized:
        return False
    if LOWER_CONTINUATION_RE.match(normalized):
        return True
    if normalized[:1] in {")", "]", ",", ".", ";", ":"}:
        return True
    if DOI_RE.search(normalized) or JOURNAL_RE.search(normalized) or PAGE_RANGE_RE.search(normalized):
        return True
    if YEAR_RE.search(normalized) and (normalized.count(",") >= 1 or len(normalized) <= 240):
        return True
    return False


__all__ = [
    "looks_like_reference_continuation_text",
    "looks_like_reference_entry_text",
    "looks_like_reference_heading",
    "normalize_reference_heading",
    "resolve_reference_cutoff",
]
