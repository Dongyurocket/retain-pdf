"""Pytest bootstrap for package-oriented RetainPDF Python tests."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_ROOT = REPO_ROOT / "backend" / "scripts"


def _ensure_package_imports_available() -> None:
    """Prefer installed packages, but keep source checkout fallback for now."""

    if importlib.util.find_spec("services") is not None:
        return
    sys.path.insert(0, str(SCRIPTS_ROOT))


_ensure_package_imports_available()


@pytest.fixture(autouse=True)
def restore_pipeline_configuration():
    """Restore process settings changed by stage entrypoint tests."""
    import foundation.config.layout as layout
    import foundation.shared.ocr_provider_config as provider_config

    layout_values = {
        name: value for name, value in vars(layout).items() if name.isupper()
    }
    provider_config._ocr_provider_config.cache_clear()
    yield
    for name, value in layout_values.items():
        setattr(layout, name, value)
    provider_config._ocr_provider_config.cache_clear()
