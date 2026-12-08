"""Opt-in TOC/symbol translation adapter for the local workflow."""
from __future__ import annotations

import logging
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

from services.translation.core.payload import apply_translated_text_map
from services.translation.services.terms import GlossaryEntry
from services.translation.services.terms import normalize_glossary_entries

_LOG = logging.getLogger(__name__)
DEFAULT_TOC_MODE = "off"
TOC_MODES = frozenset({"off", "agent"})
TOC_CONTEXT_ENV = "RETAINPDF_TOC_CONTEXT"
TOC_CONTEXT_MODES = frozenset({"off", "rules", "model"})


@dataclass(frozen=True)
class TocAgentPreparation:
    fixed_translations: dict[str, str]
    book_terms: list[GlossaryEntry]
    summary: dict[str, Any]


def normalize_toc_mode(value: Any) -> str:
    mode = str(value or DEFAULT_TOC_MODE).strip().lower()
    return mode if mode in TOC_MODES else DEFAULT_TOC_MODE


def _ensure_agent_importable() -> None:
    backend_root = Path(__file__).resolve().parents[5]
    package_root = backend_root / "toc-agent"
    value = str(package_root)
    if value not in sys.path:
        sys.path.insert(0, value)


def _entry_source(entry: Any) -> str:
    value = getattr(entry, "description", "")
    return " ".join(str(value or "").split())


def _entry_id(entry: Any) -> str:
    return str(getattr(entry, "id", "") or "")


def _entry_kind(entry: Any) -> str:
    return str(getattr(entry, "kind", "symbol") or "symbol").strip().lower()


def prepare_toc_agent(
    document: dict,
    *,
    output_dir: Path,
    model: str,
    base_url: str,
    api_key: str,
    glossary_entries: Iterable[Any] = (),
    skip_titles: bool = False,
    mode: Any = "off",
    chat_fn: Callable[..., Any] | None = None,
    source_pdf_path: Path | None = None,
    context_mode: Any = None,
) -> TocAgentPreparation:
    """Run TOC and symbol fixed translations independently; either may fail safely."""
    if normalize_toc_mode(mode) != "agent":
        return TocAgentPreparation({}, [], {"mode": "off", "toc": "disabled", "symbols": "disabled"})

    _ensure_agent_importable()
    from retainpdf_toc_agent_engine import context_drafts_from_document
    from retainpdf_toc_agent_engine import normalize_context_mode
    from retainpdf_toc_agent_engine import symbol_fixed_translations
    from retainpdf_toc_agent_engine import toc_chat_fn
    from retainpdf_toc_agent_engine import toc_context
    from retainpdf_toc_agent_engine import toc_fixed_translations
    from retainpdf_toc_agent_engine.run import collect_symbols

    chat = chat_fn or toc_chat_fn(model=model, base_url=base_url, api_key=api_key)
    identity = {"model": model, "base_url": base_url}
    user_glossary = normalize_glossary_entries(list(glossary_entries or []))
    fixed: dict[str, str] = {}
    status: dict[str, Any] = {"mode": "agent"}
    symbol_mapping: dict[str, str] = {}

    raw_context_mode = os.environ.get(TOC_CONTEXT_ENV, "off") if context_mode is None else context_mode
    active_context_mode = normalize_context_mode(raw_context_mode)
    status["context_mode"] = active_context_mode
    if active_context_mode != "off":
        if source_pdf_path is None or not Path(source_pdf_path).is_file():
            status["context"] = "source_pdf_missing"
        else:
            try:
                import fitz
                from retainpdf_toc_agent_engine.run import collect
                from services.document_schema.toc_pages import apply_toc_context

                with fitz.open(source_pdf_path) as pdf:
                    drafts, skipped = context_drafts_from_document(document, pdf)
                    _entries, headings = collect(document, skip_titles=skip_titles)
                    outcomes = toc_context(
                        drafts,
                        pdf=pdf,
                        output_dir=Path(output_dir),
                        mode=active_context_mode,
                        chat_fn=chat if active_context_mode == "model" else None,
                        model_identity=identity,
                        heading_texts=[heading.text for heading in headings],
                    )
                    changed = apply_toc_context(document, [outcome.to_record() for outcome in outcomes]) if active_context_mode == "model" else 0
                status["context"] = {"drafts": len(drafts), "skipped": len(skipped), "changed": changed}
            except Exception as error:  # noqa: BLE001 - context analysis is an optional stage.
                status["context"] = "failed"
                _LOG.warning("toc-context failed; continuing with current TOC blocks (%s: %s)", type(error).__name__, error)

    try:
        fixed.update(toc_fixed_translations(
            document,
            output_dir=Path(output_dir),
            chat_fn=chat,
            model_identity=identity,
            glossary_entries=user_glossary,
            skip_titles=skip_titles,
        ))
        status["toc"] = "completed"
    except Exception as error:  # noqa: BLE001 - opted-in agent errors are non-fatal.
        status["toc"] = "failed"
        _LOG.warning("toc-agent failed; classic translation will handle these blocks (%s: %s)", type(error).__name__, error)

    try:
        symbol_mapping = symbol_fixed_translations(
            document,
            output_dir=Path(output_dir),
            chat_fn=chat,
            model_identity=identity,
            glossary_entries=user_glossary,
        )
        fixed.update(symbol_mapping)
        status["symbols"] = "completed"
    except Exception as error:  # noqa: BLE001 - symbol failure does not disable TOC or body translation.
        status["symbols"] = "failed"
        _LOG.warning("symbol-agent failed; classic translation will handle these blocks (%s: %s)", type(error).__name__, error)

    glossary_sources = {entry.source.casefold() for entry in user_glossary}
    seen: set[str] = set()
    book_terms: list[GlossaryEntry] = []
    try:
        symbol_entries = collect_symbols(document)
    except Exception as error:  # noqa: BLE001
        symbol_entries = []
        _LOG.warning("symbol-agent term collection failed; continuing without symbol terms (%s: %s)", type(error).__name__, error)
    for entry in symbol_entries:
        source = _entry_source(entry)
        target = str(symbol_mapping.get(_entry_id(entry)) or "").strip()
        key = source.casefold()
        if not source or not target or _entry_kind(entry) == "group" or key in glossary_sources or key in seen:
            continue
        seen.add(key)
        book_terms.append(GlossaryEntry(
            source=source,
            target=target,
            level="preferred",
            match_mode="case_insensitive",
            note="symbol table description",
        ))

    status["fixed_translations"] = len(fixed)
    status["symbol_terms"] = len(book_terms)
    return TocAgentPreparation(fixed, book_terms, status)


