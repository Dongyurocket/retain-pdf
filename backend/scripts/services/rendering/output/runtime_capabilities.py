"""Read-only runtime probe; never import the OCR models or download assets."""
from __future__ import annotations

import importlib.util
import json

from foundation.config.runtime_assets import ensure_scan_ocr_on_sys_path


def probe_capabilities() -> dict:
    from services.rendering.output.rpr.engine_cli import RprEngineUnavailable
    from services.rendering.output.rpr.engine_cli import resolve_engine_runtime
    from services.rendering.output.rpr.engine_cli import resolve_node_runtime

    try:
        runtime = resolve_engine_runtime()
        engine = {"available": True, "node_version": runtime.node_version}
    except RprEngineUnavailable as error:
        engine = {"available": False, "reason": str(error), "code": error.code}
        if error.code in {"engine_not_installed", "engine_dependencies_missing"}:
            try:
                _, node_version, _ = resolve_node_runtime()
                engine.update(node_ok=True, node_version=node_version, node_error_code=None)
            except RprEngineUnavailable as node_error:
                engine.update(node_ok=False, node_version=None, node_error_code=node_error.code)
    try:
        _, scan_ocr_reason = ensure_scan_ocr_on_sys_path()
    except Exception:  # The probe must survive an unreadable bundle cache.
        scan_ocr_reason = ""
    scan_ocr_installed = all(
        importlib.util.find_spec(name) is not None
        for name in ("onnxruntime", "rapidocr")
    )
    capabilities = {
        "render_engines": {"rpr_fit": engine},
        "scan_ocr_installed": scan_ocr_installed,
    }
    if not scan_ocr_installed and scan_ocr_reason:
        capabilities["scan_ocr_reason"] = scan_ocr_reason
    return capabilities


if __name__ == "__main__":
    print(json.dumps(probe_capabilities(), ensure_ascii=True))
