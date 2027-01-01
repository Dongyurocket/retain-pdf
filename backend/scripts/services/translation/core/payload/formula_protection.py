from __future__ import annotations

from dataclasses import asdict
from dataclasses import dataclass
import hashlib
import re
from typing import Iterable

from services.translation.core.terms.glossary import GlossaryEntry
from services.translation.core.terms.glossary import context_matches
from services.translation.core.terms.glossary import glossary_hard_entries
from services.translation.core.terms.glossary import normalize_glossary_entries
from services.translation.core.terms.glossary import term_pattern


LEGACY_FORMULA_PLACEHOLDER_RE = re.compile(r"\[\[FORMULA_(\d+)]]")
LEGACY_ALIAS_PLACEHOLDER_RE = re.compile(r"@@F\d+@@")
TYPED_TOKEN_RE = re.compile(r"<(?P<prefix>[futnvc])(?P<index>\d+)-(?P<checksum>[0-9a-z]{3})/>")
PROTECTED_TOKEN_RE = re.compile(
    r"<[futnvc]\d+-[0-9a-z]{3}/>"
    r"|\[\[FORMULA_\d+]]"
    r"|@@F\d+@@"
)
INLINE_MATH_RE = re.compile(r"(?<!\\)\$(?P<body>[^$\n]+)\$")
_CURRENCY_RE = re.compile(r"(?:\bUSD\s*)?\$\s*\d+(?:,\d{3})*(?:\.\d{1,2})?(?:\s*(?:million|billion|thousand))?\b", re.I)
PROSE_BOUNDARY_RE = re.compile(r"([}\]])([A-Za-z][a-z]{2,})")
LATEX_FORMULA_RE = re.compile(
    r"""
    (
        (?:
            \\[A-Za-z]+
            | [A-Za-z]
        )
        (?:
            \s*
            (?:
                _\s*\{[^{}]*\}
                | \^\s*\{[^{}]*\}
                | _\s*[A-Za-z0-9]
                | \^\s*[A-Za-z0-9]
                | \{[^{}]*\}
                | \([^()]*\)
                | \[[^\[\]]*\]
                | [=+\-−*/<>.,]
                | [A-Za-z0-9]
                | \\[A-Za-z]+
            )
        ){1,256}
    )
    """,
    re.VERBOSE,
)
GREEK_RUN_RE = re.compile(
    r"""
    (
        (?:\\[A-Za-z]+|[\u0370-\u03ff∂∇∑∏∫√∞±×÷≤≥≠≈])
        (?:
            \s*
            (?:
                _\s*\{[^{}]*\}
                | \^\s*\{[^{}]*\}
                | [A-Za-z0-9]
                | \\[A-Za-z]+
            )
        )*
    )
    """,
    re.VERBOSE,
)
GREEK_COMMA_PAIR_RE = re.compile(
    r"""
    ^
    (?:\\(?:alpha|beta|gamma|delta|epsilon|theta|lambda|mu|nu|xi|pi|rho|sigma|tau|phi|chi|psi|omega)|[α-ωΑ-Ω])
    \s*
    (?:\{\s*,\s*\}|,)
    \s*
    (?:\\(?:alpha|beta|gamma|delta|epsilon|theta|lambda|mu|nu|xi|pi|rho|sigma|tau|phi|chi|psi|omega)|[α-ωΑ-Ω])
    (?:\s*-\s*[A-Za-z]+)?
    $
    """,
    re.VERBOSE,
)
SIMPLE_DISPLAY_COMMAND_RE = re.compile(r"\\(?:mathrm|mathit|mathbf|mathcal|text)\s*\{\s*([^{}]+?)\s*\}")
STANDALONE_GREEK_RE = re.compile(r"^(?:\\[A-Za-z]+|[\u0370-\u03ff∂∇∑∏∫√∞±×÷≤≥≠≈])$")
SHORT_BOND_LIKE_RE = re.compile(r"^[A-Za-z]{1,3}-[A-Za-z]{1,3}$")
CITATIONISH_PSEUDO_FORMULA_RE = re.compile(r"^(?:\d+\s*[A-Za-z]|[A-Za-z])(?:\s*,\s*(?:\d+\s*[A-Za-z]|[A-Za-z])){2,}$")
PROSE_HEAVY_WORD_RE = re.compile(r"[A-Za-z]{3,}")
REFERENCE_TOKEN_RE = re.compile(r"^(?:\d+\s*[A-Za-z](?:\s*-\s*[A-Za-z])?|[A-Za-z](?:\s*-\s*[A-Za-z])?)$")
FORMULA_NEIGHBOR_ALLOWED_RE = re.compile(r"^[A-Za-z0-9(){}\[\]_^\-+*/=~.,%\\:;]+$")
FORMULA_NEIGHBOR_PUNCT_RE = re.compile(r"^[,.;:)\]}]+$")


