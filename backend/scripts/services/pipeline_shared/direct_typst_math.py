"""direct_typst 译文的机械格式规整。

direct_typst 模式让模型直接输出 `$...$` inline LaTeX(渲染时由 mitex 解析)。
模型可靠地完成语义任务(识别公式、翻译、修复 OCR 损伤),但偶尔违反机械格式
规则:`$...$` 与正文紧贴、相邻公式 `$..$$..$`、双反斜杠命令。这些规则在 `$`
边界存在的前提下是确定性文本操作,由本模块在翻译时统一保证(验证前、入缓存
前),而不是靠提示词要求模型自律。

`$` 扫描语义与渲染层 tokenizer(services/rendering/layout/text_tokens.py)共享同一套
金额与跨度边界判定,使平衡检查、规整与渲染 passthrough 保持一致。渲染层既有的规整链
(surround_inline_math_with_spaces 等)保持不动,作为旧缓存条目的幂等兜底。
本模块必须保持零依赖:translation 与 rendering 都可以 import pipeline_shared,
但二者不能互相 import。
"""

from __future__ import annotations

import re

MAX_INLINE_MATH_CHARS = 1200

_LEFT_NO_SPACE = set("([{\"'“‘（【「『")
_RIGHT_NO_SPACE = set(".,;:!?)]}，。！？；：、（）【】「」『』")
_DOUBLE_BACKSLASH_COMMAND_RE = re.compile(r"\\{2,}(?=[A-Za-z])")
_LINEBREAK_ENV_NAMES = (
    r"(?:[pbBvV]?matrix|smallmatrix|cases|dcases|rcases|array|"
    r"align\*?|aligned|alignedat|flalign\*?|alignat\*?|"
    r"gather\*?|gathered|split|multline\*?|eqnarray\*?)"
)
_LINEBREAK_ENV_BLOCK_RE = re.compile(
    rf"\\begin\s*\{{(?P<env>{_LINEBREAK_ENV_NAMES})\}}.*?\\end\s*\{{(?P=env)\}}",
    re.DOTALL,
)
_LINEBREAK_ENV_MARKER_RE = re.compile(
    r"\\(?:begin|end)\s*\{[^}]*(?:matrix|cases|array|align|gather|split|multline|eqnarray)[^}]*\}|\\(?:substack|atop)\b"
)
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")
_CURRENCY_RE = re.compile(
    r"(?<![\\$])\$(?=\d(?:[\d,]*\d)?(?:\.\d+)?(?!\d)(?![,.]?\d)(?!\s*[=+*<>^_{}|\\$])(?![\^_{}\\$]))"
)
_CURRENCY_NUMBER_AT_RE = re.compile(
    r"\$(?=\d(?:[\d,]*\d)?(?:\.\d+)?(?!\d)(?![,.]?\d))"
)
_FORMULA_INSIDE_RE = re.compile(r"[\^_{}\\=<>/*+\-]")
_TRAILING_OPERATOR_RE = re.compile(r"(?:\s[+\-*/=<>]|[+\-*/=<>])\s*$")
_LATEX_COMMAND_RE = re.compile(r"\\[A-Za-z]+")
_WORD_INSIDE_RE = re.compile(r"[A-Za-z]{3,}")


def _is_cjk_char(char: str) -> bool:
    if not char:
        return False
    code = ord(char)
    return (
        0x3400 <= code <= 0x4DBF
        or 0x4E00 <= code <= 0x9FFF
        or 0xF900 <= code <= 0xFAFF
        or 0x3000 <= code <= 0x303F
        or 0xFF00 <= code <= 0xFFEF
        or 0x20000 <= code <= 0x2EE5F
        or 0x2F800 <= code <= 0x2FA1F
        or 0x30000 <= code <= 0x323AF
    )


def _is_escaped(text: str, index: int) -> bool:
    backslashes = 0
    cursor = index - 1
    while cursor >= 0 and text[cursor] == "\\":
        backslashes += 1
        cursor -= 1
    return backslashes % 2 == 1


def _find_same_line_closing_dollar(text: str, start: int) -> int:
    cursor = start + 1
    limit = min(len(text), start + MAX_INLINE_MATH_CHARS + 1)
    while cursor < limit:
        char = text[cursor]
        if char in "\r\n":
            return -1
        if char == "\\":
            cursor += 2
            continue
        if char == "$":
            return cursor
        cursor += 1
    return -1


