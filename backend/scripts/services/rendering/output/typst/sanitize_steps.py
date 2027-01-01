from __future__ import annotations

from pathlib import Path
import re
from typing import Callable

from foundation.config import fonts
from services.rendering.layout.model.render_text import get_render_protected_text
from services.rendering.layout.text_analysis import RAW_MATH_TOKEN_KINDS
from services.rendering.layout.text_analysis import analyze_text
from services.rendering.layout.text_analysis import math_token_body
from services.rendering.output.typst.compiler import compile_typst_overlay_pdf
from services.rendering.output.typst.compiler import TypstCompileError
from services.rendering.output.typst.repair import repair_items_with_llm_for_typst
from services.rendering.output.typst.shared import force_plain_text_item_at_index
from services.rendering.output.typst.shared import strip_formula_commands_for_item_at_index

TypstRepairRequestFn = Callable[..., str]

_UNICODE_MATH_COMMANDS: dict[str, str] = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ϵ",
    "varepsilon": "ε", "zeta": "ζ", "eta": "η", "theta": "θ", "vartheta": "ϑ",
    "iota": "ι", "kappa": "κ", "lambda": "λ", "mu": "μ", "nu": "ν",
    "xi": "ξ", "pi": "π", "varpi": "ϖ", "rho": "ρ", "varrho": "ϱ",
    "sigma": "σ", "varsigma": "ς", "tau": "τ", "upsilon": "υ", "phi": "ϕ",
    "varphi": "φ", "chi": "χ", "psi": "ψ", "omega": "ω",
    "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ",
    "Pi": "Π", "Sigma": "Σ", "Upsilon": "Υ", "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
    "pm": "±", "mp": "∓", "times": "×", "div": "÷", "cdot": "·", "cdots": "⋯",
    "ldots": "…", "dots": "…", "vdots": "⋮", "ddots": "⋱",
    "ast": "∗", "star": "⋆", "circ": "∘", "bullet": "•", "oplus": "⊕", "otimes": "⊗",
    "leq": "≤", "le": "≤", "geq": "≥", "ge": "≥", "neq": "≠", "ne": "≠",
    "approx": "≈", "equiv": "≡", "sim": "∼", "simeq": "≃", "cong": "≅",
    "propto": "∝", "ll": "≪", "gg": "≫", "subset": "⊂", "supset": "⊃",
    "subseteq": "⊆", "supseteq": "⊇", "in": "∈", "notin": "∉", "ni": "∋",
    "cup": "∪", "cap": "∩", "emptyset": "∅", "varnothing": "∅",
    "forall": "∀", "exists": "∃", "neg": "¬", "lnot": "¬", "wedge": "∧", "land": "∧",
    "vee": "∨", "lor": "∨", "to": "→", "rightarrow": "→", "leftarrow": "←",
    "leftrightarrow": "↔", "Rightarrow": "⇒", "Leftarrow": "⇐", "Leftrightarrow": "⇔",
    "mapsto": "↦", "infty": "∞", "partial": "∂", "nabla": "∇",
    "sum": "∑", "prod": "∏", "int": "∫", "iint": "∬", "iiint": "∭", "oint": "∮",
    "angle": "∠", "perp": "⊥", "parallel": "∥", "triangle": "△", "hbar": "ℏ",
    "ell": "ℓ", "Re": "ℜ", "Im": "ℑ", "aleph": "ℵ", "degree": "°", "prime": "′",
    "langle": "⟨", "rangle": "⟩", "lfloor": "⌊", "rfloor": "⌋", "lceil": "⌈", "rceil": "⌉",
    "lvert": "|", "rvert": "|", "lVert": "‖", "rVert": "‖", "mid": "|",
    "dagger": "†", "ddagger": "‡", "S": "§", "P": "¶", "therefore": "∴", "because": "∵",
}

