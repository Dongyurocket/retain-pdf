import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from dataclasses import replace
import json
import subprocess
import textwrap
import types

import pytest

from services.translation.artifacts import TranslationRunDiagnostics
from services.translation.llm.shared.control_context import TranslationControlContext
from services.translation.services.policy import TranslationPolicyConfig
from services.translation.workflow.execution import TranslationExecutionRequest
from services.translation.workflow.execution_plan import TranslationExecutionPlan
from services.translation.workflow.execution_runner import run_translation_execution_plan
from services.translation.core.ocr.json_extractor import extract_text_items
from services.translation.core.payload import load_translations
from services.translation.entrypoints.translate_only_pipeline import translation_options_extra_body


def _block(text: str, *, subtype: str = "body", role: str = "body", metadata: dict | None = None) -> dict:
    return {
        "type": "text",
        "sub_type": subtype,
        "bbox": [0, 0, 180, 20],
        "text": text,
        "lines": [],
        "segments": [],
        "layout_role": "paragraph",
        "semantic_role": role,
        "structure_role": role,
        "policy": {"translate": True, "translate_reason": "agent integration test"},
        "metadata": dict(metadata or {}),
    }


def _document() -> dict:
    return {
        "schema": "normalized_document_v1",
        "schema_version": "1.1",
        "document_id": "translation-agent-integration",
        "source": {"provider": "test", "provider_version": "test", "raw_files": {}},
        "page_count": 1,
        "pages": [{
            "page_index": 0,
            "width": 200.0,
            "height": 120.0,
            "unit": "pt",
            "blocks": [
                _block("A short fixed heading.", subtype="heading", role="heading", metadata={
                    "fixed_translation": "\u56fa\u5b9a\u6807\u9898",
                    "fixed_translation_source": "toc_agent",
                }),
                _block("The result is clear."),
            ],
        }],
        "derived": {},
        "markers": {},
    }


def _plan(tmp_path: Path, *, options: dict | None = None) -> tuple[TranslationExecutionRequest, TranslationExecutionPlan]:
    data = _document()
    text_items = extract_text_items(data, page_idx=0)
    fixed_translations = {text_items[0].item_id: "\u56fa\u5b9a\u6807\u9898"}
    policy = TranslationPolicyConfig(
        mode="fast",
        math_mode="direct_typst",
        enable_candidate_continuation_review=False,
    )
    context = TranslationControlContext(mode="fast", context_mode="off", glossary_mode="off", memory_mode="off")
    diagnostics = TranslationRunDiagnostics(
        provider_family="test",
        model="test-model",
        base_url="https://example.invalid/v1",
        configured_workers=1,
        configured_batch_size=1,
        configured_classify_batch_size=1,
    )
    plan = TranslationExecutionPlan(
        data=data,
        start=0,
        stop=0,
        page_indices=range(0, 1),
        policy_config=policy,
        translation_context=context,
        run_diagnostics=diagnostics,
        glossary_entries=[],
        fixed_translations=fixed_translations,
        agent_book_terms=[],
        agent_summary={"mode": "agent", "fixed_translations": 1},
    )
    request = TranslationExecutionRequest(
        source_json_path=tmp_path / "document.v1.json",
        output_dir=tmp_path / "translated",
        api_key="test-key",
        model="test-model",
        base_url="https://example.invalid/v1",
        options=options,
        force_full_reprocess=False,
    )
    return request, plan


def _install_fake_agent(monkeypatch, tmp_path: Path):
    from services.translation.services.agents import translation_agent_stage

    translation_agent_stage._ensure_agent_importable()
    from retainpdf_translation_agent.agent import format_answer
    from retainpdf_translation_agent_engine import agent_flow
    from retainpdf_translation_agent_engine.agent_openai import make_openai_transport

    calls: list[dict] = []

    def fake_openai_chat(messages: list[dict[str, str]], **kwargs) -> str:
        calls.append({"messages": messages, "kwargs": kwargs})
        payload = json.loads(messages[-1]["content"])
        translations = {
            block["id"]: "\u8fd9\u662f\u4e00\u4e2a\u6e05\u695a\u7684\u7ffb\u8bd1\u7ed3\u679c\u3002"
            for block in payload.get("blocks", [])
            if block.get("translate")
        }
        return format_answer(translations)

    transport = make_openai_transport(
        api_key="test-key",
        model="test-model",
        base_url="https://example.invalid/v1",
        chat=fake_openai_chat,
    )
    monkeypatch.setattr(agent_flow, "_connection_transport", lambda **kwargs: transport)
    monkeypatch.setattr(agent_flow, "AGENT_REQUEST_CACHE_DIR", tmp_path / "shared-agent-cache")
    monkeypatch.setattr(agent_flow, "run_page_policy_stage", lambda **kwargs: 0)
    return agent_flow, calls


