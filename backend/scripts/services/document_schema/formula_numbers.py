from __future__ import annotations

import re

SOURCE_LAYOUT_BLOCK = "layout_block"
SOURCE_LATEX_TAG = "latex_tag"
SOURCE_PDF_TEXT_LAYER = "pdf_text_layer"
SOURCE_OCR_CROP = "ocr_crop"
FORMULA_NUMBER_SOURCES = (SOURCE_LAYOUT_BLOCK, SOURCE_LATEX_TAG, SOURCE_PDF_TEXT_LAYER, SOURCE_OCR_CROP)
REPAIRABLE_SOURCES = (SOURCE_LAYOUT_BLOCK, SOURCE_LATEX_TAG, SOURCE_OCR_CROP)

VERTICAL_TOLERANCE_RATIO = 0.4
MAX_GAP_RATIO = 0.5
AMBIGUITY_MARGIN = 0.02
LEFT_SIDE_PENALTY = 0.03
VERTICAL_WEIGHT = 0.5

_OPEN = "(（[［"
_CLOSE = ")）]］"
_LABEL_CORE = (
    r"(?:[A-Z]{1,3}\s*[.\-]?\s*)?\d{1,4}(?:\s*[.\-–]\s*\d{1,4}){0,3}\s*[a-z]?\s*[′'*]{0,2}"
    r"|[IVXLC]{1,6}|[A-Za-z]|\*{1,3}"
)
_LAYOUT_NUMBER_RE = re.compile(
    rf"^[{re.escape(_OPEN)}]?\s*({_LABEL_CORE})\s*[{re.escape(_CLOSE)}]?$"
)
_TEXT_LAYER_NUMBER_RE = re.compile(
    r"^[(（]\s*((?:[A-Z]{1,3}\s*[.\-]?\s*)?\d{1,4}(?:\s*[.\-–]\s*\d{1,4}){0,3}\s*[a-z]?)\s*[)）]$"
)
_TAG_RE = re.compile(r"\\tag(\*?)\s*\{((?:[^{}]|\{[^{}]*\})*)\}")
_MATH_WRAPPERS_RE = re.compile(r"^\s*(?:\$\$?|\\\(|\\\[)\s*|\s*(?:\$\$?|\\\)|\\\])\s*$")


def _bbox(block: dict) -> list[float] | None:
    value = (block.get("geometry") or {}).get("bbox", block.get("bbox"))
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    try:
        box = [float(item) for item in value]
    except (TypeError, ValueError):
        return None
    if box[2] <= box[0] or box[3] <= box[1]:
        return None
    return box


def _content(block: dict) -> dict:
    content = block.get("content")
    return content if isinstance(content, dict) else {}


def _text(block: dict) -> str:
    return str(_content(block).get("text", block.get("text", "")) or "").strip()


def is_formula_block(block: dict) -> bool:
    if str(_content(block).get("kind", block.get("type", "")) or "").strip().lower() != "formula":
        return False
    sub_type = str(block.get("sub_type", "") or "").strip().lower()
    return sub_type not in {"inline_formula", "inline_equation", "inline_math"}


def is_formula_number_block(block: dict) -> bool:
    if str(block.get("structure_role", "") or "").strip().lower() == "formula_number":
        return True
    if str(block.get("sub_type", "") or "").strip().lower() == "formula_number":
        return True
    provenance = block.get("provenance") or {}
    return str(provenance.get("raw_label", "") or "").strip().lower() == "formula_number"


def parse_number_text(text: str, *, strict: bool = False) -> tuple[str, str] | None:
    """Return printed number and normalized label, rejecting prose-like values."""
    raw = _MATH_WRAPPERS_RE.sub("", str(text or "")).strip()
    if not raw or len(raw) > 24:
        return None
    match = (_TEXT_LAYER_NUMBER_RE if strict else _LAYOUT_NUMBER_RE).fullmatch(raw)
    if match is None:
        return None
    if (raw[0] in _OPEN) != (raw[-1] in _CLOSE):
        return None
    label = re.sub(r"\s+", "", match.group(1))
    return (raw, label) if label else None