_STRIP_ONLY_COMMANDS = frozenset({
    "left", "right", "big", "Big", "bigg", "Bigg",
    "bigl", "bigr", "Bigl", "Bigr", "biggl", "biggr", "Biggl", "Biggr",
    "displaystyle", "textstyle", "scriptstyle", "scriptscriptstyle",
    "limits", "nolimits", "quad", "qquad", "enspace", "thinspace",
    "nonumber", "notag",
})

_UNWRAP_TEXT_STYLE_COMMANDS = frozenset({
    "text", "mathrm", "mathbf", "mathit", "mathsf", "mathtt", "mathcal",
    "mathbb", "mathfrak", "mathscr", "boldsymbol", "bm", "operatorname",
    "textbf", "textit", "textrm", "textsf", "texttt", "mbox", "hbox",
    "overline", "underline", "hat", "bar", "vec", "tilde", "dot", "ddot",
    "widehat", "widetilde", "boxed", "smash", "phantom",
})

_ESCAPED_PUNCT_MAP: dict[str, str] = {
    r"\|": "‖",
    r"\{": "{",
    r"\}": "}",
    r"\%": "%",
    r"\_": "_",
    r"\&": "&",
    r"\#": "#",
    r"\,": " ",
    r"\;": " ",
    r"\:": " ",
    r"\!": "",
    r"\ ": " ",
}

_SUPERSCRIPT_CHARS: dict[str, str] = {
    "0": "⁰", "1": "¹", "2": "²", "3": "³", "4": "⁴",
    "5": "⁵", "6": "⁶", "7": "⁷", "8": "⁸", "9": "⁹",
    "+": "⁺", "-": "⁻", "=": "⁼", "(": "⁽", ")": "⁾",
    "n": "ⁿ", "i": "ⁱ", "°": "°", "*": "*",
}

_SUBSCRIPT_CHARS: dict[str, str] = {
    "0": "₀", "1": "₁", "2": "₂", "3": "₃", "4": "₄",
    "5": "₅", "6": "₆", "7": "₇", "8": "₈", "9": "₉",
    "+": "₊", "-": "₋", "=": "₌", "(": "₍", ")": "₎",
}

_ESCAPED_PUNCT_RE = re.compile(r"\\([|{}%_&#,;:! ])")
_LATEX_COMMAND_RE = re.compile(r"\\([A-Za-z]+)")
_MULTI_SPACE_RE = re.compile(r"\s+")


def _extract_balanced_braces(text: str, open_index: int) -> tuple[str, int] | None:
    if open_index >= len(text) or text[open_index] != "{":
        return None
    depth = 0
    cursor = open_index
    while cursor < len(text):
        char = text[cursor]
        if char == "\\":
            cursor += 2
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[open_index + 1 : cursor], cursor + 1
        cursor += 1
    return None


