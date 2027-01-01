from __future__ import annotations

import re

from services.rendering.layout.text_analysis import analyze_text
from services.rendering.layout.text_analysis import math_token_body
from services.rendering.layout.text_analysis import normalize_direct_typst_math_boundaries
from services.rendering.layout.text_analysis import RAW_MATH_TOKEN_KINDS
from services.rendering.layout.text_analysis import replace_non_formula_segments
from services.rendering.layout.text_analysis import TextToken
from services.rendering.layout.text_analysis import TextTokenKind
from services.rendering.layout.inline_content.math_rules import MATHSCR_COMMAND_RE
from services.rendering.layout.inline_content.math_rules import is_registered_mark_formula


MARKDOWN_EMPHASIS_RE = re.compile(
    r"(?<![\\*])(?P<marker>\*\*|\*)"
    r"(?=\S)"
    r"(?P<body>[^*\n]*?\S)"
    r"(?P=marker)"
    r"(?!\*)"
)
_PURE_SUPERSCRIPT_RE = re.compile(
    r"^\$\s*(?:\{\})?\^\s*(?:\{[0-9a-z,\-–*†‡§\\dagger\\ddagger\s]+\}|[0-9a-z*]|\\dagger|\\ddagger)\s*\$$"
)
TEXT_HEAVY_INLINE_MATH_MIN_TEXT_CHARS = 10
TEXT_HEAVY_INLINE_MATH_MIN_TEXT_BLOCKS = 2
ANGLE_EXPECTATION_RE = re.compile(
    r"\\langle\s*(?P<body>[^$]+?)\s*\\rangle(?P<script>_\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\})"
)
BARE_ANGLE_EXPECTATION_RE = re.compile(
    r"\\langle\s*(?P<body>[^$]+?)\s*\\rangle"
)
LATEX_SIZED_DELIMITER_RE = re.compile(
    r"\\(?:left|right)\s*(?P<delimiter>\\langle|\\rangle|\\lfloor|\\rfloor|\\lceil|\\rceil|\\lvert|\\rvert|\\lVert|\\rVert|\\[|{}]|[⟨⟩|()\[\]{}.])"
)
LINEBREAK_ENV_RE = re.compile(r"\\(?:begin|end)\s*\{[^}]*(?:matrix|cases|array|align|gather|split|multline|eqnarray|tabular)[^}]*\}|\\(?:substack|atop)\b")
DOUBLED_SLASH_COMMAND_RE = re.compile(r"\\{2,}(?=[A-Za-z]{2,})")
LEFT_RIGHT_RE = re.compile(r"\\(left|right)(?![A-Za-z])")
CIRCLED_COMMAND_RE = re.compile(r"\\(?:textcircled|circled)\s*\{\s*([^{}]+?)\s*\}")
CIRCLED_SPECIAL_RE = re.compile(
    r"\\(?:textcircled|circled)\s*\{\s*\\times\s*\}"
    r"|\\(?:textcircled|circled)\s*\{\s*\\parallel\s*\}"
    r"|\\textcircled\s*\{\s*\\scriptsize\s*\{\s*\\parallel\s*\}\s*\}"
)
CIRCLED_MATH_TOKEN_RE = re.compile(r"\$\s*\\(?:textcircled|circled)\s*\{\s*([^{}$]{1,3}?)\s*\}\s*\$")
CJK_TAIL_RE = re.compile(r"[\u3400-\u9fff]")
INLINE_MATH_TAIL_RE = re.compile(r"\\[A-Za-z]+|[_^=+*/<>]")
DISPLAY_MATH_TAIL_RE = re.compile(r"[A-Za-z]|\\[A-Za-z]+|[_^=+*/<>]")
COLLAPSE_HORIZONTAL_SPACES_RE = re.compile(r"[ \t]{2,}")
ESCAPED_BRACES_RE = re.compile(r"\\([{}])")
WHITESPACE_RE = re.compile(r"\s+")
REPEATED_WHITESPACE_RE = re.compile(r"\s{2,}")
MATH_PUNCTUATION_ONLY_RE = re.compile(r"[,;:，。！？、()\[\]{}（）]+")
MATH_OPERATOR_RE = re.compile(r"[_^=|<>+\-*/]")
MATH_LATIN_WORD_RE = re.compile(r"\b[A-Za-z]\b")
MATH_GREEK_RE = re.compile(r"[Α-Ωα-ω]")
COMMA_SPACING_RE = re.compile(r"\s*,\s*")
RIGHT_PAREN_SPACING_RE = re.compile(r"\s*\)\s*")
LEFT_PAREN_SPACING_RE = re.compile(r"\s*\(\s*")
SPREADSHEET_CELL_RE = re.compile(r"\\([A-Za-z]{1,3})\\([0-9]{1,7})")
ANGLE_COMMAND_RE = re.compile(r"\\angle(?=[A-Za-z])")
VARPHI_COMMAND_RE = re.compile(r"\\varPhi(?=[^A-Za-z]|$)")
HBAR_COMMAND_RE = re.compile(r"\\hbar\b")
PARTIAL_COMMAND_RE = re.compile(r"\\partial\b")
OTIMES_COMMAND_RE = re.compile(r"\\otimes\b")
LEFT_SIZED_DELIMITER_PREFIX_RE = re.compile(r"\\left\s+(?=[|()\[\]])")
RIGHT_SIZED_DELIMITER_PREFIX_RE = re.compile(r"\\right\s+(?=[|()\[\]])")
SIZED_DOT_DELIMITER_RE = re.compile(r"\\(?:left|right)\s*\.(?![A-Za-z])")
LANGLE_COMMAND_RE = re.compile(r"\\langle\b")
RANGLE_COMMAND_RE = re.compile(r"\\rangle\b")


