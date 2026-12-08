"""Normalize Chinese typography in render Markdown while preserving protected spans."""
from __future__ import annotations

import re

from services.rendering.layout.inline_content.core.inline_math import is_pure_superscript
from services.rendering.layout.text_analysis import RAW_MATH_TOKEN_KINDS
from services.rendering.layout.text_analysis import analyze_text

NBSP = "\u00a0"
_HAN = r"㐀-鿿豈-﫿"
_HAN_RE = re.compile(f"[{_HAN}]")
_REFERENCE_WORDS = (
    "参考文献", "习题", "例题", "定理", "引理", "推论", "定义", "附录", "公式", "方程",
    "图", "表", "式", "节", "章", "题", "例", "第", "页", "卷", "期",
)
_REFERENCE_RE = re.compile(
    rf"({'|'.join(_REFERENCE_WORDS)})[ \t]+(?=[0-9(（\[IVX\u0000])"
)
_NUMBER_COUNTER_RE = re.compile(r"([0-9])[ \t]+(?=[章节页条款卷期部篇次版])")
_UNITS = (
    "kJ/mol", "kcal/mol", "J/mol", "cm⁻¹", "cm-1", "km/s", "cm/s", "m/s",
    "kJ", "kcal", "mol", "mmol", "μmol", "µmol", "keV", "MeV", "GeV", "meV",
    "eV", "nm", "pm", "μm", "µm", "mm", "cm", "km", "Å", "GHz", "MHz",
    "kHz", "Hz", "GPa", "MPa", "kPa", "Pa", "bar", "atm", "Torr", "mL",
    "μL", "µL", "mg", "μg", "µg", "kg", "ms", "μs", "µs", "ns", "ps",
    "fs", "mV", "kV", "mA", "μA", "µA", "kW", "MW", "mW", "°C", "K",
)
_UNIT_RE = re.compile(
    r"(?<![A-Za-z])([0-9](?:[0-9.,]*[0-9])?)[ \t]?("
    + "|".join(re.escape(unit) for unit in sorted(_UNITS, key=len, reverse=True))
    + r")(?![A-Za-z0-9])"
)
_HALF_PAREN_HAN_RE = re.compile(rf"\(([^()（）]*[{_HAN}][^()（）]*)\)")
_FULL_PAREN_LATIN_RE = re.compile(rf"（([^（）{_HAN}]*[A-Za-z][^（）{_HAN}]*)）")
_FULL_TO_HALF_PUNCT = {"，": ", ", "；": "; ", "：": ": "}
_LIST_MARK_RE = re.compile(r"(?m)^([ \t]*)[-*][ \t]+(?=\S)")
_LONE_ELLIPSIS_RE = re.compile(r"(?<!…)…(?!…)")
_CJK_CONTEXT_RE = re.compile(rf"[{_HAN}，。、；：！？”’）]")
_URL_RE = re.compile(r"(?i)\b(?:https?://|www\.)[^\s<>()\]]+")
_BACKTICK_RE = re.compile(r"`+")
_SPACE_BEFORE_SUPERSCRIPT_RE = re.compile(
    rf"(?<=[{_HAN}，。、；：！？”’）])[ \t]+(?=\u0001\d+\u0001)"
)
_SPACE_AFTER_SUPERSCRIPT_RE = re.compile(
    rf"(\u0001\d+\u0001)[ \t]+(?=[{_HAN}，。、；：！？”’（])"
)


def _pair_ascii_quotes(text: str) -> str:
    if text.count('"') < 2 or text.count('"') % 2:
        return text
    out = []
    opening = True
    for char in text:
        if char == '"':
            out.append("“" if opening else "”")
            opening = not opening
        else:
            out.append(char)
    return "".join(out)


def _latin_citation(match: re.Match) -> str:
    inner = match.group(1)
    for full, half in _FULL_TO_HALF_PUNCT.items():
        inner = inner.replace(full, half)
    return "(" + re.sub(r"[ \t]{2,}", " ", inner).strip() + ")"


def normalize_text_chunk(text: str) -> str:
    """Normalize a plain text segment that contains Chinese characters."""
    if not text or not _HAN_RE.search(text):
        return text
    text = _REFERENCE_RE.sub(lambda match: match.group(1) + NBSP, text)
    text = _NUMBER_COUNTER_RE.sub(lambda match: match.group(1) + NBSP, text)
    text = _UNIT_RE.sub(lambda match: match.group(1) + NBSP + match.group(2), text)
    text = _pair_ascii_quotes(text)
    text = text.replace("「", "“").replace("」", "”").replace("『", "‘").replace("』", "’")
    text = _HALF_PAREN_HAN_RE.sub(lambda match: "（" + match.group(1) + "）", text)
    text = _FULL_PAREN_LATIN_RE.sub(_latin_citation, text)
    text = _LIST_MARK_RE.sub(lambda match: match.group(1) + "• ", text)

    def normalize_ellipsis(match: re.Match) -> str:
        before = text[match.start() - 1 : match.start()]
        after = text[match.end() : match.end() + 1]
        if _CJK_CONTEXT_RE.match(before or " ") or _CJK_CONTEXT_RE.match(after or " "):
            return "……"
        return "…"

    return _LONE_ELLIPSIS_RE.sub(normalize_ellipsis, text)