def latex_tag_number(latex: str) -> tuple[str, str] | None:
    """Extract one unambiguous ``\\tag`` or ``\\tag*`` equation number."""
    found: list[tuple[str, str]] = []
    for star, inner in _TAG_RE.findall(str(latex or "")):
        inner = inner.strip()
        if not inner:
            continue
        if star:
            parsed = parse_number_text(inner)
            text = inner
            label = parsed[1] if parsed else inner.strip(_OPEN + _CLOSE).strip()
        else:
            text = f"({inner})"
            label = inner
        if label:
            found.append((text, re.sub(r"\s+", "", label)))
    if not found or len({label for _text_value, label in found}) != 1:
        return None
    return found[0]


def _number_record(*, text: str, label: str, source: str, in_latex: bool, block_id: str = "") -> dict:
    record = {"text": text, "label": label, "source": source, "in_latex": in_latex}
    if block_id:
        record["block_id"] = block_id
    return record


def _append_unique(values: object, additions: list[str]) -> list[str]:
    current = [str(value).strip() for value in values if str(value).strip()] if isinstance(values, list) else []
    return list(dict.fromkeys([*current, *additions]))


def _new_summary() -> dict:
    return {
        "formula_count": 0,
        "numbered": {source: 0 for source in FORMULA_NUMBER_SOURCES},
        "number_block_count": 0,
        "unpaired_number_blocks": {},
        "repaired": 0,
    }


def _count_unpaired(summary: dict, reason: str) -> None:
    counts = summary["unpaired_number_blocks"]
    counts[reason] = int(counts.get(reason, 0)) + 1


def _page_size(page: dict, blocks: list[dict]) -> tuple[float, float]:
    boxes = [box for box in (_bbox(block) for block in blocks) if box]
    values: list[float] = []
    for key, index in (("width", 2), ("height", 3)):
        try:
            value = float(page.get(key, 0) or 0)
        except (TypeError, ValueError):
            value = 0.0
        values.append(value if value > 0 else (max((box[index] for box in boxes), default=1.0) or 1.0))
    return values[0], values[1]


def _candidate(number_box: list[float], formula_box: list[float], page_width: float) -> tuple[str, float] | None:
    nx0, ny0, nx1, ny1 = number_box
    fx0, fy0, fx1, fy1 = formula_box
    formula_height = fy1 - fy0
    number_height = ny1 - ny0
    number_center_y = (ny0 + ny1) / 2
    tolerance = max(VERTICAL_TOLERANCE_RATIO * formula_height, 0.5 * number_height)
    if not fy0 - tolerance <= number_center_y <= fy1 + tolerance:
        return None

    overlap_tolerance = 0.5 * (nx1 - nx0)
    if nx0 >= fx1 - overlap_tolerance:
        side, gap = "right", max(0.0, nx0 - fx1)
    elif nx1 <= fx0 + overlap_tolerance:
        side, gap = "left", max(0.0, fx0 - nx1)
    else:
        side = "right" if (nx0 + nx1) / 2 >= (fx0 + fx1) / 2 else "left"
        gap = 0.0
    if gap > MAX_GAP_RATIO * page_width:
        return None
    vertical = abs(number_center_y - (fy0 + fy1) / 2) / max(formula_height, number_height, 1e-6)
    cost = gap / max(page_width, 1.0) + VERTICAL_WEIGHT * vertical
    if side == "left":
        cost += LEFT_SIDE_PENALTY
    return side, cost


def _crosses_other_block(
    blocks: list[dict],
    *,
    excluded: set[int],
    x_from: float,
    x_to: float,
    y_center: float,
    half_band: float,
) -> bool:
    if x_to <= x_from:
        return False
    for block in blocks:
        if id(block) in excluded:
            continue
        box = _bbox(block)
        if box is None or box[3] <= y_center - half_band or box[1] >= y_center + half_band:
            continue
        if min(box[2], x_to) > max(box[0], x_from):
            return True
    return False


def _attach(formula: dict, record: dict, number_block: dict | None = None) -> None:
    content = formula.setdefault("content", {})
    content["formula_number"] = record
    if number_block is not None:
        formula_id = str(formula.get("block_id", "") or "").strip()
        number_content = number_block.setdefault("content", {})
        number_content["number_of_block_id"] = formula_id
        number_content["related_block_ids"] = _append_unique(
            number_content.get("related_block_ids"),
            [formula_id],
        )