def annotate_document_with_fixed_translations(document: dict, fixed: dict[str, str]) -> int:
    """Attach agent output to source blocks so the existing payload bridge carries it opt-in."""
    if not fixed:
        return 0
    count = 0
    for page in document.get("pages") or []:
        for block in page.get("blocks") or []:
            block_id = str(block.get("block_id") or "") if isinstance(block, dict) else ""
            translation = str(fixed.get(block_id) or "").strip()
            if not translation:
                continue
            metadata = block.setdefault("metadata", {})
            if not isinstance(metadata, dict):
                metadata = {}
                block["metadata"] = metadata
            metadata["fixed_translation"] = translation
            metadata["fixed_translation_source"] = "toc_agent"
            count += 1
    return count


def apply_fixed_translations(page_payloads: dict[int, list[dict]]) -> int:
    """Apply fixed values through the translation payload's single writer."""
    translated_count = 0
    for items in page_payloads.values():
        translated: dict[str, dict[str, Any]] = {}
        for item in items:
            metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
            value = str(metadata.get("fixed_translation") or "").strip()
            if not value or metadata.get("fixed_translation_source") != "toc_agent":
                continue
            if not item.get("should_translate", True):
                continue
            item_id = str(item.get("item_id") or "")
            if not item_id:
                continue
            translated[item_id] = {
                "decision": "translate",
                "translated_text": value,
                "final_status": "translated",
                "translation_diagnostics": {
                    "route_path": ["toc_agent"],
                    "fixed_translation_source": "toc_agent",
                },
            }
        if translated:
            apply_translated_text_map(items, translated)
            translated_count += len(translated)
    return translated_count


__all__ = [
    "DEFAULT_TOC_MODE",
    "TOC_MODES",
    "TOC_CONTEXT_ENV",
    "TOC_CONTEXT_MODES",
    "TocAgentPreparation",
    "annotate_document_with_fixed_translations",
    "apply_fixed_translations",
    "normalize_toc_mode",
    "prepare_toc_agent",
]
