from __future__ import annotations

import re


REGISTERED_MARK_FORMULAS = frozenset(
    {"^®", "^{®}", r"^\circled{R}", r"^\textcircled{R}"}
)
MATHSCR_COMMAND_RE = re.compile(r"\\mathscr\b")


def is_registered_mark_formula(expr: str) -> bool:
    return expr in REGISTERED_MARK_FORMULAS
