from __future__ import annotations

import json

import pytest

from foundation.shared.stage_specs import ProviderStageSpec
from services.ocr_provider.paddle_api import build_optional_payload


OPTIONS = {
    "use_seal_recognition": True,
    "restructure_pages": True,
    "merge_tables": False,
    "relevel_titles": True,
    "use_layout_deform": True,
    "layout_deform_conf_thresh": 0.65,
    "layout_deform_min_roll": 1.5,
    "layout_deform_min_shear": 2,
    "layout_deform_min_keystone": 3,
    "layout_split_formula": False,
}


def test_provider_spec_preserves_v4_types_to_real_paddle_payload(tmp_path):
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF-1.4\n")
    payload = {
        "schema_version": "provider.stage.v1", "stage": "provider",
        "job": {"job_id": "phase2", "job_root": str(tmp_path), "workflow": "book"},
        "source": {"file_path": str(source)},
        "ocr": {"provider": "paddle", "paddle_model": "PaddleOCR-VL-1.8", "options": OPTIONS},
        "translation": {}, "render": {},
    }
    spec_path = tmp_path / "provider.spec.json"
    spec_path.write_text(json.dumps(payload))
    spec = ProviderStageSpec.load(spec_path)
    assert spec.ocr.options == OPTIONS
    result = build_optional_payload(spec.ocr.paddle_model, spec.ocr.options)
    for key, value in OPTIONS.items():
        camel = key.split("_")[0] + "".join(part.title() for part in key.split("_")[1:])
        assert result[camel] == value
        assert type(result[camel]) is type(value)


@pytest.mark.parametrize("model,expected", [("PaddleOCR-VL-1.6", True), ("PaddleOCR-VL-1.8", False)])
def test_omitted_postprocessing_keeps_model_specific_defaults(model, expected):
    result = build_optional_payload(model)
    assert result["restructurePages"] is expected
    assert result["mergeTables"] is expected
    assert result["relevelTitles"] is expected


def test_vl18_only_thresholds_do_not_leak_to_older_models():
    result = build_optional_payload("PaddleOCR-VL-1.6", OPTIONS)
    assert result["useSealRecognition"] is True
    assert result["mergeTables"] is False
    for key in ["useLayoutDeform", "layoutSplitFormula", "layoutDeformConfThresh", "layoutDeformMinRoll",
                "layoutDeformMinShear", "layoutDeformMinKeystone"]:
        assert key not in result
