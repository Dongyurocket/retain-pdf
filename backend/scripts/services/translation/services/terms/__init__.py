from services.translation.core.terms.abbreviations import AbbreviationEntry
from services.translation.core.terms.abbreviations import extract_abbreviation_entries_from_texts
from services.translation.core.terms.abbreviations import extract_abbreviations
from services.translation.core.terms.glossary import GlossaryEntry
from services.translation.core.terms.glossary import GlossaryPatternIssue
from services.translation.core.terms.glossary import glossary_hard_entries
from services.translation.core.terms.glossary import matched_glossary_entries
from services.translation.core.terms.glossary import normalize_glossary_entries
from services.translation.core.terms.glossary import parse_glossary_json
from services.translation.core.terms.glossary import validate_glossary_entries
from services.translation.core.terms.glossary import validate_term_pattern
from services.translation.core.terms.injection import build_terms_guidance
from .preserve import auto_preserve_glossary_entries_from_texts
from .preserve import merge_auto_preserve_glossary_entries
from .symbol_table import symbol_terms_from_translations
from .usage import summarize_glossary_usage

__all__ = [
    "AbbreviationEntry",
    "GlossaryEntry",
    "GlossaryPatternIssue",
    "auto_preserve_glossary_entries_from_texts",
    "build_terms_guidance",
    "extract_abbreviation_entries_from_texts",
    "extract_abbreviations",
    "glossary_hard_entries",
    "matched_glossary_entries",
    "merge_auto_preserve_glossary_entries",
    "normalize_glossary_entries",
    "parse_glossary_json",
    "summarize_glossary_usage",
    "symbol_terms_from_translations",
    "validate_glossary_entries",
    "validate_term_pattern",
]
