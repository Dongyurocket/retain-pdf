from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest import mock

import pytest
import requests


REPO_SCRIPTS_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_SCRIPTS_ROOT))

from foundation.shared.prompt_loader import load_prompt
from services.pipeline_shared.direct_typst_math import escape_currency
from services.pipeline_shared.direct_typst_math import has_balanced_unescaped_dollars
from services.translation.core.payload.parts.result_entries import salvage_reasoning_leak
from services.translation.core.terms import AbbreviationEntry
from services.translation.core.terms import GlossaryEntry
from services.translation.core.terms import extract_abbreviation_entries_from_texts
from services.translation.core.terms import extract_abbreviations
from services.translation.core.terms import matched_glossary_entries
from services.translation.llm.providers.deepseek import client as deepseek_client
from services.translation.llm.providers.deepseek import translation_client
from services.translation.llm.shared.cache import cache_key_for_item
from services.translation.llm.shared.control_context import build_translation_control_context
from services.translation.llm.shared.orchestration.common import single_item_http_retry_attempts
from services.translation.llm.shared.orchestration.common import split_sentences
from services.translation.llm.shared.orchestration.direct_typst import translate_direct_typst_plain_text_with_retries
from services.translation.llm.shared.orchestration.sentence_level import sentence_level_fallback
from services.translation.llm.shared.prompt_building import build_single_item_fallback_messages
from services.translation.llm.shared.response_parsing import extract_single_item_translation_text
from services.translation.llm.shared.stage_options import translation_options_extra_body
from services.translation.llm.validation.english_residue import looks_like_mixed_english_residue_output
from services.translation.llm.validation.errors import EmptyTranslationError
from services.translation.llm.validation.errors import MathDelimiterError
from services.translation.llm.validation.errors import TruncatedTranslationError
from services.translation.llm.validation.quality import review_translation_item
from services.translation.services.context.windows import annotate_translation_context_windows
from services.translation.services.context.windows import build_translation_context_windows
from services.translation.services.finalization.untranslated import recover_blocking_untranslated_items
from services.translation.services.postprocess import garbled_reconstruction
from services.translation.workflow.batching.batching import _build_translation_batches
from services.translation.workflow.batching.batching import _effective_translation_batch_size
from services.translation.workflow.execution import TranslationExecutionRequest
from services.translation.workflow.execution_plan import build_translation_execution_plan
from services.translation.workflow.phases import repair as repair_phase


class _DummyResponse:
    def __init__(self, *, status_code: int = 200, json_data: dict | None = None, chunks: list[bytes] | None = None):
        self.status_code = status_code
        self.reason = "OK" if status_code < 400 else "Bad Request"
        self.url = "https://example.test/v1/chat/completions"
        self.headers = {"Content-Type": "application/json" if chunks is None else "text/event-stream"}
        self._json_data = json_data or {"choices": [{"message": {"content": "中文译文"}}]}
        self._chunks = chunks
        self.text = json.dumps(self._json_data, ensure_ascii=False)

    def json(self):
        return self._json_data

    def iter_content(self, chunk_size: int = 8192):
        del chunk_size
        for chunk in self._chunks or []:
            yield chunk


class _DummySession:
    def __init__(self, responses):
        self._responses = list(responses)
        self.calls: list[dict] = []

    def post(self, url, *, headers, json, timeout, stream):
        self.calls.append(
            {
                "url": url,
                "headers": headers,
                "json": dict(json),
                "timeout": timeout,
                "stream": stream,
            }
        )
        next_item = self._responses.pop(0)
        if isinstance(next_item, Exception):
            raise next_item
        return next_item


def test_timeout_seconds_scales_and_caps_main_chain_requests(monkeypatch) -> None:
    session = _DummySession([_DummyResponse(), _DummyResponse(), _DummyResponse()])
    monkeypatch.setattr(deepseek_client, "get_session", lambda: session)
    monkeypatch.setattr(deepseek_client, "_prewarm_dns", lambda *_a, **_k: None)

    with deepseek_client.active_llm_config_scope(timeout=300):
        deepseek_client.request_chat_content([{"role": "user", "content": "hi"}], timeout=35)
        deepseek_client.request_chat_content([{"role": "user", "content": "hi"}], timeout=120)
    with deepseek_client.active_llm_config_scope(timeout=60):
        deepseek_client.request_chat_content([{"role": "user", "content": "hi"}], timeout=75)

    assert session.calls[0]["timeout"] == 88
    assert session.calls[1]["timeout"] == 300
    assert session.calls[2]["timeout"] == 38


