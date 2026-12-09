"""Apply API overrides once, at the dedicated worker process boundary.

Existing rendering consumers (including preprocessing threads and Node children)
share these three environment settings. Absent fields deliberately leave the
process environment untouched, so legacy requests keep their original behavior.
This function must not be called by a shared, multi-job server process.
"""
from __future__ import annotations

import os

from foundation.shared.stage_specs import optional_render_fields


def apply_worker_render_options(params: object) -> None:
    values = optional_render_fields({
        key: getattr(params, key, None)
        for key in ("toc_mode", "symbol_replace", "rpr_font_weight")
    })
    for key, env in (
        ("toc_mode", "RETAIN_TOC_MODE"),
        ("symbol_replace", "RETAIN_SYMBOL_REPLACE"),
        ("rpr_font_weight", "RETAIN_RPR_PDF_FONT_WEIGHT"),
    ):
        value = values[key]
        if value is not None:
            os.environ[env] = str(value).lower()
