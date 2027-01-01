"""Best-effort OCR-time prewarm for the shared translation domain cache."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foundation.shared.stage_specs import DOMAIN_PREWARM_STAGE_SCHEMA_VERSION
from foundation.shared.stage_specs import DomainPrewarmStageSpec
from foundation.shared.stage_specs import resolve_credential_ref
from services.translation.llm.domain_context import infer_domain_context, active_llm_config_scope


SCHEMA_VERSION = DOMAIN_PREWARM_STAGE_SCHEMA_VERSION


def _credential(credential_ref: str) -> str:
    try:
        return resolve_credential_ref(credential_ref)
    except RuntimeError:
        return ""


def run(spec: DomainPrewarmStageSpec | dict[str, Any]) -> str:
    if isinstance(spec, DomainPrewarmStageSpec):
        schema_version = spec.schema_version
        no_cache = bool(spec.params.no_cache)
        force_full_reprocess = bool(spec.params.force_full_reprocess)
        mode = str(spec.params.mode or "").strip().lower()
        source_pdf = spec.inputs.source_pdf
        credential_ref = spec.params.credential_ref
        url = str(spec.params.url or "")
        model = str(spec.params.model or "")
        base_url = str(spec.params.base_url or "")
    else:
        schema_version = spec.get("schema_version")
        params = spec.get("params") if isinstance(spec.get("params"), dict) else {}
        inputs = spec.get("inputs") if isinstance(spec.get("inputs"), dict) else {}
        no_cache = bool(params.get("no_cache"))
        force_full_reprocess = bool(params.get("force_full_reprocess"))
        mode = str(params.get("mode") or "").strip().lower()
        source_pdf = Path(str(inputs.get("source_pdf") or ""))
        credential_ref = str(params.get("credential_ref") or "")
        url = str(params.get("url") or "")
        model = str(params.get("model") or "")
        base_url = str(params.get("base_url") or "")

    if schema_version != SCHEMA_VERSION:
        return f"skipped: unknown schema {schema_version!r}"
    if no_cache or force_full_reprocess:
        return "skipped: cache bypass requested"
    if mode != "sci":
        return "skipped: domain inference is disabled for this mode"
    if not source_pdf.is_file():
        return "skipped: source PDF is unavailable"
    api_key = _credential(credential_ref)
    if not api_key:
        return "skipped: translation API key is unavailable"

    with active_llm_config_scope(url=url):
        context = infer_domain_context(
            source_pdf_path=source_pdf,
            api_key=api_key,
            model=model,
            base_url=base_url,
            output_dir=None,
        )
    domain = str(context.get("domain") or "").strip() or "unknown"
    return f"done: domain={domain}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Prewarm translation domain context while OCR runs.")
    parser.add_argument("--spec", required=True, help="Path to domain-prewarm.spec.json")
    args = parser.parse_args(argv)
    try:
        spec = DomainPrewarmStageSpec.load(Path(args.spec))
        result = run(spec)
        print(f"domain-prewarm: {result}", flush=True)
    except Exception as exc:  # Cache prewarming must never fail the main job.
        print(f"domain-prewarm: failed: {type(exc).__name__}: {exc}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
