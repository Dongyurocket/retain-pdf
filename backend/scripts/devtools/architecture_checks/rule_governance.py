from __future__ import annotations

import ast

from devtools.architecture_checks.common import SCRIPTS_ROOT
from devtools.architecture_checks.common import parse_python_file


TEXT_RULES_PATH = (
    SCRIPTS_ROOT / "services" / "translation" / "core" / "text_rules.py"
)
REFERENCE_SECTION_PATH = (
    SCRIPTS_ROOT / "services" / "translation" / "services" / "policy" / "reference_section.py"
)
SOFT_HINTS_PATH = (
    SCRIPTS_ROOT / "services" / "translation" / "services" / "policy" / "soft_hints.py"
)
LATEX_NORMALIZER_PATH = (
    SCRIPTS_ROOT
    / "services"
    / "rendering"
    / "layout"
    / "inline_content"
    / "fallback"
    / "latex_normalizer.py"
)

REFERENCE_REGEX_NAMES = (
    "YEAR_RE",
    "DOI_RE",
    "JOURNAL_RE",
    "PAGE_RANGE_RE",
    "REF_INDEX_RE",
    "AUTHOR_START_RE",
)
CLI_REGEX_NAMES = (
    "FLAG_TOKEN_RE",
    "FILE_TOKEN_RE",
    "NUMBER_TOKEN_RE",
    "COMMAND_HEAD_RE",
    "ARG_TOKEN_RE",
)
DOCUMENT_SPECIFIC_PATCH_TABLE = "ELECTROCATALYSIS_OCR_FORMULA_PATCHES"
DOCUMENT_SPECIFIC_LITERALS = ("ASMALL", "ABIG", "C 0 0 H")


def _target_names(target: ast.expr) -> set[str]:
    if isinstance(target, ast.Name):
        return {target.id}
    if isinstance(target, (ast.Tuple, ast.List)):
        names: set[str] = set()
        for element in target.elts:
            names.update(_target_names(element))
        return names
    return set()


def _assignment_parts(node: ast.stmt) -> tuple[set[str], ast.expr] | None:
    if isinstance(node, ast.Assign):
        names: set[str] = set()
        for target in node.targets:
            names.update(_target_names(target))
        return names, node.value
    if isinstance(node, ast.AnnAssign):
        return _target_names(node.target), node.value
    return None


def _is_re_compile(node: ast.expr) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "compile"
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "re"
    )


def _compiled_assignment_names(tree: ast.AST) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.stmt):
            continue
        assignment = _assignment_parts(node)
        if assignment is None:
            continue
        assigned_names, value = assignment
        if _is_re_compile(value):
            names.update(assigned_names)
    return names


def _patch_table_literal_nodes(tree: ast.AST) -> set[int]:
    allowed: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.stmt):
            continue
        assignment = _assignment_parts(node)
        if assignment is None:
            continue
        assigned_names, value = assignment
        if DOCUMENT_SPECIFIC_PATCH_TABLE in assigned_names:
            allowed.update(id(child) for child in ast.walk(value))
    return allowed


def check_rule_governance(errors: list[str]) -> None:
    text_rules = parse_python_file(TEXT_RULES_PATH)
    for name in (*REFERENCE_REGEX_NAMES, *CLI_REGEX_NAMES):
        if name not in _compiled_assignment_names(text_rules):
            errors.append(f"text_rules.py must define {name} with re.compile(...)")

    for path, names in (
        (REFERENCE_SECTION_PATH, REFERENCE_REGEX_NAMES),
        (SOFT_HINTS_PATH, CLI_REGEX_NAMES),
    ):
        tree = parse_python_file(path)
        duplicated = sorted(_compiled_assignment_names(tree).intersection(names))
        for name in duplicated:
            errors.append(
                f"{path.name} must import shared {name} instead of recompiling it"
            )

    latex_tree = parse_python_file(LATEX_NORMALIZER_PATH)
    allowed_literals = _patch_table_literal_nodes(latex_tree)
    for node in ast.walk(latex_tree):
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in allowed_literals
        ):
            for literal in DOCUMENT_SPECIFIC_LITERALS:
                if literal in node.value:
                    errors.append(
                        f"latex_normalizer.py:{node.lineno} contains document-specific "
                        f"literal {literal!r} outside {DOCUMENT_SPECIFIC_PATCH_TABLE}"
                    )


__all__ = ["check_rule_governance"]
