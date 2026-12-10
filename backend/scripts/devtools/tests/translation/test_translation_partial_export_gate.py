import json
import sys
from pathlib import Path


REPO_SCRIPTS_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_SCRIPTS_ROOT))

from foundation.shared.structured_errors import TranslationUnresolvedItemsError  # noqa: E402
from services.translation.artifacts import blocking_untranslated_items  # noqa: E402
from services.translation.artifacts.status import (  # noqa: E402
    PARTIAL_EXPORT_MARKER,
    blocking_untranslated_preview,
    mark_partial_export_items,
)
from services.translation.entrypoints.translate_only_pipeline import (  # noqa: E402
    PARTIAL_EXPORT_ARTIFACT_NAME,
    allow_partial_export_from_options,
    retry_blocking_untranslated_items_once,
    run_export_gate,
)


SOURCE_TEXT = "The density functional is evaluated on the numerical grid."
TRANSLATED_TEXT = "密度泛函在数值网格上求值。"


def _failed_item(item_id: str = "p001-b001", *, page_idx: int = 0, source_text: str = SOURCE_TEXT) -> dict:
    return {
        "item_id": item_id,
        "page_idx": page_idx,
        "block_type": "text",
        "block_kind": "text",
        "raw_block_type": "text",
        "layout_role": "paragraph",
        "semantic_role": "body",
        "structure_role": "body",
        "source_text": source_text,
        "protected_source_text": source_text,
        "translation_unit_protected_source_text": source_text,
        "should_translate": True,
        "final_status": "failed",
        "translation_diagnostics": {
            "final_status": "failed",
            "degradation_reason": "sentence_level_fallback_failed",
            "fallback_to": "retry_required",
        },
        "protected_map": [],
        "formula_map": [],
        "translation_unit_protected_map": [],
        "translation_unit_formula_map": [],
    }


def _write_page(translations_dir: Path, page_idx: int, payload: list[dict]) -> Path:
    translations_dir.mkdir(parents=True, exist_ok=True)
    path = translations_dir / f"page-{page_idx + 1:03d}-deepseek.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def test_allow_partial_export_defaults_to_false() -> None:
    assert allow_partial_export_from_options(None) is False
    assert allow_partial_export_from_options({}) is False
    assert allow_partial_export_from_options({"engine": "classic"}) is False
    assert allow_partial_export_from_options({"allow_partial_export": False}) is False
    assert allow_partial_export_from_options({"allow_partial_export": "false"}) is False
    assert allow_partial_export_from_options({"allow_partial_export": "0"}) is False
    assert allow_partial_export_from_options({"allow_partial_export": "off"}) is False
    assert allow_partial_export_from_options({"allow_partial_export": "enabled"}) is False


def test_allow_partial_export_accepts_explicit_true_only() -> None:
    assert allow_partial_export_from_options({"allow_partial_export": True}) is True
    assert allow_partial_export_from_options({"allow_partial_export": "true"}) is True
    assert allow_partial_export_from_options({"allow_partial_export": "1"}) is True
    assert allow_partial_export_from_options({"allow_partial_export": "yes"}) is True
    assert allow_partial_export_from_options({"allow_partial_export": "on"}) is True


def test_retry_recovers_blocking_items_once_and_persists_page_json(tmp_path: Path) -> None:
    payload = [_failed_item()]
    translations_dir = tmp_path / "translated"
    page_path = _write_page(translations_dir, 0, payload)

    def _fake_request(*_args, **_kwargs):
        return TRANSLATED_TEXT

    summary = retry_blocking_untranslated_items_once(
        {0: payload},
        api_key="sk-test",
        model="demo-model",
        base_url="https://example.com/v1",
        workers=1,
        translations_dir=translations_dir,
        request_chat_content_fn=_fake_request,
    )

    assert summary["blocking_before"] == 1
    assert summary["attempted_items"] == 1
    assert summary["recovered_items"] == 1
    assert summary["blocking_after"] == 0
    assert summary["persisted"] == 1
    assert blocking_untranslated_items({0: payload}) == []

    saved = json.loads(page_path.read_text(encoding="utf-8"))
    assert saved[0]["translated_text"] == TRANSLATED_TEXT
    assert saved[0]["final_status"] == "translated"
    assert saved[0].get("partial_export_marker") is not True


def test_retry_is_a_noop_when_gate_is_clean() -> None:
    item = _failed_item()
    item["final_status"] = "translated"
    item["translated_text"] = TRANSLATED_TEXT
    item["translation_diagnostics"] = {
        "final_status": "translated",
        "route_path": ["block_level", "plain_text"],
    }

    def _fake_request(*_args, **_kwargs):
        raise AssertionError("clean gate must not call the provider")

    summary = retry_blocking_untranslated_items_once(
        {0: [item]},
        api_key="sk-test",
        model="demo-model",
        base_url="https://example.com/v1",
        workers=4,
        request_chat_content_fn=_fake_request,
    )

    assert summary == {
        "blocking_before": 0,
        "attempted_items": 0,
        "recovered_items": 0,
        "dead_letter_items": 0,
        "blocking_after": 0,
        "skipped_by_budget": 0,
        "persisted": 0,
    }