def test_max_retries_maps_to_attempts_and_respects_zero_retries(monkeypatch) -> None:
    assert deepseek_client.attempts_from_max_retries(0) == 1
    assert deepseek_client.attempts_from_max_retries(1) == 2
    assert deepseek_client.attempts_from_max_retries(2) == 3

    session = _DummySession([requests.Timeout("t1"), requests.Timeout("t2")])
    monkeypatch.setattr(deepseek_client, "get_session", lambda: session)
    monkeypatch.setattr(deepseek_client, "_prewarm_dns", lambda *_a, **_k: None)
    monkeypatch.setattr(deepseek_client, "_retry_after_delay", lambda *_a, **_k: (0.0, "test"))
    monkeypatch.setattr(deepseek_client.time, "sleep", lambda _s: None)

    with deepseek_client.active_llm_config_scope(max_attempts=deepseek_client.attempts_from_max_retries(0)):
        assert single_item_http_retry_attempts({"item_id": "a"}, context=build_translation_control_context()) == 1
        with pytest.raises(requests.Timeout):
            deepseek_client.request_chat_content([{"role": "user", "content": "hi"}], max_attempts=2)
    assert len(session.calls) == 1


def test_temperature_passthrough_locks_formula_and_structured_and_exempts_reasoning_models(monkeypatch) -> None:
    session = _DummySession([_DummyResponse(), _DummyResponse(), _DummyResponse(), _DummyResponse()])
    monkeypatch.setattr(deepseek_client, "get_session", lambda: session)
    monkeypatch.setattr(deepseek_client, "_prewarm_dns", lambda *_a, **_k: None)

    with deepseek_client.active_llm_config_scope(temperature=0.6):
        # Regular prose respects user temperature
        translation_client.translate_single_item_plain_text(
            {
                "item_id": "p1",
                "protected_source_text": "Simple prose sentence.",
                "math_mode": "direct_typst",
                "metadata": {"structure_role": "body"},
            },
            model="gpt-4.1",
            base_url="https://api.openai.com/v1",
        )
        # Formula-placeholder item stays locked at 0.0
        deepseek_client.request_chat_content(
            [{"role": "user", "content": "hi"}],
            model="gpt-4.1",
            base_url="https://api.openai.com/v1",
            temperature=0.0,
        )
        # Structured JSON stays locked at 0.0 even with default temp=0.2
        deepseek_client.request_chat_content(
            [{"role": "user", "content": "hi"}],
            model="gpt-4.1",
            base_url="https://api.openai.com/v1",
            temperature=0.2,
            response_format={"type": "json_object"},
        )
        # OpenAI reasoning models omit temperature completely
        deepseek_client.request_chat_content(
            [{"role": "user", "content": "hi"}],
            model="openai/gpt-5-mini",
            base_url="https://openrouter.ai/api/v1",
            temperature=0.6,
        )

    assert session.calls[0]["json"]["temperature"] == 0.6
    assert session.calls[1]["json"]["temperature"] == 0.0
    assert session.calls[2]["json"]["temperature"] == 0.2
    assert "temperature" not in session.calls[3]["json"]


def test_reasoning_effort_disabled_never_sends_literal_disabled(monkeypatch) -> None:
    session = _DummySession([_DummyResponse(), _DummyResponse(), _DummyResponse(), _DummyResponse()])
    monkeypatch.setattr(deepseek_client, "get_session", lambda: session)
    monkeypatch.setattr(deepseek_client, "_prewarm_dns", lambda *_a, **_k: None)

    cases = [
        ("gpt-5", "https://api.openai.com/v1"),
        ("qwen3-32b", "https://dashscope.aliyuncs.com/compatible-mode/v1"),
        ("glm-4.5", "https://open.bigmodel.cn/api/paas/v4"),
        ("deepseek-flash", "https://api.deepseek.com/v1"),
    ]
    for model, base_url in cases:
        deepseek_client.request_chat_content(
            [{"role": "user", "content": "hi"}],
            model=model,
            base_url=base_url,
            reasoning_effort="disabled",
        )

    assert session.calls[0]["json"].get("reasoning_effort") == "none"
    assert session.calls[1]["json"].get("enable_thinking") is False
    assert "reasoning_effort" not in session.calls[1]["json"]
    assert session.calls[2]["json"].get("thinking") == {"type": "disabled"}
    assert "reasoning_effort" not in session.calls[2]["json"]
    assert "reasoning_effort" not in session.calls[3]["json"]
    assert all(call["json"].get("reasoning_effort") != "disabled" for call in session.calls)


