from __future__ import annotations

from functools import lru_cache
import re


STRUCTURAL_LATEX_COMMANDS = {
    "begin",
    "end",
    "frac",
    "sqrt",
    "left",
    "right",
    "overline",
    "underline",
    "overset",
    "underset",
    "stackrel",
    "operatorname",
    "text",
    "textbf",
    "textit",
    "binom",
}

STYLE_WRAPPER_MACROS = r"(?:pmb|bf|rm|it|sf|tt|em)"
LEGACY_LAYOUT_WRAPPER_MACROS = r"(?:smash|mbox|hbox|vbox|fbox|textnormal|textrm|textsf|texttt)"
TRAILING_PUNCTUATION_RE = re.compile(r"\s*([,.;:])\s*$")
DIGIT_DECIMAL_SPACING_RE = re.compile(r"(?<=\d)\s*\.\s*(?=\d)")
DIGIT_DECIMAL_COMPONENT_RE = re.compile(r"(?<=\d)\s+(?=\d\s*\\mathrm\s*\{\s*eV)")
OPERATOR_SPACING_RE = re.compile(r"(?<!\\)(?<![:<>=!])([=+*/<>:,;])(?![=<>])")
STYLE_GROUP_PREFIX_RE = re.compile(r"\{\s*\\(textbf|textit|emph|bf|rm|it|sf|tt|pmb|em)\s+([^{}]+?)\s*\}")
STYLE_DIRECT_GROUP_RE = re.compile(r"\\(textbf|textit|emph|bf|rm|it|sf|tt|pmb|em)\s*\{\s*([^{}]+?)\s*\}")
STYLE_UNBRACED_EM_RE = re.compile(r"\\em\s+([A-Za-z])")
SPACED_NESTED_STYLE_RE = re.compile(r"\\(textbf|textit|emph|em|bf|rm|it|sf|tt|pmb)\s*\{\s*\\(textbf|textit|emph|em|bf|rm|it|sf|tt|pmb)\s+([A-Za-z])\s*\}")
NESTED_STYLE_COMMAND_RE = re.compile(r"\\(textbf|textit|emph|em|bf|rm|it|sf|tt|pmb)\s*")
LETTER_HYPHEN_RE = re.compile(
    r"(?P<left>(?:\\[A-Za-z]+|[A-Za-z])[A-Za-z0-9]*)(?P<before>\s*)-(?P<after>\s*)(?P<right>(?:\\[A-Za-z]+|[A-Za-z])[A-Za-z0-9]*)"
)
SIMPLIFY_SINGLE_ARG_COMMAND_RE = re.compile(r"\\([A-Za-z]+)\s*(?:\[[^\]]*])?\s*\{\s*([^{}]*)\s*\}(?!\s*\{)")
SIMPLIFY_TWO_ARG_STYLE_RE = re.compile(r"\\(?:textcolor|colorbox)\s*\{[^{}]*\}\s*\{([^{}]*)\}")
SIMPLIFY_COLOR_DECLARATION_RE = re.compile(r"\\color\s*\{[^{}]*\}")
ELECTROCATALYSIS_OCR_FORMULA_PATCHES = {
    re.compile(r"\bC\s*0\s*0\s*H(?=\s*\^\s*\{\s*\*\s*\})"): "COOH",
    re.compile(r"~\s*\\mathrm\s*\{\s*e\s*V\s*\}"): r" \\mathrm{eV}",
    re.compile(r"\\langlen\b"): r"\\langle n",
}


def _strip_trailing_formula_punctuation(expr: str) -> str:
    return TRAILING_PUNCTUATION_RE.sub(r"\1", expr)


def _compact_mathrm_payload(expr: str) -> str:
    def _collapse_mathrm_letters(match: re.Match[str]) -> str:
        inner = match.group(1)
        collapsed = re.sub(r"\s+", "", inner)
        return f"\\mathrm{{{collapsed}}}"

    expr = re.sub(
        r"\\mathrm\s*\{\s*\{\s*([A-Za-z0-9](?:\s+[A-Za-z0-9])+)\s*\}\s*\}",
        _collapse_mathrm_letters,
        expr,
    )
    expr = re.sub(
        r"\\mathrm\s*\{\s*([A-Za-z0-9](?:\s+[A-Za-z0-9])+)\s*\}",
        _collapse_mathrm_letters,
        expr,
    )
    return expr


