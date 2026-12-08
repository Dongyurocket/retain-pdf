"""Engine binding to the local translation client and parser."""
from __future__ import annotations

import base64
import pytest

from services.translation.llm.shared.response_parsing import extract_json_text as base_extract
import retainpdf_table_agent_engine.llm as engine_llm
from retainpdf_table_agent import ChatResult
from retainpdf_table_agent.json_text import extract_json_text as core_extract

SAMPLES = [
    '{"action":"submit","cells":{"r1c1":"\\u6e29\\u5ea6"}}',
    '```json\n{"action":"lookup_terms","terms":["yield"]}\n```',
    'prefix {"action":"submit","cells":{"r0c0":"\\u6837\\u54c1"}} suffix',
    '{"action":"submit","cells":{"r2c1":"$\\\\beta$ \\u503c"}}',
    '{"action":"submit","cells":{"r1c0":"Vue\\u2019s"}}',
]


@pytest.mark.parametrize("reply", SAMPLES)
def test_core_json_extraction_matches_the_local_parser(reply: str) -> None:
    assert core_extract(reply) == base_extract(reply)


def test_no_json_raises_in_both() -> None:
    for extract in (core_extract, base_extract):
        with pytest.raises(ValueError):
            extract("no json")


def test_chat_fn_returns_the_core_chat_result(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(engine_llm, "request_chat_content", lambda messages, **kwargs: '{"action":"submit","cells":{}}')
    chat = engine_llm.table_chat_fn(model="m", base_url="http://127.0.0.1:9", api_key="k")
    result = chat([{"role": "user", "content": "table"}], purpose="table_translate", response_format={"type": "json_object"})
    assert isinstance(result, ChatResult)
    assert result.content == '{"action":"submit","cells":{}}'


def test_structure_requests_use_the_local_stage_label(monkeypatch: pytest.MonkeyPatch) -> None:
    labels = []
    monkeypatch.setattr(engine_llm, "request_chat_content", lambda messages, **kwargs: labels.append(kwargs["request_label"]) or "{}")
    chat = engine_llm.table_chat_fn(model="m", base_url="http://127.0.0.1:9", api_key="k")
    chat([{"role": "user", "content": "table"}], purpose="table_structure")
    chat([{"role": "user", "content": "table"}], purpose="table_translate")
    assert labels == ["table-translate-structure", "table-translate"]


def test_screenshot_part_is_a_standard_data_url() -> None:
    fitz = pytest.importorskip("fitz")
    from retainpdf_table_agent_engine import table_screenshot_part

    document = fitz.open()
    page = document.new_page(width=400, height=300)
    page.insert_text((60, 80), "Sample Phase Mass")
    part = table_screenshot_part(page, [50, 60, 250, 120])
    url = part["image_url"]["url"]
    assert url.startswith("data:image/png;base64,")
    assert base64.b64decode(url.split(",", 1)[1])
