from __future__ import annotations

import os


TOC_MODE_REFLOW = "reflow"
TOC_MODE_REPLACE = "replace"
TOC_MODE_ENV_VAR = "RETAIN_TOC_MODE"
TOC_MODES = frozenset({TOC_MODE_REFLOW, TOC_MODE_REPLACE})


def resolve_toc_mode(value: str | None = None) -> str:
    """Resolve the shared TOC mode; legacy reflow is the safe default."""
    raw = os.environ.get(TOC_MODE_ENV_VAR, "") if value is None else value
    mode = str(raw or "").strip().lower()
    return mode if mode in TOC_MODES else TOC_MODE_REFLOW


__all__ = [
    "TOC_MODE_ENV_VAR",
    "TOC_MODE_REFLOW",
    "TOC_MODE_REPLACE",
    "TOC_MODES",
    "resolve_toc_mode",
]
