from __future__ import annotations

import sys
from pathlib import Path

import pytest
import requests


REPO_SCRIPTS_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_SCRIPTS_ROOT))


from services.ocr_provider import paddle_api
from services.document_schema.provider_adapters.paddle.page_trace import attach_layout_trace, build_layout_box_lookup, build_page_trace
from services.document_schema.provider_adapters.paddle.block_labels import map_block_kind
from services.translation.core.text_rules import CJK_CHAR_RE
from services.translation.services.policy.reference_section import normalize_reference_heading
from services.ocr_provider import paddle_markdown
from services.mineru import mineru_api
from services.network import retry as network_retry


class _Response:
    def __init__(self, status_code: int, headers: dict[str, str] | None = None) -> None:
        self.status_code = status_code
        self.headers = headers or {}
        self.url = "https://paddleocr.aistudio-app.com/api/v2/ocr/jobs"
        self.reason = "error"

    def raise_for_status(self) -> None:
        raise requests.HTTPError(f"{self.status_code} Client Error", response=self)


class _Session:
    def __init__(self, response: _Response) -> None:
        self.response = response
        self.calls = 0

    def request(self, *_args, **_kwargs):
        self.calls += 1
        return self.response


def test_paddle_request_retries_429_and_raises_rate_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    session = _Session(_Response(429, headers={"Retry-After": "1"}))
    sleeps: list[float] = []

    monkeypatch.setattr(paddle_api, "_get_session", lambda: session)
    monkeypatch.setenv(paddle_api.PADDLE_RETRY_ATTEMPTS_ENV, "2")
    monkeypatch.setattr(paddle_api.time, "sleep", lambda seconds: sleeps.append(seconds))

    with pytest.raises(paddle_api.PaddleRateLimitError):
        paddle_api._request_with_retry("get", "https://paddleocr.aistudio-app.com/api/v2/ocr/jobs", timeout=1)

    assert session.calls == 2
    assert sleeps == [1.0]


def test_paddle_request_does_not_retry_auth_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    session = _Session(_Response(401))

    monkeypatch.setattr(paddle_api, "_get_session", lambda: session)
    monkeypatch.setenv(paddle_api.PADDLE_RETRY_ATTEMPTS_ENV, "3")

    with pytest.raises(requests.HTTPError):
        paddle_api._request_with_retry("get", "https://paddleocr.aistudio-app.com/api/v2/ocr/jobs", timeout=1)

    assert session.calls == 1


def test_paddle_optional_payload_sets_page_limit() -> None:
    payload = paddle_api.build_optional_payload("PaddleOCR-VL-1.5")
    assert payload["max_num_input_imgs"] == 999

    structure_payload = paddle_api.build_optional_payload("PP-StructureV3")
    assert structure_payload["max_num_input_imgs"] == 999


def test_paddle_optional_payload_vl18_gates_and_overrides_v4_options() -> None:
    legacy = paddle_api.build_optional_payload("PaddleOCR-VL-1.6", {"use_layout_deform": True, "layout_split_formula": True})
    assert not any(key.startswith("layoutDeform") or key in {"useLayoutDeform", "layoutSplitFormula"} for key in legacy)
    assert legacy["useSealRecognition"] is False
    vl18 = paddle_api.build_optional_payload("paddleocr-vl-1.8")
    mixed = paddle_api.build_optional_payload("PaddleOCR-VL-1.8", {"merge_tables": True, "restructure_pages": False})
    assert mixed["mergeTables"] and not mixed["restructurePages"] and not mixed["relevelTitles"]
    assert legacy["restructurePages"] and legacy["mergeTables"]
    assert all(vl18[key] is False for key in ("restructurePages", "mergeTables", "relevelTitles"))
    disabled = paddle_api.build_optional_payload("PaddleOCR-VL-1.8", {key: False for key in ("restructure_pages", "merge_tables", "relevel_titles")})
    assert all(disabled[key] is False for key in ("restructurePages", "mergeTables", "relevelTitles"))
    assert vl18["useLayoutDeform"] is False and "layoutSplitFormula" not in vl18
    overridden = paddle_api.build_optional_payload("PaddleOCR-VL-1.8", {"use_layout_deform": True, "layout_deform_min_roll": 2.5, "layout_split_formula": True})
    assert overridden["useLayoutDeform"] is True
    assert overridden["layoutDeformMinRoll"] == 2.5
    assert overridden["layoutSplitFormula"] is True


def test_paddle_model_defaults_and_aliases_use_shared_config() -> None:
    assert paddle_api.normalize_model_name("") == "PaddleOCR-VL-1.6"
    assert paddle_api.normalize_model_name("paddleocr-vl") == "PaddleOCR-VL-1.6"
    assert paddle_api.normalize_model_name("paddle-ocr-vl-1.6") == "PaddleOCR-VL-1.6"
    assert paddle_api.normalize_model_name("paddleocr-vl-1.5") == "PaddleOCR-VL-1.5"
    assert paddle_api.normalize_model_name("paddleocr-vl-1.8") == "PaddleOCR-VL-1.8"