def _repair_common_ocr_formula_noise(expr: str) -> str:

    def _compact_superscript_mathrm(match: re.Match[str]) -> str:
        superscript = re.sub(r"\s+", "", match.group(2))
        return rf"\mathrm{{{match.group(1)}^{{{superscript}}}}}"

    expr = re.sub(
        r"\\mathrm\s*\{\s*([A-Za-z0-9]+)\s*\^\s*\{\s*([^{}]+?)\s*\}\s*\}",
        _compact_superscript_mathrm,
        expr,
    )
    expr = re.sub(r"(?<=\d)\s*\.\s*(?=\d)", ".", expr)
    expr = re.sub(r"^\{\s*([A-Za-z])\s*\}(?=\s+\{)", r"\1", expr)
    return expr


def _unwrap_style_wrappers(expr: str) -> str:
    command_names = {"bf": "mathbf", "rm": "mathrm", "it": "mathit", "sf": "mathsf", "tt": "mathtt", "pmb": "boldsymbol", "em": "mathit"}
    prev = None
    while expr != prev:
        prev = expr
        expr = STYLE_GROUP_PREFIX_RE.sub(lambda m: m.group(2).strip() if m.group(1) in {"textbf", "textit", "emph"} else "\\" + command_names[m.group(1)] + "{" + m.group(2).strip() + "}", expr)
        expr = STYLE_DIRECT_GROUP_RE.sub(lambda m: m.group(2).strip() if m.group(1) in {"textbf", "textit", "emph"} else "\\" + command_names[m.group(1)] + "{" + m.group(2).strip() + "}", expr)
        expr = STYLE_UNBRACED_EM_RE.sub(lambda m: f"\\mathit{{{m.group(1)}}}", expr)
    return expr


def _find_balanced_group(text: str, start: int) -> tuple[str, int]:
    if start >= len(text) or text[start] != "{":
        raise ValueError("expected {")
    depth = 0
    for idx in range(start, len(text)):
        if text[idx] == "{":
            depth += 1
        elif text[idx] == "}":
            depth -= 1
            if depth == 0:
                return text[start + 1 : idx], idx + 1
    raise ValueError("unbalanced braces")


def _unwrap_named_macros(expr: str, macro_names: set[str]) -> str:
    out: list[str] = []
    i = 0
    while i < len(expr):
        if expr[i] == "\\":
            j = i + 1
            while j < len(expr) and expr[j].isalpha():
                j += 1
            macro_name = expr[i + 1 : j]
            if macro_name in macro_names:
                k = j
                while k < len(expr) and expr[k].isspace():
                    k += 1
                if k < len(expr) and expr[k] == "{":
                    try:
                        inner, end = _find_balanced_group(expr, k)
                    except ValueError:
                        out.append(expr[i])
                        i += 1
                        continue
                    out.append(normalize_formula_for_latex_math(inner))
                    i = end
                    continue
        out.append(expr[i])
        i += 1
    return "".join(out)


def _unwrap_legacy_layout_wrappers(expr: str) -> str:
    return _unwrap_named_macros(
        expr,
        {
            "smash",
            "mbox",
            "hbox",
            "vbox",
            "fbox",
            "textnormal",
            "textrm",
            "textsf",
            "texttt",
        },
    )


def _unwrap_inline_text_wrappers(expr: str) -> str:
    return _unwrap_named_macros(expr, {"textbf", "textit", "emph", "em"})