def replace_circled_commands(text: str) -> str:
    value = CIRCLED_SPECIAL_RE.sub(lambda match: "⊗" if r"\times" in match.group(0) else "∘", text or "")
    value = CIRCLED_MATH_TOKEN_RE.sub(lambda match: _circled_glyph(match.group(1)), value)
    return CIRCLED_COMMAND_RE.sub(lambda match: _circled_glyph(match.group(1)), value)


def is_pure_superscript(expr: str) -> bool:
    """True for citation and footnote markers represented as a superscript formula."""
    return bool(_PURE_SUPERSCRIPT_RE.match(str(expr or "").strip()))


def _circled_glyph(content: str) -> str:
    value = content.strip()
    if value.isdigit():
        number = int(value)
        if number == 0:
            return "⓪"
        if 1 <= number <= 20:
            return chr(0x2460 + number - 1)
    if len(value) == 1 and value.isalpha():
        base = 0x24D0 if value.islower() else 0x24B6
        return chr(base + ord(value.lower()) - ord("a"))
    return f"({value})"


def collapse_doubled_command_backslashes(expr: str) -> str:
    text = str(expr or "")
    if LINEBREAK_ENV_RE.search(text):
        return text
    return DOUBLED_SLASH_COMMAND_RE.sub(r"\\", text)


def balance_latex_left_right(expr: str) -> str:
    left = right = missing_left = 0
    for match in LEFT_RIGHT_RE.finditer(expr):
        if match.group(1) == "left":
            left += 1
        elif left:
            left -= 1
        else:
            missing_left += 1
    return r"\left. " * missing_left + expr + r" \right." * left


def restore_truncated_inline_math(text: str) -> str:
    source = str(text or "")
    delimiters: list[tuple[int, int]] = []
    index = 0
    while index < len(source):
        if source[index] != "$" or _is_escaped(source, index):
            index += 1
        elif index + 1 < len(source) and source[index + 1] == "$" and not _is_escaped(source, index + 1):
            delimiters.append((index, 2))
            index += 2
        else:
            delimiters.append((index, 1))
            index += 1
    state: int | None = None
    opening_index = -1
    for position, width in delimiters:
        if state == 2 and width == 1:
            continue
        if state is None:
            state, opening_index = width, position
        elif state == width:
            state, opening_index = None, -1
    if state is None or opening_index < 0:
        return source
    tail = source[opening_index + state:]
    if not tail or len(tail) > 500 or "\n" in tail or "\r" in tail or CJK_TAIL_RE.search(tail):
        return source
    tail_re = DISPLAY_MATH_TAIL_RE if state == 2 else INLINE_MATH_TAIL_RE
    if not tail_re.search(tail):
        return source
    return source + ("$$" if state == 2 else "$")


def separate_double_scripts(expr: str) -> str:
    text = str(expr or "")
    out: list[str] = []
    seen: set[str] = set()
    index = 0
    while index < len(text):
        char = text[index]
        if char in "_^":
            if char in seen:
                out.append("{}")
                seen.clear()
            end = index + 1
            while end < len(text) and text[end].isspace():
                end += 1
            if end < len(text) and text[end] == "{":
                depth = 1
                end += 1
                while end < len(text) and depth:
                    if text[end] == "{": depth += 1
                    elif text[end] == "}": depth -= 1
                    end += 1
            elif end < len(text) and text[end] == "\\":
                end += 1
                while end < len(text) and text[end].isalpha(): end += 1
            elif end < len(text):
                end += 1
            out.append(text[index:end])
            seen.add(char)
            index = end
            continue
        out.append(char)
        if char not in " \t": seen.clear()
        index += 1
    return "".join(out)


