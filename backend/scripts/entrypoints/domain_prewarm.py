"""Best-effort OCR-time prewarm for the shared translation domain cache."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.translation.llm.domain_context import infer_domain_context, active_llm_config_scope


SCHEMA_VERSION = "domain-prewarm.stage.v1"


def _credential(credential_ref: str) -> str:
    prefix, separator, name = str(credential_ref or "").partition(":")
    if not separator or prefix != "env" or not name.strip():
        return ""
    return os.environ.get(name.strip(), "").strip()


def run(spec: dict[str, Any]) -> str:
    if spec.get("schema_version") != SCHEMA_VERSION:
        return f"skipped: unknown schema {spec.get('schema_version')!r}"

    params = spec.get("params") if isinstance(spec.get("params"), dict) else {}
    inputs = spec.get("inputs") if isinstance(spec.get("inputs"), dict) else {}
    if bool(params.get("no_cache")) or bool(params.get("force_full_reprocess")):
        return "skipped: cache bypass requested"
    if str(params.get("mode") or "").strip().lower() != "sci":
        return "skipped: domain inference is disabled for this mode"

    source_pdf = Path(str(inputs.get("source_pdf") or ""))
    if not source_pdf.is_file():
        return "skipped: source PDF is unavailable"
    api_key = _credential(str(params.get("credential_ref") or ""))
    if not api_key:
        return "skipped: translation API key is unavailable"

    with active_llm_config_scope(url=str(params.get("url") or "")):
        context = infer_domain_context(
            source_pdf_path=source_pdf,
            api_key=api_key,
            model=str(params.get("model") or ""),
            base_url=str(params.get("base_url") or ""),
            output_dir=None,
        )
    domain = str(context.get("domain") or "").strip() or "unknown"
    return f"done: domain={domain}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Prewarm translation domain context while OCR runs.")
    parser.add_argument("--spec", required=True, help="Path to domain-prewarm.spec.json")
    args = parser.parse_args(argv)
    try:
        spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
        result = run(spec)
        print(f"domain-prewarm: {result}", flush=True)
    except Exception as exc:  # Cache prewarming must never fail the main job.
        print(f"domain-prewarm: failed: {type(exc).__name__}: {exc}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