def _replace_frac_and_sqrt(expr: str) -> str:
    result = expr
    for _ in range(6):
        changed = False
        out: list[str] = []
        i = 0
        while i < len(result):
            if result[i] == "\\":
                j = i + 1
                while j < len(result) and result[j].isalpha():
                    j += 1
                cmd = result[i + 1 : j]
                k = j
                while k < len(result) and result[k].isspace():
                    k += 1
                if cmd in {"frac", "dfrac", "tfrac", "cfrac"} and k < len(result) and result[k] == "{":
                    num = _extract_balanced_braces(result, k)
                    if num is not None:
                        num_body, after_num = num
                        m = after_num
                        while m < len(result) and result[m].isspace():
                            m += 1
                        den = _extract_balanced_braces(result, m) if m < len(result) and result[m] == "{" else None
                        if den is not None:
                            den_body, after_den = den
                            num_clean = num_body.strip()
                            den_clean = den_body.strip()
                            num_part = num_clean if len(num_clean) == 1 else f"({num_clean})"
                            den_part = den_clean if len(den_clean) == 1 else f"({den_clean})"
                            out.append(f"{num_part}/{den_part}")
                            i = after_den
                            changed = True
                            continue
                if cmd == "sqrt":
                    root_prefix = ""
                    if k < len(result) and result[k] == "[":
                        close_bracket = result.find("]", k + 1)
                        if close_bracket > k:
                            root_prefix = result[k + 1 : close_bracket].strip()
                            k = close_bracket + 1
                            while k < len(result) and result[k].isspace():
                                k += 1
                    rad = _extract_balanced_braces(result, k) if k < len(result) and result[k] == "{" else None
                    if rad is not None:
                        rad_body, after_rad = rad
                        rad_clean = rad_body.strip()
                        rad_part = rad_clean if len(rad_clean) == 1 else f"({rad_clean})"
                        out.append(f"{root_prefix}√{rad_part}")
                        i = after_rad
                        changed = True
                        continue
                if cmd in _UNWRAP_TEXT_STYLE_COMMANDS and k < len(result) and result[k] == "{":
                    inner = _extract_balanced_braces(result, k)
                    if inner is not None:
                        out.append(inner[0])
                        i = inner[1]
                        changed = True
                        continue
            out.append(result[i])
            i += 1
        result = "".join(out)
        if not changed:
            break
    return result


def _convert_simple_scripts(expr: str) -> str:
    def _map_script(prefix: str, content: str, table: dict[str, str]) -> str:
        stripped = content.strip()
        if not stripped:
            return ""
        if all(ch in table for ch in stripped):
            return "".join(table[ch] for ch in stripped)
        return f"{prefix}({stripped})" if len(stripped) > 1 else f"{prefix}{stripped}"

    out: list[str] = []
    i = 0
    while i < len(expr):
        ch = expr[i]
        if ch in "^_" and i + 1 < len(expr):
            table = _SUPERSCRIPT_CHARS if ch == "^" else _SUBSCRIPT_CHARS
            if expr[i + 1] == "{":
                extracted = _extract_balanced_braces(expr, i + 1)
                if extracted is not None:
                    out.append(_map_script(ch, extracted[0], table))
                    i = extracted[1]
                    continue
            elif expr[i + 1] in table:
                out.append(table[expr[i + 1]])
                i += 2
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def latex_to_unicode_plain_text(expr: str) -> str:
    """Degrade a LaTeX math expression to readable Unicode text without 'x' placeholders."""
    text = str(expr or "").strip()
    if not text:
        return ""
    text = _replace_frac_and_sqrt(text)
    text = re.sub(r"\\(?:begin|end)\s*\{[^{}]*\}", " ", text)
    text = _ESCAPED_PUNCT_RE.sub(lambda m: _ESCAPED_PUNCT_MAP.get(m.group(0), m.group(1)), text)

    def _replace_cmd(match: re.Match[str]) -> str:
        name = match.group(1)
        if name in _STRIP_ONLY_COMMANDS:
            return ""
        if name in _UNICODE_MATH_COMMANDS:
            return _UNICODE_MATH_COMMANDS[name]
        if name in _UNWRAP_TEXT_STYLE_COMMANDS:
            return ""
        return name

    text = _LATEX_COMMAND_RE.sub(_replace_cmd, text)
    text = _convert_simple_scripts(text)
    text = text.replace("{", "").replace("}", "").replace("~", " ")
    text = _MULTI_SPACE_RE.sub(" ", text).strip()
    return text


def item_contains_raw_math(item: dict) -> bool:
    return analyze_text(get_render_protected_text(item)).stats.raw_math_count > 0


def _plain_math_token_text(expr: str) -> str:
    text = latex_to_unicode_plain_text(expr)
    if text:
        return text
    return " ".join(str(expr or "").split())


def _replace_math_tokens_with_plain_text(text: str) -> str:
    chunks: list[str] = []
    for token in analyze_text(text or "").tokens:
        if token.kind in RAW_MATH_TOKEN_KINDS:
            chunks.append(_plain_math_token_text(math_token_body(token)))
        else:
            chunks.append(token.value)
    return "".join(chunks)


