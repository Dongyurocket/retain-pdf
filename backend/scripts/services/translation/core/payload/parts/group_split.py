from __future__ import annotations

import re

from services.pipeline_shared.direct_typst_math import has_balanced_unescaped_dollars

from .formula_gaps import DISPLAY_FORMULA_RE

TOKEN_RE = re.compile(r"(<[futnvc]\d+-[0-9a-z]{3}/>|\[\[FORMULA_\d+]]|\s+|[A-Za-z0-9_\-./]+|[\u4e00-\u9fff]|.)")
INLINE_MATH_SPAN_RE = re.compile(r"(?<![$\\])\$(?!\$)(?:\\[\s\S]|[^$\\])+(?<![$\\])\$(?!\$)")
MATH_AWARE_TOKEN_RE = re.compile(
    rf"(<[futnvc]\d+-[0-9a-z]{{3}}/>|\[\[FORMULA_\d+]]|\s+|{DISPLAY_FORMULA_RE.pattern}|{INLINE_MATH_SPAN_RE.pattern}|[A-Za-z0-9_\-./]+|[\u4e00-\u9fff]|.)"
)
ANY_MATH_SPAN_RE = re.compile(rf"{DISPLAY_FORMULA_RE.pattern}|{INLINE_MATH_SPAN_RE.pattern}")
SPLIT_PUNCTUATION = "。！？；，、,.!?;:)]}）】」』"


def math_spans(text: str) -> list[str]:
    return [match.group(0).strip() for match in ANY_MATH_SPAN_RE.finditer(str(text or "")) if match.group(0).strip()]


def token_units(token: str) -> float:
    if not token:
        return 0.0
    if token.isspace():
        return 0.2
    if token.startswith("<") or token.startswith("[[FORMULA_"):
        return 3.0
    if re.fullmatch(r"[A-Za-z0-9_\-./]+", token):
        return max(1.0, len(token) * 0.55)
    return 1.0


def text_units(text: str) -> float:
    return sum(token_units(token) for token in TOKEN_RE.findall(str(text or "")))


def tokenize_group_translation(text: str) -> list[str]:
    return MATH_AWARE_TOKEN_RE.findall(str(text or "").strip())


def join_tokens(tokens: list[str]) -> str:
    return "".join(tokens).strip()


def _direct_typst(items: list[dict]) -> bool:
    return bool(items) and all(str(item.get("math_mode", "") or "").strip() == "direct_typst" for item in items)


def _formula_key(text: str) -> str:
    return re.sub(r"\s+", "", str(text or "").strip().strip("$"))


def _gap_formula_spans(text: str, gaps: list[str]) -> list[tuple[int, int]] | None:
    spans: list[tuple[int, int]] = []
    position = 0
    for gap in gaps:
        formulas = DISPLAY_FORMULA_RE.findall(gap) or [gap]
        found: tuple[int, int] | None = None
        for formula in formulas:
            key = _formula_key(formula)
            match = next(
                (
                    candidate
                    for candidate in ANY_MATH_SPAN_RE.finditer(text, position)
                    if _formula_key(candidate.group(0)) == key
                ),
                None,
            )
            if match is None:
                found = None
                break
            found = (found[0] if found else match.start(), match.end())
            position = match.end()
        if found is None:
            break
        spans.append(found)
    if len(spans) == len(gaps):
        return spans
    displays = [match.span() for match in DISPLAY_FORMULA_RE.finditer(text)]
    return displays if len(displays) == len(gaps) else None


