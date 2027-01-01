from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_SCRIPTS_ROOT = Path(__file__).resolve().parents[2] / "scripts"
if str(REPO_SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_SCRIPTS_ROOT))

from foundation.shared.structured_errors import TranslationUnresolvedItemsError
from services.document_schema.adapters import adapt_payload_to_document_v1
from services.document_schema.providers import PROVIDER_MINERU
from services.document_schema.providers import PROVIDER_MINERU_CONTENT_LIST_V2
from services.document_schema.providers import PROVIDER_PADDLE
from services.document_schema.semantics import TRANSLATE_ACADEMIC_FOOTNOTES_ENV
from services.translation.artifacts.status import PARTIAL_EXPORT_MARKER
from services.translation.artifacts.status import has_repaired_translation_artifact
from services.translation.artifacts.status import is_blocking_untranslated
from services.translation.core.payload.parts.apply import apply_single_translated_entry
from services.translation.entrypoints.translate_only_pipeline import run_export_gate
from services.translation.llm.result_payload import result_entry
from services.translation.llm.shared.control_context import build_translation_control_context
from services.translation.llm.shared.orchestration.direct_typst_long_text import (
    translate_direct_typst_long_text_chunks,
)
from services.translation.llm.shared.response_parsing import extract_json_text
from services.translation.services.finalization.untranslated import _mark_final_dead_letter
from services.translation.services.policy.config import build_translation_policy_config
from services.translation.services.policy.payload_rules.policy_defaults import is_default_translatable_text_item
from services.translation.services.policy.payload_rules.policy_mutations import reset_policy_state


def _roundtrip_pages_via_json(path: Path, pages: dict[int, list[dict]]) -> dict[int, list[dict]]:
    path.parent.mkdir(parents=True, exist_ok=True)
    serialized = {str(k): v for k, v in pages.items()}
    path.write_text(json.dumps(serialized, ensure_ascii=False), encoding="utf-8")
    loaded = json.loads(path.read_text(encoding="utf-8"))
    return {int(k): v for k, v in loaded.items()}


# ---- P0-07 (P0-T2 & P0-T5): Strict export gate cannot be bypassed by legacy repair flags or cleaning ----


def test_p0_07_dead_letter_with_legacy_agent_repaired_still_blocks_strict_export_after_partial_export_and_reload(
    tmp_path: Path,
) -> None:
    """Reproduces Codex Counterexample #1:
    Dead-letter item carrying legacy agent_repaired=True goes through partial export,
    is serialized & reloaded from disk, and MUST STILL be blocked by strict run_export_gate!
    """
    translations_dir = tmp_path / "translated"
    artifacts_dir = tmp_path / "artifacts"
    translations_dir.mkdir(parents=True, exist_ok=True)
    artifacts_dir.mkdir(parents=True, exist_ok=True)

    item = {
        "item_id": "p001-b001",
        "page_idx": 0,
        "block_kind": "text",
        "source_text": "Unresolved scientific paragraph.",
        "protected_source_text": "Unresolved scientific paragraph.",
        "should_translate": True,
        "translated_text": "",
        "final_status": "failed",
        "translation_diagnostics": {
            "agent_repaired": True,  # legacy repair flag from an earlier attempt
        },
    }
    _mark_final_dead_letter(item, RuntimeError("upstream timeout"))
    assert item["translation_diagnostics"]["unresolved_dead_letter"] is True
    assert item["translation_diagnostics"]["dead_letter"] is True

    # Step 1: Opt-in partial export writes PARTIAL_EXPORT_MARKER + partial_export_marker=True
    pages = {0: [item]}
    partial_res = run_export_gate(
        {"translated_pages_map": pages},
        job_id="job-p0-07-dlq",
        translations_dir=translations_dir,
        artifacts_dir=artifacts_dir,
        allow_partial_export=True,
    )
    assert partial_res["partial_export"] is True
    assert item["partial_export_marker"] is True
    assert PARTIAL_EXPORT_MARKER in item["translated_text"]

    # Step 2: Serialize -> reload from JSON on disk
    reloaded_pages = _roundtrip_pages_via_json(tmp_path / "reloaded_dlq.json", pages)
    reloaded_item = reloaded_pages[0][0]
    assert has_repaired_translation_artifact(reloaded_item) is False
    assert is_blocking_untranslated(reloaded_item) is True

    # Step 3: Strict export gate MUST STILL BLOCK!
    with pytest.raises(TranslationUnresolvedItemsError):
        run_export_gate(
            {"translated_pages_map": reloaded_pages},
            job_id="job-p0-07-dlq",
            translations_dir=translations_dir,
            artifacts_dir=artifacts_dir,
            allow_partial_export=False,
        )

    # Step 4: Only a real successful new translation clears the blocking flags
    apply_single_translated_entry(
        reloaded_item,
        result_entry("translate", "已成功重新翻译的学术段落。", final_status="translated"),
    )
    assert reloaded_item.get("partial_export_marker") is None
    assert reloaded_item["translation_diagnostics"]["unresolved_dead_letter"] is False
    assert reloaded_item["translation_diagnostics"]["dead_letter"] is False
    strict_after_fix = run_export_gate(
        {"translated_pages_map": reloaded_pages},
        job_id="job-p0-07-dlq",
        translations_dir=translations_dir,
        artifacts_dir=artifacts_dir,
        allow_partial_export=False,
    )
    assert strict_after_fix["blocking_items"] == []


