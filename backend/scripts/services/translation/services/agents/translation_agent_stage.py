"""Lazy adapter for the pure-stdlib translation-agent package."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any


def _ensure_agent_importable() -> None:
    backend_root = Path(__file__).resolve().parents[5]
    package_root = backend_root / "translation-agent"
    value = str(package_root)
    if value not in sys.path:
        sys.path.insert(0, value)


def run_translation_agent_stage(**kwargs: Any):
    """Run the translation-agent engine after explicit workflow opt-in."""
    _ensure_agent_importable()
    from retainpdf_translation_agent_engine.agent_flow import translate_book_with_agent

    return translate_book_with_agent(**kwargs)


__all__ = ["run_translation_agent_stage"]