def _attach_layout_numbers(page: dict, summary: dict) -> None:
    blocks = [block for block in page.get("blocks", []) or [] if isinstance(block, dict)]
    formulas = [block for block in blocks if is_formula_block(block) and _bbox(block)]
    numbers = [block for block in blocks if is_formula_number_block(block) and not is_formula_block(block)]
    # Give provider-labelled numbers priority. Plain text must be an isolated,
    # parenthesized label alongside exactly one unnumbered display formula.
    inferred = [
        block for block in blocks
        if block.get("sub_type") in {"text", "body"}
        and _content(block).get("kind", block.get("type")) == "text"
        and not is_formula_number_block(block)
        and parse_number_text(_text(block), strict=True)
        and _bbox(block)
    ]
    inferred_ids = {id(block) for block in inferred}
    numbers.extend(inferred)
    summary["number_block_count"] += len(numbers) - len(inferred)
    if not formulas or not numbers:
        return
    page_width, _page_height = _page_size(page, blocks)
    proposals: list[tuple[dict, dict, tuple[str, str], float]] = []

    for number in numbers:
        parsed = parse_number_text(_text(number))
        number_box = _bbox(number)
        if parsed is None or number_box is None:
            _count_unpaired(summary, "not_a_number")
            continue
        candidates: list[tuple[float, dict, str]] = []
        for formula in formulas:
            formula_box = _bbox(formula)
            found = _candidate(number_box, formula_box, page_width)
            if found is None:
                continue
            side, cost = found
            if id(number) in inferred_ids:
                center = (number_box[1] + number_box[3]) / 2
                if not formula_box[1] <= center <= formula_box[3]:
                    continue
                if side != "right" or number_box[0] < formula_box[2] - 1:
                    continue
                if number_box[0] - formula_box[2] > page_width * .18:
                    continue
                if latex_tag_number(_text(formula)) or _content(formula).get("formula_number"):
                    continue
            x_from, x_to = (
                (formula_box[2], number_box[0])
                if side == "right"
                else (number_box[2], formula_box[0])
            )
            if _crosses_other_block(
                blocks,
                excluded={id(formula), id(number)},
                x_from=x_from,
                x_to=x_to,
                y_center=(number_box[1] + number_box[3]) / 2,
                half_band=max(1.0, (number_box[3] - number_box[1]) / 2),
            ):
                continue
            candidates.append((cost, formula, side))
        if id(number) in inferred_ids and len(candidates) != 1:
            continue
        if not candidates:
            _count_unpaired(summary, "no_candidate")
            continue
        candidates.sort(key=lambda value: value[0])
        if len(candidates) > 1 and candidates[1][0] - candidates[0][0] < AMBIGUITY_MARGIN:
            _count_unpaired(summary, "ambiguous")
            continue
        _cost, formula, _side = candidates[0]
        proposals.append((formula, number, parsed, _cost))

    by_formula: dict[int, list[tuple[dict, dict, tuple[str, str], float]]] = {}
    by_number: dict[int, list[tuple[dict, dict, tuple[str, str], float]]] = {}
    for proposal in proposals:
        formula, number, _parsed, _cost = proposal
        if id(number) in inferred_ids and id(formula) in by_formula:
            if any(id(other[1]) not in inferred_ids for other in by_formula[id(formula)]):
                continue
        by_formula.setdefault(id(formula), []).append(proposal)
        by_number.setdefault(id(number), []).append(proposal)

    for proposal in proposals:
        formula, number, parsed, _cost = proposal
        if id(number) not in by_number:
            continue
        if len(by_formula[id(formula)]) != 1 or len(by_number[id(number)]) != 1:
            _count_unpaired(summary, "contested")
            continue
        if id(number) in inferred_ids:
            number.update(sub_type="formula_number", structure_role="formula_number", semantic_role="metadata")
            number.setdefault("policy", {}).update(translate=False, translate_reason="paired_formula_number")
            number.setdefault("metadata", {}).update(
                semantic_role="metadata", structure_role="formula_number", policy_translate=False,
            )
            number["tags"] = sorted(set(number.get("tags") or []) | {"formula_number", "skip_translation"})
            summary["number_block_count"] += 1
        tagged = latex_tag_number(_text(formula))
        _attach(
            formula,
            _number_record(
                text=parsed[0],
                label=parsed[1],
                source=SOURCE_LAYOUT_BLOCK,
                in_latex=tagged is not None,
                block_id=str(number.get("block_id", "") or "").strip(),
            ),
            number,
        )
        summary["numbered"][SOURCE_LAYOUT_BLOCK] += 1


def _store_summary(document: dict, summary: dict) -> None:
    if summary["formula_count"] or summary["number_block_count"]:
        document.setdefault("derived", {})["formula_numbers"] = summary