TOKEN_TYPE_PREFIX = {
    "formula": "f",
    "term": "t",
    "unit": "u",
    "numeric": "n",
    "variable": "v",
    "citation": "c",
}


@dataclass(frozen=True)
class ProtectedToken:
    token_tag: str
    token_type: str
    original_text: str
    restore_text: str
    source_offset: int
    checksum: str

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True)
class _Span:
    start: int
    end: int
    token_type: str
    original_text: str
    restore_text: str


@dataclass(frozen=True)
class _SegmentRecord:
    index: int
    segment_type: str
    content: str
    start: int
    end: int


def _prepare_text(text: str) -> str:
    return PROSE_BOUNDARY_RE.sub(r"\1 \2", text)


def _checksum(value: str, token_type: str) -> str:
    return hashlib.blake2s(f"{token_type}\0{value}".encode("utf-8"), digest_size=2).hexdigest()[:3]


def _token_tag(token_type: str, index: int, checksum: str) -> str:
    prefix = TOKEN_TYPE_PREFIX[token_type]
    return f"<{prefix}{index}-{checksum}/>"


def _iter_formula_matches(text: str) -> Iterable[tuple[int, int, str]]:
    inline_matches = list(_iter_inline_math_matches(text))
    excluded_spans = [(start, end) for start, end, _ in inline_matches]
    yield from inline_matches

    for start, end, value in _iter_balanced_latex_formula_matches(text, excluded_spans):
        if GREEK_COMMA_PAIR_RE.match(value):
            continue
        if _should_skip_formula_candidate(value):
            continue
        if len(PROSE_HEAVY_WORD_RE.findall(value)) > 6 and not re.search(r"\\|[=+*/^{}]", value):
            continue
        if _has_formula_signal(value):
            yield start, end, value

    for match in GREEK_RUN_RE.finditer(text):
        start, end = match.span()
        if any(start < ex_end and end > ex_start for ex_start, ex_end in excluded_spans):
            continue
        value = match.group(0).strip()
        if GREEK_COMMA_PAIR_RE.match(value):
            continue
        if _should_skip_formula_candidate(value):
            continue
        if len(PROSE_HEAVY_WORD_RE.findall(value)) > 6 and not re.search(r"\\|[=+*/^{}]", value):
            continue
        if _has_formula_signal(value):
            yield start, end, value


_OPEN_TO_CLOSE = {"{": "}", "(": ")", "[": "]"}
_MATH_CONTINUATION_OPERATORS = set("=+-−*/<>.,")
_PROSE_SHORT_STOPWORDS = frozenset(
    {
        "am",
        "an",
        "as",
        "at",
        "be",
        "by",
        "do",
        "go",
        "he",
        "if",
        "in",
        "is",
        "it",
        "me",
        "my",
        "no",
        "of",
        "on",
        "or",
        "so",
        "to",
        "up",
        "us",
        "we",
    }
)


