from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
import re

from services.translation.core.terms.glossary import TERM_WORD_CHARS


_ABBR_DEF_RE = re.compile(r"\(([A-Z][A-Za-z0-9]*[A-Z][A-Za-z0-9]*s?)\)")
_ABBR_STOP_WORDS = frozenset({"of", "and", "the", "for", "in", "on", "over", "to", "a", "an", "by", "with"})
DEFAULT_MAX_EXTRACTED_ABBREVIATIONS = 64


@dataclass(frozen=True)
class AbbreviationEntry:
    source: str
    target: str = ""
    expansion: str = ""
    strategy: str = "keep"


def extract_abbreviations(text: str) -> list[tuple[str, str]]:
    """Zero-LLM abbreviation extractor: finds `Full Expansion (ABBR)` pairs by matching initials."""
    source = str(text or "")
    if "(" not in source:
        return []
    found: list[tuple[str, str]] = []
    for match in _ABBR_DEF_RE.finditer(source):
        abbr = match.group(1)
        letters = re.sub(r"s$", "", abbr) if abbr.endswith("s") and abbr[:-1].isupper() else abbr
        if len(letters) < 2:
            continue
        words = re.findall(r"[A-Za-z][\w-]*", source[max(0, match.start() - 120) : match.start()])
        for size in range(1, min(8, len(words)) + 1):
            candidate = words[-size:]
            if candidate[0].lower() in _ABBR_STOP_WORDS:
                continue
            initials_all = "".join(word[0] for word in candidate)
            initials_content = "".join(word[0] for word in candidate if word.lower() not in _ABBR_STOP_WORDS)
            if letters.lower() in (initials_all.lower(), initials_content.lower()):
                found.append((abbr, " ".join(candidate)))
                break
    return found


def extract_abbreviation_entries_from_texts(
    texts: Iterable[str],
    *,
    max_entries: int = DEFAULT_MAX_EXTRACTED_ABBREVIATIONS,
) -> list[AbbreviationEntry]:
    entries: list[AbbreviationEntry] = []
    seen: set[str] = set()
    limit = max(0, int(max_entries))
    if limit == 0:
        return entries
    for text in texts:
        for abbr, expansion in extract_abbreviations(text):
            key = abbr.casefold()
            if key in seen:
                continue
            seen.add(key)
            entries.append(AbbreviationEntry(source=abbr, expansion=expansion, strategy="keep"))
            if len(entries) >= limit:
                return entries
    return entries


def build_abbreviation_guidance(entries: list[AbbreviationEntry]) -> str:
    if not entries:
        return ""
    lines = ["Abbreviation preferences:"]
    for entry in entries:
        summary = f"- {entry.source}: strategy={entry.strategy}"
        if entry.target.strip():
            summary = f"{summary}, target={entry.target.strip()}"
        if entry.expansion.strip():
            summary = f"{summary}, expansion={entry.expansion.strip()}"
        lines.append(summary)
    return "\n".join(lines)


def matched_abbreviation_entries(entries: list[AbbreviationEntry] | None, text: str) -> list[AbbreviationEntry]:
    if not entries or not text:
        return []
    matched: list[AbbreviationEntry] = []
    seen: set[tuple[str, str, str, str]] = set()
    for entry in sorted(entries, key=lambda item: (-len(item.source), item.source.casefold())):
        source = entry.source.strip()
        if not source:
            continue
        pattern = re.compile(
            rf"(?<![{TERM_WORD_CHARS}]){re.escape(source)}(?![{TERM_WORD_CHARS}])",
            re.IGNORECASE,
        )
        if not pattern.search(text):
            continue
        key = (source.casefold(), entry.target.strip().casefold(), entry.expansion.strip().casefold(), entry.strategy.strip().casefold())
        if key in seen:
            continue
        seen.add(key)
        matched.append(entry)
    return matched