def test_allow_partial_export_excluded_from_extra_body() -> None:
    extra = translation_options_extra_body({"allow_partial_export": True, "bypass_cache": True, "custom_vendor_flag": 1})
    assert extra == {"custom_vendor_flag": 1}


def test_deepseek_client_strips_think_blocks_guards_none_sets_stream_options_and_caches_schema_400(monkeypatch) -> None:
    deepseek_client.clear_json_schema_capability_cache()
    monkeypatch.setattr(deepseek_client, "_prewarm_dns", lambda *_a, **_k: None)

    # 1. Strip <think>...</think> and guard None content in non-streaming mode
    session = _DummySession(
        [
            _DummyResponse(json_data={"choices": [{"message": {"content": "<think>step 1</think>\n真实译文。"}}]}),
            _DummyResponse(json_data={"choices": [{"message": {"content": None}}]}),
        ]
    )
    monkeypatch.setattr(deepseek_client, "get_session", lambda: session)
    out = deepseek_client.request_chat_content([{"role": "user", "content": "hi"}], max_attempts=1)
    assert out == "真实译文。"
    with pytest.raises(ValueError, match="did not contain any content"):
        deepseek_client.request_chat_content([{"role": "user", "content": "hi"}], max_attempts=1)

    # 2. Streaming mode includes stream_options.include_usage and strips <think>
    monkeypatch.setenv(deepseek_client.STREAM_RESPONSES_ENV, "true")
    sse_chunks = [
        b'data: {"choices":[{"delta":{"content":"<think>thinking</think>"}}]}\n',
        b'data: {"choices":[{"delta":{"content":"\xe6\xb5\x81\xe5\xbc\x8f\xe8\xaf\x91\xe6\x96\x87"}}]}\n',
        b'data: {"choices":[],"usage":{"prompt_tokens":10,"completion_tokens":5}}\n',
        b"data: [DONE]\n",
    ]
    stream_session = _DummySession([_DummyResponse(chunks=sse_chunks)])
    monkeypatch.setattr(deepseek_client, "get_session", lambda: stream_session)
    stream_out = deepseek_client.request_chat_content([{"role": "user", "content": "hi"}], max_attempts=1)
    assert stream_out == "流式译文"
    assert stream_session.calls[0]["json"]["stream_options"] == {"include_usage": True}
    monkeypatch.delenv(deepseek_client.STREAM_RESPONSES_ENV, raising=False)

    # 3. Process-wide cache of (base_url, model) json_schema 400 fallback
    schema = {"type": "json_schema", "json_schema": {"name": "demo", "schema": {"type": "object"}}}
    schema_session = _DummySession(
        [
            _DummyResponse(status_code=400, json_data={"error": "json_schema unsupported"}),
            _DummyResponse(json_data={"choices": [{"message": {"content": '{"ok": true}'}}]}),
            _DummyResponse(json_data={"choices": [{"message": {"content": '{"ok": true}'}}]}),
        ]
    )
    monkeypatch.setattr(deepseek_client, "get_session", lambda: schema_session)
    deepseek_client.request_chat_content(
        [{"role": "user", "content": "1"}],
        model="proxy-model",
        base_url="https://proxy.example.test/v1",
        response_format=schema,
    )
    deepseek_client.request_chat_content(
        [{"role": "user", "content": "2"}],
        model="proxy-model",
        base_url="https://proxy.example.test/v1",
        response_format=schema,
    )
    # First call: 400 on json_schema + fallback to json_object; second call goes straight to json_object!
    assert len(schema_session.calls) == 3
    assert schema_session.calls[0]["json"]["response_format"]["type"] == "json_schema"
    assert schema_session.calls[1]["json"]["response_format"] == {"type": "json_object"}
    assert schema_session.calls[2]["json"]["response_format"] == {"type": "json_object"}


