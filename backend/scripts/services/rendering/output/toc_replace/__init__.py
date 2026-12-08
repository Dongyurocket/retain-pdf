"""Optional in-place replacement for normalized TOC entry blocks."""

from services.rendering.output.toc_replace.apply import apply_toc_replace
from services.rendering.output.toc_replace.plan import TOC_MODE_REFLOW
from services.rendering.output.toc_replace.plan import TOC_MODE_REPLACE
from services.rendering.output.toc_replace.plan import TocReplacePlan
from services.rendering.output.toc_replace.plan import plan_toc_replace

__all__ = [
    "TOC_MODE_REFLOW",
    "TOC_MODE_REPLACE",
    "TocReplacePlan",
    "apply_toc_replace",
    "plan_toc_replace",
]
