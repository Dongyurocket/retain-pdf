"""Bridge continuation members across standalone display-formula blocks."""

from __future__ import annotations

import re

from services.translation.core.item_reader import item_block_kind
from services.translation.core.item_reader import item_source_text

DISPLAY_FORMULA_RE = re.compile(r"(?<!\\)\$\$[\s\S]+?(?<!\\)\$\$")


def display_formula_text(item: dict) -> str:
    if item_block_kind(item) != "formula" and str(item.get("block_type") or "").lower() != "formula":
        return ""
    text = item_source_text(item).strip()
    body = text.strip("$").strip()
    return f"$$ {body} $$" if body else ""


def formulas_between(payload: list[dict], members: list[dict]) -> list[str]:
    """Return formulas between consecutive group members in payload order."""
    position = {id(item): index for index, item in enumerate(payload)}
    result = [""]
    for previous, current in zip(members, members[1:]):
        start = position.get(id(previous))
        end = position.get(id(current))
        if start is None or end is None or end <= start:
            result.append("")
            continue
        formulas = [
            formula
            for formula in (display_formula_text(item) for item in payload[start + 1 : end])
            if formula
        ]
        result.append("\n".join(formulas))
    return result


__all__ = ["DISPLAY_FORMULA_RE", "display_formula_text", "formulas_between"]
