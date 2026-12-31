import sys
from pathlib import Path

import pytest

REPO_SCRIPTS_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_SCRIPTS_ROOT))

from services.pipeline_shared.direct_typst_math import has_balanced_unescaped_dollars
from services.pipeline_shared.direct_typst_math import normalize_direct_typst_translation
from services.translation.llm.result_canonicalizer import canonicalize_batch_result


NORMALIZE_CASES = [
    {
        "name": "tight_citation_superscript",
        "source": "此前研究已有报道$^{[12,13]}$显示活性提升。",
        "expected": "此前研究已有报道 $^{[12,13]}$ 显示活性提升。",
    },
    {
        "name": "adjacent_inline_math_split",
        "source": "$a$$b$",
        "expected": "$a$ $b$",
    },
    {
        "name": "tight_prefix_and_suffix",
        "source": "速率常数$k = A e^{-E_a/RT}$随温度上升。",
        "expected": "速率常数 $k = A e^{-E_a/RT}$ 随温度上升。",
    },
    {
        "name": "double_backslash_command_collapse",
        "source": r"浓度为 $10 \\mu mol$ 时反应完成。",
        "expected": r"浓度为 $10 \mu mol$ 时反应完成。",
    },
    {
        "name": "left_bracket_no_extra_space",
        "source": "（$x$）",
        "expected": "（$x$）",
    },
    {
        "name": "right_punctuation_no_extra_space",
        "source": "结果为 $x$。",
        "expected": "结果为 $x$。",
    },
    {
        "name": "already_normalized_untouched",
        "source": "能量 $E = m c^2$ 保持守恒。",
        "expected": "能量 $E = m c^2$ 保持守恒。",
    },
    {
        "name": "newline_inside_inline_math_collapsed",
        "source": "$k =\nA$ 成立。",
        "expected": "$k = A$ 成立。",
    },
    {
        "name": "display_math_newline_preserved",
        "source": "$$a =\nb$$ 成立。",
        "expected": "$$a =\nb$$ 成立。",
    },
    {
        "name": "escaped_dollar_is_literal",
        "source": r"价格为 \$3.50 且 $x$成立。",
        "expected": r"价格为 \$3.50 且 $x$ 成立。",
    },
    {
        "name": "no_math_passthrough",
        "source": "纯正文，没有公式。",
        "expected": "纯正文，没有公式。",
    },
    {
        # 字面 $ 变量(如 Q-Chem 的 $rem 输入段)会被扫描器误判成公式跨度,
        # ASCII 相邻时必须原样保留,守护 test_direct_typst_protocol_shell 的契约。
        "name": "literal_dollar_variables_untouched",
        "source": "要启用该计算，请在 $rem 部分设置 INCDFT = 2，并使用 $active_orbitals 输入段。",
        "expected": "要启用该计算，请在 $rem 部分设置 INCDFT = 2，并使用 $active_orbitals 输入段。",
    },
]


@pytest.mark.parametrize("case", NORMALIZE_CASES, ids=lambda case: case["name"])
def test_normalize_direct_typst_translation_cases(case) -> None:
    assert normalize_direct_typst_translation(case["source"]) == case["expected"]


@pytest.mark.parametrize("case", NORMALIZE_CASES, ids=lambda case: case["name"])
def test_normalize_direct_typst_translation_is_idempotent(case) -> None:
    once = normalize_direct_typst_translation(case["source"])
    assert normalize_direct_typst_translation(once) == once


def test_unbalanced_dollars_returned_unchanged_for_repair_path() -> None:
    broken = "速率常数$k = A e^{-E_a/RT随温度上升。"
    assert not has_balanced_unescaped_dollars(broken)
    assert normalize_direct_typst_translation(broken) == broken


def test_canonicalize_batch_result_normalizes_direct_typst_items() -> None:
    item = {
        "item_id": "p001-b001",
        "protected_source_text": "Previous reports$^{[12,13]}$ showed improvement.",
        "math_mode": "direct_typst",
        "metadata": {"structure_role": "body"},
    }
    result = canonicalize_batch_result(
        [item],
        {"p001-b001": {"decision": "translate", "translated_text": "此前报道$^{[12,13]}$显示改善。"}},
    )
    assert result["p001-b001"]["translated_text"] == "此前报道 $^{[12,13]}$ 显示改善。"


def test_canonicalize_batch_result_leaves_placeholder_mode_untouched() -> None:
    item = {
        "item_id": "p001-b002",
        "protected_source_text": "Rate constant[[FORMULA_1]]increases.",
        "math_mode": "placeholder",
        "metadata": {"structure_role": "body"},
    }
    result = canonicalize_batch_result(
        [item],
        {"p001-b002": {"decision": "translate", "translated_text": "速率常数$k$随温度上升。"}},
    )
    assert result["p001-b002"]["translated_text"] == "速率常数$k$随温度上升。"


