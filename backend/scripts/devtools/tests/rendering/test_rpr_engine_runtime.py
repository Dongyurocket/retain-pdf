"""rpr 排版引擎的公用部分：找到并调用引擎 CLI（engine_cli）、排版 markdown 转引擎文本（text）、
按 render.engine 分流与回退 Typst。

以前这里是 render.engine = "rpr" 整条路线的测试（输入组装、障碍物、报告转换……），那条路线 2026-11-02 删了，
旧取值按 rpr_fit 处理；rpr_fit 自己的端到端在 test_rpr_fit_route.py。一律用假引擎
（rendering_support/fake_rpr_engine.py），不需要 node，也不需要 typst。
"""

from __future__ import annotations

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import json
import shutil
from pathlib import Path
from unittest import mock

import pytest

from devtools.tests.rendering_support.fake_rpr_engine import FAKE_ENGINE_VERSION
from devtools.tests.rendering_support.fake_rpr_engine import install_fake_rpr_engine
from foundation.shared.stage_specs import RenderStageSpec
from foundation.shared.stage_specs import normalize_render_engine
from services.rendering.output.rpr import engine_cli
from services.rendering.output.runtime_capabilities import probe_capabilities
from services.rendering.output.rpr.text import markdown_to_engine_text
from services.rendering.output.rpr.text import plain_to_engine_text
from services.rendering.output.rpr_fit.report import fit_report_scope
from services.rendering.workflow.context import RenderExecutionContext
from services.rendering.workflow.engine_dispatch import dispatch_with_render_engine
from services.rendering.workflow.engine_dispatch import render_engine_summary


# ---------------------------------------------------------------- 文本


def test_markdown_to_engine_text_unescapes_and_strips_emphasis() -> None:
    assert markdown_to_engine_text(r"a \* b **粗体** *斜* \_x\_") == "a * b 粗体 斜 _x_"


def test_markdown_to_engine_text_keeps_math_and_literal_dollar() -> None:
    text = markdown_to_engine_text(r"价格 \$5，公式 $a*b \_ c$ 和 $$x^2$$")
    assert text == r"价格 \$5，公式" + "\u00a0" + r"$a*b \_ c$ 和 $x^2$"


def test_markdown_to_engine_text_soft_and_paragraph_breaks() -> None:
    assert markdown_to_engine_text("第一行\n第二行") == "第一行第二行"
    assert markdown_to_engine_text("first line\nsecond") == "first line second"
    assert markdown_to_engine_text("段一\n\n段二") == "段一\n\n段二"
    assert markdown_to_engine_text("行一\n行二", preserve_line_breaks=True) == "行一\n行二"


def test_markdown_to_engine_text_joins_math_broken_across_lines() -> None:
    assert markdown_to_engine_text("见 $a +\n b$ 式") == "见 $a + b$ 式"


def test_plain_to_engine_text_escapes_dollar_and_keeps_newlines() -> None:
    assert plain_to_engine_text("cost $5\nnext") == "cost \\$5\nnext"


def test_markdown_to_engine_text_turns_html_scripts_into_inline_math() -> None:
    # cmarker（Typst 路线）认 <sup>/<sub>；引擎只认 $...$，不转会把标签原样印出来。
    assert markdown_to_engine_text("先验<sup>37</sup>相比") == "先验$^{\\text{37}}$相比"
    assert markdown_to_engine_text("速率 3 s<sup>−1</sup>") == "速率 3 s$^{\\text{−1}}$"
    assert markdown_to_engine_text("H<sub>2</sub>O") == "H$_{\\text{2}}$O"
    assert markdown_to_engine_text("x<SUP>a_b</SUP>") == "x$^{\\text{a\\_b}}$"
    assert markdown_to_engine_text("<sup> </sup>空") == "空"
    # 公式里的内容不动
    assert markdown_to_engine_text("$a<sup>b$") == "$a<sup>b$"


# ---------------------------------------------------------------- 引擎定位与调用


