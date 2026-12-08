"""Detect unexpected foreign writing systems in Chinese translation output."""

from __future__ import annotations

import unicodedata


MIN_UNEXPECTED_SCRIPT_LETTERS = 2

_SCRIPT_RANGES: tuple[tuple[str, tuple[tuple[int, int], ...]], ...] = (
    (
        "Cyrillic",
        (
            (0x0400, 0x052F),
            (0x2DE0, 0x2DFF),
            (0xA640, 0xA69F),
        ),
    ),
    (
        "Hangul",
        (
            (0x1100, 0x11FF),
            (0x3130, 0x318F),
            (0xA960, 0xA97F),
            (0xAC00, 0xD7AF),
            (0xD7B0, 0xD7FF),
        ),
    ),
    (
        "Kana",
        (
            (0x3040, 0x309F),
            (0x30A0, 0x30FF),
            (0x31F0, 0x31FF),
            (0xFF65, 0xFF9F),
        ),
    ),
)


def _script_letter_count(text: str, ranges: tuple[tuple[int, int], ...]) -> int:
    return sum(
        1
        for char in text
        if unicodedata.category(char).startswith("L")
        and any(start <= ord(char) <= end for start, end in ranges)
    )


def find_unexpected_foreign_scripts(source_text: str, translated_text: str) -> list[dict[str, int | str]]:
    """Return scripts with multiple translated letters absent from the source."""
    source = str(source_text or "")
    translated = str(translated_text or "")
    unexpected: list[dict[str, int | str]] = []
    for name, ranges in _SCRIPT_RANGES:
        if _script_letter_count(source, ranges):
            continue
        count = _script_letter_count(translated, ranges)
        if count >= MIN_UNEXPECTED_SCRIPT_LETTERS:
            unexpected.append({"name": name, "letter_count": count})
    return unexpected


__all__ = ["MIN_UNEXPECTED_SCRIPT_LETTERS", "find_unexpected_foreign_scripts"]