def _currency_opens_formula(text: str, start: int) -> bool:
    close = _find_same_line_closing_dollar(text, start)
    if close < 0:
        return False
    inside = text[start + 1 : close]
    if not inside.strip():
        return False
    if "\\" not in inside and _WORD_INSIDE_RE.search(inside):
        return False
    if "\\" in inside and _WORD_INSIDE_RE.search(_LATEX_COMMAND_RE.sub(" ", inside)):
        # Allow standard unit suffixes like `$10 \mu mol$` when a LaTeX command is present,
        # unless the inside looks like a prose phrase with multiple words.
        words = _WORD_INSIDE_RE.findall(_LATEX_COMMAND_RE.sub(" ", inside))
        if len(words) >= 2:
            return False
    # Reject currency ranges/expressions like `$50 - $30` or `$50-$30` where an operator dangles before another currency `$`.
    if _TRAILING_OPERATOR_RE.search(inside):
        if re.search(r"\s", inside) or _CURRENCY_NUMBER_AT_RE.match(text, close):
            return False
    return bool(_FORMULA_INSIDE_RE.search(inside)) or not re.search(r"\s", inside)


def is_currency_dollar(text: str, index: int) -> bool:
    """Return True when `text[index]` is a literal currency `$` rather than a math opener."""
    if index < 0 or index >= len(text) or text[index] != "$":
        return False
    if text.startswith("$$", index) or _is_escaped(text, index):
        return False
    if index > 0 and text[index - 1] == "$" and not _is_escaped(text, index - 1):
        return False
    if _CURRENCY_RE.match(text, index) is None:
        return False
    return not _currency_opens_formula(text, index)


def escape_currency(text: str) -> str:
    """Escape literal currency `$` (e.g. `$50`, `$12.59`) as `\\$` without touching digit-leading formulas (`$1 - x$`, `$1 / r^{2}$`)."""
    source = str(text or "")
    if "$" not in source:
        return source
    return _CURRENCY_RE.sub(
        lambda match: match.group(0) if _currency_opens_formula(source, match.start()) else r"\$",
        source,
    )


def match_display_math(text: str, index: int) -> int:
    if not text.startswith("$$", index) or _is_escaped(text, index):
        return index
    cursor = index + 2
    while cursor + 1 < len(text):
        if text[cursor] == "\\":
            cursor += 2
            continue
        if text.startswith("$$", cursor):
            return cursor + 2
        cursor += 1
    return index


def match_inline_math(text: str, index: int, *, allow_newlines: bool = False) -> int:
    if (
        index < 0
        or index >= len(text)
        or text[index] != "$"
        or text.startswith("$$", index)
        or _is_escaped(text, index)
        or index + 1 >= len(text)
        or is_currency_dollar(text, index)
    ):
        return index
    cursor = index + 1
    while cursor < len(text):
        if cursor - index > MAX_INLINE_MATH_CHARS:
            return index
        char = text[cursor]
        if char in "\r\n":
            if not allow_newlines:
                return index
            # Never span across a paragraph break (blank line).
            if char == "\n" and cursor + 1 < len(text) and text[cursor + 1] in "\r\n":
                return index
            cursor += 1
            continue
        if char == "\\":
            cursor += 2
            continue
        if char == "$":
            body = text[index + 1 : cursor].strip()
            return cursor + 1 if body else index
        cursor += 1
    return index


def has_balanced_unescaped_dollars(text: str) -> bool:
    """Check whether unescaped math delimiters (`$` and `$$`) are properly balanced after currency exclusion."""
    source = escape_currency(text or "")
    if "$" not in source:
        return True
    state: str | None = None  # None | "$" | "$$"
    index = 0
    length = len(source)
    while index < length:
        if source[index] != "$" or _is_escaped(source, index):
            index += 1
            continue
        if state == "$":
            # Any unescaped `$` closes an open inline span (handles adjacent `$a$$b$`).
            state = None
            index += 1
            continue
        if state == "$$":
            if source.startswith("$$", index):
                state = None
                index += 2
                continue
            # Single `$` inside display math does not close `$$`.
            index += 1
            continue
        # state is None: opening a new math span.
        if source.startswith("$$", index):
            state = "$$"
            index += 2
        else:
            state = "$"
            index += 1
    return state is None


def _scan_math_spans(text: str) -> list[tuple[int, int, bool]]:
    spans: list[tuple[int, int, bool]] = []
    index = 0
    while index < len(text):
        if text[index] == "$":
            end = match_display_math(text, index)
            if end > index:
                spans.append((index, end, True))
                index = end
                continue
            end = match_inline_math(text, index)
            if end > index:
                spans.append((index, end, False))
                index = end
                continue
        index += 1
    return spans


def _collapse_newlines_inside_inline_math(text: str) -> str:
    # 对齐渲染层:只对真正闭合的行内数学跨度内的换行折叠成空格,
    # 绝不吞掉金额 `$5\nMass $x$` 这样的正文换行,也不改动 `$$...$$` 块内换行。
    chunks: list[str] = []
    index = 0
    length = len(text)
    while index < length:
        if text[index] == "$" and not _is_escaped(text, index):
            display_end = match_display_math(text, index)
            if display_end > index:
                chunks.append(text[index:display_end])
                index = display_end
                continue
            inline_end = match_inline_math(text, index, allow_newlines=True)
            if inline_end > index:
                span_text = text[index:inline_end]
                if "\n" in span_text or "\r" in span_text:
                    collapsed = re.sub(r"[ \t]*[\r\n]+[ \t]*", " ", span_text)
                    chunks.append(collapsed)
                else:
                    chunks.append(span_text)
                index = inline_end
                continue
        chunks.append(text[index])
        index += 1
    return "".join(chunks)


