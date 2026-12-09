"""Regression coverage for existing task configuration consumers."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from entrypoints import domain_prewarm
from foundation.shared.job_dirs import ensure_job_dirs, resolve_job_dirs
from services.mineru import mineru_api, submission, job_flow
from services.ocr_provider import provider_pipeline
from services.translation.entrypoints import from_ocr_pipeline
from services.translation.llm.shared.control_context import (
    _normalize_context_mode, _normalize_glossary_mode,
)
from services.translation.llm.shared.provider_runtime import get_active_llm_config


@pytest.mark.parametrize("disabled", [True, False])
def test_mineru_local_v4_request_includes_all_options(monkeypatch, tmp_path, disabled):
    calls = []
    def post(url, headers, payload):
        calls.append((url, payload))
        return {"data": {"batch_id": "batch", "file_urls": ["https://upload.invalid"]}}
    monkeypatch.setattr(mineru_api, "post_json", post)
    monkeypatch.setattr(submission, "upload_file", lambda *_: None)
    monkeypatch.setattr(submission, "query_batch_status", lambda *_: {"data": {"extract_result": [{"file_name": "scan.pdf", "state": "done"}]}})
    result = submission.run_local_extract_task(
        token="test", file_path=tmp_path / "scan.pdf", model_version="vlm",
        data_id="id", is_ocr=True, enable_formula=not disabled, enable_table=disabled,
        language="en", extra_formats=["docx", "html"], page_ranges="2-5",
        poll_interval=1, poll_timeout=5,
    )
    assert result["data"]["state"] == "done"
    assert calls == [(f"{mineru_api.MINERU_BASE_URL}/api/v4/file-urls/batch", {
        "files": [{"name": "scan.pdf", "data_id": "id", "is_ocr": True, "page_ranges": "2-5"}],
        "model_version": "vlm", "enable_formula": not disabled, "enable_table": disabled,
        "language": "en", "extra_formats": ["docx", "html"],
    })]


def test_mineru_job_flow_passes_local_options(monkeypatch, tmp_path):
    dirs = resolve_job_dirs(tmp_path / "job")
    ensure_job_dirs(dirs)
    source = dirs.source_dir / "scan.pdf"
    source.write_bytes(b"%PDF")
    args = SimpleNamespace(
        mineru_token="test", job_root=str(dirs.root), file_url="", file_path=str(source),
        model_version="vlm", is_ocr=True, disable_formula=True, disable_table=False,
        language="en", extra_formats="docx,html", page_ranges="3-5", data_id="id",
        poll_interval=1, poll_timeout=5,
    )
    seen = {}
    for name in ("source_dir", "ocr_dir", "translated_dir", "rendered_dir", "artifacts_dir", "logs_dir"):
        setattr(args, name, str(getattr(dirs, name)))
    class Submitted(Exception):
        pass
    def submit(**kwargs):
        seen.update(kwargs)
        raise Submitted()
    monkeypatch.setattr(job_flow, "run_local_extract_task", submit)
    with pytest.raises(Submitted):
        job_flow.run_mineru_to_job_dir(args)
    for key, expected in {
        "is_ocr": True, "enable_formula": False, "enable_table": True,
        "language": "en", "extra_formats": ["docx", "html"], "page_ranges": "3-5",
    }.items():
        assert seen[key] == expected


@pytest.mark.parametrize("raw,context,glossary", [
    ("none", "off", "off"), ("full", "all", "all"),
    ("off", "off", "off"), ("all", "all", "all"),
    ("bad", "needed", "matched"),
])
def test_legacy_control_modes_migrate(raw, context, glossary):
    assert _normalize_context_mode(raw) == context
    assert _normalize_glossary_mode(raw) == glossary


def test_domain_prewarm_applies_and_restores_full_url(monkeypatch, tmp_path):
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF")
    monkeypatch.setenv("RETAIN_TRANSLATION_API_KEY", "test")
    previous = get_active_llm_config()
    def infer(**_):
        assert get_active_llm_config().url == "https://proxy.example/custom"
        return {"domain": "physics"}
    monkeypatch.setattr(domain_prewarm, "infer_domain_context", infer)
    assert domain_prewarm.run({
        "schema_version": "domain-prewarm.stage.v1",
        "inputs": {"source_pdf": str(source)},
        "params": {"mode": "sci", "url": "https://proxy.example/custom", "credential_ref": "env:RETAIN_TRANSLATION_API_KEY"},
    }) == "done: domain=physics"
    assert get_active_llm_config() == previous


@pytest.mark.parametrize("module,stage", [(from_ocr_pipeline, "book"), (provider_pipeline, "provider")])
def test_book_and_provider_workers_scope_llm_options_during_execution(monkeypatch, tmp_path, module, stage):
    root = tmp_path / stage
    ensure_job_dirs(resolve_job_dirs(root))
    source = root / "source" / "source.pdf"
    source.write_bytes(b"%PDF")
    normalized = root / "ocr" / "document.v1.json"
    normalized.write_text('{"pages":[]}', encoding="utf-8")
    spec = {
        "schema_version": f"{stage}.stage.v1", "stage": stage,
        "job": {"job_id": stage, "job_root": str(root), "workflow": "book"},
        "inputs": {"source_json": str(normalized), "source_pdf": str(source)},
        "source": {"file_path": str(source), "file_url": ""},
        "ocr": {"provider": "paddle"},
        "translation": {
            "model": "test", "base_url": "https://proxy.example/v1", "url": "https://proxy.example/custom",
            "temperature": 0.7, "top_p": 0.8, "timeout_seconds": 180, "max_retries": 3,
            "reasoning_effort": "high", "context_mode": "off", "glossary_mode": "all",
            "options": {"review": "split", "presence_penalty": 0.5},
        }, "render": {},
    }
    path = root / "spec.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    monkeypatch.setattr(module, "parse_args", lambda: SimpleNamespace(spec=str(path)))
    monkeypatch.setattr(module, "enable_job_log_capture", lambda *_args, **_kw: None)
    if stage == "provider":
        monkeypatch.setattr(module, "run_registered_ocr_provider", lambda *_args, **_kw: SimpleNamespace(
            job_dirs=resolve_job_dirs(root), source_pdf_path=source,
            provider_result_json_path=normalized, normalized_json_path=normalized,
        ))
        monkeypatch.setattr(module, "start_ocr_render_preprocess", lambda **_: None)
    previous = get_active_llm_config()
    class Executed(Exception):
        pass
    def run(**kwargs):
        active = get_active_llm_config()
        assert active.url == spec["translation"]["url"]
        assert active.temperature == 0.7 and active.top_p == 0.8
        assert active.timeout == 180 and active.max_attempts == 3
        assert active.reasoning_effort == "high"
        assert active.extra_body == {"presence_penalty": 0.5}
        assert kwargs["context_mode"] == "off"
        assert kwargs["glossary_mode"] == "all"
        raise Executed()
    monkeypatch.setattr(module, "run_book_pipeline", run)
    with pytest.raises(Executed):
        module.main()
    assert get_active_llm_config() == previous
