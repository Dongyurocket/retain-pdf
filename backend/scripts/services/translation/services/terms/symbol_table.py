from __future__ import annotations

import re


BOOK_TERM_NOTE = "symbol table description"
BOOK_TERM_MAX_WORDS = 8
_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U000323af]")


def symbol_terms_from_translations(
    translated_pages_map: dict[int, list[dict]],
    glossary_entries: list | None = None,
) -> list[dict]:
    """Build preferred glossary records from translated symbol-entry descriptions.

    User glossary records win case-insensitively. Group labels, failed or empty
    translations, unchanged English, and degenerate symbol names are omitted.
    """
    taken = {
        str(
            getattr(entry, "source", "")
            or (entry.get("source") if isinstance(entry, dict) else "")
            or ""
        )
        .strip()
        .casefold()
        for entry in glossary_entries or []
    }
    terms: list[dict] = []
    for items in translated_pages_map.values():
        for item in items or []:
            if not isinstance(item, dict) or str(item.get("structure_role") or "").strip().lower() != "symbol_entry":
                continue
            metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
            if str(metadata.get("symbol_entry_kind") or "symbol").strip().lower() == "group":
                continue
            if metadata.get("symbol_entry_keep_original"):
                continue
            status = str(item.get("final_status") or "").strip().lower()
            if status and status not in {"translated", "translated_fixed", "fixed_translation"}:
                continue
            source = " ".join(
                str(
                    metadata.get("fixed_translation_term_source")
                    or metadata.get("symbol_entry_description")
                    or item.get("source_text")
                    or ""
                ).split()
            ).rstrip(".")
            target = " ".join(
                str(
                    item.get("translated_text")
                    or item.get("final_text")
                    or item.get("translation")
                    or ""
                ).split()
            ).rstrip("。.")
            key = source.casefold()
            if (
                not source
                or not target
                or not _CJK_RE.search(target)
                or len(source.split()) > BOOK_TERM_MAX_WORDS
                or sum(char.isalpha() for char in source) < 3
                or key in taken
            ):
                continue
            taken.add(key)
            terms.append(
                {
                    "source": source,
                    "target": target,
                    "level": "preferred",
                    "match_mode": "case_insensitive",
                    "note": BOOK_TERM_NOTE,
                }
            )
    return terms


__all__ = ["BOOK_TERM_NOTE", "BOOK_TERM_MAX_WORDS", "symbol_terms_from_translations"]
