"""Separate orchestration options from provider request extensions."""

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
})


def translation_options_extra_body(options: object) -> dict | None:
    if not isinstance(options, dict):
        return None
    return {key: value for key, value in options.items() if key not in EXTRA_BODY_EXCLUDED_OPTION_KEYS}


