from __future__ import annotations

from collections import Counter
import re

from .formula_gaps import DISPLAY_FORMULA_RE

TOKEN_RE = re.compile(r"(<[futnvc]\d+-[0-9a-z]{3}/>|\[\[FORMULA_\d+]]|\s+|[A-Za-z0-9_\-./]+|[\u4e00-\u9fff]|.)")
INLINE_MATH_SPAN_RE = re.compile(r"(?<![$\\])\$(?!\$)(?:\\[\s\S]|[^$\\])+(?<![$\\])\$(?!\$)")
MATH_AWARE_TOKEN_RE = re.compile(
    rf"(<[futnvc]\d+-[0-9a-z]{{3}}/>|\[\[FORMULA_\d+]]|\s+|{DISPLAY_FORMULA_RE.pattern}|{INLINE_MATH_SPAN_RE.pattern}|[A-Za-z0-9_\-./]+|[\u4e00-\u9fff]|.)"
)
ANY_MATH_SPAN_RE = re.compile(rf"{DISPLAY_FORMULA_RE.pattern}|{INLINE_MATH_SPAN_RE.pattern}")
PLACEHOLDER_TOKEN_RE = re.compile(r"<[futnvc]\d+-[0-9a-z]{3}/>|\[\[FORMULA_\d+]]")
SPLIT_PUNCTUATION = "。！？；，、,.!?;:)]}）】」』"


def math_spans(text: str) -> list[str]:
    return [match.group(0).strip() for match in ANY_MATH_SPAN_RE.finditer(str(text or "")) if match.group(0).strip()]


def _is_math_or_placeholder_token(token: str) -> bool:
    if not token:
        return False
    if PLACEHOLDER_TOKEN_RE.fullmatch(token):
        return True
    return len(token) >= 2 and token.startswith("$") and token.endswith("$")


def _anchor_key(token: str) -> str:
    if PLACEHOLDER_TOKEN_RE.fullmatch(token):
        return f"ph:{token}"
    if len(token) >= 2 and token.startswith("$") and token.endswith("$"):
        inner = _formula_key(token)
        return f"math:{inner}" if inner else ""
    return ""


def token_units(token: str) -> float:
    if not token:
        return 0.0
    if token.isspace():
        return 0.2
    if _is_math_or_placeholder_token(token):
        return 1.0
    if re.fullmatch(r"[A-Za-z0-9_\-./]+", token):
        return max(1.0, len(token) * 0.55)
    return 1.0


def prose_token_units(token: str) -> float:
    """Prose-only token weight (mirrors translation-agent/units.py prose_length):
    formulas and placeholders carry zero prose weight so long equations do not skew splits."""
    if not token or _is_math_or_placeholder_token(token):
        return 0.0
    return token_units(token)


def text_units(text: str) -> float:
    return sum(token_units(token) for token in MATH_AWARE_TOKEN_RE.findall(str(text or "")))


def prose_text_units(text: str) -> float:
    return sum(prose_token_units(token) for token in MATH_AWARE_TOKEN_RE.findall(str(text or "")))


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