def apply_to_non_math_segments(text: str, replacer) -> str:
    return replace_non_formula_segments(text, replacer)


def _is_escaped(text: str, index: int) -> bool:
    backslashes = 0
    index -= 1
    while index >= 0 and text[index] == "\\":
        backslashes += 1
        index -= 1
    return backslashes % 2 == 1


def escape_markdown_literal_asterisks(text: str) -> str:
    return (text or "").replace("*", r"\*")


def escape_literal_asterisks_preserving_emphasis(text: str) -> str:
    source = text or ""
    if "*" not in source:
        return source
    chunks: list[str] = []
    last_end = 0
    for match in MARKDOWN_EMPHASIS_RE.finditer(source):
        chunks.append(escape_markdown_literal_asterisks(source[last_end : match.start()]))
        chunks.append(match.group(0))
        last_end = match.end()
    chunks.append(escape_markdown_literal_asterisks(source[last_end:]))
    return "".join(chunks)


def surround_inline_math_with_spaces(markdown: str) -> str:
    text = markdown or ""
    if not text:
        return ""
    chunks: list[str] = []
    left_no_space = set("([{\"'“‘（【「『")
    right_no_space = set(".,;:!?)]}，。！？；：、（）【】「」『』")
    for token in analyze_text(text).tokens:
        if token.kind not in RAW_MATH_TOKEN_KINDS:
            chunks.append(token.value)
            continue
        expr = token.value
        prev_char = text[token.start - 1] if token.start > 0 else ""
        next_char = text[token.end] if token.end < len(text) else ""
        prefix = ""
        suffix = ""
        if is_pure_superscript(expr):
            chunks.append(expr)
            continue
        if prev_char and not prev_char.isspace() and prev_char not in left_no_space:
            prefix = " "
        if next_char and not next_char.isspace() and next_char not in right_no_space:
            suffix = " "
        chunks.append(f"{prefix}{expr}{suffix}")
    return COLLAPSE_HORIZONTAL_SPACES_RE.sub(" ", "".join(chunks)).strip()


def normalize_direct_typst_inline_math_whitespace(text: str) -> str:
    source = str(text or "")
    if not source:
        return ""
    chunks: list[str] = []
    index = 0
    in_inline_math = False
    while index < len(source):
        char = source[index]
        prev_char = source[index - 1] if index > 0 else ""
        next_char = source[index + 1] if index + 1 < len(source) else ""
        if char == "$" and not _is_escaped(source, index):
            if next_char == "$":
                chunks.append("$$")
                index += 2
                continue
            in_inline_math = not in_inline_math
            chunks.append(char)
            index += 1
            continue
        if in_inline_math and char in "\r\n":
            if not chunks or chunks[-1] != " ":
                chunks.append(" ")
            index += 1
            while index < len(source) and source[index] in "\r\n\t ":
                index += 1
            continue
        chunks.append(char)
        index += 1
    return "".join(chunks)


def _scan_latex_text_blocks(expr: str) -> list[tuple[str, str]]:
    parts: list[tuple[str, str]] = []
    index = 0
    while index < len(expr):
        start = -1
        depth = 0
        cursor = index
        while cursor < len(expr):
            if expr[cursor] == "\\":
                if depth == 0 and expr.startswith(r"\text{", cursor):
                    start = cursor
                    break
                cursor += 2
                continue
            if expr[cursor] == "{": depth += 1
            elif expr[cursor] == "}": depth = max(0, depth - 1)
            cursor += 1
        if start < 0:
            if index < len(expr):
                parts.append(("math", expr[index:]))
            break
        if start > index:
            parts.append(("math", expr[index:start]))
        cursor = start + len(r"\text{")
        depth = 1
        body_start = cursor
        while cursor < len(expr):
            char = expr[cursor]
            if char == "\\":
                cursor += 2
                continue
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    parts.append(("text", expr[body_start:cursor]))
                    cursor += 1
                    break
            cursor += 1
        else:
            parts.append(("math", expr[start:]))
            break
        index = cursor
    return parts


def _plain_text_from_latex_text(body: str) -> str:
    text = ESCAPED_BRACES_RE.sub(r"\1", body or "")
    text = WHITESPACE_RE.sub(" ", text).strip()
    return text


