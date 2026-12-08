"""Guards for the optional OCR-time domain cache prewarm."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from entrypoints import domain_prewarm


def _spec(**params):
    return {
        "schema_version": domain_prewarm.SCHEMA_VERSION,
        "inputs": {"source_pdf": "source.pdf"},
        "params": {
            "mode": "sci",
            "credential_ref": "env:RETAIN_TRANSLATION_API_KEY",
            "model": "test-model",
            "base_url": "https://example.invalid/v1",
            **params,
        },
    }


def test_no_cache_and_force_full_reprocess_skip_before_reading_pdf(monkeypatch) -> None:
    def fail_if_called(**_kwargs):
        raise AssertionError("bypassed prewarm must not infer or read a cache")

    monkeypatch.setattr(domain_prewarm, "infer_domain_context", fail_if_called)
    assert domain_prewarm.run(_spec(no_cache=True)) == "skipped: cache bypass requested"
    assert domain_prewarm.run(_spec(force_full_reprocess=True)) == "skipped: cache bypass requested"


def test_non_sci_mode_skips_without_model_call(monkeypatch) -> None:
    monkeypatch.setattr(
        domain_prewarm,
        "infer_domain_context",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("unexpected model call")),
    )
    assert domain_prewarm.run(_spec(mode="fast")) == "skipped: domain inference is disabled for this mode"


def test_missing_key_or_source_is_non_fatal(monkeypatch, tmp_path: Path) -> None:
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF-1.7")
    monkeypatch.delenv("RETAIN_TRANSLATION_API_KEY", raising=False)
    assert domain_prewarm.run(_spec()) == "skipped: source PDF is unavailable"
    assert domain_prewarm.run(
        {
            **_spec(),
            "inputs": {"source_pdf": str(source)},
        }
    ) == "skipped: translation API key is unavailable"


def test_successful_prewarm_uses_source_and_returns_domain(monkeypatch, tmp_path: Path) -> None:
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF-1.7")
    monkeypatch.setenv("RETAIN_TRANSLATION_API_KEY", "sk-test")
    seen = {}

    def fake_infer(**kwargs):
        seen.update(kwargs)
        return {"domain": "physics"}

    monkeypatch.setattr(domain_prewarm, "infer_domain_context", fake_infer)
    result = domain_prewarm.run(
        {
            **_spec(),
            "inputs": {"source_pdf": str(source)},
        }
    )

    assert result == "done: domain=physics"
    assert seen["source_pdf_path"] == source
    assert seen["api_key"] == "sk-test"
    assert seen["output_dir"] is None
