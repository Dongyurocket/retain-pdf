from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
import os

from services.pipeline_shared.direct_typst_math import normalize_direct_typst_translation
from services.translation.artifacts import blocking_untranslated_items
from services.translation.core.payload.parts.apply import apply_group_translated_entry
from services.translation.core.payload.parts.apply import apply_single_translated_entry
from services.translation.core.payload.parts.common import effective_translation_unit_id
from services.translation.core.payload.parts.common import is_group_unit_id
from services.translation.core.payload.parts.diagnostics import record_translation_diagnostics
from services.translation.core.payload.parts.policy_state import mark_keep_origin
from services.translation.core.payload.parts.policy_state import mark_translation_failed_policy_state
from services.translation.core.reading_order import continuation_reading_order
from services.translation.llm.placeholder_transform import has_formula_placeholders
from services.translation.llm.placeholder_transform import item_with_runtime_hard_glossary
from services.translation.llm.result_payload import result_entry
from services.translation.llm.shared import upstream_resilience as _resilience
from services.translation.llm.shared.orchestration.metadata import restore_runtime_term_tokens
from services.translation.llm.shared.prompt_building import build_single_item_fallback_messages
from services.translation.llm.shared.provider_runtime import extract_single_item_translation_text
from services.translation.llm.shared.provider_runtime import request_chat_content
from services.translation.llm.validation.english_residue import is_direct_math_mode
from services.translation.llm.validation.quality import review_translation_item
from services.translation.services.policy import should_skip_model_by_policy


DEFAULT_MAX_WORKERS = 32
DEFAULT_MAX_ITEMS = 64
MAX_ITEMS_ENV = "RETAIN_TRANSLATION_FINAL_RECOVERY_MAX_ITEMS"


@dataclass(frozen=True)
class FinalUntranslatedRecoverySummary:
    blocking_before: int = 0
    attempted_items: int = 0
    recovered_items: int = 0
    dead_letter_items: int = 0
    blocking_after: int = 0
    skipped_by_budget: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "blocking_before": self.blocking_before,
            "attempted_items": self.attempted_items,
            "recovered_items": self.recovered_items,
            "dead_letter_items": self.dead_letter_items,
            "blocking_after": self.blocking_after,
            "skipped_by_budget": self.skipped_by_budget,
        }


def _group_members_index(page_payloads: dict[int, list[dict]]) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    for page_idx in sorted(page_payloads):
        for item in page_payloads[page_idx]:
            unit_id = effective_translation_unit_id(item)
            if is_group_unit_id(unit_id):
                grouped.setdefault(unit_id, []).append(item)
    return {
        unit_id: continuation_reading_order(members)
        for unit_id, members in grouped.items()
    }


def _collect_recovery_units(
    blocking: list[dict],
    item_by_id: dict[str, dict],
    group_members_by_unit: dict[str, list[dict]],
) -> list[tuple[dict, list[dict]]]:
    units: list[tuple[dict, list[dict]]] = []
    seen_units: set[str] = set()
    for entry in blocking:
        item_id = str(entry.get("item_id", "") or "")
        item = item_by_id.get(item_id)
        if item is None or not _can_final_recover(item):
            continue
        unit_id = effective_translation_unit_id(item)
        if is_group_unit_id(unit_id) and len(group_members_by_unit.get(unit_id, [])) > 1:
            if unit_id in seen_units:
                continue
            seen_units.add(unit_id)
            members = [
                member
                for member in group_members_by_unit[unit_id]
                if member.get("should_translate", True) and not should_skip_model_by_policy(member)
            ]
            if not members:
                continue
            units.append((members[0], members))
            continue
        if item_id in seen_units:
            continue
        seen_units.add(item_id)
        units.append((item, [item]))
    return units


