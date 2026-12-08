"""Opt-in table translation adapter for table structures already present in document.v1."""
from __future__ import annotations

import json
import logging
import re
import sys
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable

from services.translation.services.terms import GlossaryEntry

_LOG = logging.getLogger(__name__)
TABLES_FILE_NAME = "tables.v1.json"
TABLES_SCHEMA = "tables.v1"
TABLE_MODES = frozenset({"off", "agent"})
_CJK_RE = re.compile(r"[\u3400-\u9fff]")
_LATIN_RE = re.compile(r"[A-Za-z]")


def normalize_tables_mode(value: Any) -> str:
    mode = str(value or "off").strip().lower()
    return mode if mode in TABLE_MODES else "off"


def _ensure_agent_importable() -> None:
    backend_root = Path(__file__).resolve().parents[5]
    package_root = backend_root / "table-agent"
    value = str(package_root)
    if value not in sys.path:
        sys.path.insert(0, value)


class _HtmlTableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[dict[str, Any]]] = []
        self._row: list[dict[str, Any]] | None = None
        self._cell: dict[str, Any] | None = None
        self._text: list[str] = []
        self._script_tags: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lowered = tag.lower()
        if lowered == "tr":
            self._row = []
        elif lowered in {"td", "th"}:
            self._cell = {"tag": lowered, "attrs": dict(attrs)}
            self._text = []
        elif lowered in {"sup", "sub"} and self._cell is not None:
            self._text.append(f"<{lowered}>")
            self._script_tags.append(lowered)

    def handle_endtag(self, tag: str) -> None:
        lowered = tag.lower()
        if lowered in {"sup", "sub"} and self._cell is not None:
            self._text.append(f"</{lowered}>")
            if self._script_tags:
                self._script_tags.pop()
        elif lowered in {"td", "th"} and self._cell is not None:
            self._cell["text"] = "".join(self._text).strip()
            assert self._row is not None
            self._row.append(self._cell)
            self._cell = None
            self._text = []
        elif lowered == "tr" and self._row is not None:
            if self._row:
                self.rows.append(self._row)
            self._row = None

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._text.append(data)


def _table_html(block: dict) -> str:
    content = block.get("content") if isinstance(block.get("content"), dict) else {}
    for candidate in (content.get("html"), content.get("text"), block.get("html"), block.get("text")):
        value = str(candidate or "")
        if "<table" in value.lower():
            return value
    return ""


def build_table_model(block: dict) -> dict[str, Any] | None:
    direct = block.get("table_model")
    if not isinstance(direct, dict):
        metadata = block.get("metadata") if isinstance(block.get("metadata"), dict) else {}
        direct = metadata.get("table_model")
    if isinstance(direct, dict) and isinstance(direct.get("cells"), list):
        model = dict(direct)
        model["block_id"] = str(block.get("block_id") or model.get("block_id") or "")
        return model

    source = _table_html(block)
    if not source:
        return None
    parser = _HtmlTableParser()
    try:
        parser.feed(source)
        parser.close()
    except Exception:
        return None
    if not parser.rows:
        return None

    occupied: set[tuple[int, int]] = set()
    cells: list[dict[str, Any]] = []
    n_cols = 0
    for row_index, row in enumerate(parser.rows):
        column = 0
        for raw in row:
            while (row_index, column) in occupied:
                column += 1
            attrs = raw["attrs"]
            try:
                rowspan = max(1, int(attrs.get("rowspan") or 1))
                colspan = max(1, int(attrs.get("colspan") or 1))
            except (TypeError, ValueError):
                rowspan = colspan = 1
            text = str(raw.get("text") or "").strip()
            header = raw["tag"] == "th"
            candidate = bool(_LATIN_RE.search(text)) and not _CJK_RE.search(text)
            cells.append({
                "id": f"r{row_index}c{column}",
                "row": row_index,
                "col": column,
                "rowspan": rowspan,
                "colspan": colspan,
                "text": text,
                "role": "header" if header else "data",
                "content_kind": "text" if text else "empty",
                "suggested_action": "translate" if candidate else "keep",
            })
            for delta_row in range(rowspan):
                for delta_col in range(colspan):
                    occupied.add((row_index + delta_row, column + delta_col))
            column += colspan
            n_cols = max(n_cols, column)
    return {
        "schema": "table.v1",
        "block_id": str(block.get("block_id") or ""),
        "n_rows": len(parser.rows),
        "n_cols": n_cols,
        "cells": cells,
        "issues": [],
    }


def _blocks_by_page(document: dict) -> list[tuple[int, list[dict]]]:
    result = []
    for index, page in enumerate(document.get("pages") or []):
        if isinstance(page, dict):
            result.append((int(page.get("page_index", index) or 0), list(page.get("blocks") or [])))
    return result


def _is_table(block: dict) -> bool:
    return str(block.get("type") or "").lower() == "table" or str(block.get("block_class") or "").lower() == "table"


