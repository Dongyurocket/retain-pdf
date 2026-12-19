from __future__ import annotations

import re

from services.translation.artifacts.review import TRANSLATION_REVIEW_SCHEMA
from services.translation.artifacts.review import TRANSLATION_REVIEW_SCHEMA_VERSION
from services.translation.llm.shared.control_context import TranslationControlContext
from services.translation.llm.validation.quality import _truncated_translation_issue
from services.translation.llm.validation.english_residue import unit_source_text
from services.translation.services.agents.coordinator import TranslationAgentCoordinator


def build_translation_review(
    *,
    translated_pages_map: dict[int, list[dict]],
    translation_context: TranslationControlContext | None = None,
) -> dict[str, object]:
    coordinator = (
        TranslationAgentCoordinator.from_control_context(translation_context)
        if translation_context is not None
        else TranslationAgentCoordinator()
    )
    issues: list[dict] = []
    reviewed_item_count = 0
    groups = {}
    for page_idx, items in sorted(translated_pages_map.items()):
        for item in items:
            item_id = str(item.get("item_id", "") or "")
            if not item_id:
                continue
            unit_source = unit_source_text(item)
            member_source = item.get("protected_source_text") or item.get("source_text")
            grouped = (len(item.get("translation_unit_member_ids") or []) > 1
                       or item.get("translation_unit_kind") == "group"
                       or item.get("group_protected_source_text"))
            split = bool(grouped and unit_source and unit_source != member_source)
            review_item = item
            if split:
                key = item.get("translation_unit_id") or item.get("continuation_group_id") or item_id
                groups.setdefault((key, unit_source), []).append(item)
                review_item = dict(item, translation_unit_protected_source_text=member_source or "",
                                   group_protected_source_text=member_source, review_split_member=True)
            translated = item.get("translated_text") or item.get("protected_translated_text")
            if not translated and not split:
                translated = item.get("translation_unit_translated_text") or item.get("translation_unit_protected_translated_text")
            result = {
                item_id: {
                    "decision": str(item.get("decision", "") or "translate"),
                    "translated_text": str(translated or ""),
                    "final_status": str(item.get("final_status", "") or ""),
                    "translation_diagnostics": item.get("translation_diagnostics") or {},
                }
            }
            if item.get("should_translate", True) and result[item_id]["decision"] == "translate":
                reasons = _caption_review(item, result[item_id]["translated_text"])
                if reasons:
                    issues.append({"kind": "caption_integrity", "item_id": item_id,
                                   "page_idx": page_idx, "severity": "warning", "retryable": False,
                                   "message": "Review caption content", "details": {"reasons": reasons}})
            review = coordinator.review_batch([review_item], result)
            reviewed_item_count += review.reviewed_item_count
            for issue in review.issues:
                payload = issue.as_dict()
                payload.setdefault("page_idx", int(item.get("page_idx", page_idx) or page_idx))
                payload.setdefault("page_number", int(item.get("page_idx", page_idx) or page_idx) + 1)
                payload.setdefault("block_idx", int(item["block_idx"]) if item.get("block_idx") is not None else -1)
                payload.setdefault("policy_state", _review_policy_state(item))
                issues.append(payload)

    for (unit_id, source), members in groups.items():
        first = members[0]
        if not first.get("should_translate", True) or first.get("decision") == "keep_origin":
            continue
        expected = first.get("translation_unit_member_ids") or []
        by_id = {member["item_id"]: member for member in members}
        complete = bool(expected) and set(expected) == set(by_id)
        whole = first.get("translation_unit_protected_translated_text") or first.get("translation_unit_translated_text")
        assembled = "".join(by_id[key].get("protected_translated_text") or by_id[key].get("translated_text") or ""
                            for key in expected) if complete else ""
        if not whole and not complete:
            issues.append({"item_id": unit_id, "kind": "incomplete_unit_evidence", "severity": "warning",
                           "message": "Missing complete unit translation or member mapping", "retryable": False})
            continue
        issue = _truncated_translation_issue(unit_id, source, whole or assembled)
        if issue:
            issues.append({**issue.as_dict(), "page_idx": first.get("page_idx"), "member_ids": list(by_id)})
        if whole and complete and "".join(whole.split()) != "".join(assembled.split()):
            issues.append({"item_id": unit_id, "kind": "split_content_mismatch", "severity": "warning",
                           "message": "Reassembled translation differs from the unit", "retryable": False,
                           "member_ids": list(by_id)})

    issue_summary: dict[str, int] = {}
    severity_summary: dict[str, int] = {}
    for issue in issues:
        kind = str(issue.get("kind", "") or "")
        severity = str(issue.get("severity", "") or "")
        if kind:
            issue_summary[kind] = issue_summary.get(kind, 0) + 1
        if severity:
            severity_summary[severity] = severity_summary.get(severity, 0) + 1
    return {
        "schema": TRANSLATION_REVIEW_SCHEMA,
        "schema_version": TRANSLATION_REVIEW_SCHEMA_VERSION,
        "reviewed_item_count": reviewed_item_count,
        "issue_count": len(issues),
        "has_errors": severity_summary.get("error", 0) > 0,
        "issue_summary": issue_summary,
        "severity_summary": severity_summary,
        "issues": issues,
    }

