"""Thin worker entrypoint for deterministic local Paddle PDF splitting."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys

SCRIPTS_ROOT = Path(__file__).resolve().parents[1]
SPLITTER_MODULE_PATH = SCRIPTS_ROOT / "services" / "ocr_provider" / "paddle_chunk_splitter.py"


def _load_splitter_main():
    # Load the standalone PyMuPDF splitter directly without importing
    # `services.ocr_provider.__init__`, which eagerly pulls in provider_pipeline
    # and translation HTTP dependencies (`requests`) that PDF splitting does not use.
    module_name = "retainpdf_paddle_chunk_splitter_worker"
    spec = importlib.util.spec_from_file_location(module_name, SPLITTER_MODULE_PATH)
    if spec is None or spec.loader is None:
        raise ImportError(f"Unable to load Paddle chunk splitter from {SPLITTER_MODULE_PATH}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module.main


if __name__ == "__main__":
    if str(SCRIPTS_ROOT) not in sys.path:
        sys.path.insert(0, str(SCRIPTS_ROOT))
    raise SystemExit(_load_splitter_main()())