def _table_context(blocks: list[dict], index: int):
    from retainpdf_table_agent import TableContext

    captions: list[str] = []
    footnotes: list[str] = []
    for block in reversed(blocks[max(0, index - 3):index]):
        if str(block.get("sub_type") or "") == "table_caption":
            captions.append(str(block.get("text") or ""))
            break
    for block in blocks[index + 1:index + 5]:
        role = str(block.get("sub_type") or "")
        if role == "table_footnote":
            footnotes.append(str(block.get("text") or ""))
        elif role == "table_caption" and not captions:
            captions.append(str(block.get("text") or ""))
        else:
            break
    return TableContext(caption=" ".join(" ".join(captions).split()), footnotes=" ".join(" ".join(footnotes).split()))


def _glossary_pairs(entries: list[Any] | None) -> list[tuple[str, str]]:
    pairs = []
    for entry in entries or []:
        source = str(getattr(entry, "source", "") or (entry.get("source") if isinstance(entry, dict) else "") or "").strip()
        target = str(getattr(entry, "target", "") or (entry.get("target") if isinstance(entry, dict) else "") or "").strip()
        if source and target:
            pairs.append((source, target))
    return pairs


def _read_json(path: Path) -> dict:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return payload if isinstance(payload, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json_atomic(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def translate_tables(
    *,
    document: dict,
    output_dir: Path,
    api_key: str,
    model: str,
    base_url: str,
    glossary_entries: list[GlossaryEntry] | None = None,
    chat_fn: Callable[..., Any] | None = None,
    mode: Any = "off",
) -> dict[str, Any]:
    """Translate parseable table cells, preserving each original table on any failure."""
    if normalize_tables_mode(mode) != "agent":
        return {"mode": "off"}
    _ensure_agent_importable()
    from retainpdf_table_agent import STATUS_KEPT
    from retainpdf_table_agent import TableResult
    from retainpdf_table_agent import TableTermMemory
    from retainpdf_table_agent import cache_key
    from retainpdf_table_agent import translate_table
    from retainpdf_table_agent import translated_table_html
    from retainpdf_table_agent_engine import table_chat_fn

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / TABLES_FILE_NAME
    old = _read_json(output_path)
    previous = {
        str(entry.get("cache_key")): entry
        for entry in old.get("tables", [])
        if isinstance(entry, dict) and entry.get("cache_key")
        and not str((entry.get("result") or {}).get("reason") or "").startswith("request_failed")
    }
    memory = TableTermMemory()
    memory.add_glossary(_glossary_pairs(glossary_entries))
    body_memory = _read_json(output_dir / "job-memory.json")
    for record in (body_memory.get("terms") or {}).values():
        if isinstance(record, dict) and record.get("prompt_eligible"):
            memory.add(str(record.get("key") or ""), str(record.get("value") or ""), origin="body")
    chat = chat_fn or table_chat_fn(model=model, base_url=base_url, api_key=api_key)
    engine = f"{model}@{base_url}"
    entries: list[dict[str, Any]] = []
    summary: Counter[str] = Counter()

    for page_index, blocks in _blocks_by_page(document):
        for index, block in enumerate(blocks):
            if not isinstance(block, dict) or not _is_table(block):
                continue
            table = None
            key = ""
            try:
                table = build_table_model(block)
                context = _table_context(blocks, index)
                if table is None:
                    result = TableResult(block_id=str(block.get("block_id") or ""), status=STATUS_KEPT,
                                         reason="missing_table_structure")
                else:
                    key = cache_key(table, context, engine=engine)
                    cached = previous.get(key)
                    if cached is not None:
                        result = TableResult.from_dict(cached.get("result") or {})
                        summary["cache_hits"] += 1
                    else:
                        result = translate_table(table, chat_fn=chat, memory=memory, context=context)
                        for cell_id, translation in result.translations().items():
                            cell = next((cell for cell in table.get("cells", []) if cell.get("id") == cell_id), None)
                            if cell is not None:
                                memory.add(str(cell.get("text") or ""), translation)
                result.cache_key = key
                translated_html = (
                    translated_table_html(table, result)
                    if table is not None and result.status == "translated"
                    else None
                )
            except Exception as error:  # noqa: BLE001 - any per-table failure preserves that source table.
                _LOG.warning("table-agent kept table %s after failure (%s: %s)", block.get("block_id", ""), type(error).__name__, error)
                result = TableResult(block_id=str(block.get("block_id") or ""), status=STATUS_KEPT,
                                     reason=f"request_failed:{type(error).__name__}", cache_key=key)
                translated_html = None
            summary["tables"] += 1
            summary[f"status:{result.status}"] += 1
            entries.append({
                "block_id": block.get("block_id"),
                "page_index": page_index,
                "cache_key": key,
                "model": table,
                "result": result.as_dict(),
                "translated_html": translated_html,
            })
            _write_json_atomic(output_path, {
                "schema": TABLES_SCHEMA,
                "engine": engine,
                "summary": dict(summary),
                "tables": entries,
            })
    _write_json_atomic(output_path, {
        "schema": TABLES_SCHEMA,
        "engine": engine,
        "summary": dict(summary),
        "tables": entries,
    })
    return {"mode": "agent", "path": str(output_path), **dict(summary)}


__all__ = ["TABLES_FILE_NAME", "TABLES_SCHEMA", "TABLE_MODES", "build_table_model", "normalize_tables_mode", "translate_tables"]
