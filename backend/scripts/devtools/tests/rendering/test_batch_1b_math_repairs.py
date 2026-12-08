from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from services.rendering.layout.inline_content.core.inline_math import balance_latex_left_right
from services.rendering.layout.inline_content.core.inline_math import collapse_doubled_command_backslashes
from services.rendering.layout.inline_content.core.inline_math import demote_text_heavy_inline_math
from services.rendering.layout.inline_content.core.inline_math import replace_circled_commands
from services.rendering.layout.inline_content.core.inline_math import restore_truncated_inline_math
from services.rendering.layout.inline_content.core.inline_math import sanitize_direct_typst_inline_math
from services.rendering.layout.inline_content.core.inline_math import separate_double_scripts
from services.rendering.layout.inline_content.fallback.latex_normalizer import aggressively_simplify_formula_for_latex_math
from services.rendering.layout.inline_content.fallback.latex_normalizer import ELECTROCATALYSIS_OCR_FORMULA_PATCHES
from services.rendering.layout.inline_content.fallback.latex_normalizer import normalize_formula_for_latex_math
from services.rendering.source_cleanup.planning.formula_classifier import first_formula_cleanup_class


@pytest.mark.parametrize("source", [r"\vec{v}", r"\Vec{v}"])
def test_vector_accents_survive_normalization(source: str) -> None:
    expected = r"\vec{v}"
    assert normalize_formula_for_latex_math(source) == expected


def test_legacy_bold_style_is_modernized_and_math_symbols_survive() -> None:
    for source, expected in [
        (r"{\bf x}", r"\mathbf{x}"), (r"\bf{x}", r"\mathbf{x}"),
        (r"{\rm x}", r"\mathrm{x}"), (r"\rm{x}", r"\mathrm{x}"),
        (r"{\it x}", r"\mathit{x}"), (r"{\sf x}", r"\mathsf{x}"),
        (r"{\tt x}", r"\mathtt{x}"), (r"\pmb{x}", r"\boldsymbol{x}"),
    ]:
        assert normalize_formula_for_latex_math(source) == expected
    assert aggressively_simplify_formula_for_latex_math(r"\sin{x}+\hat{x}+\mathbb{R}") == r"\sin{x} + \hat{x} + \mathbb{R}"
    assert aggressively_simplify_formula_for_latex_math(r"\textcolor{red}{x}+\boxed{y}") == "x + y"


def test_escaped_spacing_and_multichar_operators_are_preserved() -> None:
    result = normalize_formula_for_latex_math(r"a\,b+a\;b+a\:b x:=y x<=y")
    assert r"a\,b" in result and r"a\;b" in result and r"a\:b" in result
    assert "x:=y" in result and "x<=y" in result
    assert "a + b" in normalize_formula_for_latex_math("a+b")


def test_digit_spaces_are_preserved_except_decimal_spacing() -> None:
    assert "1 0 0" in normalize_formula_for_latex_math("1 0 0")
    assert "1.25" in normalize_formula_for_latex_math("1 . 25")
    assert "x - y" in normalize_formula_for_latex_math("x - y")


def test_document_specific_ocr_patches_are_opt_in_and_keep_period() -> None:
    source = r"C 0 0 H^{*} ~\mathrm{eV}. \langlen"
    assert "C 0 0 H" in normalize_formula_for_latex_math(source)
    patched = normalize_formula_for_latex_math(source, ocr_formula_patches=ELECTROCATALYSIS_OCR_FORMULA_PATCHES)
    assert "COOH" in patched and r"\langle n" in patched
    assert r"\mathrm{eV}." in patched


def test_array_environment_is_preserved() -> None:
    value = r"\begin{array}{cc}a&b\\c&d\end{array}"
    assert normalize_formula_for_latex_math(value) == value


@pytest.mark.parametrize("source,expected", [(r"\left(x", r"\left(x \right."), (r"\right)x", r"\left. \right)x")])
def test_left_right_are_balanced(source: str, expected: str) -> None:
    assert balance_latex_left_right(source) == expected


def test_sized_braces_remain_escaped_and_unbalanced_macro_is_left_intact() -> None:
    from services.rendering.layout.inline_content.core.inline_math import normalize_sized_delimiters_for_mitex
    assert normalize_sized_delimiters_for_mitex(r"\left\{x\right\}") == r"\{x\}"
    from services.rendering.layout.inline_content.fallback.latex_normalizer import _unwrap_named_macros
    assert _unwrap_named_macros(r"\mbox{unclosed", {"mbox"}) == r"\mbox{unclosed"


def test_braced_text_math_is_not_shattered_and_true_text_is_demoted() -> None:
    nested = r"$\frac{\text{lift force}}{\text{drag force}}$"
    assert demote_text_heavy_inline_math(nested) == nested
    assert demote_text_heavy_inline_math(r"$\text{lift force} + \text{drag force}$") != r"$\text{lift force} + \text{drag force}$"


