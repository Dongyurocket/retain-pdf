from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from services.translation.services.terms import GlossaryEntry
from services.translation.services.agents.toc_stage import annotate_document_with_fixed_translations
from services.translation.services.agents.toc_stage import apply_fixed_translations
from services.translation.services.agents.toc_stage import prepare_toc_agent
from services.translation.services.agents.tables_stage import TABLES_FILE_NAME
from services.translation.services.agents.tables_stage import build_table_model
from services.translation.services.agents.tables_stage import normalize_tables_mode
from services.translation.services.agents.tables_stage import translate_tables
from services.translation.workflow.page_range import resolve_page_range
from foundation.config.toc_mode import TOC_MODE_REFLOW
from foundation.config.toc_mode import resolve_toc_mode


def _block(block_id: str, text: str, role: str, *, metadata: dict | None = None, translate: bool = True) -> dict:
    return {
        "block_id": block_id,
        "type": "text",
        "structure_role": role,
        "content": {"kind": "text", "text": text},
        "text": text,
        "policy": {"translate": translate},
        "metadata": dict(metadata or {}),
    }


DOCUMENT = {
    "pages": [
        {"page_index": 0, "blocks": [
            _block("p001-b0000", "Contents", "heading"),
            _block("p001-b0001", "1 Analyzing the Audience", "toc_entry",
                   metadata={"toc_entry_number": "1", "toc_entry_level": 1}),
        ]},
        {"page_index": 1, "blocks": [
            _block("p002-b0000", "1 Analyzing the Audience", "heading"),
            _block("p002-b0001", "drag coefficient", "symbol_entry", metadata={
                "symbol_entry_kind": "symbol",
                "symbol_entry_description": "drag coefficient",
                "symbol_entry_symbol": "C_D",
                "symbol_entry_unit": "",
            }),
        ]},
    ]
}


class FakeChat:
    def __init__(self) -> None:
        self.calls: list[tuple[str, list[dict]]] = []

    def __call__(self, messages, *, purpose, response_format=None):
        from retainpdf_toc_agent import ChatResult

        self.calls.append((purpose, messages))
        payload = json.loads(messages[-1]["content"][messages[-1]["content"].find("{"):])
        translations = []
        for row in payload.get("entries", []):
            if purpose == "symbol_translate":
                target = {"drag coefficient": "阻力系数"}.get(row.get("description"), "保留")
            else:
                target = {"Analyzing the Audience": "分析受众"}.get(row.get("title"), "参考文献")
            translations.append({"k": row["k"], "zh": target})
        return ChatResult(json.dumps({"translations": translations}, ensure_ascii=False))


def test_toc_stage_fixes_entries_and_headings_and_delegates_symbol_terms(tmp_path: Path) -> None:
    document = json.loads(json.dumps(DOCUMENT))
    chat = FakeChat()
    prepared = prepare_toc_agent(
        document,
        output_dir=tmp_path,
        model="test-model",
        base_url="https://example.invalid/v1",
        api_key="test-key",
        glossary_entries=[],
        mode="agent",
        chat_fn=chat,
    )

    assert prepared.fixed_translations == {
        "p001-b0001": "1 分析受众",
        "p002-b0000": "1 分析受众",
        "p002-b0001": "阻力系数",
    }
    assert [(entry.source, entry.target) for entry in prepared.book_terms] == [("drag coefficient", "阻力系数")]
    assert [purpose for purpose, _ in chat.calls] == ["toc_translate", "symbol_translate"]
    assert annotate_document_with_fixed_translations(document, prepared.fixed_translations) == 3

    payloads = {
        page_index: [
            {"item_id": block["block_id"], "metadata": dict(block["metadata"]), "should_translate": True,
             "source_text": block["text"], "final_status": "", "translation_diagnostics": {}}
            for block in page["blocks"]
            if block["block_id"] in prepared.fixed_translations
        ]
        for page_index, page in enumerate(document["pages"])
    }
    assert apply_fixed_translations(payloads) == 3
    assert {item["translated_text"] for records in payloads.values() for item in records} == {
        "1 分析受众", "阻力系数"
    }
    assert all(item["final_status"] == "translated" for records in payloads.values() for item in records)


def _table_document() -> dict:
    return {"pages": [{"page_index": 0, "blocks": [{
        "block_id": "p001-b0001",
        "type": "table",
        "content": {"kind": "table", "text": "<table><tr><th>Name</th><th>Mass</th></tr><tr><td>sample</td><td>3 kg</td></tr></table>"},
    }]}]}


def _table_chat_with_one_correction(*, permanently_invalid: bool = False):
    calls = 0

    def chat(messages, *, purpose, response_format=None):
        nonlocal calls
        from retainpdf_table_agent import ChatResult

        calls += 1
        translations = {"r0c0": "名称", "r0c1": "质量", "r1c0": "样品"}
        translations["r1c1"] = "4 千克" if permanently_invalid or calls == 1 else "3 千克"
        return ChatResult(json.dumps({"action": "submit", "cells": translations}, ensure_ascii=False))

    return chat, lambda: calls


