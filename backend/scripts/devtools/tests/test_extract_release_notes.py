from __future__ import annotations

import importlib.util
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[4]
SCRIPT_PATH = REPO_ROOT / ".github" / "scripts" / "extract_release_notes.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("extract_release_notes", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_extracts_v440_section_from_real_changelog() -> None:
    module = _load_module()
    changelog = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8-sig")

    notes = module.build_release_notes(
        changelog,
        tag="v4.4.0",
        repo="Dongyurocket/retain-pdf",
    )

    assert notes.startswith("## RetainPDF v4.4.0\n\n")
    assert "### 变更" in notes
    assert "### 新增" in notes
    assert "### 修复与优化" in notes
    assert "### 验证" in notes
    assert "[v4.4.0]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v4.4.0" not in notes
    assert "## [v4.3.13]" not in notes
    assert "https://github.com/Dongyurocket/retain-pdf/blob/v4.4.0/CHANGELOG.md" in notes


def test_extracts_historical_section_without_leaking_neighbors() -> None:
    module = _load_module()
    changelog = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8-sig")

    section = module.extract_section(changelog, "v4.3.13")

    assert "彻底重跑" in section
    assert "v4.3.12" not in section
    assert "[v4.3.13]:" not in section


def test_missing_tag_falls_back_cleanly_without_failing() -> None:
    module = _load_module()
    notes = module.build_release_notes(
        "# Changelog\n\n## [v4.4.0] - 2026-12-09\n\n- item\n",
        tag="v9.9.9",
        repo="Dongyurocket/retain-pdf",
    )

    assert notes.startswith("## RetainPDF v9.9.9\n\n")
    assert "https://github.com/Dongyurocket/retain-pdf/blob/v9.9.9/CHANGELOG.md" in notes
    assert "- item" not in notes
