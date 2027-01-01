from __future__ import annotations

import importlib
import json
import subprocess
import sys
import threading
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
REPO_SCRIPTS_ROOT = REPO_ROOT / "backend" / "scripts"
AGENT_PKG_ROOT = REPO_ROOT / "backend" / "translation-agent"
for _path in (str(REPO_SCRIPTS_ROOT), str(AGENT_PKG_ROOT)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from foundation.shared.job_dirs import ensure_job_dirs
from foundation.shared.job_dirs import resolve_job_dirs
from foundation.shared.stage_specs import DOMAIN_PREWARM_STAGE_SCHEMA_VERSION
from foundation.shared.stage_specs import DomainPrewarmStageSpec
from foundation.shared.stage_specs import RENDER_STAGE_SCHEMA_VERSION
from foundation.shared.stage_specs import RenderStageSpec
from services.document_schema import postprocess_normalized_document
from services.document_schema.provider_adapters.paddle.adapter import build_paddle_document
from services.document_schema.provider_adapters.paddle.relations import _looks_like_metadata_text
from services.document_schema.provider_adapters.paddle.relations import classify_page_blocks
from services.translation.core.payload.formula_protection import protect_inline_formulas
from services.translation.core.payload.formula_protection import protect_inline_formulas_in_segments
from services.translation.core.payload.parts.group_split import split_group_protected_translation
from services.translation.core.terms.glossary import GlossaryEntry
from services.translation.core.terms.glossary import build_glossary_guidance
from services.translation.core.terms.glossary import normalize_glossary_entries
from services.translation.llm.providers.deepseek import translation_client
from services.translation.llm.shared.control_context import _BoundedTermScopeCache
from services.translation.llm.shared.control_context import build_translation_control_context
from services.translation.llm.shared.orchestration import batched_plain_single
from services.translation.llm.shared.orchestration.direct_typst_long_text import should_split_direct_typst_long_text
from services.translation.llm.shared.orchestration.direct_typst_recovery_handlers import (
    _direct_typst_validation_failure_payload,
)
from services.translation.llm.shared.orchestration.plain_text_retry_actions import try_raw_plain_text_fallback
from services.translation.llm.shared.orchestration.plain_text_retry_runtime import PlainTextRetryRuntime
from services.translation.llm.shared.response_parsing import extract_json_text
from services.translation.llm.validation.english_residue import looks_like_predominantly_english_output
from services.translation.llm.validation.english_residue import should_force_translate_body_text
from services.translation.llm.validation.quality import should_reject_keep_origin
from services.translation.services.agents.coordinator import TranslationAgentCoordinator
from services.translation.services.agents.repair_pipeline import run_agent_repair_pipeline
from services.translation.services.agents.runtime import TranslationAgentRuntime
from services.translation.services.agents.tables_stage import _table_context
from services.translation.services.agents.tables_stage import build_table_model
from services.translation.services.context.windows import annotate_translation_context_windows
from services.translation.services.context.windows import build_translation_context_windows
from services.translation.services.continuation.rules import first_word
from services.translation.services.continuation.rules import starts_like_continuation
from services.translation.services.policy import config as policy_config
from services.translation.services.terms.usage import summarize_glossary_usage


# ---- P1-T0: Normalized role coverage & direct_typst residue joint threshold ----


@pytest.mark.parametrize(
    ("raw_block_type", "layout_role", "semantic_role"),
    [
        ("abstract", "paragraph", "abstract"),
        ("title", "title", "unknown"),
        ("figure_caption", "caption", "unknown"),
        ("list", "list_item", "body"),
    ],
)
def test_p1_t0_normalized_text_roles_participate_in_validation_and_long_split(
    raw_block_type: str,
    layout_role: str,
    semantic_role: str,
) -> None:
    prose = (
        "This scientific study systematically evaluates the catalytic efficiency and thermal stability "
        "of layered transition metal oxides across wide operating temperatures."
    )
    item = {
        "item_id": f"p001-{raw_block_type}",
        "raw_block_type": raw_block_type,
        "block_type": raw_block_type,
        "block_kind": "text",
        "layout_role": layout_role,
        "semantic_role": semantic_role,
        "policy_translate": True,
        "math_mode": "direct_typst",
        "translation_unit_protected_source_text": prose,
    }
    assert should_force_translate_body_text(item) is True
    assert should_reject_keep_origin(item, "keep_origin") is True
    assert looks_like_predominantly_english_output(item, prose) is True

    long_item = {
        **item,
        "translation_unit_protected_source_text": (prose + " ") * 40,
    }
    assert should_split_direct_typst_long_text(long_item) is True

    failure = _direct_typst_validation_failure_payload(
        item,
        context=build_translation_control_context(),
        route_path=["block_level", "direct_typst", "failed"],
        degradation_reason="math_delimiter_unbalanced",
        error_code="MATH_DELIMITER_UNBALANCED",
    )
    assert failure[item["item_id"]]["final_status"] == "failed"


def test_p1_t0_policy_translate_false_excluded_from_force_translate() -> None:
    prose = (
        "This header text should never be forced into translation when normalized policy_translate is false."
    )
    item = {
        "item_id": "p001-b000",
        "raw_block_type": "text",
        "block_kind": "text",
        "policy_translate": False,
        "translation_unit_protected_source_text": prose,
    }
    assert should_force_translate_body_text(item) is False
    assert should_reject_keep_origin(item, "keep_origin") is False


def test_p1_t0_direct_typst_single_hanzi_does_not_bypass_residue_detection() -> None:
    prose = (
        "The neural network architecture achieves competitive generalization across multiple scientific benchmarks."
    )
    item = {
        "item_id": "p002-b004",
        "block_kind": "text",
        "policy_translate": True,
        "math_mode": "direct_typst",
        "translation_unit_protected_source_text": prose,
    }
    # Single Chinese prefix character with untranslated English prose must be detected.
    assert looks_like_predominantly_english_output(
        item,
        "图：The neural network architecture achieves competitive generalization across multiple scientific benchmarks.",
    )
    # Normal Chinese translation with inline math stays clean.
    assert not looks_like_predominantly_english_output(
        item,
        "该神经网络架构在多项科学基准测试中均取得了具有竞争力的泛化性能，且满足 $L_2$ 约束。",
    )


# ---- P1-T1: JSON LaTeX backslash repair on both success & failure paths ----


def test_p1_t1_extract_json_repairs_latex_commands_even_when_json_loads_succeeds() -> None:
    raw = (
        '{"translated_text": "计算公式 $\\frac{a}{b} + \\beta + \\theta + \\rho + \\nu$。\\n第二行说明 \\u4e2d\\u6587"}'
        .replace("\\\\frac", "\\frac")
        .replace("\\\\beta", "\\beta")
        .replace("\\\\theta", "\\theta")
        .replace("\\\\rho", "\\rho")
        .replace("\\\\nu", "\\nu")
    )
    # Verify raw string would silently parse with corrupted control chars via naive json.loads.
    naive = json.loads(raw)["translated_text"]
    assert "\x0c" in naive and "\x08" in naive

    fixed_json = extract_json_text(raw)
    parsed = json.loads(fixed_json)
    text = parsed["translated_text"]
    assert r"\frac{a}{b}" in text
    assert r"\beta" in text
    assert r"\theta" in text
    assert r"\rho" in text
    assert r"\nu" in text
    assert "\n第二行说明 中文" in text


def test_p1_t1_extract_json_repairs_invalid_escapes_and_stays_idempotent() -> None:
    raw = '{"translated_text": "参数 $\\alpha + \\underline{x} + \\frac{1}{2}$"}'
    broken = raw.replace("\\\\", "\\")
    parsed = json.loads(extract_json_text(broken))
    assert parsed["translated_text"] == r"参数 $\alpha + \underline{x} + \frac{1}{2}$"

    # Already properly escaped JSON must remain unchanged (no double-escaping).
    valid = json.dumps({"translated_text": r"公式 $\frac{1}{2}$" + "\n下一行"}, ensure_ascii=False)
    assert json.loads(extract_json_text(valid)) == json.loads(valid)


def test_p1_t1_extract_json_rejects_ambiguous_control_characters() -> None:
    ambiguous = '{"translated_text": "bad \\f1 control"}'
    with pytest.raises(ValueError):
        extract_json_text(ambiguous)


# ---- P1-T2: continuation first_word ----


def test_p1_t2_first_word_replaces_last_word_slice_bug() -> None:
    assert first_word("However, the results confirm our hypothesis.") == "however"
    assert first_word("The method and model are evaluated carefully.") == "the"
    assert first_word("1. However, this is a numbered heading") == ""
    assert starts_like_continuation("However, the experiment continued on page 2.") is True
    assert starts_like_continuation("The method and model are evaluated carefully.") is False


# ---- P1-T3: group_split prose weighting, monotonic anchors, no empty tail on unbalanced $ ----


def test_p1_t3_group_split_aligns_formula_weight_and_pins_monotonic_anchors() -> None:
    heavy_formula = r"$\frac{\partial \rho}{\partial t} + \nabla \cdot (\rho \mathbf{v}) = 0$"
    items = [
        {
            "item_id": "p001-b001",
            "math_mode": "direct_typst",
            "protected_source_text": f"The law {heavy_formula} holds.",
        },
        {
            "item_id": "p001-b002",
            "math_mode": "direct_typst",
            "protected_source_text": (
                "Under standard boundary conditions for smooth velocity fields, the conserved quantity "
                r"satisfies $\int_\Omega \rho \, dV = M$ over the entire domain."
            ),
        },
    ]
    translated = (
        f"守恒定律 {heavy_formula} 成立。在光滑速度场的标准边界条件下，守恒量在整个区域上满足 "
        r"$\int_\Omega \rho \, dV = M$。"
    )
    chunks = split_group_protected_translation(translated, items)
    assert len(chunks) == 2
    assert heavy_formula in chunks[0]
    assert r"$\int_\Omega \rho \, dV = M$" in chunks[1]
    assert chunks[0].strip() and chunks[1].strip()


def test_p1_t3_group_split_does_not_empty_subsequent_members_on_unbalanced_dollar() -> None:
    items = [
        {"item_id": "p001-b001", "math_mode": "direct_typst", "protected_source_text": "First half of the paragraph."},
        {"item_id": "p001-b002", "math_mode": "direct_typst", "protected_source_text": "Second half of the paragraph."},
    ]
    unbalanced = "这是段落的前半部分包含未闭合的 $x 记号，随后进入段落的后半部分用于继续阐述实验细节。"
    chunks = split_group_protected_translation(unbalanced, items)
    assert len(chunks) == 2
    assert chunks[0].strip() != ""
    assert chunks[1].strip() != ""


# ---- P1-T4: formula_protection, runtime term restore in raw fallback, simplified unstructured prompt ----


def test_p1_t4_formula_protection_nested_braces_display_math_and_end_currency() -> None:
    nested_text = r"The flux is \frac{\partial \mathbf{E}}{\partial t} in vacuum."
    protected, formula_map = protect_inline_formulas(nested_text)
    assert len(formula_map) == 1
    assert formula_map[0]["formula_text"] == r"\frac{\partial \mathbf{E}}{\partial t}"
    assert "<f1-" in protected

    display_text = "Energy satisfies $$E = mc^2$$ for a particle at rest."
    disp_protected, disp_map = protect_inline_formulas(display_text)
    assert len(disp_map) == 1
    assert disp_map[0]["formula_text"] == "$$E = mc^2$$"
    assert "<f1-" in disp_protected

    currency_text = "The kit costs $50"
    curr_protected, curr_map = protect_inline_formulas(currency_text)
    assert curr_map == []
    assert curr_protected == currency_text

    currency_range = "Prices increased from $20 to $50"
    range_protected, range_map = protect_inline_formulas(currency_range)
    assert range_map == []
    assert range_protected == currency_range


def test_p1_t4_merged_left_fragment_remains_protected() -> None:
    protected_text, formula_map, _ = protect_inline_formulas_in_segments(
        [
            {"type": "text", "content": "converted to"},
            {"type": "text", "content": "Ph(i-"},
            {"type": "inline_equation", "content": r"\mathrm { P r O } ) _ { 2 } S _ { \mathrm { i } } ^ { \mathrm { i } } \mathrm { H }"},
            {"type": "text", "content": "(11), traces of"},
        ]
    )
    assert len(formula_map) == 1
    assert "<f1-" in protected_text
    assert "Ph(i-" in formula_map[0]["formula_text"]


def test_p1_t4_raw_plain_text_fallback_restores_runtime_term_tokens() -> None:
    item = {
        "item_id": "p001-b001",
        "source_text": "We train GPT-5 on scientific PDFs.",
        "protected_source_text": "We train <t1-abc/> on scientific PDFs.",
        "translation_unit_protected_source_text": "We train <t1-abc/> on scientific PDFs.",
        "translation_unit_protected_map": [
            {
                "token_tag": "<t1-abc/>",
                "token_type": "term",
                "original_text": "GPT-5",
                "restore_text": "GPT-5",
            }
        ],
    }
    runtime = PlainTextRetryRuntime(
        translate_plain_fn=lambda *a, **k: {},
        translate_unstructured_fn=lambda *_a, **_k: {
            "p001-b001": {"decision": "translate", "translated_text": "我们在科学 PDF 上训练 <t1-abc/>。"}
        },
        unwrap_translation_shell_fn=lambda text, **_k: text,
        canonicalize_batch_result_fn=lambda _b, res: res,
        validate_batch_result_fn=lambda *_a, **_k: None,
        tagged_placeholder_path_fn=lambda *_a, **_k: {},
        sentence_level_fallback_fn=lambda *_a, **_k: {},
        log_placeholder_failure_fn=lambda *_a, **_k: None,
        is_transport_error_fn=lambda _exc: False,
    )
    result = try_raw_plain_text_fallback(
        item,
        api_key="k",
        model="m",
        base_url="https://example.test/v1",
        request_label="",
        context=build_translation_control_context(),
        diagnostics=None,
        plain_timeout_s=30,
        route_prefix=["block_level"],
        runtime=runtime,
    )
    assert "<t1-abc/>" not in result["p001-b001"]["translated_text"]
    assert result["p001-b001"]["translated_text"] == "我们在科学 PDF 上训练 GPT-5。"


def test_p1_t4_unstructured_retry_uses_simplified_prompt(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[list[dict[str, str]]] = []

    def _fake_request(messages, **_kwargs):
        captured.append(messages)
        return "这是一个简化提示词翻译测试。"

    monkeypatch.setattr(translation_client, "request_chat_content", _fake_request)
    item = {
        "item_id": "p001-b001",
        "block_type": "text",
        "math_mode": "direct_typst",
        "translation_unit_protected_source_text": "This is a simplified prompt test.",
    }
    result = translation_client.translate_single_item_plain_text_unstructured(
        item,
        api_key="k",
        model="m",
        base_url="https://example.test/v1",
        target_language_name="简体中文",
    )
    assert result["p001-b001"]["translated_text"] == "这是一个简化提示词翻译测试。"
    assert len(captured) == 1
    assert captured[0][1]["content"] == "This is a simplified prompt test."
    assert "Output ONLY the translated plain text" in captured[0][0]["content"]


# ---- P1-T5: Glossary preserve backfill, token cap, usage, and translation-agent ----


def test_p1_t5_glossary_preserve_backfill_token_cap_and_usage() -> None:
    entries = normalize_glossary_entries(
        [
            {"source": "RetainPDF", "target": "", "level": "preserve"},
            {"source": "Hartree-Fock", "target": "哈特里-福克", "level": "preferred"},
        ]
    )
    assert len(entries) == 2
    assert entries[0].source == "RetainPDF"
    assert entries[0].target == "RetainPDF"

    many_entries = normalize_glossary_entries(
        [{"source": f"TermName{i:03d}", "target": f"中文专业术语译名{i:03d}", "level": "preferred"} for i in range(60)]
    )
    capped = build_glossary_guidance(many_entries, max_tokens=120)
    assert capped != ""
    assert len(capped.splitlines()) < 62

    usage = summarize_glossary_usage(
        entries=[GlossaryEntry(source="RetainPDF", target="", level="preserve")],
        translated_pages_map={
            0: [
                {
                    "item_id": "p001-b001",
                    "source_text": "RetainPDF preserves PDF layout.",
                    "translated_text": "RetainPDF 保留 PDF 排版。",
                }
            ]
        },
    )
    assert usage["source_hit_entry_count"] == 1
    assert usage["target_hit_entry_count"] == 1
    assert usage["adopted_unit_count"] == 1


def test_p1_t5_translation_agent_match_mode_context_priority_and_locked_error() -> None:
    from retainpdf_translation_agent.checks import check_terms
    from retainpdf_translation_agent.context import build_context
    from retainpdf_translation_agent.contract import BlockInput
    from retainpdf_translation_agent.contract import PageInput
    from retainpdf_translation_agent.memory import APPROVED
    from retainpdf_translation_agent.memory import LOCKED
    from retainpdf_translation_agent.memory import Glossary
    from retainpdf_translation_agent.memory import glossary_from_entries

    glossary = glossary_from_entries(
        [
            {
                "source": "token",
                "target": "访问令牌",
                "level": "canonical",
                "match_mode": "exact",
                "context": "OAuth",
            },
            {
                "source": "token",
                "target": "词元",
                "level": "preferred",
                "match_mode": "case_insensitive",
                "context": "transformer",
            },
        ]
    )
    oauth_hits = glossary.lookup("The OAuth token expires quickly.", "")
    assert len(oauth_hits) == 1
    assert oauth_hits[0].target == "访问令牌"
    assert oauth_hits[0].match_mode == "exact"
    assert oauth_hits[0].context == "OAuth"

    # Case-sensitive exact match ignores "TOKEN" while matching "token".
    assert glossary.lookup("The OAuth TOKEN expires quickly.", "") == []
    # Context-matched transformer hit uses case_insensitive.
    tf_hits = glossary.lookup("Each transformer TOKEN is embedded.", "")
    assert len(tf_hits) == 1
    assert tf_hits[0].target == "词元"

    # Truncation priority strictly keeps LOCKED ahead of APPROVED even when APPROVED sorts earlier alphabetically.
    prio_glossary = Glossary()
    for i in range(20):
        prio_glossary.add(f"aaa_approved_{i:02d}", f"审定译名{i:02d}", status=APPROVED, reason="test")
    prio_glossary.add("zzz_locked_term", "强制锁定译名", status=LOCKED, reason="user")
    page_text = " ".join([f"aaa_approved_{i:02d}" for i in range(20)] + ["zzz_locked_term"])
    page = PageInput(page_label="1", chapter="c1", blocks=[BlockInput(id="b1", cls="paragraph", text=page_text, translate=True)])
    ctx = build_context(page, prio_glossary, budget=900)
    term_sources = [t["source"] for t in ctx.get("terms", [])]
    assert "zzz_locked_term" in term_sources
    assert term_sources[0] == "zzz_locked_term"

    # LOCKED violation is retryable error, while APPROVED violation stays warn.
    locked_issues = check_terms("Use zzz_locked_term here.", "这里使用错误译法。", ctx["terms"])
    assert any(i["code"] == "term_mismatch" and i["severity"] == "error" for i in locked_issues)
    approved_term = {"id": "t99", "source": "aaa_approved_00", "target": "审定译名00", "category": "term", "status": "approved"}
    approved_issues = check_terms("Use aaa_approved_00 here.", "这里使用错误译法。", [approved_term])
    assert any(i["code"] == "term_mismatch" and i["severity"] == "warn" for i in approved_issues)


# ---- P1-T6: context windows reading order & expanded connectors ----


def test_p1_t6_context_windows_use_continuation_reading_order_and_expanded_connectors() -> None:
    page_payloads = {
        0: [
            {
                "item_id": "left-1",
                "page_idx": 0,
                "block_idx": 0,
                "block_kind": "text",
                "layout_mode": "double",
                "layout_zone": "left_column",
                "bbox": [40, 100, 260, 160],
                "source_text": "Left column first paragraph.",
            },
            {
                "item_id": "right-1",
                "page_idx": 0,
                "block_idx": 1,
                "block_kind": "text",
                "layout_mode": "double",
                "layout_zone": "right_column",
                "bbox": [310, 100, 540, 160],
                "source_text": "Right column first paragraph.",
            },
            {
                "item_id": "left-2",
                "page_idx": 0,
                "block_idx": 2,
                "block_kind": "text",
                "layout_mode": "double",
                "layout_zone": "left_column",
                "bbox": [40, 200, 260, 260],
                "source_text": "However, these results contradict prior assumptions.",
            },
        ]
    }
    windows = build_translation_context_windows(page_payloads, neighbors=1)
    assert windows["left-2"].before == "Left column first paragraph."
    assert windows["left-2"].after == "Right column first paragraph."

    annotate_translation_context_windows(page_payloads, neighbors=1, mode="needed")
    assert page_payloads[0][2]["translation_context_before"] == "Left column first paragraph."


# ---- P1-T7: postprocess_normalized_document, reference_heading/start, metadata position, policy/config ----


def test_p1_t7_postprocess_reference_markers_metadata_position_and_policy_exports() -> None:
    # 1. Paddle reference heading retains structure_role="reference_heading" and markers.reference_start
    payload = {
        "layoutParsingResults": [
            {
                "prunedResult": {
                    "width": 600,
                    "height": 800,
                    "parsing_res_list": [
                        {
                            "block_label": "text",
                            "block_content": "Introduction paragraph.",
                            "block_bbox": [60, 120, 540, 200],
                        },
                    ],
                },
                "markdown": {"text": "", "images": {}},
            },
            {
                "prunedResult": {
                    "width": 600,
                    "height": 800,
                    "parsing_res_list": [
                        {
                            "block_label": "text",
                            "block_content": "This dataset is open access and funded by a national grant.",
                            "block_bbox": [60, 350, 540, 420],
                        },
                        {
                            "block_label": "text",
                            "block_content": "Copyright 2026 Example Press",
                            "block_bbox": [60, 720, 540, 760],
                        },
                    ],
                },
                "markdown": {"text": "", "images": {}},
            },
            {
                "prunedResult": {
                    "width": 600,
                    "height": 800,
                    "parsing_res_list": [
                        {
                            "block_label": "paragraph_title",
                            "block_content": "References",
                            "block_bbox": [60, 120, 200, 150],
                        },
                    ],
                },
                "markdown": {"text": "", "images": {}},
            },
        ],
        "dataInfo": {"pages": [{"width": 600, "height": 800}] * 3, "type": "paddle"},
    }
    doc = build_paddle_document(payload, "doc-p1-t7", Path("paddle.json"), "v1")
    # Middle of interior page 2 keeps body; bottom margin of page 2 is metadata.
    assert doc["pages"][1]["blocks"][0]["sub_type"] == "body"
    assert doc["pages"][1]["blocks"][1]["sub_type"] == "metadata"
    # Page 3 reference heading retains structure_role and markers.reference_start.
    ref_block = doc["pages"][2]["blocks"][0]
    assert ref_block["structure_role"] == "reference_heading"
    assert doc["markers"]["reference_start"] == {
        "page_index": 2,
        "block_id": ref_block["block_id"],
        "order": 0,
    }

    # Direct _looks_like_metadata_text position checks:
    assert not _looks_like_metadata_text(
        "This study is open access and funded by NSF.",
        page_index=2,
        page_count=10,
        bbox=[60, 350, 540, 420],
        page_height=800.0,
    )
    assert _looks_like_metadata_text(
        "This study is open access and funded by NSF.",
        page_index=9,
        page_count=10,
        bbox=[60, 350, 540, 420],
        page_height=800.0,
    )

    # postprocess_normalized_document attaches reference_start on non-paddle documents too.
    generic_doc = {
        "schema": "normalized_document_v1",
        "schema_version": "1.1",
        "document_id": "mineru-post",
        "page_count": 1,
        "pages": [
            {
                "page_index": 0,
                "width": 600.0,
                "height": 800.0,
                "unit": "pt",
                "blocks": [
                    {
                        "block_id": "p001-b0000",
                        "page_index": 0,
                        "order": 0,
                        "type": "text",
                        "sub_type": "title",
                        "layout_role": "title",
                        "structure_role": "title",
                        "bbox": [50, 50, 200, 80],
                        "text": "参考文献",
                        "tags": [],
                        "metadata": {},
                    }
                ],
            }
        ],
        "markers": {},
    }
    processed = postprocess_normalized_document(generic_doc)
    assert processed["pages"][0]["blocks"][0]["structure_role"] == "reference_heading"
    assert processed["markers"]["reference_start"]["block_id"] == "p001-b0000"

    # policy/config.py exports only valid symbols.
    for symbol in policy_config.__all__:
        assert hasattr(policy_config, symbol), f"missing exported symbol {symbol}"


# ---- P2-T1/T2 + Stage Spec ----


def test_p2_t1_batched_plain_single_aligns_cache_guidance_with_batch_context() -> None:
    batch_context = build_translation_control_context(
        glossary_entries=[
            GlossaryEntry(source="Alpha", target="阿尔法", level="preferred"),
            GlossaryEntry(source="Beta", target="贝塔", level="preferred"),
        ]
    )
    items = [
        {"item_id": "p001-b001", "source_text": "Alpha appears here.", "protected_source_text": "Alpha appears here."},
        {"item_id": "p001-b002", "source_text": "Beta appears here.", "protected_source_text": "Beta appears here."},
    ]
    scoped_batch_ctx = batch_context.scoped_to_batch(items)
    stored_guidances: list[str] = []

    def _fake_store(_batch, _result, **kwargs):
        stored_guidances.append(kwargs["domain_guidance"])

    def _fake_single(item, **_kwargs):
        return {item["item_id"]: {"decision": "translate", "translated_text": "译文", "final_status": "translated"}}

    batched_plain_single.translate_uncached_items_single(
        items,
        api_key="k",
        model="m",
        base_url="https://example.test/v1",
        request_label="",
        context=scoped_batch_ctx,
        diagnostics=None,
        single_item_translator=_fake_single,
        store_cached_batch_fn=_fake_store,
    )
    assert len(stored_guidances) == 2
    assert all(g == scoped_batch_ctx.cache_guidance for g in stored_guidances)


def test_p2_t1_control_context_reads_raw_source_and_bounds_lru_cache() -> None:
    ctx = build_translation_control_context(
        glossary_entries=[GlossaryEntry(source="Hartree-Fock", target="Hartree-Fock", level="preserve")]
    )
    item = {
        "item_id": "p001-b001",
        "source_text": "The Hartree-Fock energy converges.",
        "protected_source_text": "The <t1-abc/> energy converges.",
        "translation_unit_protected_source_text": "The <t1-abc/> energy converges.",
    }
    scoped = ctx.scoped_to_item(item)
    assert [entry.source for entry in scoped.glossary_entries] == ["Hartree-Fock"]

    lru = _BoundedTermScopeCache(max_entries=3)
    errors: list[Exception] = []

    def _worker(offset: int) -> None:
        try:
            for i in range(25):
                key = (f"k-{offset}-{i}",)
                lru.set(key, ([], []))
                _ = lru.get(key)
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=_worker, args=(t,)) for t in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert len(lru) <= 3


def test_p2_t2_repair_pipeline_covers_continuation_groups_and_verifies_issue_elimination() -> None:
    group_source = (
        "The self-consistent field procedure computes molecular orbitals before evaluating the final "
        "SCF energy across all grid points in the domain."
    )
    payload = [
        {
            "item_id": "p001-b001",
            "page_idx": 0,
            "block_type": "text",
            "block_kind": "text",
            "source_text": "The self-consistent field procedure computes molecular orbitals before",
            "protected_source_text": "The self-consistent field procedure computes molecular orbitals before",
            "translation_unit_protected_source_text": group_source,
            "continuation_group": "cg-10",
            "translation_unit_id": "__cg__:cg-10",
            "should_translate": True,
            "protected_map": [],
            "formula_map": [],
            "translation_unit_protected_map": [],
            "translation_unit_formula_map": [],
        },
        {
            "item_id": "p001-b002",
            "page_idx": 0,
            "block_type": "text",
            "block_kind": "text",
            "source_text": "evaluating the final SCF energy across all grid points in the domain.",
            "protected_source_text": "evaluating the final SCF energy across all grid points in the domain.",
            "translation_unit_protected_source_text": group_source,
            "continuation_group": "cg-10",
            "translation_unit_id": "__cg__:cg-10",
            "should_translate": True,
            "protected_map": [],
            "formula_map": [],
            "translation_unit_protected_map": [],
            "translation_unit_formula_map": [],
        },
    ]
    translated_results = {
        "p001-b001": {"decision": "translate", "translated_text": ""},
        "p001-b002": {"decision": "translate", "translated_text": ""},
    }
    glossary = [GlossaryEntry(source="SCF", target="自洽场", level="preferred")]
    coordinator = TranslationAgentCoordinator.from_control_context(
        build_translation_control_context(glossary_entries=glossary)
    )

    # First: LLM forgets required glossary term -> must be rejected because target issue remains.
    bad_summary = run_agent_repair_pipeline(
        payload=[dict(item) for item in payload],
        translated_results=translated_results,
        coordinator=coordinator,
        runtime=TranslationAgentRuntime(
            request_chat_content_fn=lambda *_a, **_k: json.dumps(
                {
                    "repaired_text": "该过程在计算网格点最终能量之前先计算分子轨道。",
                    "applied_issue_kinds": ["empty_translation", "glossary_term_missing"],
                    "confidence": 0.9,
                    "needs_manual_review": False,
                    "notes": "",
                },
                ensure_ascii=False,
            )
        ),
        glossary_entries=glossary,
    )
    assert bad_summary.candidate_items == 1
    assert bad_summary.repaired_items == 0
    assert bad_summary.failed_items == 1

    # Second: LLM repairs group and includes glossary term -> accepted and split across both members.
    good_summary = run_agent_repair_pipeline(
        payload=payload,
        translated_results=translated_results,
        coordinator=coordinator,
        runtime=TranslationAgentRuntime(
            request_chat_content_fn=lambda *_a, **_k: json.dumps(
                {
                    "repaired_text": "自洽场过程在评估区域内所有网格点的最终自洽场能量之前，先计算分子轨道。",
                    "applied_issue_kinds": ["empty_translation", "glossary_term_missing"],
                    "confidence": 0.95,
                    "needs_manual_review": False,
                    "notes": "",
                },
                ensure_ascii=False,
            )
        ),
        glossary_entries=glossary,
    )
    assert good_summary.candidate_items == 1
    assert good_summary.repaired_items == 1
    assert payload[0]["translated_text"].strip() != ""
    assert payload[1]["translated_text"].strip() != ""
    assert "自洽场" in payload[0]["group_translated_text"]


def test_p2_t2_tables_stage_non_latin_and_mineru_captions() -> None:
    block = {
        "block_id": "t1",
        "type": "table",
        "content": {
            "html": (
                "<table>"
                "<tr><th>Температура</th><th>온도</th><th>比較の表</th><th>中文</th><th>42.5</th></tr>"
                "</table>"
            )
        },
    }
    model = build_table_model(block)
    assert model is not None
    actions = [cell["suggested_action"] for cell in model["cells"]]
    assert actions == ["translate", "translate", "translate", "keep", "keep"]

    blocks = [
        {"block_id": "tb0", "type": "table", "sub_type": "table_body", "metadata": {"parent_block_id": ""}},
        {
            "block_id": "tb1",
            "type": "text",
            "sub_type": "table_caption",
            "text": "Table 1: MinerU caption after parent",
            "metadata": {"parent_block_id": "tb0"},
        },
        {
            "block_id": "tb2",
            "type": "table",
            "sub_type": "table_body",
            "content": {"html": "<table><tr><td>A</td></tr></table>"},
            "metadata": {"parent_block_id": "tb0"},
        },
        {
            "block_id": "tb3",
            "type": "text",
            "sub_type": "table_footnote",
            "text": "Note: measured at 300 K.",
            "metadata": {"parent_block_id": "tb0"},
        },
    ]
    ctx = _table_context(blocks, 2)
    assert "Table 1: MinerU caption after parent" in ctx.caption
    assert "Note: measured at 300 K." in ctx.footnotes


def test_p2_t2_agent_flow_sub_type_class_contains_five_new_keys() -> None:
    from retainpdf_translation_agent_engine.agent_flow import SUB_TYPE_CLASS

    for key in ("reference_entry", "code_block", "table_of_contents", "toc_entry", "symbol_entry"):
        assert key in SUB_TYPE_CLASS
        assert SUB_TYPE_CLASS[key] == key


def test_p2_stage_specs_render_url_domain_prewarm_and_strict_contract_check(tmp_path: Path) -> None:
    job_root = tmp_path / "job-stage-spec-check"
    ensure_job_dirs(resolve_job_dirs(job_root))
    source_pdf = job_root / "source" / "doc.pdf"
    source_pdf.write_bytes(b"%PDF-1.4\n")
    translations_dir = job_root / "translated"
    translations_dir.mkdir(parents=True, exist_ok=True)

    render_spec_path = job_root / "specs" / "render.spec.json"
    render_spec_path.parent.mkdir(parents=True, exist_ok=True)
    render_spec_path.write_text(
        json.dumps(
            {
                "schema_version": RENDER_STAGE_SCHEMA_VERSION,
                "stage": "render",
                "job": {"job_id": "job-1", "job_root": str(job_root), "workflow": "render"},
                "inputs": {"source_pdf": str(source_pdf), "translations_dir": str(translations_dir)},
                "params": {
                    "model": "deepseek-chat",
                    "base_url": "https://api.deepseek.com/v1",
                    "url": "https://api.deepseek.com/v1/chat/completions",
                    "credential_ref": "env:RETAIN_TRANSLATION_API_KEY",
                },
            }
        ),
        encoding="utf-8",
    )
    render_spec = RenderStageSpec.load(render_spec_path)
    assert render_spec.params.url == "https://api.deepseek.com/v1/chat/completions"

    prewarm_spec_path = job_root / "specs" / "domain-prewarm.spec.json"
    prewarm_spec_path.write_text(
        json.dumps(
            {
                "schema_version": DOMAIN_PREWARM_STAGE_SCHEMA_VERSION,
                "stage": "domain_prewarm",
                "job": {"job_id": "job-1", "job_root": str(job_root), "workflow": "book"},
                "inputs": {"source_pdf": str(source_pdf)},
                "params": {
                    "mode": "sci",
                    "model": "deepseek-chat",
                    "base_url": "https://api.deepseek.com/v1",
                    "url": "https://api.deepseek.com/v1/chat/completions",
                    "credential_ref": "env:RETAIN_TRANSLATION_API_KEY",
                    "no_cache": False,
                    "force_full_reprocess": False,
                },
            }
        ),
        encoding="utf-8",
    )
    prewarm_spec = DomainPrewarmStageSpec.load(prewarm_spec_path)
    assert prewarm_spec.stage == "domain_prewarm"
    assert prewarm_spec.params.url == "https://api.deepseek.com/v1/chat/completions"

    checker = REPO_SCRIPTS_ROOT / "devtools" / "check_stage_specs_contract.py"
    ok_proc = subprocess.run(
        [sys.executable, str(checker), "--strict", str(job_root / "specs")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert ok_proc.returncode == 0, ok_proc.stderr
    assert "checked=2 skipped=0" in ok_proc.stdout

    # Unknown spec file under --strict must fail (skipped > 0).
    (job_root / "specs" / "unknown-stage.spec.json").write_text("{}", encoding="utf-8")
    fail_proc = subprocess.run(
        [sys.executable, str(checker), "--strict", str(job_root / "specs")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert fail_proc.returncode == 1
    assert "skipped=1" in fail_proc.stderr