def test_table_stage_validates_cells_then_accepts_corrected_output(tmp_path: Path) -> None:
    document = _table_document()
    model = build_table_model(document["pages"][0]["blocks"][0])
    assert model is not None and model["n_rows"] == 2 and model["n_cols"] == 2
    chat, calls = _table_chat_with_one_correction()
    result = translate_tables(
        document=document,
        output_dir=tmp_path,
        api_key="test-key",
        model="test-model",
        base_url="https://example.invalid/v1",
        chat_fn=chat,
        mode="agent",
    )
    assert calls() == 2
    assert result["mode"] == "agent" and result["tables"] == 1
    record = json.loads((tmp_path / TABLES_FILE_NAME).read_text(encoding="utf-8"))["tables"][0]
    assert record["result"]["status"] == "translated"
    assert record["result"]["feedback_rounds"] == 1
    assert record["result"]["cells"]["r1c1"]["translation"] == "3 千克"


def test_table_agent_bad_cells_and_request_errors_keep_the_original(tmp_path: Path) -> None:
    bad_chat, _ = _table_chat_with_one_correction(permanently_invalid=True)
    bad_dir = tmp_path / "bad-cell"
    translate_tables(
        document=_table_document(), output_dir=bad_dir, api_key="k", model="m", base_url="u",
        chat_fn=bad_chat, mode="agent",
    )
    bad_record = json.loads((bad_dir / TABLES_FILE_NAME).read_text(encoding="utf-8"))["tables"][0]
    assert bad_record["result"]["status"] == "kept"
    assert bad_record["translated_html"] is None

    def broken_chat(*args, **kwargs):
        raise RuntimeError("offline")

    error_dir = tmp_path / "request-error"
    result = translate_tables(
        document=_table_document(), output_dir=error_dir, api_key="k", model="m", base_url="u",
        chat_fn=broken_chat, mode="agent",
    )
    error_record = json.loads((error_dir / TABLES_FILE_NAME).read_text(encoding="utf-8"))["tables"][0]
    assert result["tables"] == 1
    assert error_record["result"]["status"] == "kept"
    assert error_record["result"]["reason"].startswith("request_failed:")


def test_missing_table_structure_is_skipped_and_default_options_are_off(tmp_path: Path) -> None:
    calls = []
    document = {"pages": [{"blocks": [{"block_id": "table-1", "type": "table", "text": "unstructured table"}]}]}
    result = translate_tables(
        document=document, output_dir=tmp_path / "missing", api_key="", model="m", base_url="u",
        chat_fn=lambda *args, **kwargs: calls.append(1), mode="agent",
    )
    record = json.loads((tmp_path / "missing" / TABLES_FILE_NAME).read_text(encoding="utf-8"))["tables"][0]
    assert result["tables"] == 1 and record["result"]["reason"] == "missing_table_structure"
    assert calls == []

    toc_calls = []
    toc = prepare_toc_agent(
        DOCUMENT, output_dir=tmp_path / "off", model="m", base_url="u", api_key="",
        mode="off", chat_fn=lambda *args, **kwargs: toc_calls.append(1),
    )
    table = translate_tables(
        document=_table_document(), output_dir=tmp_path / "table-off", api_key="", model="m", base_url="u",
        chat_fn=lambda *args, **kwargs: toc_calls.append(1),
    )
    assert toc.summary["mode"] == table["mode"] == "off"
    assert toc_calls == []
    assert normalize_tables_mode(None) == "off"
    assert resolve_toc_mode() == TOC_MODE_REFLOW == "reflow"


def test_user_glossary_precedes_symbol_table_term(tmp_path: Path) -> None:
    document = json.loads(json.dumps(DOCUMENT))
    prepared = prepare_toc_agent(
        document,
        output_dir=tmp_path,
        model="test-model",
        base_url="https://example.invalid/v1",
        api_key="test-key",
        glossary_entries=[GlossaryEntry(source="drag coefficient", target="阻力系数")],
        mode="agent",
        chat_fn=FakeChat(),
    )
    assert prepared.book_terms == []



def test_toc_and_symbol_agent_exceptions_fall_back_to_classic_translation(tmp_path: Path, monkeypatch) -> None:
    import retainpdf_toc_agent_engine as engine

    def broken(*args, **kwargs):
        raise RuntimeError("offline")

    monkeypatch.setattr(engine, "toc_fixed_translations", broken)
    monkeypatch.setattr(engine, "symbol_fixed_translations", broken)
    prepared = prepare_toc_agent(
        DOCUMENT,
        output_dir=tmp_path,
        model="test-model",
        base_url="https://example.invalid/v1",
        api_key="test-key",
        mode="agent",
        chat_fn=FakeChat(),
    )
    assert prepared.fixed_translations == {}
    assert prepared.summary["toc"] == prepared.summary["symbols"] == "failed"
