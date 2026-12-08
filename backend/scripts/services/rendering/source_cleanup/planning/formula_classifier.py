from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable

from services.rendering.source_cleanup.policy.adapter import has_formula_region


FormulaPredicate = Callable[[dict], bool]

LATIN_WORD_RE = re.compile(r"[A-Za-z]{3,}")
TEX_COMMAND_RE = re.compile(r"\\[A-Za-z]+")
ENVIRONMENT_RE = re.compile(r"\\(?:begin|end)\s*\{[^{}]*\}")
SCRIPT_RE = re.compile(r"[_^]\s*\{[^{}]*\}")
ENGLISH_PHRASE_RE = re.compile(r"(?<![A-Za-z])(?P<phrase>[A-Za-z]{3,}(?:[ \t]+|,\s+)[A-Za-z]{3,})(?![A-Za-z])")
MATH_OPERATORS = frozenset("max min inf sup exp log ln sin cos tan csc sec cot sinh cosh tanh arcsin arccos arctan det lim limsup liminf arg argmin argmax dim ker deg gcd mod sgn diag rank span std var cov rms avg eff const".split())


@dataclass(frozen=True)
class FormulaCleanupClass:
    name: str
    protects_source: bool
    strips_source_text: bool
    matches: FormulaPredicate


FORMULA_CLEANUP_CLASSES: tuple[FormulaCleanupClass, ...] = (
    FormulaCleanupClass(
        name="textual_formula",
        protects_source=False,
        strips_source_text=True,
        matches=lambda item: has_formula_region(item) and formula_text_has_latin_words(item),
    ),
    FormulaCleanupClass(
        name="math_formula",
        protects_source=True,
        strips_source_text=False,
        matches=has_formula_region,
    ),
)


def first_formula_cleanup_class(item: dict) -> FormulaCleanupClass | None:
    return next((formula_class for formula_class in FORMULA_CLEANUP_CLASSES if formula_class.matches(item)), None)


def formula_text_has_latin_words(item: dict) -> bool:
    text = formula_source_text(item)
    if not text:
        return False
    normalized = SCRIPT_RE.sub(" ", ENVIRONMENT_RE.sub(" ", text))
    normalized = TEX_COMMAND_RE.sub(" ", normalized)
    for match in ENGLISH_PHRASE_RE.finditer(normalized):
        words = re.findall(r"[A-Za-z]+", match.group("phrase"))
        if len(words) >= 2 and all(any(char.islower() for char in word) and word.lower() not in MATH_OPERATORS for word in words):
            return True
    return False


def formula_source_text(item: dict) -> str:
    return str(
        item.get("source_text")
        or item.get("protected_source_text")
        or item.get("translation_unit_protected_source_text")
        or ""
    )
