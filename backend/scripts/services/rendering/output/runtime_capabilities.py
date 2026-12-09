"""Read-only runtime probe; never import the OCR models or download assets."""
from __future__ import annotations

import importlib.util
import json


def probe_capabilities() -> dict:
    from services.rendering.output.rpr.engine_cli import RprEngineUnavailable
    from services.rendering.output.rpr.engine_cli import resolve_engine_runtime

    try:
        runtime = resolve_engine_runtime()
        engine = {"available": True, "node_version": runtime.node_version}
    except RprEngineUnavailable as error:
        engine = {"available": False, "reason": str(error)}
    return {
        "render_engines": {"rpr_fit": engine},
        "scan_ocr_installed": all(
            importlib.util.find_spec(name) is not None
            for name in ("onnxruntime", "rapidocr")
        ),
    }


if __name__ == "__main__":
    print(json.dumps(probe_capabilities(), ensure_ascii=True))