def _scan_balanced_group(text: str, start: int) -> int | None:
    """Scan a balanced `{...}`, `(...)`, or `[...]` group supporting arbitrary nesting."""
    open_ch = text[start]
    close_ch = _OPEN_TO_CLOSE.get(open_ch)
    if close_ch is None:
        return None
    depth = 0
    cursor = start
    length = len(text)
    while cursor < length:
        ch = text[cursor]
        if ch == "\\" and cursor + 1 < length:
            cursor += 2
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return cursor + 1
        cursor += 1
    return None


def _scan_latex_command(text: str, start: int) -> int | None:
    if start + 1 >= len(text) or text[start] != "\\" or not text[start + 1].isalpha():
        return None
    cursor = start + 2
    length = len(text)
    while cursor < length and text[cursor].isalpha():
        cursor += 1
    return cursor


def _scan_balanced_latex_atom(text: str, start: int, *, allow_bare_word_start: bool) -> int | None:
    """Consume one LaTeX formula atom starting at `start` (balanced brackets, sub/superscripts, commands, operators)."""
    length = len(text)
    if start >= length:
        return None
    ch = text[start]
    if ch == "\\":
        return _scan_latex_command(text, start)
    if ch in _OPEN_TO_CLOSE:
        return _scan_balanced_group(text, start)
    if ch in {"_", "^"}:
        cursor = start + 1
        while cursor < length and text[cursor].isspace():
            cursor += 1
        if cursor >= length:
            return None
        if text[cursor] in _OPEN_TO_CLOSE:
            return _scan_balanced_group(text, cursor)
        if text[cursor] == "\\":
            return _scan_latex_command(text, cursor)
        if text[cursor].isalnum():
            return cursor + 1
        return None
    if ch in _MATH_CONTINUATION_OPERATORS:
        if ch == "." and (start + 1 >= length or text[start + 1].isspace()):
            return None
        return start + 1
    if ch.isdigit():
        cursor = start + 1
        while cursor < length and text[cursor].isdigit():
            cursor += 1
        return cursor
    if ch.isalpha():
        cursor = start
        while cursor < length and text[cursor].isalpha():
            cursor += 1
        word_len = cursor - start
        if word_len >= 3 and not allow_bare_word_start:
            return None
        return cursor
    return None


def _iter_balanced_latex_formula_matches(
    text: str,
    excluded_spans: list[tuple[int, int]],
) -> Iterable[tuple[int, int, str]]:
    length = len(text)
    cursor = 0
    while cursor < length:
        if any(ex_start <= cursor < ex_end for ex_start, ex_end in excluded_spans):
            cursor += 1
            continue
        ch = text[cursor]
        start = cursor
        if ch == "\\":
            first_end = _scan_latex_command(text, cursor)
            if first_end is None:
                cursor += 1
                continue
        elif ch.isalpha():
            if cursor > 0 and (text[cursor - 1].isalnum() or text[cursor - 1] == "\\"):
                cursor += 1
                continue
            if cursor + 1 < length and text[cursor + 1].isalpha():
                while cursor < length and text[cursor].isalpha():
                    cursor += 1
                continue
            probe = cursor + 1
            while probe < length and text[probe].isspace():
                probe += 1
            if probe >= length or text[probe] not in {"_", "^", "{", "(", "["}:
                cursor += 1
                continue
            first_end = cursor + 1
        else:
            cursor += 1
            continue

        end = first_end
        atom_count = 0
        while end < length and atom_count < 256:
            probe = end
            while probe < length and text[probe] in {" ", "\t"}:
                probe += 1
            if probe >= length:
                break
            if any(ex_start <= probe < ex_end for ex_start, ex_end in excluded_spans):
                break
            if text[probe].isalpha():
                word_end = probe
                while word_end < length and text[word_end].isalpha():
                    word_end += 1
                word_len = word_end - probe
                if word_len >= 3:
                    break
                if probe > end and text[probe:word_end].lower() in _PROSE_SHORT_STOPWORDS:
                    break
            next_end = _scan_balanced_latex_atom(text, probe, allow_bare_word_start=False)
            if next_end is None or next_end <= probe:
                break
            end = next_end
            atom_count += 1

        if atom_count >= 1:
            raw = text[start:end].rstrip()
            trimmed_end = start + len(raw)
            while trimmed_end > start and text[trimmed_end - 1] in {".", ",", ";", ":", "-", "+", "=", "/", "−", " ", "\t"}:
                trimmed_end -= 1
            value = text[start:trimmed_end].strip()
            if value:
                yield start, trimmed_end, value
            cursor = max(trimmed_end, cursor + 1)
        else:
            cursor = max(first_end, cursor + 1)


