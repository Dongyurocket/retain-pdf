from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from foundation.config import fonts
from foundation.config import external_tools
from foundation.config import runtime_assets


def _write_current(root: Path, assets: dict) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "current.json").write_text(
        json.dumps({"schema": "runtime_assets.current.v1", "assets": assets}),
        encoding="utf-8",
    )


def _clear_typst_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "RETAIN_PDF_TYPST_BIN",
        "TYPST_BIN",
        "RETAIN_PDF_PROJECT_ROOT",
        "RUST_API_PROJECT_ROOT",
        "RETAIN_PDF_RUNTIME_ASSETS_DIR",
        "RUST_API_DATA_ROOT",
        "RUST_API_DATA_DIR",
        "RETAIN_PDF_DATA_ROOT",
    ):
        monkeypatch.delenv(name, raising=False)


def _make_typst(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"typst test binary")
    if os.name != "nt":
        path.chmod(0o755)
    return path


def test_runtime_asset_current_file_is_read_from_data_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_root = tmp_path / "data"
    cache_root = data_root / "runtime-assets"
    font_dir = cache_root / "fonts" / "2.003R"
    font_dir.mkdir(parents=True)
    (font_dir / "SourceHanSerifSC-Regular.otf").write_bytes(b"font")
    _write_current(
        cache_root,
        {"fonts": {"version": "2.003R", "dir": "fonts/2.003R"}},
    )
    monkeypatch.delenv("RETAIN_PDF_RUNTIME_ASSETS_DIR", raising=False)
    monkeypatch.setenv("RUST_API_DATA_ROOT", str(data_root))

    assert runtime_assets.runtime_assets_root() == cache_root
    assert runtime_assets.cached_asset_dir("fonts") == font_dir


@pytest.mark.parametrize("relative", ["../../outside", "C:/outside", r"fonts\..\outside", "/outside"])
def test_runtime_asset_paths_escaping_cache_are_ignored(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    relative: str,
) -> None:
    cache_root = tmp_path / "data" / "runtime-assets"
    _write_current(cache_root, {"fonts": {"dir": relative}})
    monkeypatch.setenv("RETAIN_PDF_RUNTIME_ASSETS_DIR", str(cache_root))

    assert runtime_assets.cached_asset_dir("fonts") is None


def test_missing_and_malformed_current_json_are_ignored(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cache_root = tmp_path / "runtime-assets"
    cache_root.mkdir()
    (cache_root / "current.json").write_text("{", encoding="utf-8")
    monkeypatch.setenv("RETAIN_PDF_RUNTIME_ASSETS_DIR", str(cache_root))

    assert runtime_assets.cached_asset_dir("fonts") is None
    assert runtime_assets.cached_asset_dir("typst") is None


def test_explicit_font_override_is_not_replaced(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    override = tmp_path / "operator-font.ttf"
    monkeypatch.setenv("RETAIN_PDF_FONT_PATH", str(override))

    assert fonts._default_font_path() == override


def test_font_lookup_prefers_bundled_then_cache_and_uses_droid_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundled = tmp_path / "bundled"
    cached = tmp_path / "cached"
    bundled.mkdir()
    cached.mkdir()
    cached_font = cached / "SourceHanSerifSC-Regular.otf"
    cached_font.write_bytes(b"cached font")
    monkeypatch.delenv("RETAIN_PDF_FONT_PATH", raising=False)
    monkeypatch.setattr(fonts, "BACKEND_FONTS_DIRS", [bundled, cached])

    assert fonts._default_font_path() == cached_font

    bundled_font = bundled / "SourceHanSerifSC-Regular.otf"
    bundled_font.write_bytes(b"bundled font")
    assert fonts._default_font_path() == bundled_font

    bundled_font.unlink()
    cached_font.unlink()
    fallback = bundled / "DroidSansFallbackFull.ttf"
    fallback.write_bytes(b"fallback font")
    assert fonts._default_font_path() == fallback


def test_typst_font_paths_keep_explicit_bundled_and_cache_order(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    explicit_file = tmp_path / "explicit" / "font.otf"
    explicit_dir = tmp_path / "typst-fonts"
    bundled = tmp_path / "bundled"
    cached = tmp_path / "cached"
    monkeypatch.setenv("RETAIN_PDF_FONT_PATH", str(explicit_file))
    monkeypatch.setenv("RETAIN_PDF_TYPST_FONT_DIRS", str(explicit_dir))
    monkeypatch.setattr(fonts, "BACKEND_FONTS_DIRS", [bundled, cached])

    assert fonts.typst_font_dirs()[:4] == [
        explicit_file.parent,
        explicit_dir,
        bundled,
        cached,
    ]


def test_typst_explicit_override_precedes_bundled_cache_and_system(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_typst_env(monkeypatch)
    project = tmp_path / "project"
    # Use the current platform's expected bundle directory.
    import platform

    platform_dir = (
        "typst-win32"
        if os.name == "nt"
        else "typst-linux-arm64"
        if platform.machine().lower() in {"aarch64", "arm64"}
        else "typst-linux-x64"
    )
    executable = "typst.exe" if os.name == "nt" else "typst"
    bundled = _make_typst(project / "backend" / platform_dir / "bin" / executable)
    cache_root = tmp_path / "runtime-assets"
    cached = _make_typst(cache_root / "typst" / "0.15.1" / executable)
    _write_current(
        cache_root,
        {"typst": {"version": "0.15.1", "dir": "typst/0.15.1", "bin": executable}},
    )
    monkeypatch.setenv("RETAIN_PDF_RUNTIME_ASSETS_DIR", str(cache_root))
    monkeypatch.setenv("RETAIN_PDF_PROJECT_ROOT", str(project))
    monkeypatch.setattr(external_tools.paths, "ROOT_DIR", project)
    monkeypatch.setattr(external_tools.paths, "BACKEND_ROOT", project / "backend")
    monkeypatch.setattr(external_tools.shutil, "which", lambda _name: str(tmp_path / "system-typst"))

    assert external_tools.resolve_typst_bin() == str(bundled)

    explicit = tmp_path / "operator-typst"
    monkeypatch.setenv("RETAIN_PDF_TYPST_BIN", str(explicit))
    assert external_tools.resolve_typst_bin() == str(explicit)
    monkeypatch.delenv("RETAIN_PDF_TYPST_BIN")
    assert cached.is_file()


def test_cached_typst_precedes_system_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_typst_env(monkeypatch)
    project = tmp_path / "empty-project"
    cache_root = tmp_path / "runtime-assets"
    executable = "typst.exe" if os.name == "nt" else "typst"
    cached = _make_typst(cache_root / "typst" / "0.15.1" / executable)
    _write_current(
        cache_root,
        {"typst": {"version": "0.15.1", "dir": "typst/0.15.1", "bin": executable}},
    )
    monkeypatch.setenv("RETAIN_PDF_RUNTIME_ASSETS_DIR", str(cache_root))
    monkeypatch.setenv("RETAIN_PDF_PROJECT_ROOT", str(project))
    monkeypatch.setattr(external_tools.paths, "ROOT_DIR", project)
    monkeypatch.setattr(external_tools.paths, "BACKEND_ROOT", project / "backend")
    system = tmp_path / "system-typst"
    monkeypatch.setattr(external_tools.shutil, "which", lambda _name: str(system))

    assert external_tools.resolve_typst_bin() == str(cached)