def is_cjk_char(char: str) -> bool:
    """Return whether a character participates in CJK line-break spacing."""
    if not char:
        return False
    code = ord(char)
    return (
        bool(_HAN_RE.fullmatch(char))
        or 0x3000 <= code <= 0x303F
        or 0x3040 <= code <= 0x30FF
        or 0xAC00 <= code <= 0xD7AF
        or 0xFF00 <= code <= 0xFFEF
    )


def _code_span_end(source: str, start: int) -> int | None:
    opening = _BACKTICK_RE.match(source, start)
    if opening is None:
        return None
    delimiter = opening.group(0)
    cursor = opening.end()
    while True:
        closing = source.find(delimiter, cursor)
        if closing < 0:
            return None
        left_is_tick = closing > 0 and source[closing - 1] == "`"
        right = closing + len(delimiter)
        right_is_tick = right < len(source) and source[right] == "`"
        if not left_is_tick and not right_is_tick:
            return right
        cursor = right


def _markdown_link_end(source: str, start: int) -> int | None:
    if source[start] != "[" or (start > 0 and source[start - 1] == "\\"):
        return None
    depth = 1
    cursor = start + 1
    while cursor < len(source):
        if source[cursor] == "\\":
            cursor += 2
            continue
        if source[cursor] == "[":
            depth += 1
        elif source[cursor] == "]":
            depth -= 1
            if depth == 0:
                break
        cursor += 1
    if depth or cursor + 1 >= len(source) or source[cursor + 1] != "(":
        return None
    depth = 1
    cursor += 2
    while cursor < len(source):
        if source[cursor] == "\\":
            cursor += 2
            continue
        if source[cursor] == "(":
            depth += 1
        elif source[cursor] == ")":
            depth -= 1
            if depth == 0:
                return cursor + 1
        cursor += 1
    return None


def _protected_non_math_ranges(source: str) -> list[tuple[int, int]]:
    ranges = []
    index = 0
    while index < len(source):
        if source[index] == "`":
            end = _code_span_end(source, index)
            if end is not None:
                ranges.append((index, end))
                index = end
                continue
        if source[index] == "[":
            end = _markdown_link_end(source, index)
            if end is not None:
                ranges.append((index, end))
                index = end
                continue
        url = _URL_RE.match(source, index)
        if url is not None:
            end = url.end()
            while end > index and source[end - 1] in ".,;:!?，。！？；：、":
                end -= 1
            if end > index:
                ranges.append((index, end))
                index = end
                continue
        index += 1
    return ranges


def normalize_cjk_markdown(markdown: str) -> str:
    """Normalize prose but preserve math, URLs, Markdown links, and code spans."""
    source = markdown or ""
    if not source or not _HAN_RE.search(source):
        return source

    protected = _protected_non_math_ranges(source)
    tokens = []
    plain_ranges = []
    cursor = 0
    for start, end in protected:
        if cursor < start:
            plain_ranges.append((cursor, start))
        cursor = end
    if cursor < len(source):
        plain_ranges.append((cursor, len(source)))
    for range_start, range_end in plain_ranges:
        plain_text = source[range_start:range_end]
        for token in analyze_text(plain_text).tokens:
            if token.kind not in RAW_MATH_TOKEN_KINDS:
                continue
            tokens.append(
                (
                    range_start + token.start,
                    range_start + token.end,
                    token.value,
                    "\u0001" if is_pure_superscript(token.value) else "\u0000",
                )
            )
    tokens.extend((start, end, source[start:end], "\u0002") for start, end in protected)
    tokens.sort(key=lambda token: (token[0], token[1]))

    pieces: list[str] = []
    restores: list[tuple[str, str]] = []
    cursor = 0
    for start, end, original, delimiter in tokens:
        if start < cursor:
            continue
        pieces.append(source[cursor:start])
        placeholder = f"{delimiter}{len(restores)}{delimiter}"
        restores.append((placeholder, original))
        pieces.append(placeholder)
        cursor = end
    pieces.append(source[cursor:])

    normalized = normalize_text_chunk("".join(pieces))
    normalized = _SPACE_BEFORE_SUPERSCRIPT_RE.sub("", normalized)
    normalized = _SPACE_AFTER_SUPERSCRIPT_RE.sub(r"\1", normalized)
    for placeholder, original in restores:
        normalized = normalized.replace(placeholder, original)
    return normalized


__all__ = ["NBSP", "is_cjk_char", "normalize_cjk_markdown", "normalize_text_chunk"]