def _has_formula_signal(value: str) -> bool:
    return any(marker in value for marker in ("\\", "_", "^", "{", "}")) or bool(
        re.search(r"[\u0370-\u03ff∂∇∑∏∫√∞±×÷≤≥≠≈]", value)
    )


def _has_inline_math_signal(value: str) -> bool:
    return _has_formula_signal(value) or any(marker in value for marker in ("=", "+", "-", "*", "/", "<", ">"))


def _iter_display_math_matches(text: str) -> list[tuple[int, int, str]]:
    matches: list[tuple[int, int, str]] = []
    length = len(text)
    index = 0
    pending_start: int | None = None
    while index < length - 1:
        if text[index] == "$" and text[index + 1] == "$" and not _is_escaped(text, index):
            if pending_start is None:
                pending_start = index
            else:
                body = text[pending_start + 2 : index]
                if body.strip():
                    matches.append((pending_start, index + 2, text[pending_start : index + 2]))
                pending_start = None
            index += 2
            continue
        index += 1
    return matches


def _iter_inline_math_matches(text: str) -> Iterable[tuple[int, int, str]]:
    display_matches = _iter_display_math_matches(text)
    display_ranges = [(start, end) for start, end, _ in display_matches]
    yield from display_matches

    dollar_positions: list[int] = []
    length = len(text)
    index = 0
    while index < length:
        if any(start <= index < end for start, end in display_ranges):
            index += 1
            continue
        if text[index] != "$" or _is_escaped(text, index):
            index += 1
            continue
        if index + 1 < length and text[index + 1] == "$":
            index += 2
            continue
        currency = _CURRENCY_RE.match(text, index)
        if currency is not None:
            following = text[currency.end() :]
            next_nonspace = following.lstrip()[:1]
            next_is_math_cont = next_nonspace in {"$", "+", "-", "/", "*", "=", "<", ">", "^", "_", "\\"}
            if not next_is_math_cont:
                index += 1
                continue
        dollar_positions.append(index)
        index += 1

    pending_start: int | None = None
    for position in dollar_positions:
        if pending_start is None:
            pending_start = position
            continue
        body = text[pending_start + 1 : position]
        if body.strip() and "\n" not in body and _has_inline_math_signal(body):
            yield pending_start, position + 1, text[pending_start : position + 1]
        pending_start = None


def _is_escaped(text: str, index: int) -> bool:
    slash_count = 0
    cursor = index - 1
    while cursor >= 0 and text[cursor] == "\\":
        slash_count += 1
        cursor -= 1
    return slash_count % 2 == 1


def _unwrap_display_commands(value: str) -> str:
    previous = value
    while True:
        replaced = SIMPLE_DISPLAY_COMMAND_RE.sub(r"\1", previous)
        if replaced == previous:
            return replaced
        previous = replaced


def _normalize_formula_candidate(value: str) -> str:
    text = _unwrap_display_commands(str(value or "").strip())
    text = text.replace("{", "").replace("}", "")
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _looks_like_standalone_greek_symbol(value: str) -> bool:
    normalized = _normalize_formula_candidate(value)
    if any(marker in normalized for marker in ("_", "^", "(", ")", "[", "]", "+", "=", "/")):
        return False
    return bool(STANDALONE_GREEK_RE.fullmatch(normalized))