def recover_blocking_untranslated_items(
    page_payloads: dict[int, list[dict]],
    *,
    api_key: str,
    model: str,
    base_url: str,
    target_language_name: str = "简体中文",
    max_items: int = DEFAULT_MAX_ITEMS,
    workers: int = DEFAULT_MAX_WORKERS,
    request_chat_content_fn=request_chat_content,
    translation_context=None,
) -> FinalUntranslatedRecoverySummary:
    max_items = _max_items_from_env(max_items)
    blocking = blocking_untranslated_items(page_payloads)
    if not blocking:
        return FinalUntranslatedRecoverySummary()
    item_by_id = _item_index(page_payloads)
    blocking_before = len(blocking)
    for item in (
        item_by_id[item["item_id"]]
        for item in blocking
        if item.get("item_id") in item_by_id and should_skip_model_by_policy(item_by_id[item["item_id"]])
    ):
        _mark_final_policy_keep_origin(item)
    blocking = blocking_untranslated_items(page_payloads)
    if not blocking:
        return FinalUntranslatedRecoverySummary(
            blocking_before=blocking_before,
            blocking_after=0,
        )
    group_members_by_unit = _group_members_index(page_payloads)
    recoverable_units = _collect_recovery_units(blocking, item_by_id, group_members_by_unit)
    candidates = recoverable_units[: max(0, max_items)]
    skipped_by_budget = max(0, len(recoverable_units) - len(candidates))
    if not candidates:
        return FinalUntranslatedRecoverySummary(
            blocking_before=blocking_before,
            blocking_after=len(blocking),
            skipped_by_budget=skipped_by_budget,
        )

    recovered = 0
    dead_letter = 0
    max_workers = max(1, min(int(workers or 1), len(candidates)))
    if max_workers <= 1:
        results = [
            _recover_one(
                rep_item,
                members,
                api_key=api_key,
                model=model,
                base_url=base_url,
                target_language_name=target_language_name,
                request_chat_content_fn=request_chat_content_fn,
                translation_context=translation_context,
            )
            for rep_item, members in candidates
        ]
    else:
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = [
                executor.submit(
                    _recover_one,
                    rep_item,
                    members,
                    api_key=api_key,
                    model=model,
                    base_url=base_url,
                    target_language_name=target_language_name,
                    request_chat_content_fn=request_chat_content_fn,
                    translation_context=translation_context,
                )
                for rep_item, members in candidates
            ]
            results = [future.result() for future in as_completed(futures)]

    for _rep_item, members, payload, exc in results:
        if payload is not None:
            if len(members) > 1:
                apply_group_translated_entry(members, payload)
                recovered += len(members)
            else:
                apply_single_translated_entry(members[0], payload)
                recovered += 1
            continue
        for member in members:
            _mark_final_dead_letter(member, exc)
            dead_letter += 1

    after = blocking_untranslated_items(page_payloads)
    return FinalUntranslatedRecoverySummary(
        blocking_before=blocking_before,
        attempted_items=len(candidates),
        recovered_items=recovered,
        dead_letter_items=dead_letter,
        blocking_after=len(after),
        skipped_by_budget=skipped_by_budget,
    )


def _max_items_from_env(default: int) -> int:
    raw = str(os.environ.get(MAX_ITEMS_ENV, "") or "").strip()
    if not raw:
        return max(0, int(default))
    try:
        return max(0, int(raw))
    except ValueError:
        return max(0, int(default))


def _item_index(page_payloads: dict[int, list[dict]]) -> dict[str, dict]:
    return {
        str(item.get("item_id", "") or ""): item
        for page_idx in sorted(page_payloads)
        for item in page_payloads[page_idx]
        if str(item.get("item_id", "") or "")
    }


def _can_final_recover(item: dict) -> bool:
    if should_skip_model_by_policy(item):
        return False
    source_text = _source_text(item)
    return bool(source_text and any(ch.isalpha() for ch in source_text))


def _prepare_recovery_item(item: dict, translation_context) -> tuple[dict, str, str]:
    working = dict(item)
    domain_guidance = ""
    mode = "fast"
    if translation_context is not None:
        scoped = translation_context.scoped_to_item(working)
        working = item_with_runtime_hard_glossary(working, getattr(scoped, "glossary_entries", None))
        dynamic_guidance = str(
            getattr(scoped, "dynamic_user_guidance", "") or getattr(scoped, "terms_guidance", "") or ""
        ).strip()
        if dynamic_guidance:
            working["_scoped_terms_guidance"] = dynamic_guidance
        domain_guidance = str(
            getattr(scoped, "prompt_system_guidance", "") or getattr(scoped, "domain_guidance", "") or ""
        ).strip()
        mode = str(getattr(scoped, "mode", "fast") or "fast").strip() or "fast"
    return working, domain_guidance, mode