def _minimal_input(tmp_path: Path) -> Path:
    """rpr_fit 引擎最小的输入：一页、没有块。"""
    input_path = tmp_path / "in.json"
    payload = {
        "schema": "rpr_fit_input_v1",
        "document": {"pages": [{"page_index": 0, "width": 200, "height": 100, "blocks": []}]},
        "translations": [],
        "drawings": {"0": {}},
        "pages": [0],
    }
    input_path.write_text(json.dumps(payload), encoding="utf-8")
    return input_path


def test_resolve_runtime_with_fake_engine(tmp_path: Path, monkeypatch) -> None:
    install_fake_rpr_engine(tmp_path / "engine", monkeypatch)
    runtime = engine_cli.resolve_engine_runtime()
    assert engine_cli._parse_version(runtime.node_version) >= engine_cli.MIN_NODE_VERSION
    assert runtime.electron_as_node is True
    assert runtime.engine_version == f"{FAKE_ENGINE_VERSION}+0123456789ab"


@pytest.mark.parametrize(
    ("setup", "code"),
    [
        ("node_old", "node_too_old"),
        ("node_missing", "node_not_found"),
        ("no_entry", "engine_not_installed"),
        ("no_mathjax", "engine_dependencies_missing"),
    ],
)
def test_resolve_runtime_reports_why_engine_is_unavailable(tmp_path: Path, monkeypatch, setup: str, code: str) -> None:
    root = install_fake_rpr_engine(tmp_path / "engine", monkeypatch, with_mathjax=setup != "no_mathjax")
    if setup == "node_old":
        monkeypatch.setattr(engine_cli, "_node_version", lambda *_args, **_kwargs: "22.7.9")
    elif setup == "node_missing":
        monkeypatch.setenv("RETAINPDF_NODE_BIN", str(tmp_path / "nope" / "node"))
    elif setup == "no_entry":
        (root / "engine" / "bin" / "rpr-fit.js").unlink()
    with pytest.raises(engine_cli.RprEngineUnavailable) as caught:
        engine_cli.resolve_engine_runtime()
    assert caught.value.code == code


def test_node_on_path_is_used_without_electron_flag(tmp_path: Path, monkeypatch) -> None:
    install_fake_rpr_engine(tmp_path / "engine", monkeypatch)
    monkeypatch.delenv("RETAINPDF_NODE_BIN")
    runtime = engine_cli.resolve_engine_runtime()
    assert runtime.electron_as_node is False
    assert runtime.node


def test_engine_without_fontkit_is_unavailable(tmp_path: Path, monkeypatch) -> None:
    # An older node_modules (mathjax-full only) cannot write the PDF.
    install_fake_rpr_engine(tmp_path / "engine", monkeypatch)
    shutil.rmtree(tmp_path / "engine" / "node_modules" / "fontkit")
    with pytest.raises(engine_cli.RprEngineUnavailable) as excinfo:
        engine_cli.resolve_engine_runtime()
    assert excinfo.value.code == "engine_dependencies_missing"
    assert "fontkit" in str(excinfo.value)


def test_run_engine_writes_the_pdf_itself_with_fonts_and_electron_flag(tmp_path: Path, monkeypatch) -> None:
    install_fake_rpr_engine(tmp_path / "engine", monkeypatch)
    runtime = engine_cli.resolve_engine_runtime()
    input_path = _minimal_input(tmp_path)
    run = engine_cli.run_engine(runtime, input_path=input_path, out_dir=tmp_path / "out")
    assert run.overlay_pdf.is_file()
    assert run.report["schema"] == "rpr_fit_report_v1"
    argv = json.loads((tmp_path / "out" / "argv.json").read_text(encoding="utf-8"))
    # The engine writes the PDF itself: no Typst involved.
    assert argv["argv"][argv["argv"].index("--output") + 1] == "pdf"
    assert "--typst" not in argv["argv"]
    assert "--font-path" in argv["argv"]
    assert argv["electron_run_as_node"] == "1"