def test_protocol_shell_hint_allows_normal_prose_with_decision_and_translations() -> None:
    prose = "在 Markov decision process 中，刚体 translations 不会改变 item_id 的几何拓扑。"
    assert extract_single_item_translation_text(prose, "p001-b001") == prose

    with pytest.raises(ValueError):
        extract_single_item_translation_text('{"translated_text": "broken', "p001-b001")


def test_salvage_reasoning_leak_checks_source_and_disables_aggressive_quote_cut() -> None:
    # Normal Chinese prose containing "按照规则" + "更简洁" + a quoted term must NOT be truncated!
    source = "According to the rules, a more concise form called 'normalized form' is used for all equations."
    normal_zh = "按照规则，所有方程都采用更简洁的表达，称为“规范形式”，以便在后续章节中进行统一推导。"
    cleaned, changed = salvage_reasoning_leak(normal_zh, source_text=source)
    assert changed is False
    assert cleaned == normal_zh

    # Genuine reasoning leak IS still salvaged
    leaky = "我选择更简洁的译法。因此输出：金属氧化物在高温下保持稳定。"
    cleaned_leak, changed_leak = salvage_reasoning_leak(leaky, source_text="Metal oxides remain stable at high temperature.")
    assert changed_leak is True
    assert cleaned_leak == "金属氧化物在高温下保持稳定。"


def test_direct_typst_three_blind_spots_fixed() -> None:
    # 1. Hard glossary placeholder mismatch is caught even in direct_typst mode
    item_hard_term = {
        "item_id": "p001-b001",
        "block_type": "text",
        "math_mode": "direct_typst",
        "metadata": {"structure_role": "body"},
        "translation_unit_protected_source_text": "We evaluate <t1-abc/> on the test set with $x > 0$.",
    }
    report = review_translation_item(
        item_hard_term,
        {"decision": "translate", "translated_text": "我们在测试集上评估模型，其中 $x > 0$。"},
    )
    assert any(issue.kind == "placeholder_inventory_mismatch" for issue in report.issues)

    # 2. Half-translated English residue is caught via clause/window alignment in direct_typst
    half_item = {
        "item_id": "p001-b002",
        "block_type": "text",
        "math_mode": "direct_typst",
        "metadata": {"structure_role": "body"},
        "translation_unit_protected_source_text": (
            "The experimental apparatus consists of a vacuum chamber connected to a laser source for excitation. "
            "After thermal annealing at high temperature, the samples exhibit significantly higher carrier mobility "
            "across all measured temperatures and show stable optical emission under continuous irradiation."
        ),
    }
    half_translated = (
        "实验装置由连接到激光源的真空腔室组成，用于激发样品。"
        "After thermal annealing at high temperature, the samples exhibit significantly higher carrier mobility "
        "across all measured temperatures and show stable optical emission under continuous irradiation."
    )
    assert looks_like_mixed_english_residue_output(half_item, half_translated) is True

    # 3. Currency symbols $50 / $12.59 do not trigger unbalanced math dollar errors
    assert escape_currency("The unit costs $50 or $12.59 per sample.") == r"The unit costs \$50 or \$12.59 per sample."
    assert has_balanced_unescaped_dollars("The unit costs $50 per sample.") is True
    assert has_balanced_unescaped_dollars("Price is $12.59 for $x^2 + 1$.") is True
    assert escape_currency("The field scales as $1 / r^{2}$.") == "The field scales as $1 / r^{2}$."
    assert has_balanced_unescaped_dollars("Broken formula $x + y without end") is False