def _looks_like_short_bond_token(value: str) -> bool:
    normalized = _normalize_formula_candidate(value).replace(" ", "")
    if any(marker in normalized for marker in ("_", "^", "+", "=", "/", "*")):
        return False
    return bool(SHORT_BOND_LIKE_RE.fullmatch(normalized))


def _looks_like_citationish_pseudo_formula(value: str) -> bool:
    normalized = _normalize_formula_candidate(value)
    if any(marker in normalized for marker in ("_", "^", "(", ")", "[", "]", "+", "=", "/")):
        return False
    normalized = re.sub(r"\s+", " ", normalized).strip()
    if CITATIONISH_PSEUDO_FORMULA_RE.fullmatch(normalized):
        return True
    parts = [part.strip() for part in normalized.split(",") if part.strip()]
    if len(parts) < 4:
        return False
    return all(REFERENCE_TOKEN_RE.fullmatch(part) for part in parts)


def _looks_like_prose_heavy_formula_candidate(value: str) -> bool:
    command_stripped = re.sub(r"\\[A-Za-z]+", " ", str(value or ""))
    normalized = _normalize_formula_candidate(command_stripped)
    words = PROSE_HEAVY_WORD_RE.findall(normalized)
    if len(words) < 3:
        return False
    lowercase_words = sum(1 for word in words if any(ch.islower() for ch in word))
    return lowercase_words >= 2


def _should_skip_formula_candidate(value: str) -> bool:
    return (
        _looks_like_prose_heavy_formula_candidate(value)
        or _looks_like_citationish_pseudo_formula(value)
        or _looks_like_standalone_greek_symbol(value)
        or _looks_like_short_bond_token(value)
    )


def _looks_like_formula_neighbor_fragment(text: str) -> bool:
    normalized = " ".join((text or "").split()).strip()
    if not normalized or len(normalized) > 24:
        return False
    words = re.findall(r"[A-Za-z]+", normalized)
    if " " in normalized:
        if len(words) >= 2:
            return False
        if len(words) == 1 and len(normalized) > 8:
            return False
    compact = normalized.replace(" ", "")
    if not compact:
        return False
    if compact.lower() in {"and", "or", "to", "of", "by", "with", "from", "for", "in", "at"}:
        return False
    if FORMULA_NEIGHBOR_PUNCT_RE.fullmatch(compact):
        return False
    if not FORMULA_NEIGHBOR_ALLOWED_RE.fullmatch(compact):
        return False
    if any(ch in compact for ch in "()[]{}_^-+*/=~.,%\\"):
        return True
    return bool(re.search(r"[A-Za-z]+\d|\d+[A-Za-z]|[A-Z][a-z]?[A-Z]", compact))


def _should_protect_segment_formula_candidate(value: str, *, merged_left_fragment: bool = False) -> bool:
    del merged_left_fragment
    if "\ufffd" in value or "��" in value:
        return False
    return not _should_skip_formula_candidate(value)


def _overlaps_any(span: tuple[int, int], selected: list[_Span]) -> bool:
    start, end = span
    return any(start < existing.end and end > existing.start for existing in selected)


def _collect_formula_spans(text: str) -> list[_Span]:
    raw_matches = sorted(_iter_formula_matches(text), key=lambda item: (item[0], -(item[1] - item[0])))
    selected: list[_Span] = []
    cursor = 0
    for start, end, value in raw_matches:
        if end <= cursor or start < cursor:
            continue
        selected.append(_Span(start, end, "formula", value, value))
        cursor = end
    return selected