def test_p0_07_long_text_partial_failure_survives_neighbor_leak_cleaning_and_blocks_strict_export(
    tmp_path: Path,
) -> None:
    """Reproduces Codex Counterexample #2:
    Long paragraph has degraded_chunk_count=1 (retained failed origin chunk), then triggers
    _sanitize_neighbor_continuation_leak -> cleaning_reasons appended without overwriting
    blocking facts -> JSON roundtrip -> strict run_export_gate MUST STILL BLOCK!
    """
    translations_dir = tmp_path / "translated"
    artifacts_dir = tmp_path / "artifacts"
    translations_dir.mkdir(parents=True, exist_ok=True)
    artifacts_dir.mkdir(parents=True, exist_ok=True)

    sentence = "This long technical paragraph analyzes the variational energy functional carefully. "
    # Trailing incomplete clause (no terminal punctuation) so neighbor leak sanitization activates!
    long_source = (sentence * 70) + "where the coupling constant depends on"
    item = {
        "item_id": "p002-b001",
        "page_idx": 1,
        "block_type": "text",
        "block_kind": "text",
        "math_mode": "direct_typst",
        "source_text": long_source,
        "protected_source_text": long_source,
        "translation_unit_protected_source_text": long_source,
        "should_translate": True,
        "metadata": {"structure_role": "body"},
    }
    next_item = {
        "item_id": "p002-b002",
        "page_idx": 1,
        "block_type": "text",
        "block_kind": "text",
        "source_text": r"the auxiliary potential $\Psi_{next}(x)$ defined in section 3.",
        "protected_source_text": r"the auxiliary potential $\Psi_{next}(x)$ defined in section 3.",
    }

    calls = {"count": 0}

    def _translator(chunk_item, **_kwargs):
        calls["count"] += 1
        if calls["count"] == 2:
            raise RuntimeError("chunk 2 failure")
        if calls["count"] == 1:
            return {
                chunk_item["item_id"]: result_entry(
                    "translate",
                    r"该长段详细分析变分能量泛函并引入辅助势 $\Psi_{next}(x)$ 的相关定义。",
                )
            }
        return {
            chunk_item["item_id"]: result_entry("translate", "其余分块译文。"),
        }

    context = build_translation_control_context()
    split_result = translate_direct_typst_long_text_chunks(
        item,
        api_key="sk-test",
        model="deepseek-chat",
        base_url="https://api.deepseek.com/v1",
        request_label="",
        context=context,
        diagnostics=None,
        translator=_translator,
    )
    assert split_result is not None
    raw_entry = split_result["p002-b001"]
    assert raw_entry["translation_diagnostics"]["degraded_chunk_count"] == 1
    assert raw_entry["translation_diagnostics"]["retained_failed_origin_chunks"] is True

    # Apply entry with next_item so _sanitize_neighbor_continuation_leak runs!
    apply_single_translated_entry(item, raw_entry, next_item=next_item)
    diag = item["translation_diagnostics"]
    assert "neighbor_continuation_leak_trimmed" in diag.get("cleaning_reasons", [])
    assert diag["degradation_reason"] == "partial_chunk_origin_fallback"
    assert diag["retained_failed_origin_chunks"] is True
    assert diag["degraded_chunk_count"] == 1

    # JSON serialize -> reload -> strict export gate MUST STILL BLOCK!
    reloaded_pages = _roundtrip_pages_via_json(tmp_path / "reloaded_long.json", {1: [item]})
    assert is_blocking_untranslated(reloaded_pages[1][0]) is True
    with pytest.raises(TranslationUnresolvedItemsError):
        run_export_gate(
            {"translated_pages_map": reloaded_pages},
            job_id="job-p0-07-long",
            translations_dir=translations_dir,
            artifacts_dir=artifacts_dir,
            allow_partial_export=False,
        )