def test_context_window_trims_before_from_tail_and_excludes_same_group() -> None:
    pages = {
        0: [
            {
                "item_id": "p0-b0",
                "page_idx": 0,
                "block_idx": 0,
                "block_type": "text",
                "source_text": "EARLIEST_PREFIX " + ("alpha " * 80),
            },
            {
                "item_id": "p0-b1",
                "page_idx": 0,
                "block_idx": 1,
                "block_type": "text",
                "source_text": "IMMEDIATE_PREVIOUS_NEIGHBOR_END.",
            },
            {
                "item_id": "p0-b2",
                "page_idx": 0,
                "block_idx": 2,
                "block_type": "text",
                "continuation_group": "cg-1",
                "source_text": "Group member one",
            },
            {
                "item_id": "p0-b3",
                "page_idx": 0,
                "block_idx": 3,
                "block_type": "text",
                "continuation_group": "cg-1",
                "source_text": "and group member two.",
            },
            {
                "item_id": "p0-b4",
                "page_idx": 0,
                "block_idx": 4,
                "block_type": "text",
                "source_text": "NEXT_AFTER_GROUP_START.",
            },
        ]
    }
    windows = build_translation_context_windows(pages, neighbors=2, text_limit=120)
    assert "IMMEDIATE_PREVIOUS_NEIGHBOR_END." in windows["p0-b2"].before
    assert windows["p0-b2"].before.startswith("...")
    # Same continuation group members must not appear in each other's before/after context
    assert "Group member one" not in windows["p0-b3"].before
    assert "and group member two." not in windows["p0-b2"].after
    assert "NEXT_AFTER_GROUP_START." in windows["p0-b2"].after
    # mode="off" clears context without building windows
    annotate_translation_context_windows(pages, mode="off")
    assert pages[0][2]["translation_context_before"] == ""


def test_split_sentences_protects_inline_math_and_abbreviations_and_restores_terms() -> None:
    text = "See Fig. 1 and Smith et al. (2020) for $f(x; \\theta) = 0$. The second sentence follows."
    parts = split_sentences(text)
    assert parts == [
        "See Fig. 1 and Smith et al. (2020) for $f(x; \\theta) = 0$.",
        "The second sentence follows.",
    ]

    # sentence_level_fallback restores runtime term tokens on the translate_unstructured branch
    item = {
        "item_id": "p1-b1",
        "block_type": "text",
        "metadata": {"structure_role": "body"},
        "protected_source_text": "Sentence one uses <t1-abc/>. Sentence two uses <t1-abc/>.",
        "translation_unit_protected_source_text": "Sentence one uses <t1-abc/>. Sentence two uses <t1-abc/>.",
        "protected_map": [
            {"token_tag": "<t1-abc/>", "token_type": "term", "original_text": "Q-Chem", "restore_text": "Q-Chem"}
        ],
        "translation_unit_protected_map": [
            {"token_tag": "<t1-abc/>", "token_type": "term", "original_text": "Q-Chem", "restore_text": "Q-Chem"}
        ],
    }
    ctx = build_translation_control_context(mode="sci")
    result = sentence_level_fallback(
        item,
        api_key="sk",
        model="demo",
        base_url="https://example.test/v1",
        request_label="test",
        context=ctx,
        diagnostics=None,
        translate_plain_fn=lambda *_a, **_k: (_ for _ in ()).throw(EmptyTranslationError("p1-b1")),
        translate_unstructured_fn=lambda sent_item, **_k: {
            sent_item["item_id"]: {"decision": "translate", "translated_text": "句译文含 <t1-abc/>。"}
        },
    )
    assert "<t1-abc/>" not in result["p1-b1"]["translated_text"]
    assert "Q-Chem" in result["p1-b1"]["translated_text"]


def test_cache_key_includes_all_runtime_and_context_dimensions() -> None:
    base_item = {
        "item_id": "p1-b1",
        "math_mode": "direct_typst",
        "source_text": "Energy conservation holds.",
        "translation_context_before": "Previous paragraph A.",
        "text_flow": "flow",
    }
    k_base = cache_key_for_item(base_item, model="m", base_url="https://example.test/v1")
    assert k_base != cache_key_for_item({**base_item, "math_mode": "placeholder"}, model="m", base_url="https://example.test/v1")
    assert k_base != cache_key_for_item({**base_item, "translation_context_before": "Different prev."}, model="m", base_url="https://example.test/v1")
    assert k_base != cache_key_for_item({**base_item, "text_flow": "preserve_lines"}, model="m", base_url="https://example.test/v1")
    with deepseek_client.active_llm_config_scope(temperature=0.7):
        k_temp = cache_key_for_item(base_item, model="m", base_url="https://example.test/v1")
    with deepseek_client.active_llm_config_scope(top_p=0.8):
        k_top_p = cache_key_for_item(base_item, model="m", base_url="https://example.test/v1")
    with deepseek_client.active_llm_config_scope(reasoning_effort="high"):
        k_effort = cache_key_for_item(base_item, model="m", base_url="https://example.test/v1")
    with repair_phase.repair_profile_scope("quality"):
        k_repair = cache_key_for_item(base_item, model="m", base_url="https://example.test/v1")
    assert len({k_base, k_temp, k_top_p, k_effort, k_repair}) == 5


