"""Tests for cached scan_ocr mounting, ABI protection, probing, and OCR loading."""

from __future__ import annotations

import builtins
import hashlib
import importlib.util
import json
import os
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

REPO_ROOT = Path(__file__).resolve().parents[4]
SCRIPTS_ROOT = REPO_ROOT / "backend" / "scripts"
TOC_AGENT_ROOT = REPO_ROOT / "backend" / "toc-agent"
for path in (SCRIPTS_ROOT, TOC_AGENT_ROOT):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from foundation.config import runtime_assets  # noqa: E402
from services.document_schema import formula_number_ocr  # noqa: E402
from services.rendering.output import runtime_capabilities  # noqa: E402
from services.rendering.output.rpr import engine_cli  # noqa: E402

ASSET_RELATIVE_DIR = "scan_ocr/3.10.0-cp311-win32-x64"


@pytest.fixture(autouse=True)
def restore_sys_path():
    original = list(sys.path)
    yield
    sys.path[:] = original


def _bundle_meta(*, abi: str = "cp311", schema: str = "scan_ocr.bundle.v1") -> dict:
    return {
        "schema": schema,
        "platform": "win32-x64",
        "python_abi": abi,
        "rapidocr_version": "3.10.0",
        "onnxruntime_version": "1.32.0",
        "models": {"det": "0" * 64, "rec": "1" * 64},
    }


