from __future__ import annotations

from services.translation.core.payload.parts.diagnostics import record_translation_diagnostics

from .models import FinalStatus


ALLOWED_UNTRANSLATED_ROUTE_NAMES = {
    "fast_path_keep_origin",
}
ALLOWED_UNTRANSLATED_REASONS = {
    "code",
    "keep_origin",
    "no_trans",
    "short_non_body_label",
    "skip_interline_equation",
    "skip_display_formula",
    "skip_model_keep_origin",
}
KEEP_ORIGIN_POLICY_LABELS = {
    "code",
    "keep_origin",
    "no_trans",
    "skip_model_keep_origin",
}
BLOCKING_PARTIAL_DEGRADATION_REASONS = frozenset(
    {
        "partial_chunk_origin_fallback",
        "direct_typst_long_text_split_partial",
    }
)
# Only applied when the caller explicitly opted into partial export. The strict
# gate never renders this marker and keeps treating the same items as blocking.
PARTIAL_EXPORT_MARKER = "〔未翻译〕"


def translation_artifact_text(item: dict) -> str:
    return str(
        item.get("translated_text")
        or item.get("protected_translated_text")
        or item.get("translation_unit_translated_text")
        or item.get("translation_unit_protected_translated_text")
        or ""
    ).strip()


def has_translation_artifact(item: dict) -> bool:
    return bool(translation_artifact_text(item))


def has_unresolved_dead_letter(item: dict, diagnostics: dict | None = None) -> bool:
    effective = _effective_diagnostics(item, diagnostics)
    if effective.get("unresolved_dead_letter") is True:
        return True
    if effective.get("dead_letter") is True and effective.get("unresolved_dead_letter") is not False:
        return True
    return False


def has_retained_failed_origin_chunks(item: dict, diagnostics: dict | None = None) -> bool:
    effective = _effective_diagnostics(item, diagnostics)
    if effective.get("retained_failed_origin_chunks") is True:
        return True
    if effective.get("retained_failed_origin_chunks") is False:
        return False
    try:
        if int(effective.get("degraded_chunk_count") or 0) > 0:
            return True
    except (TypeError, ValueError):
        pass
    degradation_reason = str(
        effective.get("degradation_reason", "")
        or item.get("degradation_reason", "")
        or ""
    ).strip()
    return degradation_reason in BLOCKING_PARTIAL_DEGRADATION_REASONS


def has_repaired_translation_artifact(item: dict, diagnostics: dict | None = None) -> bool:
    if item.get("partial_export_marker") is True:
        return False
    effective = _effective_diagnostics(item, diagnostics)
    if effective.get("partial_export_kept_origin") is True:
        return False
    if has_unresolved_dead_letter(item, effective) or has_retained_failed_origin_chunks(item, effective):
        return False
    if not has_translation_artifact(item):
        return False
    if effective.get("garbled_reconstructed") is True:
        return True
    if str(item.get("classification_label", "") or "").strip() == "llm_reconstructed_garbled":
        return True
    if effective.get("agent_repaired") is True:
        return True
    return False


def _effective_diagnostics(item: dict, diagnostics: dict | None = None) -> dict:
    merged = dict(item.get("translation_diagnostics") or {})
    if diagnostics:
        merged.update(diagnostics)
    return merged


def is_allowed_untranslated(item: dict, diagnostics: dict | None = None, route_path: list | None = None) -> bool:
    effective_diagnostics = _effective_diagnostics(item, diagnostics)
    if has_unresolved_dead_letter(item, effective_diagnostics):
        return False
    if has_retained_failed_origin_chunks(item, effective_diagnostics):
        return False
    if _policy_state_allows_keep_origin(item):
        return True
    if str(item.get("block_kind", "") or "").strip().lower() == "formula":
        return True
    route_names = {
        str(route or "").strip()
        for route in (route_path if route_path is not None else effective_diagnostics.get("route_path") or [])
    }
    if route_names & ALLOWED_UNTRANSLATED_ROUTE_NAMES:
        return True
    reasons = {
        str(item.get("skip_reason", "") or "").strip(),
        str(item.get("classification_label", "") or "").strip(),
        str(effective_diagnostics.get("degradation_reason", "") or "").strip(),
        str(effective_diagnostics.get("fallback_to", "") or "").strip(),
    }
    return bool(reasons & ALLOWED_UNTRANSLATED_REASONS)


def item_final_status(item: dict, diagnostics: dict | None = None) -> str:
    diagnostics = diagnostics or {}
    return str(diagnostics.get("final_status", "") or item.get("final_status", "") or "").strip()


