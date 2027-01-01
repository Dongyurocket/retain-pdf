from __future__ import annotations

from typing import Any

from services.translation.core.terms.glossary import GlossaryEntry
from services.translation.core.terms.glossary import context_matches
from services.translation.core.terms.glossary import normalize_glossary_entries
from services.translation.core.terms.glossary import term_pattern
from services.translation.core.terms.glossary import validate_glossary_entries

MAX_UNAPPLIED_SAMPLES = 20


def _iter_translation_units(translated_pages_map: dict[int, list[dict]]) -> list[tuple[int, dict]]:
    units: list[tuple[int, dict]] = []
    seen_unit_ids: set[str] = set()
    for page_idx in sorted(translated_pages_map):
        for item in translated_pages_map[page_idx] or []:
            if not isinstance(item, dict):
                continue
            unit_id = str(item.get("translation_unit_id") or "").strip()
            if unit_id:
                if unit_id in seen_unit_ids:
                    continue
                seen_unit_ids.add(unit_id)
            units.append((int(page_idx), item))
    return units


def _entry_applies_to_unit(entry: GlossaryEntry, item: dict, source_text: str) -> bool:
    if entry.pattern_error or not source_text:
        return False
    pattern = term_pattern(entry)
    matches = list(pattern.finditer(source_text))
    if not matches:
        return False
    if not entry.context:
        return True
    if any(context_matches(source_text, entry, start=match.start(), end=match.end()) for match in matches):
        return True
    neighbor_context = " ".join(
        part
        for part in (
            str(item.get("translation_context_before") or "").strip(),
            str(item.get("translation_context_after") or "").strip(),
        )
        if part
    )
    return bool(neighbor_context) and entry.context.casefold() in neighbor_context.casefold()


def summarize_glossary_usage(
    *,
    entries: list[GlossaryEntry | dict[str, Any]] | None,
    translated_pages_map: dict[int, list[dict]],
    glossary_id: str = "",
    glossary_name: str = "",
    resource_entry_count: int = 0,
    inline_entry_count: int = 0,
    overridden_entry_count: int = 0,
) -> dict[str, object]:
    normalized_entries = normalize_glossary_entries(entries)
    invalid_entries = validate_glossary_entries(entries)
    if inline_entry_count <= 0 and not glossary_id and normalized_entries:
        inline_entry_count = len(normalized_entries)

    units = _iter_translation_units(translated_pages_map)
    source_hit_keys: set[tuple[str, str, str, str, str | None]] = set()
    target_hit_keys: set[tuple[str, str, str, str, str | None]] = set()
    unapplied_hit_keys: set[tuple[str, str, str, str, str | None]] = set()
    preferred_applicable_keys: set[tuple[str, str, str, str, str | None]] = set()
    preferred_hit_keys: set[tuple[str, str, str, str, str | None]] = set()
    level_counts = {"preserve": 0, "canonical": 0, "preferred": 0}

    applicable_unit_count = 0
    adopted_unit_count = 0
    preferred_applicable_unit_count = 0
    preferred_adopted_unit_count = 0
    unapplied_samples: list[dict[str, Any]] = []

    for entry in normalized_entries:
        level_counts[entry.level] = level_counts.get(entry.level, 0) + 1
        if entry.pattern_error:
            continue
        key = _entry_key(entry)
        is_preserve = entry.level == "preserve"
        target_needle = entry.source.casefold() if is_preserve else entry.target.casefold()
        if not entry.source or not target_needle:
            continue
        for page_idx, item in units:
            raw_source = _source_text(item)
            if not _entry_applies_to_unit(entry, item, raw_source):
                continue
            source_hit_keys.add(key)
            applicable_unit_count += 1
            if entry.level == "preferred":
                preferred_applicable_keys.add(key)
                preferred_applicable_unit_count += 1
            raw_translated = _translated_text(item)
            translated_text = raw_translated.casefold()
            if is_preserve and entry.match_mode == "regex":
                adopted = bool(term_pattern(entry).search(raw_translated))
            else:
                adopted = target_needle in translated_text
            if adopted:
                target_hit_keys.add(key)
                adopted_unit_count += 1
                if entry.level == "preferred":
                    preferred_hit_keys.add(key)
                    preferred_adopted_unit_count += 1
            else:
                unapplied_hit_keys.add(key)
                if len(unapplied_samples) < MAX_UNAPPLIED_SAMPLES:
                    unapplied_samples.append(
                        {
                            "item_id": str(item.get("item_id") or ""),
                            "page": page_idx + 1,
                            "source": entry.source,
                            "target": entry.target,
                            "level": entry.level,
                            "match_mode": entry.match_mode,
                            "context": entry.context,
                        }
                    )

    entry_count = len(normalized_entries)
    source_hit_count = len(source_hit_keys)
    target_hit_count = len(target_hit_keys)
    preferred_denominator = len(preferred_applicable_keys) if preferred_applicable_keys else 0
    return {
        "enabled": entry_count > 0,
        "glossary_id": (glossary_id or "").strip(),
        "glossary_name": (glossary_name or "").strip(),
        "entry_count": entry_count,
        "level_counts": level_counts,
        "resource_entry_count": max(0, int(resource_entry_count or 0)),
        "inline_entry_count": max(0, int(inline_entry_count or 0)),
        "overridden_entry_count": max(0, int(overridden_entry_count or 0)),
        "source_hit_entry_count": source_hit_count,
        "target_hit_entry_count": target_hit_count,
        "unused_entry_count": max(0, entry_count - source_hit_count),
        "unapplied_source_hit_entry_count": len(unapplied_hit_keys),
        "preferred_hit_entry_count": len(preferred_hit_keys),
        "preferred_applicable_entry_count": preferred_denominator,
        "preferred_adoption_rate": round(len(preferred_hit_keys) / preferred_denominator, 4) if preferred_denominator else 0.0,
        "applicable_unit_count": applicable_unit_count,
        "adopted_unit_count": adopted_unit_count,
        "unit_adoption_rate": round(adopted_unit_count / applicable_unit_count, 4) if applicable_unit_count else 0.0,
        "preferred_applicable_unit_count": preferred_applicable_unit_count,
        "preferred_adopted_unit_count": preferred_adopted_unit_count,
        "preferred_unit_adoption_rate": (
            round(preferred_adopted_unit_count / preferred_applicable_unit_count, 4)
            if preferred_applicable_unit_count
            else 0.0
        ),
        "unapplied_samples": unapplied_samples,
        "invalid_entry_count": len(invalid_entries),
        "invalid_entries": invalid_entries,
    }


def _entry_key(entry: GlossaryEntry) -> tuple[str, str, str, str, str | None]:
    normalized_source = entry.source.strip()
    if entry.match_mode == "case_insensitive":
        normalized_source = normalized_source.casefold()
    return (
        entry.match_mode,
        normalized_source,
        entry.target.strip().casefold(),
        entry.level,
        entry.context.strip().casefold() if entry.context else None,
    )


def _source_text(item: dict) -> str:
    return str(
        item.get("translation_unit_protected_source_text")
        or item.get("group_protected_source_text")
        or item.get("protected_source_text")
        or item.get("source_text")
        or ""
    )


def _translated_text(item: dict) -> str:
    return str(
        item.get("translated_text")
        or item.get("translation_unit_translated_text")
        or item.get("protected_translated_text")
        or ""
    )
