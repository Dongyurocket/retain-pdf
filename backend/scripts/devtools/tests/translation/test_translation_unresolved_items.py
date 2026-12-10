import json
import sys
from pathlib import Path


REPO_SCRIPTS_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_SCRIPTS_ROOT))

from foundation.shared.structured_errors import (  # noqa: E402
    TranslationUnresolvedItemsError,
    classify_exception,
    sanitize_failure_text,
)
from services.translation.entrypoints.translate_only_pipeline import (  # noqa: E402
    _unresolved_items_payload,
)


ITEMS = [
    {
        "item_id": "p001-b001",
        "page": 1,
        "reason": "stream_decode_failed",
        "raw_excerpt": "StreamFrameDecodeError: invalid chunk header at frame 3",
    },
    {
        "item_id": "p002-b004",
        "page": 2,
        "reason": "fallback_to=retry_required",
        "raw_excerpt": "TranslationProtocolError: protocol/json shell",
    },
]


def _classify(items, *, root_cause=""):
    try:
        raise TranslationUnresolvedItemsError(items, root_cause=root_cause)
    except TranslationUnresolvedItemsError as exc:
        return exc, classify_exception(exc, default_stage="translation", provider="translation")


def test_exception_carries_count_items_and_first_raw_excerpt_as_root_cause():
    exc, _failure = _classify(ITEMS)

    assert exc.failure_code == "translation_unresolved_items"
    assert exc.unresolved_count == 2
    assert exc.items == [
        {"item_id": "p001-b001", "page": 1, "reason": "stream_decode_failed"},
        {"item_id": "p002-b004", "page": 2, "reason": "fallback_to=retry_required"},
    ]
    assert exc.root_cause == "StreamFrameDecodeError: invalid chunk header at frame 3"


def test_classify_exception_emits_dedicated_unresolved_failure_code():
    _exc, failure = _classify(ITEMS)

    payload = json.loads(failure.to_json())
    assert payload["failed_stage"] == "translation"
    assert payload["stage"] == "translation"
    assert payload["failure_code"] == "translation_unresolved_items"
    assert payload["error_type"] == "translation_unresolved_items"
    assert payload["failure_category"] == "translation"
    assert payload["summary"] == "翻译未完成：2 个片段未解决"
    assert payload["detail"] == "StreamFrameDecodeError: invalid chunk header at frame 3"
    assert payload["retryable"] is True
    assert payload["suggestion"] == "可只重试失败片段，或关闭流式/降低并发后重跑"
    assert payload["unresolved_count"] == 2
    assert payload["unresolved_items"] == [
        {"item_id": "p001-b001", "page": 1, "reason": "stream_decode_failed"},
        {"item_id": "p002-b004", "page": 2, "reason": "fallback_to=retry_required"},
    ]
    assert payload["raw_excerpt"] == "StreamFrameDecodeError: invalid chunk header at frame 3"


def test_unresolved_failure_redacts_credentials_from_root_cause():
    _exc, failure = _classify(
        ITEMS,
        root_cause=(
            "StreamFrameDecodeError: bad frame "
            "api_key=sk-live-1234567890 Authorization: Bearer secret-token-abc"
        ),
    )

    payload = json.loads(failure.to_json())
    assert "sk-live-1234567890" not in payload["detail"]
    assert "secret-token-abc" not in payload["detail"]
    assert "sk-live-1234567890" not in failure.to_json()
    assert "secret-token-abc" not in failure.to_json()


def test_sanitize_failure_text_keeps_ordinary_token_expiry_message():
    assert (
        sanitize_failure_text("token expired while calling provider")
        == "token expired while calling provider"
    )


def test_unresolved_items_payload_maps_page_number_and_item_raw_excerpt():
    translated_pages_map = {
        2: [
            {
                "item_id": "p003-b004",
                "page_idx": 2,
                "translation_diagnostics": {
                    "error_trace": [
                        {
                            "type": "stream",
                            "message": "StreamFrameDecodeError: bad frame header",
                        }
                    ]
                },
            }
        ]
    }
    blocked = [
        {
            "item_id": "p003-b004",
            "page_idx": 2,
            "reason": "stream_decode_failed",
        }
    ]

    payload = _unresolved_items_payload(blocked, translated_pages_map)

    assert payload == [
        {
            "item_id": "p003-b004",
            "page": 3,
            "reason": "stream_decode_failed",
            "raw_excerpt": "StreamFrameDecodeError: bad frame header",
        }
    ]

    _exc, failure = _classify(payload)
    classified = json.loads(failure.to_json())
    assert classified["summary"] == "翻译未完成：1 个片段未解决"
    assert classified["detail"] == "StreamFrameDecodeError: bad frame header"
    assert classified["unresolved_items"] == [
        {"item_id": "p003-b004", "page": 3, "reason": "stream_decode_failed"}
    ]


def test_empty_root_cause_falls_back_to_summary_detail():
    _exc, failure = _classify([{"item_id": "p001-b001", "page": 1, "reason": "untranslated"}])

    payload = json.loads(failure.to_json())
    assert payload["unresolved_count"] == 1
    assert payload["detail"] == "翻译未完成：1 个片段未解决"
    assert payload["retryable"] is True