def _collect_term_spans(text: str, glossary_entries: list[GlossaryEntry] | None) -> list[_Span]:
    selected: list[_Span] = [
        _Span(match.start(), match.end(), "protected", match.group(0), match.group(0))
        for match in PROTECTED_TOKEN_RE.finditer(text)
    ]
    term_spans: list[_Span] = []
    for entry in glossary_hard_entries(normalize_glossary_entries(glossary_entries)):
        pattern = term_pattern(entry)
        for match in pattern.finditer(text):
            start, end = match.span()
            if start == end or _overlaps_any((start, end), selected):
                continue
            if not context_matches(text, entry, start=start, end=end):
                continue
            original = match.group(0)
            restore_text = original if entry.level == "preserve" else entry.target
            span = _Span(start, end, "term", original, restore_text)
            selected.append(span)
            term_spans.append(span)
    return term_spans


def _protect_spans(text: str, spans: list[_Span]) -> tuple[str, list[dict]]:
    ordered = sorted(spans, key=lambda span: (span.start, -(span.end - span.start)))
    selected: list[_Span] = []
    for span in ordered:
        if _overlaps_any((span.start, span.end), selected):
            continue
        selected.append(span)

    counters: dict[str, int] = {}
    protected_map: list[dict] = []
    chunks: list[str] = []
    cursor = 0
    for span in selected:
        chunks.append(text[cursor:span.start])
        counters[span.token_type] = counters.get(span.token_type, 0) + 1
        checksum = _checksum(span.original_text, span.token_type)
        token_tag = _token_tag(span.token_type, counters[span.token_type], checksum)
        protected_map.append(
            ProtectedToken(
                token_tag=token_tag,
                token_type=span.token_type,
                original_text=span.original_text,
                restore_text=span.restore_text,
                source_offset=span.start,
                checksum=checksum,
            ).to_dict()
        )
        chunks.append(token_tag)
        cursor = span.end
    chunks.append(text[cursor:])
    return "".join(chunks), protected_map


def _next_token_indexes(existing_map: list[dict]) -> dict[str, int]:
    counters = {token_type: 0 for token_type in TOKEN_TYPE_PREFIX}
    for entry in existing_map or []:
        token_type = str(entry.get("token_type", "") or "")
        token_tag = str(entry.get("token_tag") or entry.get("placeholder") or "")
        match = TYPED_TOKEN_RE.fullmatch(token_tag)
        if token_type in counters and match is not None:
            counters[token_type] = max(counters[token_type], int(match.group("index")))
    return counters


def protect_glossary_terms(
    text: str,
    *,
    glossary_entries: list[GlossaryEntry] | None = None,
    existing_map: list[dict] | None = None,
) -> tuple[str, list[dict]]:
    normalized = normalize_glossary_entries(glossary_entries)
    if not normalized:
        return text, list(existing_map or [])
    term_spans = _collect_term_spans(text, normalized)
    if not term_spans:
        return text, list(existing_map or [])
    counters = _next_token_indexes(existing_map or [])
    selected = sorted(term_spans, key=lambda span: (span.start, -(span.end - span.start)))
    protected_map = list(existing_map or [])
    chunks: list[str] = []
    cursor = 0
    for span in selected:
        chunks.append(text[cursor:span.start])
        counters["term"] += 1
        checksum = _checksum(span.original_text, span.token_type)
        token_tag = _token_tag(span.token_type, counters["term"], checksum)
        protected_map.append(
            ProtectedToken(
                token_tag=token_tag,
                token_type=span.token_type,
                original_text=span.original_text,
                restore_text=span.restore_text,
                source_offset=span.start,
                checksum=checksum,
            ).to_dict()
        )
        chunks.append(token_tag)
        cursor = span.end
    chunks.append(text[cursor:])
    return "".join(chunks), protected_map


def _formula_map_from_protected_map(protected_map: list[dict]) -> list[dict]:
    return [
        {
            "placeholder": str(entry.get("token_tag", "") or ""),
            "formula_text": str(entry.get("restore_text", "") or entry.get("original_text", "") or ""),
        }
        for entry in protected_map
        if str(entry.get("token_type", "") or "") == "formula"
    ]