def collapse_doubled_command_backslashes(body: str) -> str:
    """Fix stray doubled backslashes before commands while preserving `\\\\` row separators in math environments."""
    text = str(body or "")
    if "\\\\" not in text:
        return text
    if _LINEBREAK_ENV_BLOCK_RE.search(text):
        parts: list[str] = []
        last_end = 0
        for match in _LINEBREAK_ENV_BLOCK_RE.finditer(text):
            outside = text[last_end : match.start()]
            if outside and not _LINEBREAK_ENV_MARKER_RE.search(outside):
                outside = _DOUBLE_BACKSLASH_COMMAND_RE.sub(r"\\", outside)
            parts.append(outside)
            parts.append(match.group(0))
            last_end = match.end()
        tail = text[last_end:]
        if tail and not _LINEBREAK_ENV_MARKER_RE.search(tail):
            tail = _DOUBLE_BACKSLASH_COMMAND_RE.sub(r"\\", tail)
        parts.append(tail)
        return "".join(parts)
    if _LINEBREAK_ENV_MARKER_RE.search(text):
        return text
    return _DOUBLE_BACKSLASH_COMMAND_RE.sub(r"\\", text)


def _normalize_math_body(value: str, *, display: bool) -> str:
    marker = "$$" if display else "$"
    body = value[len(marker) : len(value) - len(marker)]
    body = collapse_doubled_command_backslashes(body)
    return f"{marker}{body}{marker}"


def normalize_direct_typst_translation(text: str) -> str:
    source = str(text or "")
    if not source or "$" not in source:
        return source
    if not has_balanced_unescaped_dollars(source):
        # 定界符不平衡属于结构性损坏,交给 math_delimiter_unbalanced 验证和
        # LLM 修复处理原始文本,不在残缺输入上做规整。
        return source
    source = _collapse_newlines_inside_inline_math(source)
    spans = _scan_math_spans(source)
    if not spans:
        return source
    chunks: list[str] = []
    last_end = 0
    prev_span_end = -1
    for start, end, display in spans:
        chunks.append(source[last_end:start])
        expr = _normalize_math_body(source[start:end], display=display)
        prev_char = source[start - 1] if start > 0 else ""
        next_char = source[end] if end < len(source) else ""
        # 只修确定是违规的紧贴:跨度紧邻中文正文,或两个公式跨度直接相邻
        # ($a$$b$)。ASCII 相邻不动——译文里可能出现字面 $ 变量(如 $rem),
        # 扫描器会把 `$rem ... $` 误判成跨度,补空格会破坏字面文本。
        prefix = " " if (_is_cjk_char(prev_char) and prev_char not in _LEFT_NO_SPACE) or start == prev_span_end else ""
        suffix = " " if _is_cjk_char(next_char) and next_char not in _RIGHT_NO_SPACE else ""
        chunks.append(f"{prefix}{expr}{suffix}")
        last_end = end
        prev_span_end = end
    chunks.append(source[last_end:])
    return _MULTI_SPACE_RE.sub(" ", "".join(chunks))


# mitex 不兼容写法数据库:与渲染层 sanitize_direct_typst_inline_math 的
# 改写规则对应(services/rendering/layout/inline_content/core/inline_math.py)。
# 用途:翻译前扫描源文本,匹配到哪条就把哪条提示给模型,由模型在语义层
# 完成替换——复杂公式里正则改写必然出错,但"检测某命令出现过"是可靠的。
# 渲染期正则改写保留作兜底。
MITEX_REWRITE_DATABASE: tuple[tuple[str, str], ...] = (
    (r"\hbar", "ℏ"),
    (r"\partial", "∂"),
    (r"\otimes", "⊗"),
    (r"\mathscr", r"\mathcal"),
    (r"\varPhi", r"\Phi"),
    (r"\langle", "⟨"),
    (r"\rangle", "⟩"),
    (r"\circled", r"\otimes 或普通字符"),
)


def find_mitex_rewrites(text: str) -> list[tuple[str, str]]:
    source = str(text or "")
    if "\\" not in source:
        return []
    matched: list[tuple[str, str]] = []
    for command, preferred in MITEX_REWRITE_DATABASE:
        if re.search(re.escape(command) + r"(?![A-Za-z])", source):
            matched.append((command, preferred))
    return matched


__all__ = [
    "MAX_INLINE_MATH_CHARS",
    "MITEX_REWRITE_DATABASE",
    "collapse_doubled_command_backslashes",
    "escape_currency",
    "find_mitex_rewrites",
    "has_balanced_unescaped_dollars",
    "is_currency_dollar",
    "match_display_math",
    "match_inline_math",
    "normalize_direct_typst_translation",
]