def attach_formula_numbers(document: dict) -> dict:
    """Attach layout-number blocks first, then unpaired LaTeX ``\\tag`` values."""
    existing = (document.get("derived") or {}).get("formula_numbers")
    if isinstance(existing, dict):
        return existing
    summary = _new_summary()
    for page in document.get("pages", []) or []:
        _attach_layout_numbers(page, summary)
        for formula in page.get("blocks", []) or []:
            if not isinstance(formula, dict) or not is_formula_block(formula):
                continue
            summary["formula_count"] += 1
            if isinstance(_content(formula).get("formula_number"), dict):
                continue
            parsed = latex_tag_number(_text(formula))
            if parsed is None:
                continue
            _attach(
                formula,
                _number_record(
                    text=parsed[0],
                    label=parsed[1],
                    source=SOURCE_LATEX_TAG,
                    in_latex=True,
                ),
            )
            summary["numbered"][SOURCE_LATEX_TAG] += 1
    _store_summary(document, summary)
    return summary


def _word_lines(words: list[tuple]) -> list[dict]:
    lines: dict[tuple[int, int], dict] = {}
    for word in words:
        if len(word) < 7:
            continue
        x0, y0, x1, y1, text, block_no, line_no = word[:7]
        key = (int(block_no), int(line_no))
        line = lines.setdefault(key, {"bbox": [x0, y0, x1, y1], "words": []})
        box = line["bbox"]
        line["bbox"] = [min(box[0], x0), min(box[1], y0), max(box[2], x1), max(box[3], y1)]
        line["words"].append((x0, y0, x1, y1, str(text)))
    for line in lines.values():
        line["words"].sort(key=lambda item: item[0])
        line["text"] = "".join(item[4] for item in line["words"])
    return list(lines.values())


def _overlap_area(left: list[float], right: list[float]) -> float:
    width = min(left[2], right[2]) - max(left[0], right[0])
    height = min(left[3], right[3]) - max(left[1], right[1])
    return width * height if width > 0 and height > 0 else 0.0


def _inside(box: list[float], container: list[float], slack: float = 1.0) -> bool:
    return (
        box[0] >= container[0] - slack
        and box[1] >= container[1] - slack
        and box[2] <= container[2] + slack
        and box[3] <= container[3] + slack
    )


def _is_paragraph_like(block: dict, box: list[float], number_box: list[float]) -> bool:
    content = _content(block)
    if str(content.get("kind", block.get("type", "")) or "").strip().lower() != "text":
        return False
    return box[3] - box[1] > 2 * (number_box[3] - number_box[1])


def _different_column(
    *,
    number_box: list[float],
    formula_box: list[float],
    paragraphs: list[list[float]],
    near: float,
) -> bool:
    number_center_x = (number_box[0] + number_box[2]) / 2
    number_width = number_box[2] - number_box[0]
    for box in paragraphs:
        if box[2] - box[0] < 3 * number_width:
            continue
        vertical_gap = max(box[1] - number_box[3], number_box[1] - box[3], 0.0)
        if vertical_gap > near or not box[0] <= number_center_x <= box[2]:
            continue
        if min(box[2], formula_box[2]) <= max(box[0], formula_box[0]):
            return True
    return False


def number_position_blocked(
    *,
    box: list[float],
    side: str,
    formula: dict,
    blocks: list[dict],
    page_height: float,
) -> bool:
    """Reject a detected number that belongs to another block, column, or text row."""
    formula_box = _bbox(formula)
    if formula_box is None:
        return True
    number_boxes = [_bbox(block) for block in blocks if is_formula_number_block(block)]
    if any(
        number_box and (_inside(box, number_box) or _overlap_area(box, number_box) > 0)
        for number_box in number_boxes
    ):
        return True

    other_blocks = [
        (block, block_box)
        for block in blocks
        if block is not formula
        and not is_formula_number_block(block)
        and (block_box := _bbox(block)) is not None
    ]
    covering = [(block, block_box) for block, block_box in other_blocks if _overlap_area(box, block_box) > 0]
    if any(parse_number_text(_text(block), strict=True) is None for block, _block_box in covering):
        return True

    x_from, x_to = (formula_box[2], box[0]) if side == "right" else (box[2], formula_box[0])
    y_center = (box[1] + box[3]) / 2
    half_band = max(1e-6, (box[3] - box[1]) / 4)
    covering_ids = {id(block) for block, _block_box in covering}
    for block, block_box in other_blocks:
        if id(block) in covering_ids:
            continue
        if block_box[3] <= y_center - half_band or block_box[1] >= y_center + half_band:
            continue
        if min(block_box[2], x_to) > max(block_box[0], x_from):
            return True

    paragraphs = [
        block_box
        for block, block_box in other_blocks
        if _is_paragraph_like(block, block_box, box)
    ]
    return _different_column(
        number_box=box,
        formula_box=formula_box,
        paragraphs=paragraphs,
        near=0.1 * page_height,
    )


