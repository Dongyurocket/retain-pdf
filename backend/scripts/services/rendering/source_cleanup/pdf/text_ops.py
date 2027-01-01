from __future__ import annotations

from dataclasses import dataclass
import math
from statistics import median

import pikepdf
from pikepdf import Name

from services.rendering.source_cleanup.pdf.hit_test import RectTuple
from services.rendering.source_cleanup.pdf.pdf_math import PdfMatrix
from services.rendering.source_cleanup.pdf.pdf_math import matrix_point
from services.rendering.source_cleanup.pdf.pdf_math import to_float


TEXT_SHOW_OPERATORS = {"Tj", "TJ", "'", '"'}
DEFAULT_TEXT_ADVANCE_PT = 18.0
MIN_TEXT_BOX_HEIGHT_PT = 2.0
TEXT_DEFAULT_RENDER_MODE = 0
DEFAULT_GLYPH_WIDTH_EM = 0.5


@dataclass(frozen=True, slots=True)
class FontMetricsInfo:
    is_cid: bool = False
    avg_glyph_width_em: float = DEFAULT_GLYPH_WIDTH_EM
    uncertain_width: bool = False
    bytes_per_glyph: int | None = None


@dataclass(slots=True)
class TextState:
    font_size: float = 12.0
    char_spacing: float = 0.0
    word_spacing: float = 0.0
    horizontal_scaling: float = 1.0
    rise: float = 0.0
    render_mode: int = TEXT_DEFAULT_RENDER_MODE
    font_name: str = ""
    font_metrics: FontMetricsInfo | None = None

    def copy(self) -> "TextState":
        return TextState(
            font_size=self.font_size,
            char_spacing=self.char_spacing,
            word_spacing=self.word_spacing,
            horizontal_scaling=self.horizontal_scaling,
            rise=self.rise,
            render_mode=self.render_mode,
            font_name=self.font_name,
            font_metrics=self.font_metrics,
        )

    def set_font_size(self, font_size: float) -> None:
        self.font_size = max(float(font_size), 0.1)

    def set_font(
        self,
        font_name: str,
        font_size: float,
        *,
        font_metrics: FontMetricsInfo | None = None,
    ) -> None:
        self.font_name = str(font_name or "")
        self.set_font_size(font_size)
        self.font_metrics = font_metrics

    def set_char_spacing(self, char_spacing: float) -> None:
        self.char_spacing = float(char_spacing)

    def set_word_spacing(self, word_spacing: float) -> None:
        self.word_spacing = float(word_spacing)

    def set_horizontal_scaling(self, percent: float) -> None:
        self.horizontal_scaling = max(float(percent) / 100.0, 0.01)

    def set_rise(self, rise: float) -> None:
        self.rise = float(rise)

    def set_render_mode(self, render_mode: int) -> None:
        self.render_mode = int(render_mode)


TextOperandMetrics = tuple[int, int, float]


def font_metrics_from_resources(stream_obj: object) -> dict[str, FontMetricsInfo]:
    """Inspect ``/Resources /Font`` to extract conservative per-font width metadata."""
    try:
        container = stream_obj.obj if isinstance(stream_obj, pikepdf.Page) else stream_obj
        resources = container.get(Name("/Resources"))
        if resources is None:
            return {}
        fonts_dict = resources.get(Name("/Font"))
        if fonts_dict is None:
            return {}
    except Exception:
        return {}
    metrics: dict[str, FontMetricsInfo] = {}
    try:
        items = list(fonts_dict.items())
    except Exception:
        return {}
    for name, font_obj in items:
        key = str(name)
        info = _inspect_font_object(font_obj)
        metrics[key] = info
        if key.startswith("/"):
            metrics[key[1:]] = info
    return metrics


def _inspect_font_object(font_obj: object) -> FontMetricsInfo:
    try:
        subtype = str(font_obj.get(Name("/Subtype")) or "")
        descendants = font_obj.get(Name("/DescendantFonts"))
        is_cid = subtype == "/Type0" or descendants is not None
        if is_cid:
            encoding = str(font_obj.get(Name("/Encoding")) or "")
            is_identity_2byte = encoding in {"/Identity-H", "/Identity-V"}
            width_em, has_explicit_widths = _cid_font_width_em(descendants)
            return FontMetricsInfo(
                is_cid=True,
                avg_glyph_width_em=width_em,
                uncertain_width=not (is_identity_2byte and has_explicit_widths),
                bytes_per_glyph=2 if is_identity_2byte and has_explicit_widths else None,
            )
        widths_obj = font_obj.get(Name("/Widths"))
        if isinstance(widths_obj, pikepdf.Array):
            positive = [to_float(w) for w in widths_obj if to_float(w) > 0.0]
            if positive:
                avg_em = max(0.25, min(1.05, float(median(positive)) / 1000.0))
                return FontMetricsInfo(is_cid=False, avg_glyph_width_em=avg_em, uncertain_width=False, bytes_per_glyph=1)
    except Exception:
        return FontMetricsInfo()
    return FontMetricsInfo()


