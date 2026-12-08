from __future__ import annotations

import time
import sys
from pathlib import Path

REPO_SCRIPTS_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_SCRIPTS_ROOT))

from services.translation.core.payload.formula_protection import protect_inline_formulas
from services.translation.core.payload.formula_protection import _has_formula_signal
from services.translation.core.payload.formula_protection import restore_protected_tokens
from services.translation.core.text_rules import looks_like_code_literal_text_value
from services.translation.core.text_rules import looks_like_reference_entry_text
from services.translation.llm.shared.response_parsing import extract_json_text
from services.translation.llm.validation.english_residue import looks_like_english_prose
from services.translation.services.policy.payload_rules.legacy_policy_checks import REFERENCE_ENTRY_RE
from services.translation.services.policy.reference_section import looks_like_reference_heading
from services.translation.services.policy.reference_section import resolve_reference_cutoff
from services.translation.services.policy.soft_hints import _looks_like_command_line
from services.translation.core.text_rules import JOURNAL_RE
from services.translation.services.postprocess.garbled_reconstruction import _formula_is_garbled
from services.translation.services.postprocess.garbled_reconstruction import _looks_like_duplicate_glued_text
from services.translation.services.policy.payload_rules.legacy_policy_checks import prose_cue_match


def test_json_smart_punctuation_is_preserved_and_malformed_outer_punctuation_repaired() -> None:
    valid = '{"translated_text":"称为“倾转旋翼”：见图1"}'
    assert extract_json_text(valid) == valid
    malformed = '{“translated_text”： “称为“倾转旋翼”：见图1”}'
    assert extract_json_text(malformed) == '{"translated_text": "称为“倾转旋翼”：见图1"}'
    assert extract_json_text('"translations": [{"item_id":"x","translated_text":"译文"}]') == '{"translations": [{"item_id":"x","translated_text":"译文"}]}'
    ascii_shell = '{"translated_text"： "称为“倾转旋翼”：见图1"}'
    ascii_parsed = __import__("json").loads(extract_json_text(ascii_shell))
    assert ascii_parsed["translated_text"] == "称为“倾转旋翼”：见图1"
    several_keys = '{“a”：“值1”, “b”：“值2”}'
    assert extract_json_text(several_keys) == '{"a":"值1", "b":"值2"}'
    latex = r'{"translated_text": "速度 $\alpha$ 称为“倾转”：见图"}'
    parsed = __import__("json").loads(extract_json_text(latex))
    assert parsed["translated_text"] == '速度 $\\alpha$ 称为“倾转”：见图'


def test_english_residue_urls_do_not_bypass_prose_detection() -> None:
    assert not looks_like_english_prose("https://github.com/foo/bar")
    assert not looks_like_english_prose("作者地址 author@univ.edu")
    assert looks_like_english_prose("This untranslated paragraph explains the method and reports the result at https://github.com/foo/bar")
    assert looks_like_english_prose("This untranslated paragraph gives the authors method and results contact author@univ.edu")
    many_urls = "请参考 " + " ".join(f"https://example{i}.com" for i in range(10))
    assert not looks_like_english_prose(many_urls)
    boundary_prose = "The model.The result is repeated through the procedure, which improves the measured accuracy in our experiment."
    assert looks_like_english_prose(boundary_prose)


def test_reference_heading_detection_handles_chinese_and_heading_roles() -> None:
    assert looks_like_reference_heading("References")
    assert looks_like_reference_heading("参考文献：")
    assert looks_like_reference_heading("（2）参考文献")
    assert not looks_like_reference_heading("The references are discussed in this paragraph")
    assert not looks_like_reference_heading("本文讨论参考文献相关工作")
    document = {
        "schema": "normalized_document_v1",
        "markers": {},
        "pages": [{"blocks": [
            {"type": "text", "sub_type": "heading", "text": "参考文献：", "lines": [{"spans": [{"text": "参考文献："}]}]},
        ]}],
    }
    assert resolve_reference_cutoff(document) == (0, 0)


def test_reference_entry_and_journal_heuristics_reject_ordinary_prose() -> None:
    assert looks_like_reference_entry_text("[12] Smith, J. 2024. Journal of Testing, 12, 10–20")
    assert not looks_like_reference_entry_text("In 2024, 10-20 m/s inflow velocity was measured in the tunnel")
    assert not looks_like_reference_entry_text("In 2023, no change was observed during testing")
    assert JOURNAL_RE.search("Smith, J., 2024, no. 12")
    assert looks_like_reference_entry_text("Smith, J., 2024, vol. 3, no. 12")
    assert not JOURNAL_RE.search("In 2023, no change was observed")
    assert not JOURNAL_RE.search("In 2024, chemical process voltage changed")
    assert not looks_like_reference_entry_text("In 2024, chemical process voltage changed")
    assert REFERENCE_ENTRY_RE.match("Smith, J. A. Journal of Tests")
    assert not REFERENCE_ENTRY_RE.match("However, Mach number effects dominate the response")
    assert prose_cue_match("vertices bump order governed") is None