def block_bbox(block: dict) -> list[float] | None:
    """Return a block's valid bbox, preferring normalized geometry."""
    return _bbox(block)


def page_size(page: dict) -> tuple[float, float]:
    """Return page dimensions, estimating missing values from its blocks."""
    blocks = [block for block in page.get("blocks", []) or [] if isinstance(block, dict)]
    return _page_size(page, blocks)


def pending_formulas(blocks: list[dict]) -> list[dict]:
    return [
        block
        for block in blocks
        if is_formula_block(block) and not isinstance(_content(block).get("formula_number"), dict)
    ]


def attach_found_number(formula: dict, *, text: str, label: str, source: str) -> None:
    _attach(
        formula,
        _number_record(text=text, label=label, source=source, in_latex=latex_tag_number(_text(formula)) is not None),
    )


def count_numbered(document: dict, source: str, count: int) -> None:
    summary = (document.get("derived") or {}).get("formula_numbers")
    if count and isinstance(summary, dict):
        numbered = summary.setdefault("numbered", {})
        numbered[source] = int(numbered.get(source, 0)) + count


def _text_layer_candidates(
    formula: dict,
    blocks: list[dict],
    words: list[tuple],
    page_width: float,
) -> list[tuple[str, str, list[float]]]:
    formula_box = _bbox(formula)
    if formula_box is None:
        return []
    fx0, fy0, fx1, fy1 = formula_box
    height = fy1 - fy0
    band_words = [
        word
        for word in words
        if fy0 - 0.2 * height <= (word[1] + word[3]) / 2 <= fy1 + 0.2 * height
    ]
    outside = [word for word in band_words if word[0] >= fx1 - 1.0 or word[2] <= fx0 + 1.0]
    number_boxes = [_bbox(block) for block in blocks if is_formula_number_block(block)]
    number_boxes = [box for box in number_boxes if box]
    found: list[tuple[str, str, list[float]]] = []

    for line in _word_lines(outside):
        parsed = parse_number_text(line["text"], strict=True)
        if parsed is None:
            continue
        box = line["bbox"]
        side = "right" if box[0] >= fx1 - 1.0 else "left"
        gap = box[0] - fx1 if side == "right" else fx0 - box[2]
        if gap < -1.0 or gap > MAX_GAP_RATIO * page_width:
            continue
        if any(_overlap_area(box, number_box) > 0 for number_box in number_boxes):
            continue
        # The text-layer number must be the only content in its OCR text block
        # and between the formula and number on the same line.
        covered_by_prose = False
        for block in blocks:
            if block is formula or is_formula_number_block(block):
                continue
            block_box = _bbox(block)
            if block_box and _overlap_area(box, block_box) > 0 and parse_number_text(_text(block), strict=True) is None:
                covered_by_prose = True
                break
        if covered_by_prose:
            continue
        x_from, x_to = (fx1, box[0]) if side == "right" else (box[2], fx0)
        y_center = (box[1] + box[3]) / 2
        half_band = max(1.0, (box[3] - box[1]) / 2)
        between = [
            word
            for word in band_words
            if word[0] >= x_from - 0.5
            and word[2] <= x_to + 0.5
            and abs((word[1] + word[3]) / 2 - y_center) < half_band
        ]
        if between or _crosses_other_block(
            blocks,
            excluded={id(formula)},
            x_from=x_from,
            x_to=x_to,
            y_center=y_center,
            half_band=half_band,
        ):
            continue
        found.append((parsed[0], parsed[1], box))
    return found