def _recover_one(
    item: dict,
    members: list[dict],
    *,
    api_key: str,
    model: str,
    base_url: str,
    target_language_name: str,
    request_chat_content_fn,
    translation_context=None,
):
    try:
        working_item, domain_guidance, mode = _prepare_recovery_item(item, translation_context)
        translated = _request_final_translation(
            working_item,
            api_key=api_key,
            model=model,
            base_url=base_url,
            target_language_name=target_language_name,
            domain_guidance=domain_guidance,
            mode=mode,
            request_chat_content_fn=request_chat_content_fn,
        )
        translated = extract_single_item_translation_text(translated, str(working_item.get("item_id", "") or ""))
        if is_direct_math_mode(working_item) and translated:
            translated = normalize_direct_typst_translation(translated)
        payload = result_entry("translate", translated)
        payload["translation_diagnostics"] = {
            "item_id": item.get("item_id", ""),
            "page_idx": item.get("page_idx"),
            "route_path": ["block_level", "final_untranslated_recovery"],
            "fallback_to": "final_untranslated_recovery",
            "degradation_reason": "blocking_untranslated_recovered",
            "final_status": "translated",
            "dead_letter": False,
            "unresolved_dead_letter": False,
            "retained_failed_origin_chunks": False,
            "degraded_chunk_count": 0,
            "partial_export_kept_origin": False,
        }
        issues = [
            issue
            for issue in review_translation_item(working_item, payload).issues
            if issue.severity == "error"
        ]
        if issues:
            raise ValueError("final recovery output failed validation: " + ", ".join(issue.kind for issue in issues[:3]))
        item_id = str(working_item.get("item_id", "") or "")
        restored = restore_runtime_term_tokens({item_id: payload}, item=working_item).get(item_id, payload)
        return item, members, restored, None
    except Exception as exc:
        return item, members, None, exc


def _request_final_translation(
    item: dict,
    *,
    api_key: str,
    model: str,
    base_url: str,
    target_language_name: str,
    request_chat_content_fn,
    domain_guidance: str = "",
    mode: str = "fast",
) -> str:
    messages = build_single_item_fallback_messages(
        item,
        domain_guidance=domain_guidance,
        mode=mode,
        structured_decision=False,
        response_style="plain_text",
        target_language_name=target_language_name,
    )
    temperature = 0.0 if has_formula_placeholders(item) else 0.2
    content = request_chat_content_fn(
        messages,
        api_key=api_key,
        model=model,
        base_url=base_url,
        temperature=temperature,
        response_format=None,
        timeout=45,
        request_label=f"final-untranslated-recovery {item.get('item_id', '')}",
        max_attempts=None,
    )
    translated = str(content or "").strip()
    if not translated:
        raise ValueError("final recovery returned empty translation")
    return translated


def _source_text(item: dict) -> str:
    return str(
        item.get("translation_unit_protected_source_text")
        or item.get("protected_source_text")
        or item.get("source_text")
        or ""
    ).strip()


def _mark_final_dead_letter(item: dict, exc: Exception | None) -> None:
    # 先 mark 再 record:record 写入时重读 item 上的最新诊断,
    # 避免旧快照回写盖掉 mark_translation_failed_policy_state 链路刚写入的内容。
    mark_translation_failed_policy_state(item)
    record_translation_diagnostics(
        item,
        "final_recovery",
        {
            "item_id": item.get("item_id", ""),
            "page_idx": item.get("page_idx"),
            "route_path": ["block_level", "final_untranslated_recovery", "dead_letter"],
            "fallback_to": "dead_letter_queue",
            "degradation_reason": "final_untranslated_recovery_failed",
            "final_status": "failed",
            "dead_letter": True,
            "unresolved_dead_letter": True,
            "final_recovery_error_type": type(exc).__name__ if exc is not None else "UnknownError",
            "final_recovery_error": _resilience.describe_upstream_error(exc) if exc is not None else "",
        },
    )


def _mark_final_policy_keep_origin(item: dict) -> None:
    mark_keep_origin(item)
    record_translation_diagnostics(
        item,
        "final_recovery",
        {
            "item_id": item.get("item_id", ""),
            "page_idx": item.get("page_idx"),
            "route_path": ["block_level", "final_untranslated_recovery", "policy_keep_origin"],
            "fallback_to": "policy_keep_origin",
            "degradation_reason": "policy_keep_origin",
            "final_status": "kept_origin",
        },
    )


__all__ = [
    "FinalUntranslatedRecoverySummary",
    "recover_blocking_untranslated_items",
]
