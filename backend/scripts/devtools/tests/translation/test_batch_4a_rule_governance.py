from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from devtools.architecture_checks.pipeline import main as pipeline_architecture_main
from services.translation.core import text_rules
from services.translation.llm.validation.english_residue import _has_long_english_residue_span
from services.translation.llm.validation.english_residue import _long_english_residue_spans
from services.translation.services.policy import reference_section
from services.translation.services.policy import soft_hints


def test_reference_and_cli_regexes_reexport_shared_singletons() -> None:
    assert reference_section.JOURNAL_RE is text_rules.JOURNAL_RE
    assert soft_hints.FLAG_TOKEN_RE is text_rules.FLAG_TOKEN_RE
    assert text_rules.JOURNAL_RE.search("J. Chem. no. 3")


def test_english_residue_boolean_matches_span_helper() -> None:
    examples = (
        "",
        "The sample has a 1H NMR spectrum with peaks at 1.2 2.4 3.6 4.8 5.0 6.2.",
        "The proposed method provides a clear and reliable framework for the analysis "
        "of complex systems under different experimental conditions.",
    )
    for text in examples:
        assert _has_long_english_residue_span(text) is bool(
            _long_english_residue_spans(text)
        )


def test_pipeline_architecture_gate_passes() -> None:
    assert pipeline_architecture_main() == 0
