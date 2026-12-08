from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from devtools.validate_glossary_csv import validate_file


def _write_glossary(path: Path, count: int) -> None:
    rows = ["source,target"]
    rows.extend(f"term-{index},target-{index}" for index in range(count))
    path.write_text("\n".join(rows), encoding="utf-8")


def test_python_glossary_validator_accepts_300_entries(tmp_path: Path) -> None:
    path = tmp_path / "300.csv"
    _write_glossary(path, 300)
    assert validate_file(path)


def test_python_glossary_validator_accepts_1000_entries(tmp_path: Path) -> None:
    path = tmp_path / "1000.csv"
    _write_glossary(path, 1000)
    assert validate_file(path)


def test_python_glossary_validator_rejects_1001_entries(tmp_path: Path) -> None:
    path = tmp_path / "1001.csv"
    _write_glossary(path, 1001)
    assert not validate_file(path)
