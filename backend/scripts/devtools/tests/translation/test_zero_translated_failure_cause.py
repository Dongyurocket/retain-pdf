from __future__ import annotations

import sys
from pathlib import Path

REPO_SCRIPTS_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_SCRIPTS_ROOT))

from services.translation.workflow.execution_runner import dominant_failure_cause


def test_zero_translation_failure_reports_most_frequent_upstream_cause():
    pages = {
        0: [
            {
                "item_id": f"block-{index}",
                "should_translate": True,
                "final_status": "failed",
                "translation_diagnostics": {
                    "final_status": "failed",
                    "error_trace": [{"code": code, "message": message}],
                },
            }
            for index, (code, message) in enumerate(
                [
                    ("HTTPError", "401 invalid API key"),
                    ("HTTPError", "401 invalid API key"),
                    ("HTTPError", "429 rate limited"),
                ]
            )
        ]
    }

    cause = dominant_failure_cause(pages)

    assert "401 invalid API key" in cause
    assert "2/3 failed translatable items" in cause