def _split_by_ratio(protected_text: str, items: list[dict]) -> list[str]:
    if len(items) <= 1:
        return [str(protected_text or "").strip()]
    if _direct_typst(items) and not has_balanced_unescaped_dollars(str(protected_text or "")):
        return [str(protected_text or "").strip()] + [""] * (len(items) - 1)
    tokens = tokenize_group_translation(protected_text)
    if not tokens:
        return [""] * len(items)

    token_costs = [token_units(token) for token in tokens]
    total_cost = sum(token_costs)
    if total_cost <= 0:
        return [join_tokens(tokens)] + [""] * (len(items) - 1)

    source_weights = [
        max(1.0, text_units(item.get("protected_source_text") or item.get("source_text") or ""))
        for item in items
    ]
    total_source_weight = max(1.0, sum(source_weights))

    chunks: list[str] = []
    cursor = 0
    cumulative_target_cost = 0.0
    source_seen = 0.0
    for index, weight in enumerate(source_weights[:-1]):
        source_seen += weight
        target_cost = total_cost * source_seen / total_source_weight
        cumulative = cumulative_target_cost
        anchor = cursor + 1
        while anchor < len(tokens) - (len(source_weights) - index - 1) and cumulative < target_cost:
            cumulative += token_costs[anchor - 1]
            anchor += 1

        left = max(cursor + 1, anchor - 36)
        right = min(len(tokens) - (len(source_weights) - index - 1), anchor + 36)
        best = anchor
        best_score = None
        for probe in range(left, right + 1):
            if probe <= cursor:
                continue
            probe_cost = cumulative_target_cost + sum(token_costs[cursor:probe])
            score = abs(probe_cost - target_cost)
            prev = tokens[probe - 1].rstrip() if probe - 1 < len(tokens) else ""
            if prev.endswith(SPLIT_PUNCTUATION):
                score -= 2.0
            if best_score is None or score < best_score:
                best = probe
                best_score = score

        chunks.append(join_tokens(tokens[cursor:best]))
        cumulative_target_cost += sum(token_costs[cursor:best])
        cursor = best

    chunks.append(join_tokens(tokens[cursor:]))
    while len(chunks) < len(items):
        chunks.append("")
    return chunks[: len(items)]


def _split_at_gap_formulas(protected_text: str, items: list[dict]) -> list[str] | None:
    gaps = [str(item.get("translation_unit_formula_before") or "").strip() for item in items]
    cut_at = [index for index in range(1, len(items)) if gaps[index]]
    if not cut_at or not _direct_typst(items):
        return None
    text = str(protected_text or "")
    spans = _gap_formula_spans(text, [gaps[index] for index in cut_at])
    if spans is None:
        without_display = re.sub(rf"\s*(?:{DISPLAY_FORMULA_RE.pattern})\s*", " ", text).strip()
        return _split_by_ratio(without_display, items)

    pieces: list[str] = []
    start = 0
    for span_start, span_end in spans:
        pieces.append(text[start:span_start])
        start = span_end
    pieces.append(text[start:])
    bounds = [0, *cut_at, len(items)]
    chunks: list[str] = []
    for index, piece in enumerate(pieces):
        piece = piece.strip()
        if index > 0:
            piece = piece.lstrip("，。、；：,.;: ").strip()
        chunks.extend(_split_by_ratio(piece, items[bounds[index] : bounds[index + 1]]))
    return chunks


def _inline_unrequested_display(protected_text: str, items: list[dict]) -> str:
    text = str(protected_text or "")
    if not _direct_typst(items) or "$$" not in text or any("$$" in str(item.get("protected_source_text", "")) for item in items):
        return text
    return DISPLAY_FORMULA_RE.sub(lambda match: f"${match.group(0)[2:-2].strip()}$", text)


def split_group_protected_translation(protected_text: str, items: list[dict]) -> list[str]:
    if len(items) <= 1:
        return [str(protected_text or "").strip()]
    split_at_formula = _split_at_gap_formulas(protected_text, items)
    if split_at_formula is not None:
        return split_at_formula
    return _split_by_ratio(_inline_unrequested_display(protected_text, items), items)


__all__ = [
    "DISPLAY_FORMULA_RE",
    "INLINE_MATH_SPAN_RE",
    "math_spans",
    "split_group_protected_translation",
    "text_units",
    "token_units",
]