def protect_inline_formulas(
    text: str,
    *,
    glossary_entries: list[GlossaryEntry] | None = None,
) -> tuple[str, list[dict]]:
    protected_text, protected_map = protect_inline_content(text, glossary_entries=glossary_entries)
    return protected_text, _formula_map_from_protected_map(protected_map)


def protect_inline_content(
    text: str,
    *,
    glossary_entries: list[GlossaryEntry] | None = None,
) -> tuple[str, list[dict]]:
    prepared = _prepare_text(text)
    spans = _collect_formula_spans(prepared)
    spans.extend(_collect_term_spans(prepared, glossary_entries))
    return _protect_spans(prepared, spans)


def protect_inline_formulas_in_segments(
    segments: list[dict],
    *,
    glossary_entries: list[GlossaryEntry] | None = None,
) -> tuple[str, list[dict], list[dict]]:
    chunks: list[str] = []
    records: list[_SegmentRecord] = []
    cursor = 0
    for index, segment in enumerate(segments):
        raw_content = segment.get("content", "").strip()
        if not raw_content:
            continue
        segment_type = str(segment.get("type", "") or "")
        # Normalize non-equation segments before computing offsets so segment spans
        # stay aligned with the final assembled string after space insertion.
        content = raw_content if segment_type == "inline_equation" else _prepare_text(raw_content)
        if chunks:
            chunks.append(" ")
            cursor += 1
        start = cursor
        chunks.append(content)
        cursor += len(content)
        records.append(
            _SegmentRecord(
                index=index,
                segment_type=segment_type,
                content=content,
                start=start,
                end=cursor,
            )
        )
    text = "".join(chunks)
    formula_spans: list[_Span] = []
    consumed_indexes: set[int] = set()
    for position, record in enumerate(records):
        if record.index in consumed_indexes:
            continue
        if record.segment_type != "inline_equation":
            continue
        if GREEK_COMMA_PAIR_RE.match(record.content):
            continue
        start_record = record
        end_record = record
        merged_left_fragment = False
        if position > 0:
            left = records[position - 1]
            if (
                left.index not in consumed_indexes
                and left.segment_type == "text"
                and _looks_like_formula_neighbor_fragment(left.content)
            ):
                start_record = left
                consumed_indexes.add(left.index)
                merged_left_fragment = True
        merged_content = text[start_record.start:end_record.end]
        if not _should_protect_segment_formula_candidate(
            merged_content,
            merged_left_fragment=merged_left_fragment,
        ):
            continue
        consumed_indexes.add(record.index)
        formula_spans.append(_Span(start_record.start, end_record.end, "formula", merged_content, merged_content))
    spans = formula_spans + _collect_term_spans(text, glossary_entries)
    protected_text, protected_map = _protect_spans(text, spans)
    return protected_text, _formula_map_from_protected_map(protected_map), protected_map


def protected_map_from_formula_map(formula_map: list[dict]) -> list[dict]:
    protected_map: list[dict] = []
    if isinstance(formula_map, dict):
        iterable = []
    else:
        iterable = list(formula_map or [])
    for index, item in enumerate(iterable, start=1):
        if not isinstance(item, dict):
            continue
        token_tag = str(item.get("placeholder", "") or "")
        restore_text = str(item.get("formula_text", "") or "")
        token_type = "formula"
        checksum = _checksum(restore_text, token_type)
        protected_map.append(
            ProtectedToken(
                token_tag=token_tag,
                token_type=token_type,
                original_text=restore_text,
                restore_text=restore_text,
                source_offset=-1,
                checksum=checksum,
            ).to_dict()
        )
    return protected_map