def test_final_untranslated_recovery_groups_continuation_members_and_restores_context() -> None:
    member_1 = {
        "item_id": "p001-b001",
        "page_idx": 0,
        "block_idx": 1,
        "block_type": "text",
        "block_kind": "text",
        "raw_block_type": "text",
        "semantic_role": "body",
        "structure_role": "body",
        "math_mode": "direct_typst",
        "continuation_group": "cg-1",
        "translation_unit_id": "__cg__:cg-1",
        "translation_unit_kind": "group",
        "translation_unit_member_ids": ["p001-b001", "p001-b002"],
        "source_text": "First half of the SCF paragraph",
        "protected_source_text": "First half of the SCF paragraph",
        "translation_unit_protected_source_text": "First half of the SCF paragraph and second half with $x=1$.",
        "should_translate": True,
        "final_status": "failed",
        "translation_diagnostics": {"final_status": "failed"},
    }
    member_2 = {
        **member_1,
        "item_id": "p001-b002",
        "block_idx": 2,
        "source_text": "and second half with $x=1$.",
        "protected_source_text": "and second half with $x=1$.",
    }
    ctx = build_translation_control_context(
        mode="sci",
        domain_guidance="Quantum chemistry guidance.",
        glossary_entries=[GlossaryEntry(source="SCF", target="自洽场", level="preferred")],
    )
    captured_messages: list[list[dict[str, str]]] = []

    def _fake_request(messages, **_kwargs):
        captured_messages.append(messages)
        return "自洽场段落的前半部分以及带有 $x=1$ 的后半部分。"

    summary = recover_blocking_untranslated_items(
        {0: [member_1, member_2]},
        api_key="sk",
        model="demo",
        base_url="https://example.test/v1",
        request_chat_content_fn=_fake_request,
        translation_context=ctx,
    )

    assert len(captured_messages) == 1
    assert "Quantum chemistry guidance." in captured_messages[0][0]["content"]
    assert "direct_typst" in captured_messages[0][0]["content"]
    assert "自洽场" in captured_messages[0][1]["content"]
    assert summary.recovered_items == 2
    assert member_1["translated_text"] != member_2["translated_text"]
    assert member_1["translated_text"] + member_2["translated_text"] == "自洽场段落的前半部分以及带有 $x=1$ 的后半部分。"


def test_glossary_matches_initial_capital_and_plurals_and_extract_abbreviations_works() -> None:
    entries = [
        GlossaryEntry(source="neural network", target="神经网络", level="preferred"),
        GlossaryEntry(source="matrix", target="矩阵", level="preferred"),
        GlossaryEntry(source="cavity", target="腔体", level="preferred"),
        GlossaryEntry(source="process", target="过程", level="preferred"),
    ]
    matched = matched_glossary_entries(entries, "Neural networks use matrices, cavities, and processes.")
    assert {entry.source for entry in matched} == {"neural network", "matrix", "cavity", "process"}

    pairs = extract_abbreviations("We use Intersection over Union (IoU) and optical character recognition (OCR).")
    assert pairs == [("IoU", "Intersection over Union"), ("OCR", "optical character recognition")]
    abbr_entries = extract_abbreviation_entries_from_texts(["Optical character recognition (OCR) helps."])
    assert abbr_entries == [AbbreviationEntry(source="OCR", expansion="Optical character recognition", strategy="keep")]

    # Prompt cleanliness checks
    assert "[possibly inaccurate]" not in load_prompt("rule_profile_computational_chemistry.txt")
    assert "主动用 `$...$` 包裹" not in load_prompt("domain_inference_system.txt")