def _unwrap_nested_style_macros(expr: str) -> str:
    style_command_re = NESTED_STYLE_COMMAND_RE
    command_names = {"bf": "mathbf", "rm": "mathrm", "it": "mathit", "sf": "mathsf", "tt": "mathtt", "pmb": "boldsymbol"}
    out: list[str] = []
    index = 0
    while index < len(expr):
        match = style_command_re.match(expr, index)
        if not match:
            out.append(expr[index])
            index += 1
            continue
        name = match.group(1)
        cursor = match.end()
        if cursor < len(expr) and expr[cursor] == "{":
            try:
                inner, end = _find_balanced_group(expr, cursor)
            except ValueError:
                out.append(match.group(0))
                index = cursor
                continue
            content = _unwrap_nested_style_macros(inner.strip())
            if name in command_names:
                out.append("\\" + command_names[name] + "{" + content + "}")
            else:
                out.append(content)
            index = end
        elif cursor < len(expr) and not expr[cursor].isspace():
            out.append(expr[match.start():cursor + 1])
            index = cursor + 1
        else:
            cursor = match.end()
            while cursor < len(expr) and expr[cursor].isspace(): cursor += 1
            if cursor < len(expr):
                out.append(expr[cursor])
                index = cursor + 1
            else:
                out.append(match.group(0))
                index = cursor
    return "".join(out)


def _compact_script_groups(expr: str) -> str:
    prev = None
    while expr != prev:
        prev = expr
        expr = re.sub(
            r"_\s*\{\s*([^{}]+?)\s*\}",
            lambda m: "_{" + _compact_script_groups(m.group(1).strip()) + "}",
            expr,
        )
        expr = re.sub(
            r"\^\s*\{\s*([^{}]+?)\s*\}",
            lambda m: "^{" + _compact_script_groups(m.group(1).strip()) + "}",
            expr,
        )
        expr = re.sub(r"(?<=[A-Za-z0-9\}\)\]])\s*_\s*([A-Za-z0-9*+\-]+)", r"_\1", expr)
        expr = re.sub(r"(?<=[A-Za-z0-9\}\)\]])\s*\^\s*([A-Za-z0-9*+\-]+)", r"^\1", expr)
        expr = re.sub(r"(?<=[A-Za-z0-9\}\)\]])\s*\^\s*(\\[A-Za-z]+)", r"^\1", expr)
        expr = re.sub(r"(\\[A-Za-z]+|[A-Za-z0-9\}\)\]])\s+(_\{[^{}]*\})", r"\1\2", expr)
        expr = re.sub(r"(\\[A-Za-z]+|[A-Za-z0-9\}\)\]])\s+(\^\{[^{}]*\})", r"\1\2", expr)
        expr = re.sub(r"\^\s+\*", r"^*", expr)
    return expr


def _compact_letter_hyphen_runs(expr: str) -> str:
    def compact_asymmetric_space(match: re.Match[str]) -> str:
        before = match.group("before")
        after = match.group("after")
        if bool(before) == bool(after):
            return match.group(0)
        return f"{match.group('left')}-{match.group('right')}"

    return LETTER_HYPHEN_RE.sub(compact_asymmetric_space, expr)