def test_double_slash_and_circled_glyph_repairs_have_guards() -> None:
    assert r"$\mu$" == sanitize_direct_typst_inline_math(r"$\\mu$")
    assert r"\\b" in sanitize_direct_typst_inline_math(r"$\begin{cases}a\\b\end{cases}$")
    assert replace_circled_commands(r"\textcircled{1}\circled{A}") == "①Ⓐ"
    assert replace_circled_commands(r"\textcircled{21}") == "(21)"
    assert replace_circled_commands(r"\circled{0}\textcircled{\times}\circled{\parallel}") == "⓪⊗∘"
    assert collapse_doubled_command_backslashes(r"\begin{pmatrix}a\\b\end{pmatrix}") == r"\begin{pmatrix}a\\b\end{pmatrix}"
    assert normalize_formula_for_latex_math(r"\begin{pmatrix}a\\b\end{pmatrix}") == r"\begin{pmatrix}a\\b\end{pmatrix}"
    assert sanitize_direct_typst_inline_math(r"$$\textcircled{3}$$") == "$$③$$"
    assert separate_double_scripts(r"F_1_*") == r"F_1{}_*"


def test_missing_math_closer_is_repaired_without_closing_currency() -> None:
    assert restore_truncated_inline_math("formula $x^2") == "formula $x^2$"
    assert restore_truncated_inline_math("formula $$x") == "formula $$x$$"
    assert restore_truncated_inline_math("formula $$x^2") == "formula $$x^2$$"
    assert restore_truncated_inline_math("price $10") == "price $10"
    assert restore_truncated_inline_math("The price is $10 million") == "The price is $10 million"


@pytest.mark.parametrize("source", [
    r"Re = rho * U / mu", r"CL = CD * AR", r"dx / dt = dy / dt", r"Ma = V / a_0",
    r"C_{max} = F_{tip}/q_{inf}", r"R_{hub} + T_{rotor}", r"\begin{aligned} a &= b \end{aligned}",
])
def test_formula_classifier_keeps_math_formulas(source: str) -> None:
    result = first_formula_cleanup_class({"block_type": "formula", "source_text": source})
    assert result and result.name == "math_formula" and result.protects_source


def test_formula_classifier_demotes_genuine_english_prose() -> None:
    for prose in ("This formula block actually contains an English sentence", "where pressure drops rapidly"):
        result = first_formula_cleanup_class({"block_type": "formula", "source_text": prose})
        assert result and result.name == "textual_formula" and not result.protects_source


def test_typst_block_rewrites_circled_glyphs_and_bracketed_at_without_touching_urls() -> None:
    from services.rendering.output.typst.block_renderer import sanitize_typst_markdown_for_compile
    value = sanitize_typst_markdown_for_compile("[@foo] [ @bar ] [@foo; @bar] [\\@escaped] name@example.com https://example.com/@foo \\textcircled{2}")
    assert r"[\@foo]" in value
    assert r"[ \@bar ]" in value and r"[\@foo; @bar]" in value
    assert r"[\@escaped]" in value
    assert "name@example.com" in value and "https://example.com/@foo" in value
    assert "②" in value


def test_typst_block_special_registered_and_circled_symbols_keep_semantics() -> None:
    from services.rendering.output.typst.block_renderer import sanitize_typst_markdown_for_compile
    assert sanitize_typst_markdown_for_compile(r"$^\circled{R}$") == "®"
    assert sanitize_typst_markdown_for_compile(r"\textcircled{\times}") == "⊗"


def test_cover_fill_is_clipped_to_original_ocr_bbox() -> None:
    from services.rendering.layout.model.models import RenderBlock
    from services.rendering.output.typst.block_renderer import _clipped_fill_rect_typst
    block = RenderBlock("b1", [0, 0, 100, 20], [0, 0, 100, 20], [0, 0, 150, 20], "", "", "plain", 10, 1)
    fill = _clipped_fill_rect_typst("fill", block, x_pt=0, y_pt=0, width_pt=150, height_pt=20, fill="white")
    assert "width: 100.000pt" in fill
    assert "width: 150.000pt" not in fill


def test_expanded_typst_layout_keeps_wide_text_box_and_clips_fill() -> None:
    from services.rendering.layout.model.models import RenderBlock
    from services.rendering.output.typst.block_renderer import build_typst_block
    block = RenderBlock(
        "b1", [0, 0, 150, 20], [0, 0, 100, 20], [0, 0, 150, 20],
        "translated", "", "markdown", 10, 1, use_cover_fill=True,
    )
    source = build_typst_block("p001-b001", block)
    assert "rect(width: 100.000pt" in source
    assert "block(width: 150pt" in source