def test_default_engine_remains_classic_and_never_calls_agent_stage(tmp_path: Path, monkeypatch) -> None:
    request, plan = _plan(tmp_path, options={})
    classic_calls: list[dict] = []
    from services.translation.workflow import book_flow

    def fake_classic(**kwargs):
        classic_calls.append(kwargs)
        return {}, []

    monkeypatch.setattr(book_flow, "translate_book_with_global_continuations", fake_classic)
    blocked = types.ModuleType("services.translation.services.agents.translation_agent_stage")
    blocked.run_translation_agent_stage = lambda **kwargs: pytest.fail("agent stage must not run by default")
    monkeypatch.setitem(sys.modules, blocked.__name__, blocked)

    result = run_translation_execution_plan(request, plan)

    assert len(classic_calls) == 1
    assert "translation_agent" not in result
    assert "translation_agent" not in result["translation_review"]


def test_agent_engine_writes_renderable_payload_preserves_fixed_text_and_records_summary(tmp_path: Path, monkeypatch) -> None:
    request, plan = _plan(tmp_path, options={"engine": "agent", "agent_structure": "page", "read_first": False, "review": False})
    _agent_flow, calls = _install_fake_agent(monkeypatch, tmp_path)
    from services.translation.workflow import book_flow

    monkeypatch.setattr(
        book_flow,
        "translate_book_with_global_continuations",
        lambda **kwargs: pytest.fail("classic engine must not run when engine=agent"),
    )

    result = run_translation_execution_plan(request, plan)

    page_path = result["output_dir"] / "page-001-deepseek.json"
    payload = load_translations(page_path)
    by_id = {item["item_id"]: item for item in payload}
    fixed_id = next(iter(plan.fixed_translations))
    translated_id = next(item_id for item_id in by_id if item_id != fixed_id)
    assert by_id[fixed_id]["translated_text"] == "\u56fa\u5b9a\u6807\u9898"
    assert by_id[translated_id]["translated_text"] == "\u8fd9\u662f\u4e00\u4e2a\u6e05\u695a\u7684\u7ffb\u8bd1\u7ed3\u679c\u3002"
    assert by_id[translated_id]["final_status"] == "translated"
    assert result["translation_agent"]["mode"] == "agent"
    assert result["translation_agent"]["status"] == "completed"
    assert result["translation_agent"]["requests"] == 1
    manifest = json.loads((result["output_dir"] / "translation-manifest.json").read_text(encoding="utf-8"))
    assert manifest["translation_agent"]["status"] == "completed"
    assert len(calls) == 1


def test_force_full_reprocess_ignores_agent_progress_and_request_cache(tmp_path: Path, monkeypatch) -> None:
    options = {"engine": "agent", "agent_structure": "page", "read_first": False, "review": False}
    request, plan = _plan(tmp_path, options=options)
    _agent_flow, calls = _install_fake_agent(monkeypatch, tmp_path)
    from services.translation.workflow import book_flow

    monkeypatch.setattr(book_flow, "translate_book_with_global_continuations", lambda **kwargs: pytest.fail("classic path"))
    first = run_translation_execution_plan(request, plan)
    assert first["translation_agent"]["requests"] == 1
    assert len(calls) == 1

    second = run_translation_execution_plan(replace(request, force_full_reprocess=True), plan)

    assert second["translation_agent"]["request_cache"] == "bypassed"
    assert second["translation_agent"]["cached_requests"] == 0
    assert len(calls) == 2
    assert (tmp_path / "shared-agent-cache").exists()


def test_translation_options_never_leak_agent_control_keys_to_extra_body() -> None:
    options = {
        "engine": "agent",
        "agent_structure": "page",
        "read_first": False,
        "review": True,
        "split_review": False,
        "bypass_cache": True,
        "toc": "agent",
        "tables": "agent",
        "top_p": 0.7,
        "custom_provider_flag": "keep",
    }

    assert translation_options_extra_body(options) == {
        "top_p": 0.7,
        "custom_provider_flag": "keep",
    }


def test_importing_translation_agent_core_loads_no_third_party_modules() -> None:
    package_root = Path(__file__).resolve().parents[4] / "translation-agent"
    script = textwrap.dedent(
        """
        import sys
        import sysconfig
        from pathlib import Path
        sys.path.insert(0, sys.argv[1])
        third_party_roots = [
            Path(value).resolve()
            for key, value in sysconfig.get_paths().items()
            if key in {"purelib", "platlib"} and value
        ]
        before = set(sys.modules)
        import retainpdf_translation_agent
        imported = set(sys.modules) - before
        third_party = []
        for name in imported:
            module = sys.modules.get(name)
            origin = getattr(module, "__file__", None)
            if not origin:
                continue
            resolved = Path(origin).resolve()
            if any(root == resolved or root in resolved.parents for root in third_party_roots):
                third_party.append(name)
        assert not third_party, third_party
        assert "requests" not in sys.modules
        assert not any(name.startswith("services.") for name in sys.modules)
        """
    )
    subprocess.run([sys.executable, "-c", script, str(package_root)], check=True, capture_output=True, text=True)