def _math_chunk_needs_math(chunk: str) -> bool:
    text = WHITESPACE_RE.sub(" ", chunk or "").strip()
    if not text:
        return False
    if MATH_PUNCTUATION_ONLY_RE.fullmatch(text):
        return False
    return bool(
        "\\" in text
        or MATH_OPERATOR_RE.search(text)
        or MATH_LATIN_WORD_RE.search(text)
        or MATH_GREEK_RE.search(text)
    )


def _normalize_math_punctuation_chunk(chunk: str) -> str:
    text = WHITESPACE_RE.sub(" ", chunk or "").strip()
    text = COMMA_SPACING_RE.sub(", ", text)
    text = RIGHT_PAREN_SPACING_RE.sub(") ", text)
    text = LEFT_PAREN_SPACING_RE.sub(" (", text)
    return REPEATED_WHITESPACE_RE.sub(" ", text).strip()


def _append_demoted_math_chunk(chunks: list[str], chunk: str) -> None:
    text = WHITESPACE_RE.sub(" ", chunk or "").strip()
    if not text:
        return
    leading = ""
    trailing = ""
    while text and text[0] in "([{（":
        leading += text[0]
        text = text[1:].strip()
    while text and text[-1] in ",.;:，。；：)]）":
        trailing = text[-1] + trailing
        text = text[:-1].strip()
    if leading:
        chunks.append(leading)
    if text:
        if _math_chunk_needs_math(text):
            chunks.append(f"${text}$")
        else:
            punct = _normalize_math_punctuation_chunk(text)
            if punct:
                chunks.append(punct)
    if trailing:
        chunks.append(trailing)


def _demote_text_heavy_inline_math_expr(expr: str) -> str | None:
    parts = _scan_latex_text_blocks(expr)
    text_parts = [_plain_text_from_latex_text(value) for kind, value in parts if kind == "text"]
    text_char_count = sum(len(value) for value in text_parts)
    if text_char_count < TEXT_HEAVY_INLINE_MATH_MIN_TEXT_CHARS or len(text_parts) < TEXT_HEAVY_INLINE_MATH_MIN_TEXT_BLOCKS:
        return None

    chunks: list[str] = []
    for kind, value in parts:
        if kind == "text":
            plain = _plain_text_from_latex_text(value)
            if plain:
                chunks.append(plain)
            continue
        math = WHITESPACE_RE.sub(" ", value or "").strip()
        if not math:
            continue
        _append_demoted_math_chunk(chunks, math)
    return REPEATED_WHITESPACE_RE.sub(" ", " ".join(chunks)).strip() or None


def demote_text_heavy_inline_math(text: str) -> str:
    chunks: list[str] = []
    for token in analyze_text(text or "").tokens:
        if token.kind != TextTokenKind.INLINE_MATH:
            chunks.append(token.value)
            continue
        expr = math_token_body(token)
        replacement = _demote_text_heavy_inline_math_expr(expr)
        chunks.append(replacement if replacement is not None else token.value)
    return "".join(chunks)


def normalize_angle_bracket_expectation_for_mitex(expr: str) -> str:
    normalized = ANGLE_EXPECTATION_RE.sub(
        lambda match: f"⟨{match.group('body').strip()}⟩{match.group('script')}",
        expr or "",
    )
    return BARE_ANGLE_EXPECTATION_RE.sub(
        lambda match: f"⟨{match.group('body').strip()}⟩",
        normalized,
    )


def normalize_sized_delimiters_for_mitex(expr: str) -> str:
    delimiter_map = {
        r"\langle": "⟨",
        "⟨": "⟨",
        r"\rangle": "⟩",
        "⟩": "⟩",
        r"\lfloor": "⌊",
        r"\rfloor": "⌋",
        r"\lceil": "⌈",
        r"\rceil": "⌉",
        r"\|": "‖",
        r"\lVert": "‖",
        r"\rVert": "‖",
        r"\lvert": "|",
        r"\rvert": "|",
        ".": "",
    }

    def _replacement(match: re.Match[str]) -> str:
        delimiter = match.group("delimiter")
        if delimiter in delimiter_map:
            return delimiter_map[delimiter]
        if delimiter in {r"\{", r"\}"}:
            return delimiter
        return delimiter

    return LATEX_SIZED_DELIMITER_RE.sub(_replacement, expr or "")


