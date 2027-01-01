from __future__ import annotations

import json
import re

REASONING_LEAK_MARKERS: tuple[tuple[str, re.Pattern[str] | None], ...] = (
    ("保持简洁", re.compile(r"\b(?:concise|brief|succinct|short)\b", re.I)),
    ("按照规则", re.compile(r"\b(?:rule|rules|regulation|guideline|instruction|policy)\b|правил", re.I)),
    ("因此输出", re.compile(r"\b(?:output|emit|produce|yield)\b", re.I)),
    ("综上，输出", None),
    ("注意：原文", re.compile(r"\b(?:original|source)\b", re.I)),
    ("译文也应保留", re.compile(r"\btranslat", re.I)),
    ("为保准确", re.compile(r"\b(?:accura|precis)\w*\b", re.I)),
    ("更简洁", re.compile(r"\b(?:concise|simpler|brief|compact)\b", re.I)),
    ("我选择", re.compile(r"\b(?:i|we)\s+(?:choose|chose|select|selected)\b", re.I)),
    ("可以译为", re.compile(r"\btranslat", re.I)),
    ("可译为", re.compile(r"\btranslat", re.I)),
)
_STRONG_REASONING_MARKERS = frozenset({
    "因此输出",
    "综上，输出",
    "注意：原文",
    "译文也应保留",
    "我选择",
    "可以译为",
    "可译为",
})
REASONING_LEAK_FINAL_PATTERNS = (
    re.compile(r"(?:综上，输出。?|因此输出[:：]?)\s*(?P<text>.+?)\s*$", re.S),
    re.compile(r"(?:^|\n)\s*输出[:：]\s*(?P<text>.+?)\s*$", re.S),
    re.compile(r"我选择[:：]\s*[\"“](?P<text>[^\"”\n]+)[\"”]", re.S),
    re.compile(r"我选择[:：]\s*(?P<text>[^\n。]+)", re.S),
)


def unwrap_json_translated_text(text: str) -> tuple[str, str] | None:
    raw = str(text or "").strip()
    if not raw.startswith("{") or ("translated_text" not in raw and "translations" not in raw):
        return None
    try:
        payload = json.loads(raw)
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None
    if "translated_text" in payload:
        decision = str(payload.get("decision", "translate") or "translate").strip() or "translate"
        translated_text = str(payload.get("translated_text", "") or "").strip()
        return decision, translated_text
    translations = payload.get("translations", [])
    if not isinstance(translations, list) or len(translations) != 1 or not isinstance(translations[0], dict):
        return None
    decision = str(translations[0].get("decision", "translate") or "translate").strip() or "translate"
    translated_text = str(translations[0].get("translated_text", "") or "").strip()
    return decision, translated_text


def normalize_result_entry(value) -> tuple[str, str]:
    if isinstance(value, dict):
        decision = str(value.get("decision", "translate") or "translate").strip() or "translate"
        translated_text = str(value.get("translated_text", "") or "").strip()
        return decision, translated_text
    text = str(value or "").strip()
    unwrapped = unwrap_json_translated_text(text)
    if unwrapped is not None:
        return unwrapped
    return "translate", text


def _matched_reasoning_markers(raw: str, source_text: str = "") -> list[str]:
    source = str(source_text or "")
    matched: list[str] = []
    for marker, source_cue_re in REASONING_LEAK_MARKERS:
        if marker not in raw:
            continue
        if source and marker in source:
            continue
        if source and source_cue_re is not None and source_cue_re.search(source):
            continue
        matched.append(marker)
    return matched


