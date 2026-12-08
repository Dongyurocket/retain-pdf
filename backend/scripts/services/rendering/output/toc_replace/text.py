from __future__ import annotations

import re
import statistics
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from foundation.config import fonts

MARKUP_RE = re.compile(r"\$|\\[a-zA-Z(\[]|<[a-zA-Z/][^>]*>|\*\*|^#{1,6}\s|`")
_CJK_RE = re.compile(r"[㐀-鿿豈-﫿]")
_LEADER_RE = re.compile(r"(?:\s*[.·•…‥⋯_]){2,}\s*$")


@dataclass
class Char:
    c: str
    x0: float
    y0: float
    x1: float
    y1: float
    base: float
    size: float
    invisible: bool = False

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2

    def ink_box(self) -> list[float]:
        if self.invisible and self.size > 0:
            return [self.x0, self.base - 0.95 * self.size, self.x1, self.base + 0.28 * self.size]
        return [self.x0, self.y0, self.x1, self.y1]

    def key(self) -> tuple[str, float, float]:
        return (self.c, round(self.x0, 3), round(self.base, 3))


class CharIndex:
    TOLERANCE = 0.3

    def __init__(self, keys) -> None:
        self._by_char: dict[str, list[tuple[float, float]]] = {}
        for char, x0, baseline in keys:
            self._by_char.setdefault(char, []).append((x0, baseline))

    def has(self, key) -> bool:
        char, x0, baseline = key
        return any(
            abs(candidate_x - x0) < self.TOLERANCE and abs(candidate_base - baseline) < self.TOLERANCE
            for candidate_x, candidate_base in self._by_char.get(char, ())
        )


def page_chars(page) -> list[Char]:
    invisible: set[tuple[int, int]] = set()
    try:
        for span in page.get_texttrace():
            if int(span.get("type", 0)) == 3 or float(span.get("opacity", 1.0)) == 0.0:
                for char in span.get("chars") or ():
                    origin = char[2]
                    invisible.add((round(origin[0] * 2), round(origin[1] * 2)))
    except Exception:  # noqa: BLE001 - inaccessible trace is treated as visible text
        invisible.clear()
    chars: list[Char] = []
    for block in page.get_text("rawdict").get("blocks", []):
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                for raw in span.get("chars", []):
                    x0, y0, x1, y1 = raw["bbox"]
                    origin = raw.get("origin") or (x0, y1)
                    chars.append(
                        Char(
                            c=raw["c"],
                            x0=x0,
                            y0=y0,
                            x1=x1,
                            y1=y1,
                            base=float(origin[1]),
                            size=float(span.get("size") or 0),
                            invisible=(round(origin[0] * 2), round(origin[1] * 2)) in invisible,
                        )
                    )
    return chars


def chars_in(chars: list[Char], box, *, pad_x: float = 0.5, pad_y: float = 1.0) -> list[Char]:
    x0, y0, x1, y1 = (float(value) for value in box)
    return sorted(
        (
            char
            for char in chars
            if x0 - pad_x <= char.cx <= x1 + pad_x
            and y0 - pad_y <= char.cy <= y1 + pad_y
            and not char.c.isspace()
        ),
        key=lambda char: char.x0,
    )


def median(values, default: float = 0.0) -> float:
    values = list(values)
    return statistics.median(values) if values else default


def resolve_font_file(_font_dirs: list[Path] | None = None) -> Path | None:
    candidate = fonts.SOURCE_HAN_SERIF_SC_REGULAR_FONT_PATH
    return candidate if candidate.is_file() else None


def has_cjk(text: str) -> bool:
    return bool(_CJK_RE.search(text))


def squash(text: str) -> str:
    return "".join(str(text or "").split())


def meaningful(text: str) -> str:
    return "".join(
        char for char in unicodedata.normalize("NFKC", str(text or "")) if char.isalnum()
    ).casefold()


_CN_PREFIX_RE = re.compile(
    r"^\s*(?:第\s*[0-9０-９IVXLCivxlc一二三四五六七八九十百零〇两]+\s*[章节部篇卷编讲课]"
    r"|第?\s*[0-9IVXLC一二三四五六七八九十]+\s*部分"
    r"|(?:附录|附錄|附件|补充材料|補充材料|补遗)\s*[A-Za-z0-9IVXivx一二三四五六七八九十]*"
    r")\s*[:：.．、\-–—]?\s*"
)


def title_translation(
    text: str,
    *,
    number: str = "",
    label: str = "",
    page_label: str = "",
    source_title: str = "",
) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    number = str(number or "").strip()
    if number and text.startswith(number):
        text = text[len(number) :].lstrip(" .:：、")
    elif number:
        match = re.match(
            rf"^第\s*{re.escape(number.rstrip('.'))}\s*[章节部篇卷编讲]\s*[:：.、]?\s*",
            text,
        )
        if match:
            text = text[match.end() :]
    label = str(label or "").strip()
    if label:
        match = re.match(rf"^{re.escape(label)}\s*[:：.．、\-–—]?\s*", text, re.IGNORECASE)
        if match:
            text = text[match.end() :]
        else:
            match = _CN_PREFIX_RE.match(text)
            if match and match.end() < len(text):
                text = text[match.end() :]
    page_label = str(page_label or "").strip()
    if page_label and text.endswith(page_label) and not str(source_title or "").rstrip().endswith(page_label):
        text = text[: -len(page_label)].rstrip()
    return _LEADER_RE.sub("", text).strip()