def _cid_font_width_em(descendants: object) -> tuple[float, bool]:
    if not isinstance(descendants, pikepdf.Array) or not descendants:
        return DEFAULT_GLYPH_WIDTH_EM, False
    try:
        cid_font = descendants[0]
        w_array = cid_font.get(Name("/W"))
        sample_widths: list[float] = []
        if isinstance(w_array, pikepdf.Array):
            idx = 0
            while idx + 1 < len(w_array):
                second = w_array[idx + 1]
                if isinstance(second, pikepdf.Array):
                    for item in second:
                        val = to_float(item)
                        if val > 0.0:
                            sample_widths.append(val)
                    idx += 2
                elif idx + 2 < len(w_array):
                    val = to_float(w_array[idx + 2])
                    if val > 0.0:
                        sample_widths.append(val)
                    idx += 3
                else:
                    break
        if sample_widths:
            return max(0.35, min(1.1, float(median(sample_widths)) / 1000.0)), True
        dw_obj = cid_font.get(Name("/DW"))
        if dw_obj is not None:
            dw = to_float(dw_obj)
            if dw > 0.0:
                return max(0.35, min(1.1, dw / 1000.0)), True
    except Exception:
        return DEFAULT_GLYPH_WIDTH_EM, False
    return DEFAULT_GLYPH_WIDTH_EM, False


def text_operand_length(operands: object, *, font_metrics: FontMetricsInfo | None = None) -> int:
    return text_operand_metrics(operands, font_metrics=font_metrics)[0]


def text_operand_profile(operands: object, *, font_metrics: FontMetricsInfo | None = None) -> tuple[int, int, float]:
    return text_operand_metrics(operands, font_metrics=font_metrics)


def text_operand_metrics(operands: object, *, font_metrics: FontMetricsInfo | None = None) -> TextOperandMetrics:
    if not operands:
        return (0, 0, 0.0)
    value = operands[-1] if len(operands) > 1 else operands[0]
    return _value_text_metrics(value, font_metrics=font_metrics)


def text_advance_tx(
    text_matrix: PdfMatrix,
    operands: object,
    *,
    text_length: int | None = None,
    text_metrics: TextOperandMetrics | None = None,
    text_state: TextState | None = None,
) -> float:
    state = text_state or TextState(font_size=max(abs(text_matrix[0]), 1.0))
    metrics = text_metrics or text_operand_metrics(operands, font_metrics=state.font_metrics)
    text_length = metrics[0] if text_length is None else text_length
    glyph_width_em = (
        state.font_metrics.avg_glyph_width_em
        if state.font_metrics is not None
        else DEFAULT_GLYPH_WIDTH_EM
    )
    glyph_advance = text_length * state.font_size * glyph_width_em
    spacing_advance = text_length * state.char_spacing + metrics[1] * state.word_spacing
    adjustment_advance = -metrics[2] * state.font_size / 1000.0
    tx = max(0.0, (glyph_advance + spacing_advance + adjustment_advance) * state.horizontal_scaling)
    return max(1.0, tx)