@pytest.mark.parametrize(
    "source",
    [
        r"$$\begin{matrix}a&b\\c&d\end{matrix}$$",
        r"$$\begin{pmatrix}a&b\\c&d\end{pmatrix}$$",
        r"$$\begin{cases}x & x>0 \\ y & x \le 0\end{cases}$$",
        r"$$\begin{aligned}a &= b \\ c &= d\end{aligned}$$",
        r"$$\begin{array}{cc}a & b \\ c & d\end{array}$$",
        r"$$\begin{gather}a = b \\ c = d\end{gather}$$",
        r"$$\begin{eqnarray}a &=& b \\ c &=& d\end{eqnarray}$$",
    ],
)
def test_normalize_direct_typst_preserves_matrix_and_multiline_env_row_separators(source: str) -> None:
    once = normalize_direct_typst_translation(source)
    twice = normalize_direct_typst_translation(once)
    assert once == source
    assert twice == once


def test_normalize_direct_typst_fixes_stray_double_backslash_outside_matrix_only() -> None:
    source = r"$$\\alpha + \begin{matrix}a&b\\c&d\end{matrix} + \\beta$$"
    expected = r"$$\alpha + \begin{matrix}a&b\\c&d\end{matrix} + \beta$$"
    once = normalize_direct_typst_translation(source)
    assert once == expected
    assert normalize_direct_typst_translation(once) == once


def test_currency_vs_math_boundary_and_balance_unified_with_text_tokens() -> None:
    from services.pipeline_shared.direct_typst_math import escape_currency
    from services.rendering.layout.text_tokens import TextTokenKind
    from services.rendering.layout.text_tokens import iter_text_tokens

    # 1. `$1 - x$` is valid inline math in both balance checker and rendering tokenizer.
    assert escape_currency("$1 - x$") == "$1 - x$"
    assert has_balanced_unescaped_dollars("$1 - x$") is True
    assert [t.value for t in iter_text_tokens("$1 - x$") if t.kind == TextTokenKind.INLINE_MATH] == ["$1 - x$"]

    # 2. Unbalanced `$$x` fails balance check and yields no math tokens.
    assert has_balanced_unescaped_dollars("$$x") is False
    assert normalize_direct_typst_translation("$$x") == "$$x"
    assert [t for t in iter_text_tokens("$$x") if t.kind in {TextTokenKind.DISPLAY_MATH, TextTokenKind.INLINE_MATH}] == []

    # 3. `Cost $5\nMass $x$` keeps prose newline and treats `$5` as currency, `$x$` as inline math.
    multiline = "Cost $5\nMass $x$"
    assert has_balanced_unescaped_dollars(multiline) is True
    assert normalize_direct_typst_translation(multiline) == multiline
    assert [t.value for t in iter_text_tokens(multiline) if t.kind == TextTokenKind.INLINE_MATH] == ["$x$"]

    # 4. `$50 - $30` and `$5 and $7` are currency, not math spans.
    for currency_text in ("The range is $50 - $30.", "Items cost $5 and $7."):
        assert has_balanced_unescaped_dollars(currency_text) is True
        assert [t for t in iter_text_tokens(currency_text) if t.kind == TextTokenKind.INLINE_MATH] == []


def test_formula_protection_segment_offsets_align_after_space_insertion() -> None:
    from services.translation.core.payload.formula_protection import protect_inline_formulas_in_segments
    from services.translation.core.payload.formula_protection import restore_protected_tokens

    # 1 space insertion before inline formula (`see [1]and then` -> `see [1] and then`)
    segments = [
        {"type": "text", "content": "see [1]and then"},
        {"type": "inline_equation", "content": "$x_{12}$"},
    ]
    protected, formula_map, protected_map = protect_inline_formulas_in_segments(segments)
    assert len(formula_map) == 1
    assert protected_map[0]["original_text"] == "$x_{12}$"
    assert protected_map[0]["source_offset"] == len("see [1] and then ")
    assert restore_protected_tokens(protected, protected_map) == "see [1] and then $x_{12}$"

    # 2 space insertions + two consecutive formulas
    segments_multi = [
        {"type": "text", "content": "see [1]and [2]then"},
        {"type": "inline_equation", "content": "$x_{12}$"},
        {"type": "inline_equation", "content": "$y_{34}$"},
    ]
    protected2, formula_map2, protected_map2 = protect_inline_formulas_in_segments(segments_multi)
    assert [entry["original_text"] for entry in protected_map2] == ["$x_{12}$", "$y_{34}$"]
    assert restore_protected_tokens(protected2, protected_map2) == "see [1] and [2] then $x_{12}$ $y_{34}$"
    assert len(formula_map2) == 2