# ---- P1-T1: Valid JSON must NEVER rewrite prose \n/\t/\r into literal \neq / \text ----


def test_p1_t1_valid_json_preserves_prose_newlines_tabs_and_cr_without_latex_corruption() -> None:
    """Reproduces the exact Codex P1-T1 counterexample:
    Valid JSON containing newline + `eq = 1`, tab + `ext`, CR + `return`, and single currency `$5`.
    """
    original = {
        "translated_text": "第一行\neq = 1\n第二行\text示例\rreturn value\n价格为 $5\neq = 2"
    }
    valid_json = json.dumps(original, ensure_ascii=False)

    extracted = extract_json_text(valid_json)
    parsed = json.loads(extracted)
    assert parsed["translated_text"] == original["translated_text"]
    assert r"\neq" not in parsed["translated_text"]
    assert r"\text" not in parsed["translated_text"]
    assert r"\rreturn" not in parsed["translated_text"]

    # Inside explicit $...$ math, unescaped \neq, \text, \rho, \beta, \frac ARE still repaired
    corrupted_math_json = (
        '{"translated_text": "正文中换行\\neq = 1，但公式中 $a \\neq b, \\text{ok}, \\rho, \\beta, \\frac{1}{2}$ 应修复。"}'
        .replace("$a \\\\neq", "$a \\neq")
        .replace("\\\\text{ok}", "\\text{ok}")
        .replace("\\\\rho", "\\rho")
        .replace("\\\\beta", "\\beta")
        .replace("\\\\frac", "\\frac")
    )
    repaired_math = json.loads(extract_json_text(corrupted_math_json))["translated_text"]
    assert "正文中换行\neq = 1" in repaired_math
    assert r"$a \neq b, \text{ok}, \rho, \beta, \frac{1}{2}$" in repaired_math


def test_p1_t1_valid_json_between_two_currency_dollars_never_corrupts_cr_newline_or_tab() -> None:
    """Reproduces the exact Codex Re-audit #10 counterexamples:
    Valid JSON strings containing two currency amounts (`$100` / `$200`) bracketing
    `\\r` + letters, `\\n` + `eq = 1`, or `\\t` + `ext` must remain completely untouched,
    while genuine math formulas with unescaped `\\frac`/`\\theta`/`\\beta`/`\\rho`/`\\nu`
    continue to be repaired accurately.
    """
    counterexamples = [
        "The price is $100.\rNext quote is $200.",
        "The price is $100.\neq = 1\nNext quote is $200.",
        "The price is $100\neq = 1 and $200.",
        "The price is $100.\text value is $200.",
        "The price is $100\text $200.",
        "First $100.\rNext is $200, then $300.\neq = 1\text $400.",
    ]
    for original_text in counterexamples:
        valid_json = json.dumps({"translated_text": original_text}, ensure_ascii=False)
        extracted = extract_json_text(valid_json)
        assert extracted == valid_json
        assert json.loads(extracted)["translated_text"] == original_text

    # Mixed string: currency pairs bracketing prose \r / \n / \t alongside real broken math!
    # Raw JSON contains single JSON escapes for \rNext, \neq, \text between currency amounts,
    # and single unescaped backslashes for \frac, \theta, \beta, \rho, \nu in math.
    mixed_raw = (
        r'{"translated_text": '
        r'"The price is $100.\rNext quote is $200. '
        r'Cost $100.\neq = 1 and $100.\text $200. '
        r'Formula $\frac{a}{b} + \theta + \beta + \rho + \nu$ and $2\theta$."}'
    )
    mixed_repaired = json.loads(extract_json_text(mixed_raw))["translated_text"]
    assert "The price is $100.\rNext quote is $200." in mixed_repaired
    assert "Cost $100.\neq = 1 and $100.\text $200." in mixed_repaired
    assert r"Formula $\frac{a}{b} + \theta + \beta + \rho + \nu$ and $2\theta$." in mixed_repaired


# ---- P0-T1: Configurable ordinary academic footnote switch (default False, opt-in True) ----