def _write_cache(
    tmp_path: Path,
    monkeypatch,
    *,
    abi: str = "cp311",
    with_meta: bool = True,
    schema: str = "scan_ocr.bundle.v1",
    with_site_packages: bool = True,
    current_dir: str = ASSET_RELATIVE_DIR,
) -> Path:
    root = tmp_path / "runtime-assets"
    asset_dir = root / "scan_ocr" / "3.10.0-cp311-win32-x64"
    asset_dir.mkdir(parents=True)
    if with_site_packages:
        site_packages = asset_dir / "site-packages"
        (site_packages / "rapidocr").mkdir(parents=True)
        (site_packages / "rapidocr" / "__init__.py").write_text("", encoding="utf-8")
        (site_packages / "onnxruntime").mkdir()
        (site_packages / "onnxruntime" / "__init__.py").write_text("", encoding="utf-8")
    if with_meta:
        (asset_dir / "BUNDLE_META.json").write_text(
            json.dumps(_bundle_meta(abi=abi, schema=schema)), encoding="utf-8"
        )
    (root / "current.json").write_text(
        json.dumps(
            {
                "schema": "runtime_assets.current.v1",
                "assets": {
                    "scan_ocr": {
                        "version": "3.10.0-cp311",
                        "dir": current_dir,
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("RETAIN_PDF_RUNTIME_ASSETS_DIR", str(root))
    return asset_dir


def _norm(path: str | Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def test_cached_scan_ocr_site_packages_returns_contained_bundle(tmp_path, monkeypatch) -> None:
    asset_dir = _write_cache(tmp_path, monkeypatch)

    site_packages, reason = runtime_assets.cached_scan_ocr_site_packages("cp311")

    assert reason == "ready"
    assert site_packages == (asset_dir / "site-packages").resolve()


def test_scan_ocr_defaults_to_the_running_interpreter_abi(tmp_path, monkeypatch) -> None:
    current_abi = f"cp{sys.version_info.major}{sys.version_info.minor}"
    assert runtime_assets._current_python_abi() == current_abi
    _write_cache(tmp_path / "matching", monkeypatch, abi=current_abi)
    expected = (
        tmp_path / "matching" / "runtime-assets" / ASSET_RELATIVE_DIR / "site-packages"
    ).resolve()
    assert runtime_assets.cached_scan_ocr_site_packages() == (expected, "ready")
    _write_cache(tmp_path / "mismatch", monkeypatch, abi="cp999")
    assert runtime_assets.cached_scan_ocr_site_packages() == (
        None,
        "python_abi_mismatch",
    )


def test_scan_ocr_abi_mismatch_returns_none_without_touching_sys_path(tmp_path, monkeypatch) -> None:
    asset_dir = _write_cache(tmp_path, monkeypatch)
    before = list(sys.path)

    site_packages, reason = runtime_assets.ensure_scan_ocr_on_sys_path("cp312")

    assert (site_packages, reason) == (None, "python_abi_mismatch")
    assert sys.path == before
    assert str((asset_dir / "site-packages").resolve()) not in sys.path


def test_ensure_scan_ocr_on_sys_path_appends_once(tmp_path, monkeypatch) -> None:
    asset_dir = _write_cache(tmp_path, monkeypatch)
    expected = (asset_dir / "site-packages").resolve()

    first = runtime_assets.ensure_scan_ocr_on_sys_path("cp311")
    second = runtime_assets.ensure_scan_ocr_on_sys_path("cp311")

    assert first == (expected, "ready")
    assert second == first
    matches = [entry for entry in sys.path if entry and _norm(entry) == _norm(expected)]
    assert len(matches) == 1
    assert _norm(sys.path[0]) != _norm(expected)


def test_scan_ocr_invalid_meta_and_missing_site_packages_report_reasons(
    tmp_path, monkeypatch
) -> None:
    _write_cache(tmp_path / "no-meta", monkeypatch, with_meta=False)
    assert runtime_assets.cached_scan_ocr_site_packages("cp311") == (
        None,
        "bundle_meta_invalid",
    )

    _write_cache(tmp_path / "wrong-schema", monkeypatch, schema="something.else")
    assert runtime_assets.cached_scan_ocr_site_packages("cp311") == (
        None,
        "bundle_meta_invalid",
    )

    _write_cache(tmp_path / "no-site", monkeypatch, with_site_packages=False)
    assert runtime_assets.cached_scan_ocr_site_packages("cp311") == (
        None,
        "site_packages_missing",
    )


def test_scan_ocr_rejects_current_json_directory_escape(tmp_path, monkeypatch) -> None:
    _write_cache(tmp_path, monkeypatch, current_dir="scan_ocr/../escape")

    assert runtime_assets.cached_scan_ocr_site_packages("cp311") == (None, "not_cached")


def test_scan_ocr_rejects_site_packages_symlinked_outside_cache(tmp_path, monkeypatch) -> None:
    asset_dir = _write_cache(tmp_path, monkeypatch, with_site_packages=False)
    external = tmp_path / "external-site-packages"
    (external / "rapidocr").mkdir(parents=True)
    (external / "rapidocr" / "__init__.py").write_text("", encoding="utf-8")
    try:
        os.symlink(external, asset_dir / "site-packages", target_is_directory=True)
    except (OSError, NotImplementedError) as error:
        pytest.skip(f"directory symlinks are unavailable: {error}")

    assert runtime_assets.cached_scan_ocr_site_packages("cp311") == (
        None,
        "site_packages_missing",
    )


def test_probe_mounts_bundle_before_find_spec_and_reports_reason(monkeypatch) -> None:
    monkeypatch.setattr(
        engine_cli,
        "resolve_engine_runtime",
        lambda: SimpleNamespace(node_version="22.8.0"),
    )
    events: list[str] = []
    monkeypatch.setattr(
        runtime_capabilities,
        "ensure_scan_ocr_on_sys_path",
        lambda: events.append("ensure") or (None, "python_abi_mismatch"),
    )

    def missing(name: str):
        events.append(f"find:{name}")
        return None

    monkeypatch.setattr(importlib.util, "find_spec", missing)

    result = runtime_capabilities.probe_capabilities()

    assert result["scan_ocr_installed"] is False
    assert result["scan_ocr_reason"] == "python_abi_mismatch"
    assert events == ["ensure", "find:onnxruntime"]

    events.clear()
    monkeypatch.setattr(
        runtime_capabilities,
        "ensure_scan_ocr_on_sys_path",
        lambda: events.append("ensure") or (Path("bundle"), "ready"),
    )
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: events.append(name) or object())

    installed = runtime_capabilities.probe_capabilities()

    assert installed["scan_ocr_installed"] is True
    assert "scan_ocr_reason" not in installed
    assert events[0] == "ensure"


def test_probe_reports_real_cache_abi_mismatch(tmp_path, monkeypatch) -> None:
    _write_cache(tmp_path, monkeypatch, abi="cp999")
    monkeypatch.setattr(
        engine_cli,
        "resolve_engine_runtime",
        lambda: SimpleNamespace(node_version="22.8.0"),
    )
    monkeypatch.setattr(importlib.util, "find_spec", lambda _name: None)

    result = runtime_capabilities.probe_capabilities()

    assert result["scan_ocr_installed"] is False
    assert result["scan_ocr_reason"] == "python_abi_mismatch"


def test_rapidocr_engine_mounts_bundle_before_import(tmp_path, monkeypatch) -> None:
    package_dir = tmp_path / "rapidocr"
    models_dir = package_dir / "models"
    models_dir.mkdir(parents=True)
    (package_dir / "__init__.py").write_text("", encoding="utf-8")
    models = {}
    for key, name in {
        "det": "PP-OCRv6_det_small.onnx",
        "rec": "PP-OCRv6_rec_small.onnx",
    }.items():
        body = f"synthetic-{key}".encode()
        (models_dir / name).write_bytes(body)
        models[key] = (name, hashlib.sha256(body).hexdigest())
    monkeypatch.setattr(formula_number_ocr, "RAPIDOCR_MODELS", models)

    class FakeRapidOCR:
        def __init__(self, *, params):
            self.params = params

        def __call__(self, _image, **_kwargs):
            return SimpleNamespace(boxes=[], txts=[], scores=[])

    rapidocr_module = ModuleType("rapidocr")
    rapidocr_module.__file__ = str(package_dir / "__init__.py")
    rapidocr_module.RapidOCR = FakeRapidOCR
    monkeypatch.setitem(sys.modules, "rapidocr", rapidocr_module)

    events: list[str] = []
    monkeypatch.setattr(
        formula_number_ocr,
        "ensure_scan_ocr_on_sys_path",
        lambda: events.append("ensure") or (None, "not_cached"),
    )
    original_import = builtins.__import__

    def tracking_import(name, *args, **kwargs):
        if name == "rapidocr":
            events.append("import:rapidocr")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", tracking_import)

    engine = formula_number_ocr.RapidOcrEngine()

    assert isinstance(engine, formula_number_ocr.RapidOcrEngine)
    assert events[0] == "ensure"
    assert "import:rapidocr" in events
    assert events.index("ensure") < events.index("import:rapidocr")
    assert engine._ocr.params["Det.model_path"].endswith("PP-OCRv6_det_small.onnx")


def test_toc_agent_detector_mounts_bundle_before_engine_load(monkeypatch) -> None:
    import retainpdf_toc_agent_engine.context as engine_context

    events: list[str] = []
    monkeypatch.setattr(
        runtime_assets,
        "ensure_scan_ocr_on_sys_path",
        lambda: events.append("ensure") or (None, "not_cached"),
    )

    def unavailable():
        raise formula_number_ocr.EngineUnavailable("ocr_engine_unavailable")

    monkeypatch.setattr(formula_number_ocr, "load_default_engine", unavailable)

    assert engine_context._rapidocr_scan_line_detector() is None
    assert events == ["ensure"]


def test_toc_agent_detector_ignores_missing_foundation(monkeypatch) -> None:
    import retainpdf_toc_agent_engine.context as engine_context

    original_import = builtins.__import__

    def blocked(name, *args, **kwargs):
        if name == "foundation.config.runtime_assets":
            raise ImportError("standalone toc-agent")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", blocked)
    monkeypatch.setattr(formula_number_ocr, "load_default_engine", lambda: object())

    assert engine_context._rapidocr_scan_line_detector() is not None