_SEPARATOR_PREFIX_RE = re.compile(r"^\s*[=≡:：—–\-]\s*")
_UNIT_TAIL_PUNCTUATION = " ,，、;；"


def description_translation(
    text: str,
    *,
    symbol: str,
    separator: str,
    unit: str,
    source: str,
) -> str:
    """Keep symbol-table markup and units in place; return only the definition text."""
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    symbol = str(symbol or "").strip()
    if symbol and text.startswith(symbol) and _SEPARATOR_PREFIX_RE.match(text[len(symbol) :]):
        text = text[len(symbol) :].lstrip()
    if separator or symbol:
        text = _SEPARATOR_PREFIX_RE.sub("", text, count=1)

    unit = str(unit or "").strip()
    if unit:
        compact_unit = squash(unicodedata.normalize("NFKC", unit))
        compact = squash(unicodedata.normalize("NFKC", text))
        if compact.endswith(compact_unit) and len(compact) > len(compact_unit):
            remaining = len(compact_unit)
            index = len(text)
            while remaining and index:
                index -= 1
                if not text[index].isspace():
                    remaining -= 1
            text = text[:index].rstrip(_UNIT_TAIL_PUNCTUATION)
    if not str(source or "").rstrip().endswith((".", "。")):
        text = text.rstrip("。.")
    return text.strip()


def _latin(char: str) -> bool:
    return char.isalnum() and (
        char.isascii() or "\u00c0" <= char <= "\u024f" or "\u0370" <= char <= "\u04ff"
    )


def _han(char: str) -> bool:
    return bool(_CJK_RE.match(char))


def place(text: str, font, size: float) -> tuple[list[tuple[float, str]], float]:
    offsets: list[tuple[float, str]] = []
    x = 0.0
    previous = ""
    for char in text:
        if previous and ((_han(previous) and _latin(char)) or (_latin(previous) and _han(char))):
            x += 0.25 * size
        offsets.append((x, char))
        x += font.text_length(char, fontsize=size)
        previous = char
    return offsets, x


def tokens(text: str) -> list[str]:
    return re.findall(r"[A-Za-z0-9À-ɏͰ-ϿЀ-ӿ\-–.,:;'’()/+%]+|\s|.", text)


def split_to_lines(text: str, font, size: float, widths: list[float]) -> list[str] | None:
    if not widths:
        return None
    output: list[str] = []
    current: list[str] = []
    line = 0
    for token in tokens(text):
        candidate = "".join(current + [token]).rstrip()
        if current and not token.isspace() and font.text_length(candidate, fontsize=size) > widths[line]:
            output.append("".join(current).rstrip())
            line += 1
            if line >= len(widths):
                return None
            current = []
        current.append(token)
        if font.text_length("".join(current).strip(), fontsize=size) > widths[line]:
            return None
    if "".join(current).strip():
        output.append("".join(current).rstrip())
    return output or None


def visible_count(text: str) -> int:
    return sum(not char.isspace() for char in text)


def split_by_lines(
    text: str,
    font,
    size: float,
    widths: list[float],
    shares: list[float],
) -> list[str] | None:
    if len(widths) < 2 or len(shares) != len(widths):
        return split_to_lines(text, font, size, widths)
    words = re.findall(r"\S+\s*", text.strip())
    if len(words) < len(widths):
        return None
    lines: list[str] = []
    cursor = 0
    total_chars = len(squash(text))
    share_total = sum(shares) or 1
    for line_index in range(len(widths) - 1):
        target_chars = total_chars * sum(shares[: line_index + 1]) / share_total
        current_chars = len(squash("".join(lines)))
        best = cursor + 1
        while best < len(words) and current_chars + len(squash("".join(words[cursor:best]))) < target_chars:
            best += 1
        candidate = "".join(words[cursor:best]).strip()
        if font.text_length(candidate, fontsize=size) > widths[line_index]:
            return None
        lines.append(candidate)
        cursor = best
    last = "".join(words[cursor:]).strip()
    if not last or font.text_length(last, fontsize=size) > widths[-1]:
        return None
    lines.append(last)
    return lines


def missing_glyphs(text: str, font) -> list[str]:
    return sorted({char for char in text if not char.isspace() and not font.has_glyph(ord(char))})


__all__ = [
    "Char",
    "CharIndex",
    "MARKUP_RE",
    "chars_in",
    "description_translation",
    "has_cjk",
    "meaningful",
    "median",
    "missing_glyphs",
    "page_chars",
    "place",
    "resolve_font_file",
    "split_by_lines",
    "split_to_lines",
    "squash",
    "title_translation",
    "visible_count",
]