def test_run_engine_typst_output_for_comparison(tmp_path: Path, monkeypatch) -> None:
    install_fake_rpr_engine(tmp_path / "engine", monkeypatch)
    monkeypatch.setenv(engine_cli.ENGINE_OUTPUT_ENV_VAR, "typst")
    runtime = engine_cli.resolve_engine_runtime()
    input_path = _minimal_input(tmp_path)
    engine_cli.run_engine(runtime, input_path=input_path, out_dir=tmp_path / "out")
    argv = json.loads((tmp_path / "out" / "argv.json").read_text(encoding="utf-8"))
    assert argv["argv"][argv["argv"].index("--output") + 1] == "typst"
    assert argv["argv"][argv["argv"].index("--typst") + 1] == "/usr/bin/true"


def test_run_engine_failure_carries_stderr_error(tmp_path: Path, monkeypatch) -> None:
    install_fake_rpr_engine(tmp_path / "engine", monkeypatch)
    monkeypatch.setenv("FAKE_RPR_EXIT", "3")
    runtime = engine_cli.resolve_engine_runtime()
    input_path = tmp_path / "in.json"
    input_path.write_text(json.dumps({"schema": "rpr_fit_input_v1", "pages": []}), encoding="utf-8")
    with pytest.raises(engine_cli.RprEngineFailed) as caught:
        engine_cli.run_engine(runtime, input_path=input_path, out_dir=tmp_path / "out")
    assert caught.value.code == "engine_error"
    assert "fake engine failure" in str(caught.value)


# ---------------------------------------------------------------- 分流与回退


def _context(tmp_path: Path, **overrides) -> RenderExecutionContext:
    values = dict(output_pdf_path=tmp_path / "out.pdf", start_page=0, end_page=0, render_engine="rpr_fit")
    values.update(overrides)
    return RenderExecutionContext(**values)


def _dispatch(context, *, mode: str = "typst", extract_selected_pages: bool = False, source_pdf_path=Path("/tmp/s.pdf"), translated_pages=None):
    typst_calls: list[str] = []

    def typst_dispatch():
        typst_calls.append(mode)
        return 1, {"mode": mode}

    pages, diagnostics = dispatch_with_render_engine(
        mode=mode,
        source_pdf_path=source_pdf_path,
        translated_pages=translated_pages or {0: []},
        context=context,
        extract_selected_pages=extract_selected_pages,
        typst_dispatch=typst_dispatch,
    )
    return pages, diagnostics, typst_calls


def test_typst_engine_goes_straight_to_typst(tmp_path: Path) -> None:
    with mock.patch("services.rendering.workflow.engine_dispatch.resolve_engine_runtime") as resolve:
        pages, diagnostics, calls = _dispatch(_context(tmp_path, render_engine="typst"))
    resolve.assert_not_called()
    assert calls == ["typst"]
    assert diagnostics["render_engine_requested"] == "typst"
    assert diagnostics["render_engine"] == "typst"
    assert diagnostics["fallback_reason"] == ""
    assert diagnostics["render_engine_metadata"] == {"requested": "typst", "effective": "typst"}
    assert render_engine_summary(requested="typst", diagnostics=diagnostics) == {"requested": "typst", "effective": "typst"}


@pytest.mark.parametrize(
    ("kwargs", "context_overrides", "code"),
    [
        ({"mode": "dual"}, {}, "dual_unsupported"),
        ({"mode": "overlay", "extract_selected_pages": True}, {}, "selected_pages_unsupported"),
        ({"mode": "typst"}, {"typst_font_family": "Noto Sans CJK SC"}, "font_unsupported"),
    ],
)
def test_unsupported_requests_fall_back_to_typst(tmp_path: Path, kwargs, context_overrides, code) -> None:
    with mock.patch("services.rendering.workflow.engine_dispatch.resolve_engine_runtime") as resolve:
        pages, diagnostics, calls = _dispatch(_context(tmp_path, **context_overrides), **kwargs)
    resolve.assert_not_called()
    assert calls == [kwargs["mode"]]
    assert diagnostics["render_engine"] == "typst"
    assert diagnostics["render_engine_requested"] == "rpr_fit"
    assert diagnostics["render_engine_fallback_reason"] == code
    assert diagnostics["fallback_reason"] == code
    assert diagnostics["render_engine_metadata"]["fallback_reason"] == code
    summary = render_engine_summary(requested="rpr_fit", diagnostics=diagnostics)
    assert summary["effective"] == "typst" and summary["fallback_reason"] == code and summary["warnings"]


