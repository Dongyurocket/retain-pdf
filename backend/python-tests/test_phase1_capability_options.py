from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from foundation.config.render_options import apply_worker_render_options
from foundation.config.symbol_replace import resolve_symbol_replace_enabled
from foundation.config.toc_mode import resolve_toc_mode
from foundation.shared.stage_specs import BookStageSpec, ProviderStageSpec, RenderStageSpec, TranslateStageSpec
from services.rendering.output.rpr import engine_cli
from services.rendering.output.runtime_capabilities import probe_capabilities
from services.translation.llm.shared.stage_options import translation_options_extra_body
from services.translation.workflow.phases import repair


@pytest.mark.parametrize("kind,loader,section", [
    ("render", RenderStageSpec, "params"),
    ("translate", TranslateStageSpec, "params"),
    ("book", BookStageSpec, "render"),
    ("provider", ProviderStageSpec, "render"),
])
@pytest.mark.parametrize("explicit", [False, True])
def test_stage_fields_reach_real_render_consumers_with_legacy_env_fallback(tmp_path, monkeypatch, kind, loader, section, explicit):
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF-1.4\n")
    document = tmp_path / "document.v1.json"
    document.write_text("{}")
    translations = tmp_path / "translated"
    translations.mkdir()
    payload = {
        "schema_version": f"{kind}.stage.v1", "stage": kind,
        "job": {"job_id": "phase1", "job_root": str(tmp_path), "workflow": "book"},
        "inputs": {"source_pdf": str(source), "source_json": str(document), "translations_dir": str(translations)},
        "source": {"file_path": str(source)},
        "ocr": {"provider": "paddle"}, "translation": {}, "render": {}, "params": {},
    }
    if explicit:
        payload[section].update(toc_mode="replace", symbol_replace=False, rpr_font_weight=400)
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(payload))
    monkeypatch.setenv("RETAIN_TOC_MODE", "reflow")
    monkeypatch.setenv("RETAIN_SYMBOL_REPLACE", "true")
    monkeypatch.setenv("RETAIN_RPR_PDF_FONT_WEIGHT", "300")
    spec = loader.load(path)
    params = getattr(spec, section)
    apply_worker_render_options(params)
    assert resolve_toc_mode() == ("replace" if explicit else "reflow")
    assert resolve_symbol_replace_enabled() is not explicit
    # 400 requires no auxiliary weight files, so this tests the actual rpr consumer.
    if explicit:
        assert engine_cli.pdf_font_weight(SimpleNamespace(), []) == 400
    assert params.toc_mode == ("replace" if explicit else None)


@pytest.mark.parametrize("patch", [{"toc_mode": "other"}, {"symbol_replace": "false"}, {"rpr_font_weight": 350}])
def test_invalid_stage_fields_fail_before_changing_environment(patch, monkeypatch):
    monkeypatch.setenv("RETAIN_TOC_MODE", "reflow")
    with pytest.raises(ValueError):
        apply_worker_render_options(SimpleNamespace(**patch))
    assert resolve_toc_mode() == "reflow"


def test_repair_profile_is_request_scoped_and_never_leaks_to_provider(monkeypatch):
    monkeypatch.setenv(repair.REPAIR_PROFILE_ENV, "quality")
    assert repair._repair_profile() == "quality"
    with repair.repair_profile_scope("fast"):
        assert repair._repair_profile() == "fast"
        assert repair._garbled_reconstruction_enabled() is False
        assert repair._final_recovery_limit_from_env() == 4
        with repair.repair_profile_scope("quality"):
            assert repair._final_recovery_limit_from_env() == 64
        assert repair._repair_profile() == "fast"
    assert repair._repair_profile() == "quality"
    assert translation_options_extra_body({"repair_profile": "quality", "top_k": 10}) == {"top_k": 10}
    with pytest.raises(ValueError):
        with repair.repair_profile_scope("invalid"):
            pass


def test_execution_facade_applies_repair_profile_to_planning_and_execution(monkeypatch):
    from services.translation.workflow import execution
    profiles = []
    monkeypatch.setattr(execution, "build_translation_execution_plan", lambda request: profiles.append(repair._repair_profile()))
    monkeypatch.setattr(execution, "run_translation_execution_plan", lambda request, plan: profiles.append(repair._repair_profile()))
    execution.execute_translation_request(SimpleNamespace(options={"repair_profile": "quality"}))
    assert profiles == ["quality", "quality"]


def test_probe_uses_actual_runtime_resolver_and_lightweight_dependency_discovery(monkeypatch):
    monkeypatch.setattr(engine_cli, "resolve_engine_runtime", lambda: SimpleNamespace(node_version="22.8.0"))
    monkeypatch.setattr("importlib.util.find_spec", lambda name: object())
    result = probe_capabilities()
    assert result["render_engines"]["rpr_fit"] == {"available": True, "node_version": "22.8.0"}
    assert result["scan_ocr_installed"] is True
    def unavailable():
        raise engine_cli.RprEngineUnavailable("node_too_old", "node 20.19.0 太旧，需要 >=22.8")
    monkeypatch.setattr(engine_cli, "resolve_engine_runtime", unavailable)
    monkeypatch.setattr("importlib.util.find_spec", lambda name: None)
    result = probe_capabilities()
    assert result["render_engines"]["rpr_fit"]["available"] is False
    assert "20.19.0" in result["render_engines"]["rpr_fit"]["reason"]
    assert result["scan_ocr_installed"] is False


def test_desktop_old_electron_uses_ready_system_node(tmp_path, monkeypatch):
    from devtools.tests.rendering_support.fake_rpr_engine import install_fake_rpr_engine
    from services.rendering.output.rpr import engine_cli

    install_fake_rpr_engine(tmp_path / "engine", monkeypatch)
    configured = str(tmp_path / "electron.exe")
    system_node = str(tmp_path / "node.exe")
    monkeypatch.setattr(engine_cli, "_resolve_node", lambda: (configured, True))
    monkeypatch.setattr(engine_cli.shutil, "which", lambda _name: system_node)
    monkeypatch.setattr(engine_cli, "_node_version",
                        lambda node, **_kwargs: "20.19.0" if node == configured else "22.8.0")
    runtime = engine_cli.resolve_engine_runtime()
    assert runtime.node == system_node
    assert runtime.node_version == "22.8.0"
    assert runtime.electron_as_node is False