def formula_map_from_protected_map(protected_map: list[dict]) -> list[dict]:
    formula_map: list[dict] = []
    if isinstance(protected_map, dict):
        iterable = []
    else:
        iterable = list(protected_map or [])
    for item in iterable:
        if not isinstance(item, dict):
            continue
        if str(item.get("token_type", "") or "") != "formula":
            continue
        placeholder = str(item.get("token_tag") or item.get("placeholder") or "")
        formula_text = str(item.get("restore_text") or item.get("formula_text") or item.get("original_text") or "")
        if not placeholder or not formula_text:
            continue
        formula_map.append(
            {
                "placeholder": placeholder,
                "token_tag": placeholder,
                "formula_text": formula_text,
            }
        )
    return formula_map


def wrap_formula_inline_math(formula_text: str) -> str:
    text = str(formula_text or "").strip()
    if not text:
        return ""
    match = INLINE_MATH_RE.fullmatch(text)
    if match is not None:
        text = match.group("body").strip()
    return f"${text}$"


def restore_protected_tokens(text: str, protected_map: list[dict]) -> str:
    restored = text or ""
    for item in protected_map or []:
        token_tag = str(item.get("token_tag") or item.get("placeholder") or "")
        restore_text = str(item.get("restore_text") or item.get("formula_text") or item.get("original_text") or "")
        if str(item.get("token_type", "") or "") == "formula":
            restore_text = wrap_formula_inline_math(restore_text)
        if token_tag:
            restored = restored.replace(token_tag, restore_text)
    return restored


def restore_tokens_by_type(text: str, protected_map: list[dict], token_types: set[str]) -> str:
    restored = text or ""
    for item in protected_map or []:
        if str(item.get("token_type", "") or "") not in token_types:
            continue
        token_tag = str(item.get("token_tag") or item.get("placeholder") or "")
        restore_text = str(item.get("restore_text") or item.get("formula_text") or item.get("original_text") or "")
        if token_tag:
            restored = restored.replace(token_tag, restore_text)
    return restored


def restore_inline_formulas(text: str, formula_map: list[dict]) -> str:
    if formula_map and any("token_tag" in item for item in formula_map):
        return restore_protected_tokens(text, formula_map)
    restored = text
    for item in formula_map or []:
        placeholder = str(item.get("placeholder", "") or "")
        formula_text = wrap_formula_inline_math(str(item.get("formula_text", "") or ""))
        if placeholder:
            restored = restored.replace(placeholder, formula_text)
    return restored


def re_protect_restored_formulas(text: str, formula_map: list[dict]) -> str:
    def _can_replace_raw_formula(formula_text: str) -> bool:
        text = str(formula_text or "").strip()
        if not text:
            return False
        if len(text) <= 1:
            return False
        if re.fullmatch(r"[A-Za-z0-9]+", text):
            return False
        return any(
            marker in text
            for marker in ("\\", "_", "^", "{", "}", "(", ")", "[", "]", "+", "-", "=", "/", "*")
        )

    protected = text or ""
    if not protected or not formula_map:
        return protected

    parts = PROTECTED_TOKEN_RE.split(protected)
    delimiters = PROTECTED_TOKEN_RE.findall(protected)

    for item in sorted(formula_map or [], key=lambda entry: len(str(entry.get("formula_text", ""))), reverse=True):
        formula_text = str(item.get("formula_text", "") or "")
        placeholder = str(item.get("placeholder", "") or "")
        if not formula_text or not placeholder:
            continue
        wrapped_formula = wrap_formula_inline_math(formula_text)
        updated_parts: list[str] = []
        for chunk in parts:
            next_chunk = chunk.replace(wrapped_formula, placeholder)
            if _can_replace_raw_formula(formula_text):
                next_chunk = next_chunk.replace(formula_text, placeholder)
            updated_parts.append(next_chunk)
        parts = updated_parts

    rebuilt: list[str] = []
    for index, chunk in enumerate(parts):
        rebuilt.append(chunk)
        if index < len(delimiters):
            rebuilt.append(delimiters[index])
    return "".join(rebuilt)