def test_batching_defaults_to_1_and_caps_explicit_batch_by_total_chars() -> None:
    ctx = build_translation_control_context()
    assert _effective_translation_batch_size(batch_size=0, model="m", base_url="u", translation_context=ctx) == 1
    assert _effective_translation_batch_size(batch_size=1, model="m", base_url="u", translation_context=ctx) == 1
    assert _effective_translation_batch_size(batch_size=4, model="m", base_url="u", translation_context=ctx) == 4

    long_body = ("This scientific paragraph explains experimental convergence behavior clearly. " * 12).strip()
    pending = [
        {
            "item_id": f"i{idx}",
            "block_type": "text",
            "source_text": long_body,
            "protected_source_text": long_body,
            "should_translate": True,
        }
        for idx in range(4)
    ]
    from services.translation.services.fast_path.keep_origin import _fast_path_keep_origin_result
    from services.translation.services.fast_path.keep_origin import _is_fast_path_keep_origin_item
    from services.translation.services.fast_path.keep_origin import _plan_item_view

    batches, _ = _build_translation_batches(
        pending,
        effective_batch_size=4,
        translation_context=ctx,
        is_fast_path_keep_origin_item_fn=_is_fast_path_keep_origin_item,
        fast_path_keep_origin_result_fn=_fast_path_keep_origin_result,
        plan_item_view_fn=_plan_item_view,
    )
    # 4 * ~900 chars = ~3600 > 2000 cap -> split into 2 safe batches of 2 items each
    assert [len(batch) for batch in batches] == [2, 2]


def test_direct_typst_math_delimiter_converges_to_single_repair_and_handles_truncation() -> None:
    item = {
        "item_id": "p1-b1",
        "block_type": "text",
        "math_mode": "direct_typst",
        "metadata": {"structure_role": "body"},
        "protected_source_text": "The Hamiltonian $H = T + V$ governs the system dynamics in the experiment.",
        "translation_unit_protected_source_text": "The Hamiltonian $H = T + V$ governs the system dynamics in the experiment.",
    }
    ctx = build_translation_control_context(mode="sci")
    plain_calls = 0
    repair_calls = 0

    def _fail_math(*_a, **_k):
        nonlocal plain_calls
        plain_calls += 1
        raise MathDelimiterError("p1-b1", source_text=item["protected_source_text"], translated_text="哈密顿量 $H = T + V")

    def _fail_repair(*_a, **_k):
        nonlocal repair_calls
        repair_calls += 1
        return None

    result = translate_direct_typst_plain_text_with_retries(
        item,
        api_key="sk",
        model="demo",
        base_url="https://example.test/v1",
        request_label="test",
        context=ctx,
        diagnostics=None,
        translator=lambda *_a, **_k: {},
        translate_plain_fn=_fail_math,
        translate_unstructured_fn=lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("unstructured must not run after MathDelimiterError")),
        sentence_level_fallback_fn=lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("fallback failed")),
        repair_math_delimiters_fn=_fail_repair,
    )
    assert plain_calls == 1
    assert repair_calls == 1
    assert result["p1-b1"]["final_status"] == "failed"

    # TruncatedTranslationError on unstructured path is caught cleanly instead of crashing
    trunc_result = translate_direct_typst_plain_text_with_retries(
        item,
        api_key="sk",
        model="demo",
        base_url="https://example.test/v1",
        request_label="test",
        context=ctx,
        diagnostics=None,
        translator=lambda *_a, **_k: {},
        translate_plain_fn=lambda *_a, **_k: (_ for _ in ()).throw(TruncatedTranslationError("p1-b1", ratio=0.05)),
        translate_unstructured_fn=lambda *_a, **_k: (_ for _ in ()).throw(TruncatedTranslationError("p1-b1", ratio=0.05)),
        sentence_level_fallback_fn=lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("fallback failed")),
    )
    assert trunc_result["p1-b1"]["final_status"] == "failed"


