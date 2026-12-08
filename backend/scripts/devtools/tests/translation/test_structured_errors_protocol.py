import json
import sys
from pathlib import Path

import pytest


REPO_SCRIPTS_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_SCRIPTS_ROOT))

from foundation.shared.structured_errors import classify_exception
from foundation.shared.structured_errors import infer_failure_stage


def test_classify_exception_emits_new_and_legacy_failure_fields():
    try:
        raise RuntimeError("token expired while calling provider")
    except RuntimeError as exc:
        failure = classify_exception(exc, default_stage="translation", provider="translation")

    payload = json.loads(failure.to_json())
    assert payload["failed_stage"] == "translation"
    assert payload["stage"] == "translation"
    assert payload["failure_code"] == "auth_failed"
    assert payload["error_type"] == "auth_failed"
    assert payload["failure_category"] == "auth"
    assert payload["provider_stage"] == ""
    assert payload["provider_code"] == ""
    assert payload["retryable"] is False
    assert payload["suggestion"]
    assert payload["raw_excerpt"] == "token expired while calling provider"
    assert payload["detail"] == "token expired while calling provider"


def test_classify_exception_extracts_provider_code_and_provider_category():
    try:
        raise RuntimeError("MinerU API error code=A0211: token expired during mineru_processing")
    except RuntimeError as exc:
        failure = classify_exception(exc, default_stage="provider", provider="mineru")

    payload = json.loads(failure.to_json())
    assert payload["failed_stage"] == "provider"
    assert payload["failure_code"] == "auth_failed"
    assert payload["failure_category"] == "auth"
    assert payload["provider_stage"] == "mineru_processing"
    assert payload["provider_code"] == "A0211"
    assert payload["provider"] == "mineru"
    assert payload["summary"] == "鉴权失败"
    assert "凭据" in payload["suggestion"] or "token" in payload["suggestion"].lower()


def test_direct_typst_protocol_shell_is_classified_as_translation_not_render():
    trace = (
        'File "/Applications/RetainPDF.app/Contents/Resources/backend/scripts/'
        'services/translation/llm/shared/orchestration/direct_typst.py", line 399\n'
        "services.translation.llm.validation.errors.TranslationProtocolError: "
        "p007-b004: translated output still contains protocol/json shell"
    )

    assert infer_failure_stage(
        default_stage="render",
        trace_text=trace,
        detail="p007-b004: translated output still contains protocol/json shell",
    ) == "translation"

    try:
        raise RuntimeError("p007-b004: translated output still contains protocol/json shell")
    except RuntimeError as exc:
        failure = classify_exception(exc, default_stage="render", provider="translation")

    payload = json.loads(failure.to_json())
    assert payload["failed_stage"] == "translation"
    assert payload["failure_category"] == "translation"
    assert payload["failure_code"] == "translation_protocol_shell"


def test_rate_limit_errors_are_classified_as_retryable_rate_limit():
    try:
        raise RuntimeError("Paddle OCR rate limited after 3 attempts: too many requests retry-after=60")
    except RuntimeError as exc:
        failure = classify_exception(exc, default_stage="provider", provider="paddle")

    payload = json.loads(failure.to_json())
    assert payload["failed_stage"] == "provider"
    assert payload["failure_code"] == "upstream_rate_limited"
    assert payload["failure_category"] == "rate_limit"
    assert payload["retryable"] is True
    assert "限流" in payload["summary"]


@pytest.mark.parametrize("status, body", [(402, "payment required"), (429, "Arrearage: account balance exhausted")])
def test_quota_failures_are_non_retryable_billing_failures(status, body):
    import requests

    response = requests.Response()
    response.status_code = status
    response.url = "https://gateway.example/v1/chat/completions"
    response._content = body.encode()
    try:
        raise requests.HTTPError(f"{status} upstream rejection {body}", response=response)
    except requests.HTTPError as exc:
        failure = classify_exception(exc, default_stage="translation", provider="translation")
    payload = json.loads(failure.to_json())
    assert payload["failed_stage"] == "translation"
    assert payload["failure_code"] == "upstream_quota_exhausted"
    assert payload["failure_category"] == "billing"
    assert payload["retryable"] is False


@pytest.mark.parametrize(
    ("status", "body", "failure_code"),
    [
        (429, '{"code":"model_not_found"}', "upstream_model_unavailable"),
        (404, '{"code":"model_not_found"}', "upstream_model_unavailable"),
        (400, '{"code":"invalid_model"}', "upstream_model_unavailable"),
        (403, '{"code":"unsupported_country_region_territory"}', "upstream_region_unsupported"),
        (400, '{"message":"country, region, or territory not supported"}', "upstream_region_unsupported"),
    ],
)
def test_model_and_region_business_rejections_are_non_retryable(status, body, failure_code):
    import requests

    response = requests.Response()
    response.status_code = status
    response.url = "https://gateway.example/v1/chat/completions"
    response._content = body.encode()
    try:
        raise requests.HTTPError(f"{status} upstream rejection {body}", response=response)
    except requests.HTTPError as exc:
        failure = classify_exception(exc, default_stage="translation", provider="translation")
    payload = json.loads(failure.to_json())
    assert payload["failure_code"] == failure_code
    assert payload["retryable"] is False


def test_paddle_12001_is_structured_as_quota_exhaustion():
    try:
        raise RuntimeError("Paddle submit failed: errorCode=12001 msg=daily request quota reached")
    except RuntimeError as exc:
        failure = classify_exception(exc, default_stage="provider", provider="paddle")
    payload = json.loads(failure.to_json())
    assert payload["failure_code"] == "upstream_quota_exhausted"
    assert payload["provider_code"] == "12001"
    assert payload["retryable"] is False