def _normalize_formula_for_latex_math_impl(
    formula_text: str,
    *,
    ocr_formula_patches: dict[re.Pattern[str], str] | None = None,
) -> str:
    expr = " ".join(formula_text.strip().split())
    if not expr:
        return expr
    if expr in {"^®", "^{®}", r"^\circled{R}", r"^\textcircled{R}"}:
        return r"\text{®}"

    expr = re.sub(r"\\cal\s+([A-Za-z])", r"\\mathcal{\1}", expr)
    expr = re.sub(r"\\mathscr\b", r"\\mathcal", expr)
    expr = re.sub(r"\\rrangle\b", r"\\rangle", expr)
    expr = re.sub(r"\\llangle\b", r"\\langle", expr)
    if ocr_formula_patches:
        for pattern, replacement in ocr_formula_patches.items():
            expr = re.sub(pattern, replacement, expr)
        expr = DIGIT_DECIMAL_COMPONENT_RE.sub("", expr)
    expr = re.sub(r"\\Breve\b", r"\\breve", expr)
    expr = re.sub(r"\\Vec\b", r"\\vec", expr)
    expr = re.sub(r"\\textsuperscript\s*\{\s*([^{}]+?)\s*\}", r"^{\1}", expr)
    expr = re.sub(r"\\(?:scriptstyle|scriptscriptstyle|textstyle|displaystyle)\b", "", expr)

    expr = _compact_mathrm_payload(expr)

    expr = re.sub(r"(?<=\d)\s*\\dot\b(?=\s*$)", ".", expr)
    expr = re.sub(r"(?<=\d)\s*\\dot\b(?=\s*[\)\],;])", ".", expr)

    expr = _unwrap_style_wrappers(expr)
    expr = re.sub(r"_\s*\{\s*\\textbf\s*\{\s*\\em\s+([^{}]+?)\s*\}\s*\}", r"_{{\1}}", expr)
    expr = re.sub(r"_\s*\{\s*\\textbf\s*\{\s*\\mathit\s*\{\s*([^{}]+?)\s*\}\s*\}\s*\}", r"_{{\1}}", expr)
    expr = SPACED_NESTED_STYLE_RE.sub(r"\3", expr)
    expr = _unwrap_nested_style_macros(expr)
    expr = re.sub(r"\\textbf\b|\\textit\b|\\emph\b|\\em\b", "", expr)
    expr = _unwrap_legacy_layout_wrappers(expr)
    expr = _unwrap_inline_text_wrappers(expr)
    expr = re.sub(r"\s+([,;:])\s*$", "", expr)
    expr = re.sub(r"^\{\s*([^{}]+?)\s*\}$", r"\1", expr)

    expr = _repair_common_ocr_formula_noise(expr)
    expr = _compact_script_groups(expr)
    expr = _compact_letter_hyphen_runs(expr)
    expr = re.sub(r"\.\s+([\)\],;])", r".\1", expr)
    expr = DIGIT_DECIMAL_SPACING_RE.sub(".", expr)
    expr = OPERATOR_SPACING_RE.sub(r" \1 ", expr)
    expr = re.sub(
        r"(?P<left>(?:\d+|[)\]}]|\\[A-Za-z]+))\s*-\s*(?P<right>(?:\d+|[(\[{]|\\[A-Za-z]+))",
        r"\g<left> - \g<right>",
        expr,
    )
    expr = _compact_script_groups(expr)
    expr = re.sub(r"(?<=\^)\s+([*+\-])", r"\1", expr)
    expr = re.sub(r"\^([*+\-])\s+(?=[}\)])", r"^\1", expr)
    expr = re.sub(r"\s+", " ", expr).strip()
    expr = re.sub(r"^([_^])\{([^{}]+)\}$", r"\1{{\2}}", expr)
    if expr.startswith(("_", "^")):
        expr = "{} " + expr
    return expr


@lru_cache(maxsize=20000)
def _normalize_formula_cached(formula_text: str) -> str:
    return _normalize_formula_for_latex_math_impl(formula_text)


def normalize_formula_for_latex_math(
    formula_text: str,
    *,
    ocr_formula_patches: dict[re.Pattern[str], str] | None = None,
) -> str:
    if ocr_formula_patches is None:
        return _normalize_formula_cached(formula_text)
    return _normalize_formula_for_latex_math_impl(formula_text, ocr_formula_patches=ocr_formula_patches)


@lru_cache(maxsize=20000)
def aggressively_simplify_formula_for_latex_math(formula_text: str) -> str:
    expr = normalize_formula_for_latex_math(formula_text)
    if not expr:
        return expr
    expr = SIMPLIFY_TWO_ARG_STYLE_RE.sub(r"\1", expr)
    expr = SIMPLIFY_COLOR_DECLARATION_RE.sub("", expr)

    allowed_unsupported_commands = {
        "textcolor", "color", "colorbox", "fbox", "boxed", "mbox", "hbox",
        "phantom", "hphantom", "vphantom", "smash", "mathclap",
    }
    prev = None
    while expr != prev:
        prev = expr

        def _unwrap(match: re.Match[str]) -> str:
            command = match.group(1)
            inner = match.group(2).strip()
            if command in STRUCTURAL_LATEX_COMMANDS or command not in allowed_unsupported_commands:
                return match.group(0)
            return inner

        expr = SIMPLIFY_SINGLE_ARG_COMMAND_RE.sub(_unwrap, expr)

    expr = re.sub(r"\s+", " ", expr).strip()
    if expr.startswith(("_", "^")):
        expr = "{} " + expr
    return expr