def _monotonic_anchor_bounds(tokens: list[str], items: list[dict]) -> list[tuple[int | None, int | None]]:
    """Compute per-boundary (min_token_idx, max_token_idx) constraints from shared formulas/placeholders."""
    boundary_count = max(0, len(items) - 1)
    if boundary_count == 0 or not tokens:
        return []

    source_anchors_by_member: list[list[str]] = []
    source_counts: Counter[str] = Counter()
    for item in items:
        source = str(item.get("protected_source_text") or item.get("source_text") or "")
        member_anchors = [
            key
            for tok in MATH_AWARE_TOKEN_RE.findall(source)
            if (key := _anchor_key(tok))
        ]
        source_anchors_by_member.append(member_anchors)
        source_counts.update(member_anchors)

    target_anchors: list[tuple[int, str]] = [
        (idx, key)
        for idx, tok in enumerate(tokens)
        if (key := _anchor_key(tok))
    ]
    target_counts = Counter(key for _, key in target_anchors)

    # Only anchor tokens with identical occurrence counts on both sides so repeated
    # variables like $x$ with dropped/duplicated counts never over-constrain cuts.
    eligible_keys = {key for key, count in source_counts.items() if count > 0 and target_counts.get(key) == count}
    if not eligible_keys:
        return [(None, None)] * boundary_count

    target_positions_by_key: dict[str, list[int]] = {}
    for pos, key in target_anchors:
        if key in eligible_keys:
            target_positions_by_key.setdefault(key, []).append(pos)

    key_cursors: dict[str, int] = {}
    member_matched_positions: list[list[int]] = []
    last_matched_pos = -1
    for member_anchors in source_anchors_by_member:
        matched_for_member: list[int] = []
        for key in member_anchors:
            if key not in eligible_keys:
                continue
            positions = target_positions_by_key.get(key, [])
            occurrence = key_cursors.get(key, 0)
            if occurrence >= len(positions):
                continue
            pos = positions[occurrence]
            key_cursors[key] = occurrence + 1
            if pos >= last_matched_pos:
                matched_for_member.append(pos)
                last_matched_pos = pos
        member_matched_positions.append(matched_for_member)

    bounds: list[tuple[int | None, int | None]] = []
    for boundary in range(boundary_count):
        left_positions = [pos for m in range(boundary + 1) for pos in member_matched_positions[m]]
        right_positions = [pos for m in range(boundary + 1, len(items)) for pos in member_matched_positions[m]]
        min_cut = max(left_positions) + 1 if left_positions else None
        max_cut = min(right_positions) if right_positions else None
        if min_cut is not None and max_cut is not None and min_cut > max_cut:
            bounds.append((None, None))
        else:
            bounds.append((min_cut, max_cut))
    return bounds


def _split_by_ratio(protected_text: str, items: list[dict]) -> list[str]:
    if len(items) <= 1:
        return [str(protected_text or "").strip()]
    tokens = tokenize_group_translation(protected_text)
    if not tokens:
        return [""] * len(items)

    prose_source_weights = [
        prose_text_units(item.get("protected_source_text") or item.get("source_text") or "")
        for item in items
    ]
    prose_token_costs = [prose_token_units(token) for token in tokens]
    use_prose_weights = all(w > 0 for w in prose_source_weights) and sum(prose_token_costs) > 0
    if use_prose_weights:
        token_costs = prose_token_costs
        source_weights = [max(1.0, w) for w in prose_source_weights]
    else:
        token_costs = [token_units(token) for token in tokens]
        source_weights = [
            max(1.0, text_units(item.get("protected_source_text") or item.get("source_text") or ""))
            for item in items
        ]

    total_cost = sum(token_costs)
    if total_cost <= 0:
        return [join_tokens(tokens)] + [""] * (len(items) - 1)
    total_source_weight = max(1.0, sum(source_weights))
    anchor_bounds = _monotonic_anchor_bounds(tokens, items)

    chunks: list[str] = []
    cursor = 0
    cumulative_target_cost = 0.0
    source_seen = 0.0
    for index, weight in enumerate(source_weights[:-1]):
        source_seen += weight
        target_cost = total_cost * source_seen / total_source_weight
        remaining_members = len(source_weights) - index - 1
        hard_min = cursor + 1
        hard_max = max(hard_min, len(tokens) - remaining_members)
        anchor_min, anchor_max = anchor_bounds[index] if index < len(anchor_bounds) else (None, None)
        if anchor_min is not None:
            hard_min = max(hard_min, min(anchor_min, hard_max))
        if anchor_max is not None:
            hard_max = min(hard_max, max(anchor_max, hard_min))

        cumulative = cumulative_target_cost
        anchor = cursor + 1
        while anchor < hard_max and cumulative < target_cost:
            cumulative += token_costs[anchor - 1]
            anchor += 1
        anchor = max(hard_min, min(hard_max, anchor))

        left = max(hard_min, anchor - 36)
        right = min(hard_max, anchor + 36)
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