def replace_item_math_tokens_with_plain_text(item: dict) -> dict:
    text = get_render_protected_text(item)
    plain_math_text = _replace_math_tokens_with_plain_text(text)
    cloned = dict(item)
    for field in (
        "render_protected_text",
        "translation_unit_protected_translated_text",
        "protected_translated_text",
        "translated_text",
        "group_protected_translated_text",
        "group_translated_text",
    ):
        if field in cloned:
            cloned[field] = plain_math_text
    if not any(field in cloned for field in ("render_protected_text", "protected_translated_text", "translated_text")):
        cloned["render_protected_text"] = plain_math_text
    cloned["_typst_math_token_plain_text"] = True
    cloned.pop("_force_plain_line", None)
    return cloned


def find_bad_item_indices(
    page_width: float,
    page_height: float,
    translated_items: list[dict],
    *,
    stem: str,
    font_family: str = fonts.TYPST_DEFAULT_FONT_FAMILY,
    include_cover_rect: bool = False,
    font_paths: list[Path] | None = None,
    work_dir: Path | None = None,
    failure_details: list[dict] | None = None,
) -> list[int]:
    if not translated_items:
        return []
    bad_indices: list[int] = []
    probe_counter = 0

    def _probe(indices: list[int]) -> None:
        nonlocal probe_counter
        if not indices:
            return
        probe_counter += 1
        subset = [translated_items[idx] for idx in indices]
        try:
            compile_typst_overlay_pdf(
                page_width,
                page_height,
                subset,
                stem=f"{stem}-probe-{probe_counter:04d}",
                font_family=font_family,
                include_cover_rect=include_cover_rect,
                font_paths=font_paths,
                work_dir=work_dir,
            )
        except RuntimeError as exc:
            if len(indices) == 1:
                index = indices[0]
                bad_indices.append(index)
                if failure_details is not None:
                    detail = {
                        "item_index": index,
                        "item_id": translated_items[index].get("item_id", ""),
                        "error": str(exc),
                    }
                    if isinstance(exc, TypstCompileError):
                        detail["compile_error"] = exc.to_dict()
                    failure_details.append(detail)
                return
            midpoint = len(indices) // 2
            _probe(indices[:midpoint])
            _probe(indices[midpoint:])

    _probe(list(range(len(translated_items))))
    return sorted(bad_indices)


def try_selective_formula_strip(
    page_width: float,
    page_height: float,
    translated_items: list[dict],
    bad_indices: list[int],
    *,
    stem: str,
    font_family: str = fonts.TYPST_DEFAULT_FONT_FAMILY,
    include_cover_rect: bool = False,
    font_paths: list[Path] | None = None,
    work_dir: Path | None = None,
    diagnostics: dict | None = None,
) -> list[dict] | None:
    patched_items = translated_items
    for index in bad_indices:
        patched_items = strip_formula_commands_for_item_at_index(patched_items, index)
    try:
        compile_typst_overlay_pdf(
            page_width,
            page_height,
            patched_items,
            stem=f"{stem}-selective-strip",
            font_family=font_family,
            include_cover_rect=include_cover_rect,
            font_paths=font_paths,
            work_dir=work_dir,
        )
        return patched_items
    except RuntimeError as exc:
        if diagnostics is not None:
            diagnostics["selective_formula_strip_error"] = exc.to_dict() if isinstance(exc, TypstCompileError) else str(exc)
        return None