def test_layout_trace_matches_quad_and_preserves_warp_params() -> None:
    lookup = build_layout_box_lookup([{"coordinate": [10, 20, 30, 40], "quad": [[10, 20], [30, 20], [30, 40], [10, 40]]}])
    metadata = attach_layout_trace(metadata={}, bbox=[10.5, 20, 30, 40], layout_box_lookup=lookup)
    assert metadata["layout_det_matched"] is True
    assert len(metadata["layout_det_polygon"]) == 4
    far = attach_layout_trace(metadata={}, bbox=[50, 50, 70, 70], layout_box_lookup=lookup)
    assert far["layout_det_matched"] is False
    trace = build_page_trace(page_payload={}, pruned={"layout_det_res": {"warp_params": [1, 0.9, 2, 3, 4]}}, preprocessed_image="")
    assert trace["layout_det_res"]["warp_params"] == [1, 0.9, 2, 3, 4]


def test_shared_cjk_regex_covers_extension_and_reference_heading_normalization() -> None:
    assert CJK_CHAR_RE.search("\U00020000\U0002a700\U00030000\U000323af")
    assert CJK_CHAR_RE.search("\uf900")
    assert CJK_CHAR_RE.search("ASCII") is None
    assert normalize_reference_heading("参考文献") == "参考文献"


@pytest.mark.parametrize("label, expected", [
    ("inline_formula", ("formula", "inline_formula", ["formula", "inline_formula"])),
    ("reference", ("text", "reference_section", ["reference_zone", "skip_translation"])),
    ("seal", ("image", "seal", ["image", "seal", "skip_translation"])),
    ("vertical_text", ("text", "vertical_text", ["vertical_text", "skip_translation"])),
])
def test_new_paddle_block_labels_map_to_non_translatable_kinds(label, expected) -> None:
    assert map_block_kind(label)[:3] == expected


def test_page_trace_warns_on_non_monotonic_block_order_without_reordering() -> None:
    trace = build_page_trace(
        page_payload={},
        pruned={"parsing_res_list": [{"block_order": 2}, {"block_order": 1}]},
        preprocessed_image="",
    )
    assert trace["diagnostics"][0]["code"] == "non_monotonic_block_order"


def test_mineru_request_retries_429_and_raises_rate_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    session = _Session(_Response(429, headers={"Retry-After": "1"}))
    sleeps: list[float] = []

    monkeypatch.setattr(mineru_api, "_get_session", lambda: session)
    monkeypatch.setenv(mineru_api.MINERU_RETRY_ATTEMPTS_ENV, "2")
    monkeypatch.setattr(mineru_api.time, "sleep", lambda seconds: sleeps.append(seconds))

    with pytest.raises(mineru_api.MinerURateLimitError):
        mineru_api.request_mineru("get", "https://mineru.net/api/v4/extract/task/test", timeout=1)

    assert session.calls == 2
    assert sleeps == [1.0]


def test_sanitize_url_for_log_strips_query_and_fragment() -> None:
    signed_url = "https://cdn.example.com/bundle.zip?X-Amz-Signature=super-secret&X-Amz-Expires=900#frag"
    sanitized = network_retry.sanitize_url_for_log(signed_url)
    assert sanitized.startswith("https://cdn.example.com/bundle.zip")
    assert "super-secret" not in sanitized
    assert "X-Amz-Signature" not in sanitized
    assert "frag" not in sanitized


def test_sanitize_url_for_log_leaves_url_without_query_untouched() -> None:
    plain_url = "https://cdn.example.com/bundle.zip"
    assert network_retry.sanitize_url_for_log(plain_url) == plain_url


def test_mineru_request_retry_print_redacts_query_string(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    session = _Session(_Response(429, headers={"Retry-After": "1"}))

    monkeypatch.setattr(mineru_api, "_get_session", lambda: session)
    monkeypatch.setenv(mineru_api.MINERU_RETRY_ATTEMPTS_ENV, "2")
    monkeypatch.setattr(mineru_api.time, "sleep", lambda seconds: None)

    signed_url = "https://mineru.net/api/v4/extract/task/test?token=SUPER-SECRET-TOKEN"
    with pytest.raises(mineru_api.MinerURateLimitError):
        mineru_api.request_mineru("get", signed_url, timeout=1)

    captured = capsys.readouterr()
    assert "SUPER-SECRET-TOKEN" not in captured.out
    assert "redacted" in captured.out


def test_paddle_markdown_remote_image_uses_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    class Response:
        content = b"image-bytes"

    calls: list[tuple[str, str]] = []

    def fake_request_with_retry(_session, method, url, **_kwargs):
        calls.append((method, url))
        return Response()

    monkeypatch.setattr(paddle_markdown, "request_with_retry", fake_request_with_retry)

    assert paddle_markdown.decode_paddle_markdown_image("https://example.test/image.png") == b"image-bytes"
    assert calls == [("get", "https://example.test/image.png")]
