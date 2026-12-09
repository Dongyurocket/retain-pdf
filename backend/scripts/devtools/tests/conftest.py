"""Keep stage entrypoint tests from changing later tests' configuration."""

import importlib

import pytest


@pytest.fixture(autouse=True)
def restore_pipeline_configuration():
    """Stage entrypoints change process globals; each test owns those changes."""
    layout = importlib.import_module("foundation.config.layout")
    provider_config = importlib.import_module("foundation.shared.ocr_provider_config")
    layout_values = {
        name: value for name, value in vars(layout).items() if name.isupper()
    }
    provider_config._ocr_provider_config.cache_clear()
    yield
    for name, value in layout_values.items():
        setattr(layout, name, value)
    provider_config._ocr_provider_config.cache_clear()