def try_selective_llm_repair(
    page_width: float,
    page_height: float,
    translated_items: list[dict],
    bad_indices: list[int],
    *,
    stem: str,
    api_key: str = "",
    model: str = "",
    base_url: str = "",
    font_family: str = fonts.TYPST_DEFAULT_FONT_FAMILY,
    include_cover_rect: bool = False,
    font_paths: list[Path] | None = None,
    work_dir: Path | None = None,
    diagnostics: dict | None = None,
    request_chat_content_fn: TypstRepairRequestFn | None = None,
) -> list[dict] | None:
    patched_items = repair_items_with_llm_for_typst(
        translated_items,
        bad_indices,
        stem=stem,
        api_key=api_key,
        model=model,
        base_url=base_url,
        request_chat_content_fn=request_chat_content_fn,
    )
    if patched_items == translated_items:
        return None
    try:
        compile_typst_overlay_pdf(
            page_width,
            page_height,
            patched_items,
            stem=f"{stem}-selective-llm",
            font_family=font_family,
            include_cover_rect=include_cover_rect,
            font_paths=font_paths,
            work_dir=work_dir,
        )
        return patched_items
    except RuntimeError as exc:
        if diagnostics is not None:
            diagnostics["selective_llm_repair_error"] = exc.to_dict() if isinstance(exc, TypstCompileError) else str(exc)
        return None


def try_selective_math_token_plain_text(
    page_width: float,
    page_height: float,
    translated_items: list[dict],
    bad_indices: list[int],
    *,
    stem: str,
    font_family: str = fonts.TYPST_DEFAULT_FONT_FAMILY,
    include_cover_rect: bool = False,
    font_paths: list[Path] | None = None,
    work_dir: Path | None = None,
    diagnostics: dict | None = None,
) -> list[dict] | None:
    patched_items: list[dict] = []
    changed_indices: list[int] = []
    bad_index_set = set(bad_indices)
    for index, item in enumerate(translated_items):
        if index in bad_index_set and item_contains_raw_math(item):
            patched_items.append(replace_item_math_tokens_with_plain_text(item))
            changed_indices.append(index)
        else:
            patched_items.append(item)
    if not changed_indices:
        return None
    try:
        compile_typst_overlay_pdf(
            page_width,
            page_height,
            patched_items,
            stem=f"{stem}-math-token-plain",
            font_family=font_family,
            include_cover_rect=include_cover_rect,
            font_paths=font_paths,
            work_dir=work_dir,
        )
        if diagnostics is not None:
            diagnostics["math_token_plain_text_indices"] = changed_indices
        return patched_items
    except RuntimeError as exc:
        if diagnostics is not None:
            diagnostics["math_token_plain_text_error"] = exc.to_dict() if isinstance(exc, TypstCompileError) else str(exc)
        return None


def try_selective_plain_text(
    page_width: float,
    page_height: float,
    translated_items: list[dict],
    bad_indices: list[int],
    *,
    stem: str,
    font_family: str = fonts.TYPST_DEFAULT_FONT_FAMILY,
    include_cover_rect: bool = False,
    font_paths: list[Path] | None = None,
    work_dir: Path | None = None,
    diagnostics: dict | None = None,
) -> list[dict] | None:
    patched_items = translated_items
    skipped_math_indices: list[int] = []
    for index in bad_indices:
        if item_contains_raw_math(patched_items[index]):
            skipped_math_indices.append(index)
            continue
        patched_items = force_plain_text_item_at_index(patched_items, index)
    if skipped_math_indices and diagnostics is not None:
        diagnostics["selective_plain_text_skipped_math_indices"] = skipped_math_indices
    if len(skipped_math_indices) == len(bad_indices):
        return None
    try:
        compile_typst_overlay_pdf(
            page_width,
            page_height,
            patched_items,
            stem=f"{stem}-selective-plain",
            font_family=font_family,
            include_cover_rect=include_cover_rect,
            font_paths=font_paths,
            work_dir=work_dir,
        )
        return patched_items
    except RuntimeError as exc:
        if diagnostics is not None:
            diagnostics["selective_plain_text_error"] = exc.to_dict() if isinstance(exc, TypstCompileError) else str(exc)
        return None