def estimated_text_rect(
    matrix: PdfMatrix,
    *,
    text_length: int,
    text_state: TextState | None = None,
) -> RectTuple:
    ua, ub, uc, ud, ux, uy = matrix
    glyph_width_em = (
        text_state.font_metrics.avg_glyph_width_em
        if (text_state is not None and text_state.font_metrics is not None)
        else DEFAULT_GLYPH_WIDTH_EM
    )
    scale_x = math.hypot(ua, ub)
    scale_y = math.hypot(uc, ud)
    if scale_x <= 1e-6 and scale_y <= 1e-6:
        fallback_h = max(
            text_state.font_size if text_state is not None else MIN_TEXT_BOX_HEIGHT_PT,
            MIN_TEXT_BOX_HEIGHT_PT,
        )
        width = max(fallback_h * glyph_width_em * max(text_length, 1), 1.0)
        return (ux, uy - fallback_h * 0.35, ux + width, uy + fallback_h * 1.05)

    # Preserve scaled user-space basis vectors (ua, ub) and (uc, ud) so CTM/Tm
    # scaling (e.g. 0.1 cm with 100 Tf) and rotations produce exact user rects.
    if scale_x <= 1e-6:
        ua, ub = ud, -uc
    if scale_y <= 1e-6:
        uc, ud = -ub, ua

    width_em = max(glyph_width_em, glyph_width_em * max(text_length, 1))
    corners = (
        (0.0, -0.35),
        (width_em, -0.35),
        (0.0, 1.05),
        (width_em, 1.05),
    )
    xs = [ux + ex * ua + ey * uc for ex, ey in corners]
    ys = [uy + ex * ub + ey * ud for ex, ey in corners]
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    if x1 - x0 < MIN_TEXT_BOX_HEIGHT_PT:
        pad = (MIN_TEXT_BOX_HEIGHT_PT - (x1 - x0)) / 2.0
        x0 -= pad
        x1 += pad
    if y1 - y0 < MIN_TEXT_BOX_HEIGHT_PT:
        pad = (MIN_TEXT_BOX_HEIGHT_PT - (y1 - y0)) / 2.0
        y0 -= pad
        y1 += pad
    return (x0, y0, x1, y1)


def estimated_user_text_geometry(
    ctm: PdfMatrix,
    text_matrix: PdfMatrix,
    text_state: TextState,
    *,
    text_length: int,
) -> tuple[tuple[float, float], RectTuple]:
    a, b, c, d, e, f = text_matrix
    font_width = text_state.font_size * text_state.horizontal_scaling
    font_height = text_state.font_size
    rise = text_state.rise
    user_a = ctm[0] * (a * font_width) + ctm[2] * (b * font_width)
    user_b = ctm[1] * (a * font_width) + ctm[3] * (b * font_width)
    user_c = ctm[0] * (c * font_height) + ctm[2] * (d * font_height)
    user_d = ctm[1] * (c * font_height) + ctm[3] * (d * font_height)
    user_x = ctm[0] * (c * rise + e) + ctm[2] * (d * rise + f) + ctm[4]
    user_y = ctm[1] * (c * rise + e) + ctm[3] * (d * rise + f) + ctm[5]
    rect = estimated_text_rect(
        (user_a, user_b, user_c, user_d, user_x, user_y),
        text_length=text_length,
        text_state=text_state,
    )
    return (user_x, user_y), rect


def _string_glyph_count(value: object, font_metrics: FontMetricsInfo | None) -> tuple[int, int]:
    if font_metrics is not None and font_metrics.is_cid and font_metrics.bytes_per_glyph == 2 and not font_metrics.uncertain_width:
        try:
            raw = bytes(value) if isinstance(value, (bytes, pikepdf.String)) else str(value).encode("latin1", errors="ignore")
        except Exception:
            raw = b""
        if raw and len(raw) % 2 == 0:
            return max(1, len(raw) // 2), 0
    text = str(value)
    return len(text), text.count(" ")


def _value_text_metrics(value: object, *, font_metrics: FontMetricsInfo | None = None) -> TextOperandMetrics:
    if isinstance(value, (str, bytes, pikepdf.String)):
        chars, spaces = _string_glyph_count(value, font_metrics)
        return (chars, spaces, 0.0)
    if isinstance(value, pikepdf.Array):
        chars = 0
        spaces = 0
        adjustment = 0.0
        for item in value:
            if isinstance(item, (str, bytes, pikepdf.String)):
                item_chars, item_spaces = _string_glyph_count(item, font_metrics)
                chars += item_chars
                spaces += item_spaces
            else:
                adjustment += to_float(item)
        return (chars, spaces, adjustment)
    return (1, 0, 0.0)


__all__ = [
    "FontMetricsInfo",
    "TEXT_DEFAULT_RENDER_MODE",
    "TEXT_SHOW_OPERATORS",
    "TextOperandMetrics",
    "TextState",
    "estimated_text_rect",
    "font_metrics_from_resources",
    "text_advance_tx",
    "text_operand_length",
    "text_operand_metrics",
    "text_operand_profile",
    "estimated_user_text_geometry",
]