def test_unavailable_engine_falls_back_and_notes_fit_report(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("RETAIN_RPR_ENGINE_DIR", str(tmp_path / "missing-engine"))
    report_path = tmp_path / "fit_report.v1.json"
    with fit_report_scope(report_path) as target:
        target.recorded = True
        report_path.write_text(json.dumps({"schema": "fit_report_v1", "status": "ok", "reason": ""}), encoding="utf-8")
        _, diagnostics, calls = _dispatch(_context(tmp_path))
    assert calls == ["typst"]
    assert diagnostics["render_engine_fallback_reason"] == "engine_not_installed"
    assert json.loads(report_path.read_text(encoding="utf-8"))["reason"] == "rpr_fallback:engine_not_installed"


def _render_stage_spec(tmp_path: Path, *, engine=...) -> Path:
    source = tmp_path / "source.pdf"
    source.write_bytes(b"pdf")
    translations = tmp_path / "translations"
    translations.mkdir(exist_ok=True)
    payload = {
        "schema_version": "render.stage.v1",
        "stage": "render",
        "job": {"job_id": "job-1", "job_root": str(tmp_path / "job"), "workflow": "render"},
        "inputs": {"source_pdf": str(source), "translations_dir": str(translations)},
        "params": {} if engine is ... else {"engine": engine},
    }
    path = tmp_path / "render.spec.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_render_stage_engine_defaults_to_typst_and_honors_env_only_when_omitted(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("RETAIN_RENDER_ENGINE", raising=False)
    assert RenderStageSpec.load(_render_stage_spec(tmp_path)).params.engine == "typst"

    monkeypatch.setenv("RETAIN_RENDER_ENGINE", "rpr")
    assert RenderStageSpec.load(_render_stage_spec(tmp_path)).params.engine == "rpr_fit"
    assert RenderStageSpec.load(_render_stage_spec(tmp_path, engine="typst")).params.engine == "typst"


def test_default_request_environment_can_opt_in_to_rpr_fit(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("RETAIN_RENDER_ENGINE", "rpr_fit")
    pages, diagnostics, calls = _dispatch(_context(tmp_path, render_engine=None), mode="dual")
    assert calls == ["dual"]
    assert pages == 1
    assert diagnostics["render_engine_requested"] == "rpr_fit"
    assert diagnostics["render_engine_fallback_reason"] == "dual_unsupported"


def test_missing_engine_dependencies_fall_back_to_typst(tmp_path: Path, monkeypatch) -> None:
    install_fake_rpr_engine(tmp_path / "engine", monkeypatch, with_mathjax=False)
    context = _context(tmp_path, document_path=tmp_path / "document.json", indent_detection_pdf_path=tmp_path / "source.pdf")
    pages, diagnostics, calls = _dispatch(context, mode="overlay")
    assert calls == ["overlay"] and pages == 1
    assert diagnostics["render_engine_fallback_reason"] == "engine_dependencies_missing"
    assert render_engine_summary(requested="rpr_fit", diagnostics=diagnostics)["fallback_reason"] == "engine_dependencies_missing"


def test_normalize_render_engine() -> None:
    assert normalize_render_engine(None) == "typst"
    # 旧取值 rpr（路线 2026-11-02 删了）：接口照旧收，按 rpr_fit 处理
    assert normalize_render_engine(" RPR ") == "rpr_fit"
    assert normalize_render_engine(" typst ") == "typst"
    assert normalize_render_engine("bogus") == "bogus"


def test_the_old_rpr_value_renders_with_rpr_fit(tmp_path: Path) -> None:
    with mock.patch("services.rendering.workflow.engine_dispatch.resolve_engine_runtime") as resolve:
        resolve.side_effect = engine_cli.RprEngineUnavailable("engine_not_installed", "stop here")
        _, diagnostics, calls = _dispatch(_context(tmp_path, render_engine="rpr"), mode="overlay")
    resolve.assert_called_once_with("rpr-fit.js")
    assert calls == ["overlay"] and diagnostics["render_engine_requested"] == "rpr_fit"


def _light_font_setup(tmp_path: Path, monkeypatch, *, table: bool = True, font: bool = True) -> Path:
    """引擎里有没有 300 的字宽表、字体目录里有没有 300 的细体。返回那个字体目录。"""
    install_fake_rpr_engine(tmp_path / "engine", monkeypatch)
    if table:
        tables = tmp_path / "engine" / "engine" / "data" / "fonts"
        tables.mkdir(parents=True, exist_ok=True)
        (tables / "source-han-serif-sc-w300.json").write_text("{}", encoding="utf-8")
    fonts = tmp_path / "fonts"
    fonts.mkdir()
    if font:
        (fonts / "RetainPDFSerifSC-W300.otf").write_bytes(b"otf")
    monkeypatch.delenv(engine_cli.PDF_FONT_WEIGHT_ENV_VAR, raising=False)
    return fonts


def _engine_argv(tmp_path: Path, fonts: Path) -> list[str]:
    runtime = engine_cli.resolve_engine_runtime()
    engine_cli.run_engine(runtime, input_path=_minimal_input(tmp_path), out_dir=tmp_path / "out", font_paths=[fonts])
    return json.loads((tmp_path / "out" / "argv.json").read_text(encoding="utf-8"))["argv"]


def test_the_pdf_body_text_is_drawn_with_the_light_instance(tmp_path: Path, monkeypatch) -> None:
    # 2026-11-28 用户看样张定 300：PDF 阅读器会把嵌入字体画粗
    argv = _engine_argv(tmp_path, _light_font_setup(tmp_path, monkeypatch))
    assert argv[argv.index("--pdf-font-weight") + 1] == "300"


@pytest.mark.parametrize("missing", ["table", "font"])
def test_without_the_light_font_or_its_table_the_pdf_keeps_regular(tmp_path: Path, monkeypatch, missing: str) -> None:
    # 桌面版的字体是按需下载的，没带上细体时照旧用常规体，不因此排失败
    # （直接给字体目录：仓库自己的 resources/fonts 里有细体）
    fonts = _light_font_setup(tmp_path, monkeypatch, **{missing: False})
    runtime = engine_cli.resolve_engine_runtime()
    assert engine_cli.pdf_font_weight(runtime, [fonts]) == 400
    assert engine_cli.pdf_font_weight_args(runtime, [fonts]) == []


def test_the_pdf_font_weight_can_be_set_back_to_regular(tmp_path: Path, monkeypatch) -> None:
    fonts = _light_font_setup(tmp_path, monkeypatch)
    monkeypatch.setenv(engine_cli.PDF_FONT_WEIGHT_ENV_VAR, "400")
    assert "--pdf-font-weight" not in _engine_argv(tmp_path, fonts)


def _complete_engine(directory: Path) -> Path:
    for relative in [
        engine_cli.ENGINE_ENTRY_RELATIVE,
        *(Path("node_modules") / name / "package.json" for name in engine_cli.RUNTIME_PACKAGES),
    ]:
        file = directory / relative
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("{}", encoding="utf-8")
    return directory


def _cached_engine(tmp_path: Path, monkeypatch) -> Path:
    data_root = tmp_path / "custom-data-root"
    root = data_root / "runtime-assets"
    engine = _complete_engine(root / "rpr_fit" / "0.1.0-test")
    (root / "current.json").write_text(json.dumps({
        "assets": {"rpr_fit": {"dir": "rpr_fit/0.1.0-test", "version": "0.1.0-test"}},
    }), encoding="utf-8")
    monkeypatch.delenv("RETAIN_PDF_RUNTIME_ASSETS_DIR", raising=False)
    monkeypatch.setenv("RUST_API_DATA_ROOT", str(data_root))
    return engine


def test_engine_resolution_prefers_explicit_then_complete_repo_then_cache(tmp_path, monkeypatch):
    monkeypatch.delenv(engine_cli.ENGINE_DIR_ENV_VAR, raising=False)
    repo = tmp_path / "repo-engine"
    monkeypatch.setattr(engine_cli, "_REPO_ENGINE_DIR", repo)
    cache = _cached_engine(tmp_path, monkeypatch)
    assert engine_cli.resolve_engine_dir() == cache
    _complete_engine(repo)
    assert engine_cli.resolve_engine_dir() == repo
    monkeypatch.setenv(engine_cli.ENGINE_DIR_ENV_VAR, "  ")
    assert engine_cli.resolve_engine_dir() == repo
    explicit = tmp_path / "explicit-missing"
    monkeypatch.setenv(engine_cli.ENGINE_DIR_ENV_VAR, str(explicit))
    assert engine_cli.resolve_engine_dir() == explicit
    with pytest.raises(engine_cli.RprEngineUnavailable) as caught:
        engine_cli.resolve_engine_runtime()
    assert caught.value.code == "engine_not_installed"


@pytest.mark.parametrize("missing", [
    "engine/bin/rpr-fit.js",
    "node_modules/fontkit/package.json",
    "node_modules/mathjax-full/package.json",
])
def test_incomplete_repo_uses_cache_and_incomplete_cache_is_rejected(tmp_path, monkeypatch, missing):
    monkeypatch.delenv(engine_cli.ENGINE_DIR_ENV_VAR, raising=False)
    repo = _complete_engine(tmp_path / "repo")
    (repo / missing).unlink()
    monkeypatch.setattr(engine_cli, "_REPO_ENGINE_DIR", repo)
    cached = _cached_engine(tmp_path, monkeypatch)
    assert engine_cli.resolve_engine_dir() == cached
    (cached / missing).unlink()
    assert engine_cli.resolve_engine_dir() == repo


def test_engine_cache_can_be_discovered_without_restart(tmp_path, monkeypatch):
    monkeypatch.delenv(engine_cli.ENGINE_DIR_ENV_VAR, raising=False)
    repo = tmp_path / "missing-repo"
    monkeypatch.setattr(engine_cli, "_REPO_ENGINE_DIR", repo)
    cached = _cached_engine(tmp_path, monkeypatch)
    entry = cached / engine_cli.ENGINE_ENTRY_RELATIVE
    entry.unlink()
    assert engine_cli.resolve_engine_dir() == repo
    entry.write_text("// installed", encoding="utf-8")
    monkeypatch.setattr(engine_cli, "resolve_node_runtime", lambda: ("node", "22.8.0", False))
    assert engine_cli.resolve_engine_runtime().engine_dir == cached


@pytest.mark.parametrize("relative", ["../outside", "/outside", "C:/outside", "rpr_fit/../../outside"])
def test_engine_cache_ignores_unsafe_current_records(tmp_path, monkeypatch, relative):
    monkeypatch.delenv(engine_cli.ENGINE_DIR_ENV_VAR, raising=False)
    repo = tmp_path / "missing-repo"
    monkeypatch.setattr(engine_cli, "_REPO_ENGINE_DIR", repo)
    cache = tmp_path / "runtime-assets"
    cache.mkdir()
    (cache / "current.json").write_text(
        json.dumps({"assets": {"rpr_fit": {"dir": relative}}}), encoding="utf-8",
    )
    monkeypatch.setenv("RETAIN_PDF_RUNTIME_ASSETS_DIR", str(cache))
    assert engine_cli.resolve_engine_dir() == repo


def test_node_version_allows_three_seconds_for_cold_electron_start(monkeypatch):
    monkeypatch.setenv("ELECTRON_RUN_AS_NODE", "0")
    with mock.patch.object(engine_cli.subprocess, "run") as run:
        run.return_value = mock.Mock(returncode=0, stdout="22.8.0\n", stderr="")
        assert engine_cli._node_version("electron.exe", electron_as_node=True) == "22.8.0"
    assert run.call_args.kwargs["timeout"] == 3
    assert run.call_args.kwargs["shell"] is False
    assert run.call_args.kwargs["env"]["ELECTRON_RUN_AS_NODE"] == "1"


def test_node_version_timeout_is_structured(monkeypatch):
    with mock.patch.object(engine_cli.subprocess, "run", side_effect=engine_cli.subprocess.TimeoutExpired("node", 3)):
        with pytest.raises(engine_cli.RprEngineUnavailable) as caught:
            engine_cli._node_version("node", electron_as_node=False)
    assert caught.value.code == "node_not_runnable"


@pytest.mark.parametrize("engine_error", ["engine_not_installed", "engine_dependencies_missing"])
@pytest.mark.parametrize("node_error", [None, "node_not_found", "node_too_old", "node_not_runnable", "node_version_unknown"])
def test_missing_engine_probe_includes_structured_node_status(monkeypatch, engine_error, node_error):
    def unavailable():
        raise engine_cli.RprEngineUnavailable(engine_error, "engine is missing")

    def node_runtime():
        if node_error:
            raise engine_cli.RprEngineUnavailable(node_error, "node unavailable")
        return "node", "22.8.0", False

    monkeypatch.setattr(engine_cli, "resolve_engine_runtime", unavailable)
    monkeypatch.setattr(engine_cli, "resolve_node_runtime", node_runtime)
    monkeypatch.setattr("importlib.util.find_spec", lambda _name: None)
    result = probe_capabilities()["render_engines"]["rpr_fit"]
    assert result == {
        "available": False, "code": engine_error, "reason": "engine is missing",
        "node_ok": node_error is None, "node_version": None if node_error else "22.8.0",
        "node_error_code": node_error,
    }


def test_node_failure_probe_keeps_original_code_without_reprobing(monkeypatch):
    def unavailable():
        raise engine_cli.RprEngineUnavailable("node_too_old", "node 20 is too old")

    monkeypatch.setattr(engine_cli, "resolve_engine_runtime", unavailable)
    monkeypatch.setattr("importlib.util.find_spec", lambda _name: None)
    with mock.patch.object(engine_cli, "resolve_node_runtime") as node:
        assert probe_capabilities()["render_engines"]["rpr_fit"] == {
            "available": False, "code": "node_too_old", "reason": "node 20 is too old",
        }
    node.assert_not_called()


def test_missing_engine_node_probe_preserves_system_node_fallback(tmp_path, monkeypatch):
    monkeypatch.setenv(engine_cli.ENGINE_DIR_ENV_VAR, str(tmp_path / "missing"))
    configured = str(tmp_path / "electron.exe")
    system = str(tmp_path / "node.exe")
    monkeypatch.setattr(engine_cli, "_resolve_node", lambda: (configured, True))
    monkeypatch.setattr(engine_cli.shutil, "which", lambda _name: system)
    monkeypatch.setattr(engine_cli, "_node_version",
                        lambda node, **_kwargs: "20.19.0" if node == configured else "22.8.0")
    monkeypatch.setattr("importlib.util.find_spec", lambda _name: None)
    result = probe_capabilities()["render_engines"]["rpr_fit"]
    assert result["code"] == "engine_not_installed"
    assert result["node_ok"] is True
    assert result["node_version"] == "22.8.0"
