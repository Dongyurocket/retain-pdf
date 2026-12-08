from __future__ import annotations

import re

from services.translation.core.item_reader import item_block_kind
from services.translation.core.item_reader import item_is_bodylike
from services.translation.core.text_rules import EN_WORD_RE as _EN_WORD_RE
from services.translation.core.text_rules import PROSE_CUE_RE as _PROSE_CUE_RE
from services.translation.services.policy.soft_hints import natural_word_count

from services.translation.core.text_rules import CJK_CHAR_RE as _CJK_CHAR_RE
_LATIN_CHAR_RE = re.compile(r"[A-Za-z]")
NUMBERED_SUMMARY_RE = re.compile(r"^\s*\d+\.\s+[A-Z]")
REFERENCE_ENTRY_RE = re.compile(r"^\s*(?:\[\d+]|[A-Z][A-Za-z'`.-]+,\s+(?:[A-Z]\.\s*){1,3})")
NUMBERED_REFERENCE_ENTRY_RE = re.compile(
    r"^\s*\d+\.\s+(?:[A-Z][A-Za-z'`-]+,\s+[A-Z]|[A-Z][A-Za-z'`-]+(?:\s+[A-Z]\.){1,3}(?:\s+[A-Z][A-Za-z'`-]+)?)"
)


def english_words(text: str) -> list[str]:
    return _EN_WORD_RE.findall(str(text or ""))


def prose_cue_match(text: str):
    return _PROSE_CUE_RE.search(str(text or ""))


def should_force_translate_mixed_literal_item(item: dict) -> bool:
    if item_block_kind(item) != "text":
        return False
    if not item_is_bodylike(item):
        return False
    text = str(
        item.get("mixed_original_protected_source_text")
        or item.get("translation_unit_protected_source_text")
        or item.get("protected_source_text")
        or item.get("source_text")
        or ""
    )
    compact = " ".join(text.split())
    if len(compact) < 48:
        return False
    words = english_words(compact)
    if len(words) < 8:
        return False
    long_words = sum(1 for word in words if len(word) >= 4)
    if long_words < 5:
        return False
    prose_cues = len(_PROSE_CUE_RE.findall(compact))
    symbol_chars = sum(1 for ch in compact if ch in "=<>+-*/()[]{}")
    alpha_chars = sum(1 for ch in compact if ch.isalpha())
    if alpha_chars <= 0:
        return False
    symbol_ratio = symbol_chars / max(1, len(compact))
    return prose_cues >= 2 and symbol_ratio < 0.28 and natural_word_count(compact) >= 8


def looks_like_cjk_dominant_body_text(item: dict) -> bool:
    if item_block_kind(item) != "text":
        return False
    if not item_is_bodylike(item):
        return False
    source_text = str(
        item.get("translation_unit_protected_source_text")
        or item.get("protected_source_text")
        or item.get("source_text")
        or ""
    )
    compact = " ".join(source_text.split())
    if len(compact) < 16:
        return False
    cjk_chars = len(_CJK_CHAR_RE.findall(compact))
    if cjk_chars < 10:
        return False
    latin_chars = len(_LATIN_CHAR_RE.findall(compact))
    word_count = len(english_words(compact))
    return cjk_chars >= max(10, latin_chars * 2, word_count * 2)


__all__ = [
    "NUMBERED_REFERENCE_ENTRY_RE",
    "NUMBERED_SUMMARY_RE",
    "REFERENCE_ENTRY_RE",
    "english_words",
    "looks_like_cjk_dominant_body_text",
    "prose_cue_match",
    "should_force_translate_mixed_literal_item",
]
