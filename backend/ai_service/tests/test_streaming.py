import json
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from fastapi.testclient import TestClient

import retainpdf_ai.app as app_module
from retainpdf_ai.agent import AskCancelledError, RetrievalAgent, assemble_streaming_message
from retainpdf_ai.app import build_app
from retainpdf_ai.config import Settings
from retainpdf_ai.tools import Tool, ToolRegistry


def _sse(obj) -> str:
    return "data: " + json.dumps(obj, ensure_ascii=False)


def test_assemble_streaming_pure_content_emits_each_delta():
    lines = [
        _sse({"choices": [{"delta": {"content": "选择"}}]}),
        _sse({"choices": [{"delta": {"content": "性来自"}}]}),
        _sse({"choices": [{"delta": {"content": "共轭 [1]"}}]}),
        "data: [DONE]",
        _sse({"choices": [{"delta": {"content": "被忽略"}}]}),  # [DONE] 之后不再处理
    ]
    deltas: list[str] = []
    message = assemble_streaming_message(iter(lines), deltas.append)

    # 审计 A3 后的新契约:前 64 字符先缓冲定性(防工具轮前言泄漏),
    # 短纯回答在流结束时合并补发——总文本不变,分片方式不再逐 piece 锁死
    assert "".join(deltas) == "选择性来自共轭 [1]"
    assert message["content"] == "选择性来自共轭 [1]"
    assert "tool_calls" not in message


def test_assemble_streaming_tool_calls_do_not_emit_deltas():
    lines = [
        _sse(
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "id": "call-1",
                                    "type": "function",
                                    "function": {"name": "search_", "arguments": '{"que'},
                                }
                            ]
                        }
                    }
                ]
            }
        ),
        _sse(
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {"index": 0, "function": {"name": "fulltext", "arguments": 'ry":"x"}'}}
                            ]
                        }
                    }
                ]
            }
        ),
        "data: [DONE]",
    ]
    deltas: list[str] = []
    message = assemble_streaming_message(iter(lines), deltas.append)

    assert deltas == []  # 工具调用轮绝不 emit answer_delta
    assert message["content"] == ""
    call = message["tool_calls"][0]
    assert call["id"] == "call-1"
    assert call["function"]["name"] == "search_fulltext"
    assert json.loads(call["function"]["arguments"]) == {"query": "x"}


def test_ask_endpoint_streams_answer_deltas(monkeypatch):
    pieces = ["选择", "性来自", "共轭 [1]"]
    full = "".join(pieces)

    def fake_build(settings, client=None, *, on_delta=None):
        def chat(messages, tools):  # 2 参契约:与非流式一致
            for piece in pieces:
                if on_delta is not None:
                    on_delta(piece)
            return {"role": "assistant", "content": full, "tool_calls": []}

        return chat

    monkeypatch.setattr(app_module, "build_deepseek_chat_fn", fake_build)

    agent = RetrievalAgent(ToolRegistry([]), lambda m, t: {"content": "", "tool_calls": []})
    settings = Settings(api_keys=frozenset({"test-key"}), llm_api_key="env-llm-key")
    client = TestClient(build_app(settings, agent=agent))

    with client.stream(
        "POST",
        "/v1/ask",
        json={"question": "为什么有选择性?", "stream": True},
        headers={"X-API-Key": "test-key"},
    ) as response:
        assert response.status_code == 200
        events = []
        for line in response.iter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[len("data: "):]))

    deltas = [event for event in events if event["type"] == "answer_delta"]
    assert [event["text"] for event in deltas] == pieces
    assert events[-1]["type"] == "done"
    assert events[-1]["answer"] == full
    assert "".join(event["text"] for event in deltas) == events[-1]["answer"]


def test_assemble_streaming_stops_when_cancel_event_is_set():
    cancel_event = threading.Event()
    consumed = 0

    def line_stream():
        nonlocal consumed
        for piece in ["第一段", "第二段", "第三段"]:
            consumed += 1
            yield _sse({"choices": [{"delta": {"content": piece}}]})
            if consumed == 1:
                cancel_event.set()
        yield "data: [DONE]"

    with pytest.raises(AskCancelledError):
        assemble_streaming_message(line_stream(), cancel_event=cancel_event)

    assert consumed == 2


def test_agent_ask_stops_before_next_round_when_cancelled():
    cancel_event = threading.Event()
    chat_calls = 0

    def tool_handler(args):
        cancel_event.set()
        return {"hits": []}

    registry = ToolRegistry(
        [
            Tool(
                name="search_fulltext",
                description="search",
                parameters={"type": "object", "properties": {}},
                handler=tool_handler,
            )
        ]
    )

    def chat(messages, tools):
        nonlocal chat_calls
        chat_calls += 1
        return {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "call-1",
                    "type": "function",
                    "function": {"name": "search_fulltext", "arguments": "{}"},
                }
            ],
        }

    agent = RetrievalAgent(registry, chat, max_tool_rounds=4)
    with pytest.raises(AskCancelledError):
        agent.ask("测试取消", cancel_event=cancel_event)

    assert chat_calls == 1


def test_sse_disconnect_sets_cancel_event_and_skips_further_rounds(monkeypatch):
    cancel_observed = threading.Event()
    started = threading.Event()
    rounds_run = 0

    class SlowMultiRoundAgent(RetrievalAgent):
        def __init__(self):
            pass

        def ask(
            self,
            question,
            *,
            document_id="",
            job_id="",
            on_event=None,
            chat_fn=None,
            history=None,
            cancel_event=None,
        ):
            nonlocal rounds_run
            rounds_run = 1
            if on_event is not None:
                on_event({"type": "tool", "round": 1, "tool": "search_fulltext", "arguments": {}})
            started.set()
            assert cancel_event is not None
            if cancel_event.wait(timeout=2.0):
                cancel_observed.set()
                raise AskCancelledError("client disconnected")
            rounds_run = 2
            raise AssertionError("cancel_event was not set after SSE disconnect")

    monkeypatch.setattr(
        app_module,
        "build_deepseek_chat_fn",
        lambda settings, client=None, *, on_delta=None, cancel_event=None: (lambda m, t: {}),
    )

    from starlette.requests import Request

    async def fake_is_disconnected(self):
        return started.is_set()

    monkeypatch.setattr(Request, "is_disconnected", fake_is_disconnected)

    settings = Settings(api_keys=frozenset({"test-key"}), llm_api_key="env-llm-key")
    client = TestClient(build_app(settings, agent=SlowMultiRoundAgent()))

    with client.stream(
        "POST",
        "/v1/ask",
        json={"question": "会中途断开的问题", "stream": True},
        headers={"X-API-Key": "test-key"},
    ) as response:
        assert response.status_code == 200
        for _ in response.iter_lines():
            if started.is_set():
                break

    assert cancel_observed.wait(timeout=2.0)
    assert rounds_run == 1
