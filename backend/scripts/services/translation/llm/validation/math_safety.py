from __future__ import annotations

import re

from services.pipeline_shared.direct_typst_math import has_balanced_unescaped_dollars


UNESCAPED_INLINE_DOLLAR_RE = re.compile(r"(?<!\\)\$")


def has_balanced_inline_math_delimiters(text: str) -> bool:
    return has_balanced_unescaped_dollars(text or "")


__all__ = ["UNESCAPED_INLINE_DOLLAR_RE", "has_balanced_inline_math_delimiters"]