def _caption_review(item, translated):
    role = item.get("structure_role") or (item.get("metadata") or {}).get("structure_role") or ""
    if "caption" not in role and item.get("layout_role") != "caption":
        return []
    source = item.get("source_text") or item.get("protected_source_text") or ""
    reasons = []
    label = re.match(r"\s*(fig(?:ure)?|table)\.?\s*(\d+)", source, re.I)
    if label:
        prefix = r"(?:表|table)" if label[1].lower() == "table" else r"(?:图|fig(?:ure)?)"
        if not re.search(prefix + r"\.?\s*" + label[2] + r"(?!\d)", translated, re.I):
            reasons.append("caption_number")
    for obj in re.findall(r"\b(?:propeller|rotor|case|model)\s+([AB])\b", source, re.I):
        if not re.search(r"(?<![a-z])" + obj + r"(?![a-z])", translated, re.I):
            reasons.append("object_label")
    for value, unit in re.findall(r"(\d+(?:\.\d+)?)\s*(rpm|Hz|m/s|kPa|dB|°|%)", source, re.I):
        if not re.search(r"(?<![\d.])" + re.escape(value) + r"\s*" + re.escape(unit), translated, re.I):
            reasons.append("condition_or_unit")
    if translated.count("(") + translated.count("（") != translated.count(")") + translated.count("）"):
        reasons.append("unbalanced_parentheses")
    if re.search(r"(?:[A-Za-z]{2,}\s+){9}[A-Za-z]{2,}", translated):
        reasons.append("english_residue")
    return sorted(set(reasons))


def _review_policy_state(item: dict) -> dict[str, object]:
    diagnostics = item.get("translation_diagnostics") or {}
    return {
        "item_id": str(item.get("item_id", "") or ""),
        "block_type": str(item.get("block_type", "") or ""),
        "block_kind": str(item.get("block_kind", "") or ""),
        "raw_block_type": str(item.get("raw_block_type", "") or ""),
        "source_text": str(item.get("source_text", "") or ""),
        "protected_source_text": str(item.get("protected_source_text", "") or ""),
        "translation_unit_protected_source_text": str(
            item.get("translation_unit_protected_source_text", "") or ""
        ),
        "classification_label": str(item.get("classification_label", "") or ""),
        "should_translate": item.get("should_translate", True),
        "policy_translate": item.get("policy_translate"),
        "skip_reason": str(item.get("skip_reason", "") or ""),
        "final_status": str(item.get("final_status", "") or ""),
        "translation_diagnostics": diagnostics if isinstance(diagnostics, dict) else {},
    }


__all__ = ["build_translation_review"]