def test_repair_never_switches_provider_and_garbled_validates_before_restore(monkeypatch) -> None:
    monkeypatch.setattr(repair_phase, "get_api_key", lambda required=False: "sk-local-deepseek")
    runtime = repair_phase._garbled_reconstruction_runtime(
        api_key="sk-openai",
        model="gpt-4.1",
        base_url="https://api.openai.com/v1",
    )
    assert runtime.base_url == "https://api.openai.com/v1"
    assert runtime.model == "gpt-4.1"
    assert runtime.api_key == "sk-openai"
    assert runtime.provider_reason == "job_provider"

    # Garbled reconstruction validates before restoring placeholders, and does not count rejections
    item_with_formula = {
        "item_id": "p2-b1",
        "page_idx": 1,
        "block_kind": "text",
        "block_type": "text",
        "math_mode": "placeholder",
        "metadata": {"structure_role": "body"},
        "source_text": "The energy <f1-abc/> remains constant.",
        "protected_source_text": "The energy <f1-abc/> remains constant.",
        "protected_map": [{"token_tag": "<f1-abc/>", "token_type": "formula", "original_text": "E", "restore_text": "E"}],
        "formula_map": [{"placeholder": "<f1-abc/>", "formula_text": "E"}],
        "final_status": "failed",
    }
    accepted = garbled_reconstruction._apply_reconstruction([item_with_formula], "能量 <f1-abc/> 保持恒定。")
    assert accepted is True
    assert item_with_formula["translated_text"] == "能量 $E$ 保持恒定。"

    rejected_item = {**item_with_formula, "item_id": "p2-b2", "translated_text": "", "final_status": "failed"}
    rejected = garbled_reconstruction._apply_reconstruction([rejected_item], "能量保持恒定（丢了占位符）。")
    assert rejected is False
    assert rejected_item["final_status"] == "failed"


def test_agent_engine_skips_domain_inference_and_context_windows(monkeypatch, tmp_path: Path) -> None:
    doc = {
        "schema": "normalized_document_v1",
        "document_id": "demo",
        "source": {"provider": "paddle", "provider_version": "1.6", "pdf_path": "source.pdf"},
        "pages": [
            {
                "page_index": 0,
                "width": 600,
                "height": 800,
                "blocks": [
                    {
                        "block_id": "p001-b001",
                        "block_type": "text",
                        "sub_type": "body",
                        "bbox": [50, 50, 500, 120],
                        "text": "Optical character recognition (OCR) is evaluated.",
                        "policy": {"translate": True},
                    }
                ],
            }
        ],
    }
    source_json = tmp_path / "document.v1.json"
    source_json.write_text(json.dumps(doc), encoding="utf-8")
    source_pdf = tmp_path / "source.pdf"
    source_pdf.write_bytes(b"%PDF-1.4\n")
    monkeypatch.setattr(
        "services.translation.workflow.execution_plan.load_ocr_json_with_migration_report",
        lambda _path: (doc, {}),
    )

    called_infer = False

    def _forbid_infer(**_kwargs):
        nonlocal called_infer
        called_infer = True
        raise AssertionError("infer_domain_context must not run for engine=agent")

    monkeypatch.setattr("services.translation.llm.domain_context.infer_domain_context", _forbid_infer)
    plan = build_translation_execution_plan(
        TranslationExecutionRequest(
            source_json_path=source_json,
            output_dir=tmp_path / "out",
            api_key="sk",
            mode="sci",
            source_pdf_path=source_pdf,
            options={"engine": "agent"},
        )
    )
    assert called_infer is False
    assert plan.translation_context.context_mode == "off"
    assert plan.translation_context.abbreviation_entries == []

    # Classic engine extracts zero-LLM abbreviations and injects them on the user side
    classic_plan = build_translation_execution_plan(
        TranslationExecutionRequest(
            source_json_path=source_json,
            output_dir=tmp_path / "out-classic",
            api_key="sk",
            mode="fast",
            source_pdf_path=None,
            options={"engine": "classic"},
        )
    )
    assert [e.source for e in classic_plan.translation_context.abbreviation_entries] == ["OCR"]
    item_with_abbr = {
        "item_id": "p001-b001",
        "protected_source_text": "OCR improves accuracy.",
        "math_mode": "placeholder",
        "metadata": {"structure_role": "body"},
        "_scoped_terms_guidance": classic_plan.translation_context.scoped_to_source_texts(["OCR improves accuracy."]).dynamic_user_guidance,
    }
    messages = build_single_item_fallback_messages(
        item_with_abbr,
        domain_guidance=classic_plan.translation_context.prompt_system_guidance,
        mode="fast",
        response_style="plain_text",
    )
    assert "Optical character recognition" not in messages[0]["content"]
    assert "Optical character recognition" in messages[1]["content"]