def test_code_and_command_heuristics_preserve_prose_but_catch_literals() -> None:
    assert not looks_like_code_literal_text_value("The measured pressure, temperature; and velocity: all increased.")
    assert looks_like_code_literal_text_value("MAX_ITERATIONS = 100; OUTPUT_PATH = result_file.csv; DEBUG_MODE = 0")
    assert not _looks_like_command_line("where x = 5")
    assert _looks_like_command_line("python run_analysis.py --input data.csv --quiet")
    assert _looks_like_command_line("ln -s a b")


def test_formula_protection_handles_currency_greek_and_long_underscore_prose() -> None:
    text = r"Prices are $10 and $20, the cost is $5.00 and USD $120 million, while $1/r^2$, $x = 1$ and $2\pi$ are formulas."
    protected, formula_map = protect_inline_formulas(text)
    formula_texts = [entry["formula_text"] for entry in formula_map]
    assert any("1/r^2" in value for value in formula_texts)
    assert any("x = 1" in value for value in formula_texts)
    assert any(r"2\pi" in value for value in formula_texts)
    assert "$10" in protected and "$20" in protected and "$5.00" in protected and "$120 million" in protected
    for inline_formula in ("$x + y$", "$a - b$", "$1/2$", "$a < b$"):
        inline_protected, inline_map = protect_inline_formulas(f"Expression {inline_formula} remains mathematical.")
        assert inline_map and "<f" in inline_protected
        restored = restore_protected_tokens(inline_protected, inline_map)
        assert inline_formula in restored
    after_currency, after_currency_map = protect_inline_formulas("The price is $10, while $1/r^2$ is a formula.")
    assert after_currency_map and "$10" in after_currency
    assert "$1/r^2$" in restore_protected_tokens(after_currency, after_currency_map)
    odd_slashes, odd_slashes_map = protect_inline_formulas(r"literal \$x=1$")
    assert r"\$" in odd_slashes and all(entry["formula_text"] != "$x=1$" for entry in odd_slashes_map)
    even_slashes, even_slashes_map = protect_inline_formulas(r"literal \\$x=1$")
    assert even_slashes_map and r"\\$x=1$" in restore_protected_tokens(even_slashes, even_slashes_map)
    assert all(_has_formula_signal(symbol) for symbol in "ρ θ λ ω σ π δ ε τ ψ Δ Σ Ω ∇ ∑ ∫ ≤ ≥ ≠ ≈".split())
    greek_pair, greek_pair_map = protect_inline_formulas(r"\gamma, \delta")
    assert greek_pair == r"\gamma, \delta" and greek_pair_map == []
    escaped, escaped_map = protect_inline_formulas(r"A literal \$x\$ marker")
    assert escaped == r"A literal \$x\$ marker" and escaped_map == []
    long_text = "The underscore_named_variable " * 10000
    started = time.perf_counter()
    long_protected, long_map = protect_inline_formulas(long_text)
    assert time.perf_counter() - started < 2.0
    assert long_protected == long_text and long_map == []
    for plain in ("high-speed", "lift/drag"):
        plain_protected, plain_map = protect_inline_formulas(plain)
        assert plain_protected == plain and plain_map == []
    long_formula = r"a_1 + a_2 + a_3 + a_4 + a_5 + a_6 + a_7 + a_8 + a_9 + a_{10} = \sum_{i=1}^{10} b_i"
    long_formula_protected, long_formula_map = protect_inline_formulas(long_formula)
    assert long_formula_map and long_formula_map[0]["formula_text"] == long_formula and long_formula_protected != long_formula


def test_garbled_detection_accepts_identifiers_and_normal_matrix_formula() -> None:
    for identifier in ("VTail", "KMeans", "PValue", "TTest", "XPlane", "ZScore", "FTest", "BTree", "YAxis", "QMatrix", "NBody"):
        assert not _looks_like_duplicate_glued_text(identifier)
    assert _looks_like_duplicate_glued_text("TThis")
    assert _looks_like_duplicate_glued_text("THE THE")
    assert _looks_like_duplicate_glued_text("KMeans clustering THE THE output")
    assert not _formula_is_garbled(r"\begin{matrix} \bf x & \bf y \end{matrix}")
    assert _formula_is_garbled(r"\alpha \beta \gamma \delta \epsilon \theta \lambda \mu")