def salvage_reasoning_leak(text: str, *, source_text: str = "") -> tuple[str, bool]:
    raw = str(text or "").strip()
    if not raw:
        return raw, False
    matched_markers = _matched_reasoning_markers(raw, source_text=source_text)
    if len(matched_markers) < 2:
        return raw, False
    if not any(marker in _STRONG_REASONING_MARKERS for marker in matched_markers):
        return raw, False
    source_compact = " ".join(str(source_text or "").split())
    for pattern in REASONING_LEAK_FINAL_PATTERNS:
        match = pattern.search(raw)
        if not match:
            continue
        candidate = str(match.group("text") or "").strip()
        candidate = candidate.splitlines()[0].strip()
        candidate = candidate.strip("\"“”")
        if not candidate:
            continue
        if len(candidate) >= max(180, len(raw) * 0.45):
            continue
        if len(source_compact) >= 120 and len(candidate) < max(12, int(len(source_compact) * 0.12)):
            continue
        return candidate, True
    return raw, False


def extract_result_metadata(value) -> dict:
    if isinstance(value, dict):
        return dict(value)
    raw = str(value or "").strip()
    if not raw.startswith("{") or ("translated_text" not in raw and "translations" not in raw):
        return {}
    try:
        payload = json.loads(raw)
    except Exception:
        return {}
    return dict(payload) if isinstance(payload, dict) else {}


def result_diagnostics_for_item(metadata: dict, item: dict) -> dict:
    diagnostics = dict(metadata.get("translation_diagnostics") or {})
    if not diagnostics:
        return {}
    diagnostics["item_id"] = item.get("item_id", "")
    if item.get("page_idx") is not None:
        diagnostics["page_idx"] = item.get("page_idx")
    return diagnostics


_BLOCKING_PARTIAL_REASONS = frozenset(
    {
        "partial_chunk_origin_fallback",
        "direct_typst_long_text_split_partial",
    }
)


def _has_blocking_failure_diagnostics(diagnostics: dict, metadata: dict) -> bool:
    if diagnostics.get("unresolved_dead_letter") is True:
        return True
    if diagnostics.get("dead_letter") is True and diagnostics.get("unresolved_dead_letter") is not False:
        return True
    if diagnostics.get("retained_failed_origin_chunks") is True:
        return True
    try:
        if int(diagnostics.get("degraded_chunk_count") or 0) > 0:
            return True
    except (TypeError, ValueError):
        pass
    reason = str(diagnostics.get("degradation_reason") or metadata.get("degradation_reason") or "").strip()
    if reason in _BLOCKING_PARTIAL_REASONS:
        return True
    status = str(metadata.get("final_status") or diagnostics.get("final_status") or "").strip()
    return status == "failed"


def with_sanitized_translation(
    protected_translated_text: str,
    metadata: dict,
    *,
    source_text: str = "",
) -> tuple[str, dict]:
    sanitized, changed = salvage_reasoning_leak(protected_translated_text, source_text=source_text)
    if not changed:
        return protected_translated_text, metadata
    metadata = dict(metadata)
    diagnostics = dict(metadata.get("translation_diagnostics") or {})
    cleaning_reasons = [
        str(reason).strip()
        for reason in list(diagnostics.get("cleaning_reasons") or [])
        if str(reason).strip()
    ]
    if "reasoning_leak_salvaged" not in cleaning_reasons:
        cleaning_reasons.append("reasoning_leak_salvaged")
    diagnostics["cleaning_reasons"] = cleaning_reasons
    if not _has_blocking_failure_diagnostics(diagnostics, metadata):
        if not str(diagnostics.get("degradation_reason") or "").strip():
            diagnostics["degradation_reason"] = "reasoning_leak_salvaged"
        current_status = str(metadata.get("final_status") or diagnostics.get("final_status") or "").strip()
        if current_status != "failed":
            diagnostics["final_status"] = "partially_translated"
            metadata["final_status"] = "partially_translated"
    metadata["translation_diagnostics"] = diagnostics
    return sanitized, metadata


__all__ = [
    "extract_result_metadata",
    "normalize_result_entry",
    "result_diagnostics_for_item",
    "salvage_reasoning_leak",
    "unwrap_json_translated_text",
    "with_sanitized_translation",
]