def is_blocking_untranslated(item: dict, diagnostics: dict | None = None, route_path: list | None = None) -> bool:
    effective_diagnostics = _effective_diagnostics(item, diagnostics)
    if has_unresolved_dead_letter(item, effective_diagnostics):
        return True
    if has_retained_failed_origin_chunks(item, effective_diagnostics):
        return not is_allowed_untranslated(item, effective_diagnostics, route_path)
    if has_repaired_translation_artifact(item, effective_diagnostics):
        return False
    final_status = item_final_status(item, effective_diagnostics)
    if final_status in {FinalStatus.KEPT_ORIGIN.value, FinalStatus.FAILED.value}:
        return not is_allowed_untranslated(item, effective_diagnostics, route_path)
    if final_status == FinalStatus.PARTIALLY_TRANSLATED.value:
        return False
    if final_status == FinalStatus.TRANSLATED.value and (
        not has_translation_artifact(item) or item.get("partial_export_marker") is True
    ):
        return not is_allowed_untranslated(item, effective_diagnostics, route_path)
    return False


def blocking_untranslated_items(translated_pages_map: dict[int, list[dict]]) -> list[dict[str, object]]:
    blocked: list[dict[str, object]] = []
    for page_idx, items in sorted(translated_pages_map.items()):
        for item in items:
            diagnostics = dict(item.get("translation_diagnostics") or {})
            if (
                str(item.get("final_status", "") or "").strip() == FinalStatus.TRANSLATED.value
                and has_translation_artifact(item)
                and item.get("partial_export_marker") is not True
                and not has_unresolved_dead_letter(item, diagnostics)
                and not has_retained_failed_origin_chunks(item, diagnostics)
            ):
                diagnostics["final_status"] = FinalStatus.TRANSLATED.value
            if not is_blocking_untranslated(item, diagnostics):
                continue
            reason = str(
                diagnostics.get("degradation_reason", "")
                or diagnostics.get("fallback_to", "")
                or (
                    "final_untranslated_recovery_failed"
                    if has_unresolved_dead_letter(item, diagnostics)
                    else "partial_chunk_origin_fallback"
                    if has_retained_failed_origin_chunks(item, diagnostics)
                    else "untranslated"
                )
            )
            blocked.append(
                {
                    "item_id": str(item.get("item_id", "") or ""),
                    "page_idx": int(item.get("page_idx", page_idx) or page_idx),
                    "final_status": item_final_status(item, diagnostics),
                    "reason": reason,
                }
            )
    return blocked


def blocking_untranslated_preview(
    blocked_items: list[dict[str, object]],
    *,
    limit: int = 8,
) -> str:
    """Render `page:item:reason` locators for gate logs and failure payloads."""

    parts: list[str] = []
    for entry in blocked_items[: max(0, int(limit))]:
        try:
            page_label = f"p{int(entry.get('page_idx', 0) or 0) + 1}"
        except (TypeError, ValueError):
            page_label = "p?"
        parts.append(f"{page_label}:{entry.get('item_id', '')}:{entry.get('reason', '')}")
    preview = ", ".join(parts)
    remaining = len(blocked_items) - len(parts)
    if remaining > 0:
        preview = f"{preview} (+{remaining} more)" if preview else f"(+{remaining} more)"
    return preview


def _partial_export_source_text(item: dict) -> str:
    return str(
        item.get("translation_unit_protected_source_text")
        or item.get("protected_source_text")
        or item.get("source_text")
        or item.get("translation_unit_source_text")
        or ""
    ).strip()


def _partial_export_text(item: dict) -> str:
    base = _partial_export_source_text(item)
    if not base:
        return PARTIAL_EXPORT_MARKER
    if PARTIAL_EXPORT_MARKER in base:
        return base
    return f"{base} {PARTIAL_EXPORT_MARKER}"


def mark_partial_export_items(
    translated_pages_map: dict[int, list[dict]],
    blocked_items: list[dict[str, object]] | None = None,
) -> list[dict[str, object]]:
    """Keep untranslated source text renderable and append a visible marker.

    This is only called after the caller explicitly enabled partial export. The
    item keeps its real ``final_status`` so diagnostics remain truthful; the
    render-facing text fields carry the original protected source plus
    :data:`PARTIAL_EXPORT_MARKER`.
    """

    blocked = (
        list(blocked_items)
        if blocked_items is not None
        else blocking_untranslated_items(translated_pages_map)
    )
    if not blocked:
        return []
    item_by_key: dict[tuple[int, str], dict] = {}
    for page_idx, items in (translated_pages_map or {}).items():
        for item in items or []:
            if not isinstance(item, dict):
                continue
            try:
                item_page = int(item.get("page_idx", page_idx) or page_idx)
            except (TypeError, ValueError):
                item_page = int(page_idx)
            item_id = str(item.get("item_id", "") or "")
            item_by_key[(item_page, item_id)] = item
    annotated: list[dict[str, object]] = []
    for entry in blocked:
        try:
            page_idx = int(entry.get("page_idx", 0) or 0)
        except (TypeError, ValueError):
            page_idx = 0
        item_id = str(entry.get("item_id", "") or "")
        item = item_by_key.get((page_idx, item_id))
        if item is None:
            continue
        if item.get("partial_export_marker") is not True:
            text = _partial_export_text(item)
            for field in (
                "translated_text",
                "protected_translated_text",
                "translation_unit_translated_text",
                "translation_unit_protected_translated_text",
            ):
                item[field] = text
            record_translation_diagnostics(
                item,
                "partial_export",
                {
                    "partial_export_kept_origin": True,
                    "partial_export_marker": PARTIAL_EXPORT_MARKER,
                },
            )
            item["partial_export_marker"] = True
        annotated.append(
            {
                "item_id": item_id,
                "page_idx": page_idx,
                "page": page_idx + 1,
                "final_status": item_final_status(item),
                "reason": str(entry.get("reason", "") or "untranslated"),
            }
        )
    return annotated