def test_p0_t1_academic_footnote_toggle_defaults_false_and_allows_translation_when_enabled(
    monkeypatch,
) -> None:
    mineru_v1_payload = {
        "pdf_info": [
            {
                "page_size": [595.0, 842.0],
                "para_blocks": [
                    {
                        "type": "footnote",
                        "bbox": [40, 760, 500, 790],
                        "lines": [{"bbox": [40, 760, 500, 790], "spans": [{"type": "text", "content": "1 See supplementary proof.", "bbox": [40, 760, 500, 790]}]}],
                    },
                    {
                        "type": "page_header",
                        "bbox": [40, 20, 500, 40],
                        "lines": [{"bbox": [40, 20, 500, 40], "spans": [{"type": "text", "content": "Journal Header", "bbox": [40, 20, 500, 40]}]}],
                    },
                ],
            }
        ]
    }
    mineru_v2_payload = [
        [
            {"type": "footnote", "bbox": [40, 760, 500, 790], "content": {"footnote_content": [{"type": "text", "content": "1 See supplementary proof."}]}},
            {"type": "page_header", "bbox": [40, 20, 500, 40], "content": {"page_header_content": [{"type": "text", "content": "Journal Header"}]}},
        ]
    ]
    paddle_payload = {
        "layoutParsingResults": [
            {
                "prunedResult": {
                    "width": 595,
                    "height": 842,
                    "parsing_res_list": [
                        {"block_label": "footnote", "block_bbox": [40, 760, 500, 790], "block_content": "1 See supplementary proof."},
                        {"block_label": "header", "block_bbox": [40, 20, 500, 40], "block_content": "Journal Header"},
                    ],
                }
            }
        ]
    }

    # Default (conservative False)
    monkeypatch.delenv(TRANSLATE_ACADEMIC_FOOTNOTES_ENV, raising=False)
    for provider, payload in (
        (PROVIDER_MINERU, mineru_v1_payload),
        (PROVIDER_MINERU_CONTENT_LIST_V2, mineru_v2_payload),
        (PROVIDER_PADDLE, paddle_payload),
    ):
        doc = adapt_payload_to_document_v1(
            payload=payload,
            provider=provider,
            document_id=f"fn-default-{provider}",
            source_json_path=Path("raw.json"),
        )
        blocks = doc["pages"][0]["blocks"]
        fn_block = next(b for b in blocks if b["sub_type"] == "footnote")
        hdr_block = next(b for b in blocks if b["sub_type"] == "header")
        assert fn_block["policy"]["translate"] is False
        assert hdr_block["policy"]["translate"] is False

    # Policy config default is False
    default_cfg = build_translation_policy_config(mode="sci", skip_title_translation=False)
    assert default_cfg.translate_academic_footnotes is False
    fn_item = {
        "item_id": "p001-b001",
        "block_kind": "text",
        "normalized_sub_type": "footnote",
        "raw_block_type": "footnote",
        "layout_role": "footnote",
        "structure_role": "footnote",
        "policy_translate": False,
        "should_translate": False,
        "classification_label": "skip_footnote",
        "source_text": "1 See supplementary proof.",
    }
    assert is_default_translatable_text_item(fn_item) is False

    # Explicit opt-in True releases ordinary academic footnotes in both policy & normalization!
    enabled_cfg = build_translation_policy_config(
        mode="sci",
        skip_title_translation=False,
        translate_academic_footnotes=True,
    )
    assert enabled_cfg.translate_academic_footnotes is True
    assert is_default_translatable_text_item(fn_item, translate_academic_footnotes=True) is True
    payload_items = [dict(fn_item)]
    reset_policy_state(payload_items, translate_academic_footnotes=True)
    assert payload_items[0]["should_translate"] is True

    monkeypatch.setenv(TRANSLATE_ACADEMIC_FOOTNOTES_ENV, "1")
    for provider, payload in (
        (PROVIDER_MINERU, mineru_v1_payload),
        (PROVIDER_MINERU_CONTENT_LIST_V2, mineru_v2_payload),
        (PROVIDER_PADDLE, paddle_payload),
    ):
        doc = adapt_payload_to_document_v1(
            payload=payload,
            provider=provider,
            document_id=f"fn-enabled-{provider}",
            source_json_path=Path("raw.json"),
        )
        blocks = doc["pages"][0]["blocks"]
        fn_block = next(b for b in blocks if b["sub_type"] == "footnote")
        hdr_block = next(b for b in blocks if b["sub_type"] == "header")
        assert fn_block["policy"]["translate"] is True
        assert fn_block["policy"]["translate_reason"] == "provider_academic_footnote_enabled"
        assert hdr_block["policy"]["translate"] is False
