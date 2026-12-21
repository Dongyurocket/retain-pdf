"""Separate orchestration options from provider request extensions."""

from __future__ import annotations

from contextvars import ContextVar
import os


EXTRA_BODY_EXCLUDED_OPTION_KEYS = frozenset({
    "tables",
    "toc",
    "toc_context",
    "engine",
    "repair_profile",
    "agent_structure",
    "read_first",
    "review",
    "split_review",
    "bypass_cache",
    "allow_partial_export",
})

REPAIR_PROFILE_ENV = "RETAIN_TRANSLATION_REPAIR_PROFILE"
ACTIVE_REPAIR_PROFILE: ContextVar[str | None] = ContextVar("retain_translation_repair_profile", default=None)


def get_active_repair_profile() -> str:
    value = ACTIVE_REPAIR_PROFILE.get()
    if value is None:
        value = str(os.environ.get(REPAIR_PROFILE_ENV, "") or "").strip().lower()
    if value in {"quality", "strict", "full"}:
        return "quality"
    return "fast"


def translation_options_extra_body(options: object) -> dict | None:
    if not isinstance(options, dict):
        return None
    return {key: value for key, value in options.items() if key not in EXTRA_BODY_EXCLUDED_OPTION_KEYS}


