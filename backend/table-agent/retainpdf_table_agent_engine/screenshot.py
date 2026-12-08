"""Optional PDF screenshot helpers; the agent core never imports PyMuPDF."""
from __future__ import annotations

import base64
from typing import Any

SCREENSHOT_LONG_SIDE = 1000
SCREENSHOT_MARGIN_PT = 3.0
SCREENSHOT_MAX_ZOOM = 4.0
SCREENSHOT_MAX_BYTES = 3_500_000


def table_screenshot(page: Any, bbox: Any, *, long_side: int = SCREENSHOT_LONG_SIDE) -> tuple[bytes, str]:
    x0, y0, x1, y1 = (float(value) for value in bbox)
    rect = page.rect
    clip = (max(float(rect.x0), x0 - SCREENSHOT_MARGIN_PT), max(float(rect.y0), y0 - SCREENSHOT_MARGIN_PT),
            min(float(rect.x1), x1 + SCREENSHOT_MARGIN_PT), min(float(rect.y1), y1 + SCREENSHOT_MARGIN_PT))
    longest = max(clip[2] - clip[0], clip[3] - clip[1], 1.0)
    zoom = min(long_side / longest, SCREENSHOT_MAX_ZOOM)
    pixmap = page.get_pixmap(dpi=max(36, round(72 * zoom)), clip=clip, alpha=False)
    data = pixmap.tobytes("png")
    return (data, "image/png") if len(data) <= SCREENSHOT_MAX_BYTES else (pixmap.tobytes("jpeg"), "image/jpeg")


def table_screenshot_part(page: Any, bbox: Any) -> dict[str, Any]:
    data, media_type = table_screenshot(page, bbox)
    encoded = base64.b64encode(data).decode("ascii")
    return {"type": "image_url", "image_url": {"url": f"data:{media_type};base64,{encoded}"}}


__all__ = ["SCREENSHOT_LONG_SIDE", "table_screenshot", "table_screenshot_part"]
