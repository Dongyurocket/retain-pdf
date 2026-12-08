from __future__ import annotations

import os


SYMBOL_REPLACE_ENV_VAR = "RETAIN_SYMBOL_REPLACE"


def resolve_symbol_replace_enabled(value: str | None = None) -> bool:
    """Symbol-table in-place replacement is independent of RETAIN_TOC_MODE."""
    raw = os.environ.get(SYMBOL_REPLACE_ENV_VAR, "") if value is None else value
    return str(raw or "").strip().lower() not in {"0", "false", "no", "off"}


__all__ = ["SYMBOL_REPLACE_ENV_VAR", "resolve_symbol_replace_enabled"]