def test_failed_retry_keeps_items_blocking_for_the_strict_gate(tmp_path: Path) -> None:
    payload = [_failed_item()]
    translations_dir = tmp_path / "translated"

    def _fake_request(*_args, **_kwargs):
        raise TimeoutError("provider timeout")

    summary = retry_blocking_untranslated_items_once(
        {0: payload},
        api_key="sk-test",
        model="demo-model",
        base_url="https://example.com/v1",
        workers=1,
        translations_dir=translations_dir,
        request_chat_content_fn=_fake_request,
    )

    assert summary["recovered_items"] == 0
    assert summary["blocking_after"] == 1
    assert summary["persisted"] == 0
    assert payload[0]["final_status"] == "failed"
    assert payload[0]["should_translate"] is True
    assert payload[0].get("translated_text") in (None, "")
    assert blocking_untranslated_items({0: payload})[0]["item_id"] == "p001-b001"

    try:
        run_export_gate(
            {"translated_pages_map": {0: payload}},
            job_id="job-strict",
            translations_dir=translations_dir,
            artifacts_dir=tmp_path / "artifacts",
            allow_partial_export=False,
            retry_summary=summary,
        )
    except TranslationUnresolvedItemsError as exc:
        assert exc.failure_code == "translation_unresolved_items"
        assert exc.unresolved_count == 1
        assert exc.items == [
            {
                "item_id": "p001-b001",
                "page": 1,
                "reason": "sentence_level_fallback_failed",
            }
        ]
    else:
        raise AssertionError("strict gate must still reject the unresolved item")
    assert not (tmp_path / "artifacts" / PARTIAL_EXPORT_ARTIFACT_NAME).exists()


def test_partial_export_writes_artifact_and_visible_marker(tmp_path: Path) -> None:
    payload = [_failed_item()]
    translations_dir = tmp_path / "translated"
    artifacts_dir = tmp_path / "artifacts"
    page_path = _write_page(translations_dir, 0, payload)

    gate = run_export_gate(
        {"translated_pages_map": {0: payload}},
        job_id="job-partial",
        translations_dir=translations_dir,
        artifacts_dir=artifacts_dir,
        allow_partial_export=True,
        retry_summary={"blocking_before": 1, "recovered_items": 0},
    )

    assert gate["partial_export"] is True
    assert gate["partial_export_path"] == str(artifacts_dir / PARTIAL_EXPORT_ARTIFACT_NAME)
    artifact = json.loads(Path(gate["partial_export_path"]).read_text(encoding="utf-8"))
    assert artifact["job_id"] == "job-partial"
    assert artifact["policy"] == "strict_gate_partial_export_opt_in"
    assert artifact["marker"] == PARTIAL_EXPORT_MARKER
    assert artifact["unresolved_translation_count"] == 1
    assert artifact["items"] == [
        {
            "item_id": "p001-b001",
            "page": 1,
            "reason": "sentence_level_fallback_failed",
            "final_status": "failed",
        }
    ]
    serialized = json.dumps(artifact, ensure_ascii=False)
    assert SOURCE_TEXT not in serialized
    assert TRANSLATED_TEXT not in serialized

    saved = json.loads(page_path.read_text(encoding="utf-8"))
    assert saved[0]["partial_export_marker"] is True
    assert saved[0]["translated_text"] == f"{SOURCE_TEXT} {PARTIAL_EXPORT_MARKER}"
    assert saved[0]["protected_translated_text"] == f"{SOURCE_TEXT} {PARTIAL_EXPORT_MARKER}"
    assert saved[0]["final_status"] == "failed"
    assert saved[0]["should_translate"] is True

    again = mark_partial_export_items(
        {0: payload},
        [
            {
                "item_id": "p001-b001",
                "page_idx": 0,
                "reason": "sentence_level_fallback_failed",
            }
        ],
    )
    assert again == [
        {
            "item_id": "p001-b001",
            "page_idx": 0,
            "page": 1,
            "final_status": "failed",
            "reason": "sentence_level_fallback_failed",
        }
    ]
    assert saved[0]["translated_text"].count(PARTIAL_EXPORT_MARKER) == 1
    assert payload[0]["translated_text"].count(PARTIAL_EXPORT_MARKER) == 1


def test_successful_retry_lets_the_strict_gate_continue(tmp_path: Path) -> None:
    payload = [_failed_item()]
    translations_dir = tmp_path / "translated"
    _write_page(translations_dir, 0, payload)

    def _fake_request(*_args, **_kwargs):
        return TRANSLATED_TEXT

    summary = retry_blocking_untranslated_items_once(
        {0: payload},
        api_key="sk-test",
        model="demo-model",
        base_url="https://example.com/v1",
        workers=1,
        translations_dir=translations_dir,
        request_chat_content_fn=_fake_request,
    )

    gate = run_export_gate(
        {"translated_pages_map": {0: payload}},
        job_id="job-recovered",
        translations_dir=translations_dir,
        artifacts_dir=tmp_path / "artifacts",
        allow_partial_export=False,
        retry_summary=summary,
    )

    assert gate["partial_export"] is False
    assert gate["blocking_items"] == []
    assert not (tmp_path / "artifacts" / PARTIAL_EXPORT_ARTIFACT_NAME).exists()


def test_gate_preview_lists_page_item_reason_and_truncates() -> None:
    blocked = [
        {
            "item_id": f"p001-b{index:03d}",
            "page_idx": 0,
            "reason": "stream_decode_failed",
        }
        for index in range(10)
    ]

    preview = blocking_untranslated_preview(blocked)

    assert preview.startswith("p1:p001-b000:stream_decode_failed")
    assert "+2 more" in preview


def test_partial_export_keeps_original_source_text_for_untranslated_block() -> None:
    payload = [_failed_item(source_text="A formula stays in place.")]

    annotated = mark_partial_export_items({0: payload})

    assert [entry["item_id"] for entry in annotated] == ["p001-b001"]
    assert payload[0]["translated_text"].startswith("A formula stays in place.")
    assert payload[0]["translated_text"].endswith(PARTIAL_EXPORT_MARKER)
    # The strict gate still treats the block as unresolved; partial export only
    # changes what the renderer draws, never the recorded final status.
    assert blocking_untranslated_items({0: payload})[0]["item_id"] == "p001-b001"