def attach_formula_numbers_from_pdf_text(document: dict, pdf) -> int:
    """Use same-line PDF text as a conservative final fallback after geometry scaling."""
    attached = 0
    for page_index, page in enumerate(document.get("pages", []) or []):
        if page_index >= len(pdf):
            break
        blocks = [block for block in page.get("blocks", []) or [] if isinstance(block, dict)]
        pending = [
            block
            for block in blocks
            if is_formula_block(block) and not isinstance(_content(block).get("formula_number"), dict)
        ]
        if not pending:
            continue
        words = pdf[page_index].get_text("words")
        if not words:
            continue
        page_width, _page_height = _page_size(page, blocks)
        claims: dict[tuple[float, ...], list[tuple[dict, str, str]]] = {}
        for formula in pending:
            candidates = _text_layer_candidates(formula, blocks, words, page_width)
            if len(candidates) != 1:
                continue
            text, label, box = candidates[0]
            key = tuple(round(value, 1) for value in box)
            claims.setdefault(key, []).append((formula, text, label))
        for candidates in claims.values():
            if len(candidates) != 1:
                continue
            formula, text, label = candidates[0]
            _attach(
                formula,
                _number_record(
                    text=text,
                    label=label,
                    source=SOURCE_PDF_TEXT_LAYER,
                    in_latex=latex_tag_number(_text(formula)) is not None,
                ),
            )
            attached += 1
    if attached:
        summary = (document.get("derived") or {}).get("formula_numbers")
        if isinstance(summary, dict):
            numbered = summary.setdefault("numbered", {})
            numbered[SOURCE_PDF_TEXT_LAYER] = int(numbered.get(SOURCE_PDF_TEXT_LAYER, 0)) + attached
    return attached


# ---- Repair separators dropped by OCR ---------------------------------------------------------------

_CHAPTER_NUMBER_RE = re.compile(r"^(\d{1,3})([.\-])(\d{1,4})([a-z]?)$")
_JOINED_NUMBER_RE = re.compile(r"^(\d{2,5})([a-z]?)$")
_SPACED_NUMBER_RE = re.compile(r"^(\d{1,3}) (\d{1,4})([a-z]?)$")
MAX_REPAIR_RUN = 12


def _chapter_number(label: str) -> tuple[int, int, str, str] | None:
    match = _CHAPTER_NUMBER_RE.fullmatch(label)
    if match is None or (len(match.group(3)) > 1 and match.group(3).startswith("0")):
        return None
    chapter, separator, sequence, letter = match.groups()
    return int(chapter), int(sequence), letter, separator


def _separator_splits(label: str) -> list[tuple[int, int, str]] | None:
    spaced = _SPACED_NUMBER_RE.fullmatch(label)
    if spaced:
        pieces = [(spaced.group(1), spaced.group(2), spaced.group(3))]
    else:
        joined = _JOINED_NUMBER_RE.fullmatch(label)
        if joined is None:
            return None
        digits, letter = joined.groups()
        pieces = [(digits[:cut], digits[cut:], letter) for cut in range(1, len(digits))]
    result = []
    for chapter, sequence, letter in pieces:
        if chapter.startswith("0") or sequence.startswith("0") or len(chapter) > 3:
            continue
        result.append((int(chapter), int(sequence), letter))
    return result


def _follows(previous: tuple[int, int, str], current: tuple[int, int, str]) -> bool:
    previous_chapter, previous_sequence, previous_letter = previous
    chapter, sequence, letter = current
    if chapter == previous_chapter and sequence == previous_sequence + 1:
        return letter in ("", "a")
    if chapter == previous_chapter and sequence == previous_sequence and previous_letter:
        return letter == chr(ord(previous_letter) + 1)
    return chapter == previous_chapter + 1 and sequence == 1 and letter in ("", "a")


def _reading_sequence(document: dict) -> list[dict]:
    numbered = []
    for page in document.get("pages", []) or []:
        page_blocks = [block for block in page.get("blocks", []) or [] if isinstance(block, dict)]
        ordered = sorted(
            enumerate(page_blocks),
            key=lambda item: (
                item[1].get("reading_order") if isinstance(item[1].get("reading_order"), int) else item[0],
                item[0],
            ),
        )
        numbered.extend(
            block
            for _index, block in ordered
            if is_formula_block(block) and isinstance(_content(block).get("formula_number"), dict)
        )
    return numbered


def _rebracket(text: str, label: str) -> str:
    raw = str(text or "").strip()
    if raw and raw[0] in _OPEN and raw[-1] in _CLOSE:
        return f"{raw[0]}{label}{raw[-1]}"
    return f"({label})"