def blocking_review_error_items(review: dict | None) -> list[dict[str, object]]:
    if not isinstance(review, dict):
        return []
    blocked: list[dict[str, object]] = []
    for issue in review.get("issues") or []:
        if not isinstance(issue, dict):
            continue
        if str(issue.get("severity", "") or "") != "error":
            continue
        if _review_issue_allowed_by_policy(issue):
            continue
        blocked.append(
            {
                "item_id": str(issue.get("item_id", "") or ""),
                "page_idx": issue.get("page_idx"),
                "kind": str(issue.get("kind", "") or "review_error"),
                "message": str(issue.get("message", "") or ""),
            }
        )
    return blocked


def _review_issue_allowed_by_policy(issue: dict) -> bool:
    policy_state = issue.get("policy_state") or {}
    if not isinstance(policy_state, dict):
        return False
    has_explicit_keep_origin_state = (
        policy_state.get("should_translate") is False
        or str(policy_state.get("classification_label", "") or "").strip()
        or str(policy_state.get("skip_reason", "") or "").strip()
    )
    if not has_explicit_keep_origin_state:
        return False
    return _policy_state_allows_keep_origin(policy_state)


def _policy_state_allows_keep_origin(item: dict) -> bool:
    if item.get("should_translate") is False:
        return True
    if _policy_bool(item.get("policy_translate")) is False:
        return True
    labels = {
        str(item.get("skip_reason", "") or "").strip(),
        str(item.get("classification_label", "") or "").strip(),
    }
    return bool(labels & KEEP_ORIGIN_POLICY_LABELS)


def _policy_bool(value: object) -> bool | None:
    if isinstance(value, bool):
        return value
    normalized = str(value or "").strip().lower()
    if normalized == "true":
        return True
    if normalized == "false":
        return False
    return None


def enforce_no_blocking_review_errors(review: dict | None) -> None:
    blocked = blocking_review_error_items(review)
    if not blocked:
        return
    preview_parts: list[str] = []
    for item in blocked[:8]:
        page_idx = item.get("page_idx")
        try:
            page_label = f"p{int(page_idx) + 1}"
        except Exception:
            page_label = "p?"
        preview_parts.append(f"{page_label}:{item['item_id']}:{item['kind']}")
    preview = ", ".join(preview_parts)
    raise RuntimeError(
        f"translation review gate blocked: review_error_count={len(blocked)} preview={preview}"
    )


def enforce_no_blocking_untranslated(translated_pages_map: dict[int, list[dict]]) -> None:
    blocked = blocking_untranslated_items(translated_pages_map)
    if not blocked:
        return
    preview = blocking_untranslated_preview(blocked)
    raise RuntimeError(
        "translation export gate blocked: "
        f"unresolved_translation_count={len(blocked)} preview={preview} "
        "next=retry the failed items once; partial export stays disabled unless allow_partial_export=true"
    )


__all__ = [
    "ALLOWED_UNTRANSLATED_REASONS",
    "ALLOWED_UNTRANSLATED_ROUTE_NAMES",
    "BLOCKING_PARTIAL_DEGRADATION_REASONS",
    "KEEP_ORIGIN_POLICY_LABELS",
    "PARTIAL_EXPORT_MARKER",
    "blocking_review_error_items",
    "blocking_untranslated_items",
    "blocking_untranslated_preview",
    "enforce_no_blocking_review_errors",
    "enforce_no_blocking_untranslated",
    "has_repaired_translation_artifact",
    "has_retained_failed_origin_chunks",
    "has_translation_artifact",
    "has_unresolved_dead_letter",
    "is_allowed_untranslated",
    "is_blocking_untranslated",
    "item_final_status",
    "mark_partial_export_items",
    "translation_artifact_text",
]