def sanitize_direct_typst_inline_math(text: str) -> str:
    from services.rendering.layout.inline_content.fallback.latex_normalizer import (
        normalize_formula_for_latex_math,
    )

    def _sanitize_token(token: TextToken) -> str:
        is_display = token.kind == TextTokenKind.DISPLAY_MATH
        expr = math_token_body(token)
        if not expr:
            return token.value
        if is_registered_mark_formula(expr):
            return "®"
        spreadsheet_cell = SPREADSHEET_CELL_RE.fullmatch(expr)
        if spreadsheet_cell:
            return f"{spreadsheet_cell.group(1)}{spreadsheet_cell.group(2)}"
        expr = collapse_doubled_command_backslashes(expr)
        expr = replace_circled_commands(expr)
        expr = ANGLE_COMMAND_RE.sub(r"\\angle ", expr)
        expr = MATHSCR_COMMAND_RE.sub(r"\\mathcal", expr)
        expr = VARPHI_COMMAND_RE.sub(r"\\Phi", expr)
        expr = HBAR_COMMAND_RE.sub("ℏ", expr)
        expr = PARTIAL_COMMAND_RE.sub("∂", expr)
        expr = OTIMES_COMMAND_RE.sub("⊗", expr)
        expr = separate_double_scripts(expr)
        # Convert known sized delimiters BEFORE balancing \left/\right so any
        # remaining exotic \left/\right stays strictly balanced for Mitex.
        expr = normalize_sized_delimiters_for_mitex(expr)
        expr = balance_latex_left_right(expr)
        expr = normalize_angle_bracket_expectation_for_mitex(expr)
        expr = LANGLE_COMMAND_RE.sub("⟨", expr)
        expr = RANGLE_COMMAND_RE.sub("⟩", expr)
        # Do not rewrite prefix scripts (e.g. ⟨^{N} → ⟨{}^{N}).
        # That regex treated LaTeX "\ " (backslash-space) as a delimiter and
        # corrupted temperatures like -78\ ^{\circ}\mathrm{C} into -78\{}^{\circ}...
        # Prefix-script form is owned by translation (protect / match-then-translate);
        # rendering only does light mitex-compatible delimiter/symbol cleanup.
        if is_display:
            expr = normalize_formula_for_latex_math(expr)
        return f"$${expr}$$" if is_display else f"${expr}$"

    chunks: list[str] = []
    for token in analyze_text(restore_truncated_inline_math(text or "")).tokens:
        if token.kind in RAW_MATH_TOKEN_KINDS:
            chunks.append(_sanitize_token(token))
        else:
            chunks.append(token.value)
    return "".join(chunks)


def sanitize_direct_latex_inline_math(text: str) -> str:
    """Light OCR-artifact cleanup for engines that render full LaTeX natively (e.g. MathJax).

    Unlike `sanitize_direct_typst_inline_math`, this preserves full LaTeX commands
    such as `\\mathscr`, `\\varphi`, `\\hbar`, `\\partial`, `\\otimes`, `\\langle`/`\\rangle`,
    and sized delimiters (`\\left`/`\\right`, `\\big`/`\\Big`).
    """

    def _sanitize_token(token: TextToken) -> str:
        is_display = token.kind == TextTokenKind.DISPLAY_MATH
        expr = math_token_body(token)
        if not expr:
            return token.value
        if is_registered_mark_formula(expr):
            return "®"
        spreadsheet_cell = SPREADSHEET_CELL_RE.fullmatch(expr)
        if spreadsheet_cell:
            return f"{spreadsheet_cell.group(1)}{spreadsheet_cell.group(2)}"
        expr = collapse_doubled_command_backslashes(expr)
        expr = separate_double_scripts(expr)
        expr = balance_latex_left_right(expr)
        return f"$${expr}$$" if is_display else f"${expr}$"

    chunks: list[str] = []
    for token in analyze_text(restore_truncated_inline_math(text or "")).tokens:
        if token.kind in RAW_MATH_TOKEN_KINDS:
            chunks.append(_sanitize_token(token))
        else:
            chunks.append(token.value)
    return "".join(chunks)


def build_direct_latex_passthrough_markdown(text: str) -> str:
    normalized = normalize_direct_typst_math_boundaries(str(text or "").strip())
    normalized = normalize_direct_typst_inline_math_whitespace(normalized)
    markdown = apply_to_non_math_segments(normalized, escape_literal_asterisks_preserving_emphasis)
    markdown = sanitize_direct_latex_inline_math(markdown)
    return surround_inline_math_with_spaces(markdown)


def build_direct_typst_passthrough_markdown(text: str) -> str:
    normalized = normalize_direct_typst_math_boundaries(str(text or "").strip())
    normalized = normalize_direct_typst_inline_math_whitespace(normalized)
    markdown = apply_to_non_math_segments(normalized, escape_literal_asterisks_preserving_emphasis)
    markdown = sanitize_direct_typst_inline_math(markdown)
    return surround_inline_math_with_spaces(markdown)