def repair_formula_number_separators(
    document: dict,
    *,
    sources: tuple[str, ...] = REPAIRABLE_SOURCES,
    drop_sources: tuple[str, ...] = (SOURCE_OCR_CROP,),
) -> tuple[int, int]:
    """Restore OCR-lost chapter separators using unambiguous neighbouring numbers."""
    sequence = _reading_sequence(document)
    records = [_content(block)["formula_number"] for block in sequence]
    candidates = [
        str(record.get("source", "")) in sources
        and not record.get("repaired")
        and _separator_splits(str(record.get("label", ""))) is not None
        for record in records
    ]
    repaired = dropped = 0
    index = 0
    while index < len(records):
        if not candidates[index]:
            index += 1
            continue
        end = index
        while end < len(records) and candidates[end]:
            end += 1
        before = _neighbour_anchor(records, index - 1)
        after = _neighbour_anchor(records, end)
        fixed = _repair_run(records[index:end], before, after)
        repaired += fixed
        if not fixed:
            same_chapter = before is not None and after is not None and before[0] == after[0]
            for block, record in zip(sequence[index:end], records[index:end]):
                source = str(record.get("source", ""))
                label = str(record.get("label", ""))
                if source in drop_sources and (
                    _SPACED_NUMBER_RE.fullmatch(label)
                    or (same_chapter and _JOINED_NUMBER_RE.fullmatch(label))
                ):
                    del _content(block)["formula_number"]
                    dropped += 1
                    _count_dropped(document, source)
        index = end
    summary = (document.get("derived") or {}).get("formula_numbers")
    if isinstance(summary, dict) and (repaired or "repaired" in summary):
        summary["repaired"] = int(summary.get("repaired", 0)) + repaired
    return repaired, dropped


def _neighbour_anchor(records: list[dict], position: int) -> tuple[int, int, str, str] | None:
    if not 0 <= position < len(records):
        return None
    return _chapter_number(str(records[position].get("label", "")))


def _repair_run(
    run: list[dict],
    before: tuple[int, int, str, str] | None,
    after: tuple[int, int, str, str] | None,
) -> int:
    if before is None or after is None or before[3] != after[3] or len(run) > MAX_REPAIR_RUN:
        return 0
    options = [_separator_splits(str(record.get("label", ""))) or [] for record in run]
    solutions: list[list[tuple[int, int, str]]] = []

    def search(previous: tuple[int, int, str], chosen: list[tuple[int, int, str]]) -> None:
        if len(solutions) > 1:
            return
        if len(chosen) == len(options):
            if _follows(previous, after[:3]):
                solutions.append(list(chosen))
            return
        for option in options[len(chosen)]:
            if _follows(previous, option):
                search(option, [*chosen, option])

    search(before[:3], [])
    if len(solutions) != 1:
        return 0
    separator = before[3]
    for record, (chapter, sequence, letter) in zip(run, solutions[0]):
        label = f"{chapter}{separator}{sequence}{letter}"
        record["repaired_from"] = record.get("text", "")
        record["text"] = _rebracket(str(record.get("text", "")), label)
        record["label"] = label
        record["repaired"] = True
    return len(run)


def _count_dropped(document: dict, source: str) -> None:
    summary = (document.get("derived") or {}).get("formula_numbers")
    if not isinstance(summary, dict):
        return
    numbered = summary.setdefault("numbered", {})
    numbered[source] = max(0, int(numbered.get(source, 0)) - 1)
    if source == SOURCE_OCR_CROP:
        stats = summary.setdefault(SOURCE_OCR_CROP, {})
        rejected = stats.setdefault("rejected", {})
        rejected["unrepaired"] = int(rejected.get("unrepaired", 0)) + 1


__all__ = [
    "FORMULA_NUMBER_SOURCES",
    "REPAIRABLE_SOURCES",
    "SOURCE_LAYOUT_BLOCK",
    "SOURCE_LATEX_TAG",
    "SOURCE_OCR_CROP",
    "SOURCE_PDF_TEXT_LAYER",
    "attach_formula_numbers",
    "attach_formula_numbers_from_pdf_text",
    "attach_found_number",
    "block_bbox",
    "count_numbered",
    "is_formula_block",
    "is_formula_number_block",
    "latex_tag_number",
    "number_position_blocked",
    "page_size",
    "parse_number_text",
    "pending_formulas",
    "repair_formula_number_separators",
]
