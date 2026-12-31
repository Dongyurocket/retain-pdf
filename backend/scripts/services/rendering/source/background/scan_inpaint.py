from __future__ import annotations

import io

import fitz
from PIL import Image
from PIL import ImageChops
from PIL import ImageFilter

from services.rendering.source.background.fill import estimate_page_background_rgb
from services.rendering.source.background.fill import medoid_rgb_from_pixels
from services.rendering.source.background.fill import relative_luminance
from services.rendering.source.background.sampling import quantile


SCAN_INPAINT_DPI = 160
SCAN_INPAINT_PAD_PT = 4.0
SCAN_INPAINT_MAX_UNION_DIM_PX = 2400
SCAN_INPAINT_CLUSTER_GAP_PT = 16.0
SCAN_INPAINT_MIN_SCALE = 0.25
SCAN_INPAINT_COONS_GRID_MAX = 32
SCAN_INPAINT_MIN_INK_THRESHOLD = 18
SCAN_INPAINT_MAX_INK_THRESHOLD = 42
SCAN_INPAINT_H_LINE_MIN_PX = 28
SCAN_INPAINT_H_LINE_MIN_RATIO = 0.55
SCAN_INPAINT_V_LINE_MIN_PX = 24
SCAN_INPAINT_V_LINE_MIN_RATIO = 0.72
SCAN_INPAINT_BORDER_BAND_PX = 2
SCAN_INPAINT_BORDER_V_LINE_MIN_RATIO = 0.65
SCAN_INPAINT_MAX_LINE_THICKNESS_PX = 6
SCAN_INPAINT_DILATION_KERNEL = 5
SCAN_INPAINT_FEATHER_RADIUS_PX = 1.6


def _is_dark_patch_background(
    rgb_bytes: bytes,
    width: int,
    height: int,
    inner_box_px: tuple[int, int, int, int],
    fallback_rgb_255: tuple[float, float, float],
) -> bool:
    """Decide patch polarity once across the full 4-edge ring (never flip per tiny bin)."""
    fallback_lum = relative_luminance(*fallback_rgb_255)
    ix0, iy0, ix1, iy1 = inner_box_px
    top_h = max(2, iy0)
    bot_y0 = min(height - 2, iy1)
    left_w = max(2, ix0)
    right_x0 = min(width - 2, ix1)

    ring_lums: list[float] = []
    step_x = max(1, width // 48)
    step_y = max(1, height // 48)
    for y in range(0, top_h):
        row_base = y * width * 3
        for x in range(0, width, step_x):
            off = row_base + x * 3
            ring_lums.append(relative_luminance(rgb_bytes[off], rgb_bytes[off + 1], rgb_bytes[off + 2]))
    for y in range(bot_y0, height):
        row_base = y * width * 3
        for x in range(0, width, step_x):
            off = row_base + x * 3
            ring_lums.append(relative_luminance(rgb_bytes[off], rgb_bytes[off + 1], rgb_bytes[off + 2]))
    for y in range(top_h, bot_y0, step_y):
        row_base = y * width * 3
        for x in range(0, left_w):
            off = row_base + x * 3
            ring_lums.append(relative_luminance(rgb_bytes[off], rgb_bytes[off + 1], rgb_bytes[off + 2]))
        for x in range(right_x0, width):
            off = row_base + x * 3
            ring_lums.append(relative_luminance(rgb_bytes[off], rgb_bytes[off + 1], rgb_bytes[off + 2]))

    if not ring_lums:
        return fallback_lum < 110.0
    ring_lums.sort()
    ring_p50 = quantile(ring_lums, 50, 100)
    ring_p75 = quantile(ring_lums, 75, 100)
    # Require a clearly dark ring (e.g. navy/charcoal banner), not merely an ink-polluted light border.
    return ring_p50 < 95.0 and ring_p75 < 130.0


def _filter_edge_background_pixels(
    pixels: list[tuple[int, int, int]],
    *,
    dark_background: bool = False,
    anchor_lum: float | None = None,
) -> list[tuple[int, int, int]]:
    if not pixels:
        return []
    ordered = sorted(
        ((relative_luminance(r, g, b), r, g, b) for r, g, b in pixels),
        key=lambda item: item[0],
    )
    lums = [item[0] for item in ordered]
    if not dark_background:
        y_p85 = quantile(lums, 85, 100)
        ref_lum = y_p85 if anchor_lum is None else max(y_p85, anchor_lum - 36.0)
        margin = max(22.0, min(44.0, 0.20 * max(ref_lum, 100.0)))
        floor = ref_lum - margin
        return [(r, g, b) for lum, r, g, b in ordered if lum >= floor]
    y_p15 = quantile(lums, 15, 100)
    ref_lum = y_p15 if anchor_lum is None else min(y_p15, anchor_lum + 36.0)
    margin = max(22.0, min(44.0, 0.20 * max(255.0 - ref_lum, 100.0)))
    ceiling = ref_lum + margin
    return [(r, g, b) for lum, r, g, b in ordered if lum <= ceiling]


def _fill_and_smooth_edge_profile(
    bins: list[tuple[float, float, float] | None],
    fallback: tuple[float, float, float],
) -> list[tuple[float, float, float]]:
    count = len(bins)
    if count == 0:
        return [fallback]
    valid_indices = [idx for idx, value in enumerate(bins) if value is not None]
    if not valid_indices:
        return [fallback] * count

    filled: list[tuple[float, float, float]] = [fallback] * count
    for idx in range(count):
        val = bins[idx]
        if val is not None:
            filled[idx] = val
            continue
        left_idx = max((v for v in valid_indices if v < idx), default=None)
        right_idx = min((v for v in valid_indices if v > idx), default=None)
        if left_idx is not None and right_idx is not None:
            lv = bins[left_idx]
            rv = bins[right_idx]
            assert lv is not None and rv is not None
            t = (idx - left_idx) / max(1, right_idx - left_idx)
            filled[idx] = (
                lv[0] + (rv[0] - lv[0]) * t,
                lv[1] + (rv[1] - lv[1]) * t,
                lv[2] + (rv[2] - lv[2]) * t,
            )
        elif left_idx is not None:
            lv = bins[left_idx]
            assert lv is not None
            filled[idx] = lv
        elif right_idx is not None:
            rv = bins[right_idx]
            assert rv is not None
            filled[idx] = rv

    if count < 3:
        return filled
    smoothed = [filled[0]]
    for idx in range(1, count - 1):
        prev_v = filled[idx - 1]
        curr_v = filled[idx]
        next_v = filled[idx + 1]
        smoothed.append(
            (
                0.25 * prev_v[0] + 0.5 * curr_v[0] + 0.25 * next_v[0],
                0.25 * prev_v[1] + 0.5 * curr_v[1] + 0.25 * next_v[1],
                0.25 * prev_v[2] + 0.5 * curr_v[2] + 0.25 * next_v[2],
            )
        )
    smoothed.append(filled[-1])
    return smoothed


def _sample_edge_profile(
    rgb_bytes: bytes,
    width: int,
    height: int,
    *,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    horizontal: bool,
    num_bins: int,
    fallback: tuple[float, float, float],
    dark_background: bool = False,
) -> list[tuple[float, float, float]]:
    x0 = max(0, min(width - 1, x0))
    x1 = max(x0 + 1, min(width, x1))
    y0 = max(0, min(height - 1, y0))
    y1 = max(y0 + 1, min(height, y1))
    span = (x1 - x0) if horizontal else (y1 - y0)
    bins_count = max(2, min(num_bins, span))
    raw_bins: list[tuple[float, float, float] | None] = []
    all_clean: list[tuple[int, int, int]] = []
    anchor_lum = relative_luminance(*fallback)

    for b_idx in range(bins_count):
        seg_start = int(b_idx * span / bins_count)
        seg_end = max(seg_start + 1, int((b_idx + 1) * span / bins_count))
        pixels: list[tuple[int, int, int]] = []
        if horizontal:
            sx0, sx1 = x0 + seg_start, min(x1, x0 + seg_end)
            for y in range(y0, y1):
                row_base = y * width * 3
                for x in range(sx0, sx1):
                    off = row_base + x * 3
                    pixels.append((rgb_bytes[off], rgb_bytes[off + 1], rgb_bytes[off + 2]))
        else:
            sy0, sy1 = y0 + seg_start, min(y1, y0 + seg_end)
            for y in range(sy0, sy1):
                row_base = y * width * 3
                for x in range(x0, x1):
                    off = row_base + x * 3
                    pixels.append((rgb_bytes[off], rgb_bytes[off + 1], rgb_bytes[off + 2]))

        clean = _filter_edge_background_pixels(
            pixels,
            dark_background=dark_background,
            anchor_lum=anchor_lum if not dark_background else None,
        )
        if len(clean) >= max(3, len(pixels) // 4):
            med = medoid_rgb_from_pixels(clean)
            if med is not None:
                rgb_255 = (med[0] * 255.0, med[1] * 255.0, med[2] * 255.0)
                raw_bins.append(rgb_255)
                all_clean.extend(clean)
                continue
        raw_bins.append(None)

    edge_fallback = fallback
    if all_clean:
        edge_med = medoid_rgb_from_pixels(all_clean)
        if edge_med is not None:
            edge_fallback = (edge_med[0] * 255.0, edge_med[1] * 255.0, edge_med[2] * 255.0)

    # Reject outlier edge bins contaminated by adjacent text/rules so Coons never smears a dark band.
    valid_lums = sorted(relative_luminance(*val) for val in raw_bins if val is not None)
    if len(valid_lums) >= 3:
        med_lum = quantile(valid_lums, 50, 100)
        for idx, val in enumerate(raw_bins):
            if val is None:
                continue
            val_lum = relative_luminance(*val)
            if (not dark_background and val_lum < med_lum - 34.0) or (
                dark_background and val_lum > med_lum + 34.0
            ):
                raw_bins[idx] = None

    return _fill_and_smooth_edge_profile(raw_bins, edge_fallback)


def _resample_1d_profile(
    profile: list[tuple[float, float, float]],
    target_len: int,
) -> list[tuple[float, float, float]]:
    if target_len <= 1 or len(profile) <= 1:
        return [profile[0]] * max(1, target_len)
    src_max = len(profile) - 1
    out: list[tuple[float, float, float]] = []
    for idx in range(target_len):
        pos = idx * src_max / max(1, target_len - 1)
        lo = int(pos)
        hi = min(src_max, lo + 1)
        t = pos - lo
        a = profile[lo]
        b = profile[hi]
        out.append(
            (
                a[0] + (b[0] - a[0]) * t,
                a[1] + (b[1] - a[1]) * t,
                a[2] + (b[2] - a[2]) * t,
            )
        )
    return out


def _build_coons_background_image(
    patch_rgb: Image.Image,
    inner_box_px: tuple[int, int, int, int],
    *,
    fallback_rgb_255: tuple[float, float, float],
) -> Image.Image:
    width, height = patch_rgb.size
    ix0, iy0, ix1, iy1 = inner_box_px
    rgb_bytes = patch_rgb.tobytes()

    top_h = max(2, iy0)
    bot_y0 = min(height - 2, iy1)
    left_w = max(2, ix0)
    right_x0 = min(width - 2, ix1)

    bins_x = max(4, min(24, width // 10))
    bins_y = max(4, min(24, height // 10))
    dark_background = _is_dark_patch_background(
        rgb_bytes, width, height, inner_box_px, fallback_rgb_255
    )

    top_prof = _sample_edge_profile(
        rgb_bytes, width, height,
        x0=0, y0=0, x1=width, y1=top_h,
        horizontal=True, num_bins=bins_x, fallback=fallback_rgb_255,
        dark_background=dark_background,
    )
    bot_prof = _sample_edge_profile(
        rgb_bytes, width, height,
        x0=0, y0=bot_y0, x1=width, y1=height,
        horizontal=True, num_bins=bins_x, fallback=fallback_rgb_255,
        dark_background=dark_background,
    )
    left_prof = _sample_edge_profile(
        rgb_bytes, width, height,
        x0=0, y0=0, x1=left_w, y1=height,
        horizontal=False, num_bins=bins_y, fallback=fallback_rgb_255,
        dark_background=dark_background,
    )
    right_prof = _sample_edge_profile(
        rgb_bytes, width, height,
        x0=right_x0, y0=0, x1=width, y1=height,
        horizontal=False, num_bins=bins_y, fallback=fallback_rgb_255,
        dark_background=dark_background,
    )

    grid_w = max(2, min(width, SCAN_INPAINT_COONS_GRID_MAX))
    grid_h = max(2, min(height, SCAN_INPAINT_COONS_GRID_MAX))
    t_row = _resample_1d_profile(top_prof, grid_w)
    b_row = _resample_1d_profile(bot_prof, grid_w)
    l_col = _resample_1d_profile(left_prof, grid_h)
    r_col = _resample_1d_profile(right_prof, grid_h)

    c00 = tuple(0.5 * (t_row[0][c] + l_col[0][c]) for c in range(3))
    c10 = tuple(0.5 * (t_row[-1][c] + r_col[0][c]) for c in range(3))
    c01 = tuple(0.5 * (b_row[0][c] + l_col[-1][c]) for c in range(3))
    c11 = tuple(0.5 * (b_row[-1][c] + r_col[-1][c]) for c in range(3))

    buf = bytearray(grid_w * grid_h * 3)
    inv_w = 1.0 / max(1, grid_w - 1)
    inv_h = 1.0 / max(1, grid_h - 1)
    pos = 0
    for gy in range(grid_h):
        v = gy * inv_h
        one_minus_v = 1.0 - v
        ly = l_col[gy]
        ry = r_col[gy]
        for gx in range(grid_w):
            u = gx * inv_w
            one_minus_u = 1.0 - u
            tx = t_row[gx]
            bx = b_row[gx]
            for c in range(3):
                coons = (
                    one_minus_v * tx[c]
                    + v * bx[c]
                    + one_minus_u * ly[c]
                    + u * ry[c]
                    - (
                        one_minus_u * one_minus_v * c00[c]
                        + u * one_minus_v * c10[c]
                        + one_minus_u * v * c01[c]
                        + u * v * c11[c]
                    )
                )
                buf[pos] = max(0, min(255, int(round(coons))))
                pos += 1

    grid_img = Image.frombytes("RGB", (grid_w, grid_h), bytes(buf))
    if grid_w == width and grid_h == height:
        return grid_img
    return grid_img.resize((width, height), Image.Resampling.BILINEAR)


def _detect_protected_line_mask(
    raw_mask: Image.Image,
    inner_box_px: tuple[int, int, int, int],
) -> Image.Image:
    """Detect long continuous horizontal/vertical runs representing table rules and figure borders.

    Distinguishes true vertical table column dividers / frame borders from tall single-line
    letter stems by requiring either a nearly full-height spanning run (>=72% of patch height,
    extending into the outer margin or between rules) or proximity to the inner box perimeter.
    """
    width, height = raw_mask.size
    ix0, iy0, ix1, iy1 = inner_box_px
    inner_h = max(1, iy1 - iy0)
    data = raw_mask.tobytes()
    protected = bytearray(width * height)

    h_min_run = max(SCAN_INPAINT_H_LINE_MIN_PX, int(width * SCAN_INPAINT_H_LINE_MIN_RATIO))
    v_span_min_run = max(SCAN_INPAINT_V_LINE_MIN_PX, int(height * SCAN_INPAINT_V_LINE_MIN_RATIO))
    v_border_min_run = max(SCAN_INPAINT_V_LINE_MIN_PX, int(inner_h * SCAN_INPAINT_BORDER_V_LINE_MIN_RATIO))

    # Horizontal continuous runs (bridge 1px anti-aliasing gap)
    if width >= h_min_run:
        for y in range(height):
            row_off = y * width
            x = 0
            while x < width:
                if data[row_off + x] == 0:
                    x += 1
                    continue
                run_start = x
                while x < width:
                    if data[row_off + x] > 0:
                        x += 1
                    elif x + 1 < width and data[row_off + x + 1] > 0:
                        x += 2
                    else:
                        break
                run_end = x
                if run_end - run_start >= h_min_run:
                    # Guard: true table rules / borders are thin (<= 6px tall), not wide shaded bands.
                    sample_step = max(1, (run_end - run_start) // 16)
                    thin_hits = 0
                    sample_total = 0
                    for px in range(run_start, run_end, sample_step):
                        sample_total += 1
                        up = y
                        while up > 0 and data[(up - 1) * width + px] > 0 and (y - up) <= SCAN_INPAINT_MAX_LINE_THICKNESS_PX:
                            up -= 1
                        dn = y
                        while dn + 1 < height and data[(dn + 1) * width + px] > 0 and (dn - y) <= SCAN_INPAINT_MAX_LINE_THICKNESS_PX:
                            dn += 1
                        if (dn - up + 1) <= SCAN_INPAINT_MAX_LINE_THICKNESS_PX:
                            thin_hits += 1
                    if sample_total > 0 and thin_hits * 2 >= sample_total:
                        for py in range(max(0, y - 1), min(height, y + 2)):
                            p_off = py * width
                            for px in range(run_start, run_end):
                                protected[p_off + px] = 255

    # Vertical continuous runs (bridge 1px anti-aliasing gap)
    if height >= SCAN_INPAINT_V_LINE_MIN_PX:
        for x in range(width):
            near_side_border = (
                abs(x - ix0) <= SCAN_INPAINT_BORDER_BAND_PX
                or abs(x - ix1) <= SCAN_INPAINT_BORDER_BAND_PX
                or x < ix0
                or x >= ix1
            )
            min_run = v_border_min_run if near_side_border else v_span_min_run
            y = 0
            while y < height:
                if data[y * width + x] == 0:
                    y += 1
                    continue
                run_start = y
                while y < height:
                    if data[y * width + x] > 0:
                        y += 1
                    elif y + 1 < height and data[(y + 1) * width + x] > 0:
                        y += 2
                    else:
                        break
                run_end = y
                run_len = run_end - run_start
                extends_outside_inner = run_start < max(1, iy0 - 1) or run_end > min(height - 1, iy1 + 1)
                if run_len >= min_run or (extends_outside_inner and run_len >= v_border_min_run):
                    # Guard: true vertical table dividers / frame borders are thin (<= 6px wide).
                    sample_step = max(1, run_len // 16)
                    thin_hits = 0
                    sample_total = 0
                    for py in range(run_start, run_end, sample_step):
                        sample_total += 1
                        row_off = py * width
                        lt = x
                        while lt > 0 and data[row_off + lt - 1] > 0 and (x - lt) <= SCAN_INPAINT_MAX_LINE_THICKNESS_PX:
                            lt -= 1
                        rt = x
                        while rt + 1 < width and data[row_off + rt + 1] > 0 and (rt - x) <= SCAN_INPAINT_MAX_LINE_THICKNESS_PX:
                            rt += 1
                        if (rt - lt + 1) <= SCAN_INPAINT_MAX_LINE_THICKNESS_PX:
                            thin_hits += 1
                    if sample_total > 0 and thin_hits * 2 >= sample_total:
                        x_lo = max(0, x - 1)
                        x_hi = min(width, x + 2)
                        for py in range(run_start, run_end):
                            p_off = py * width
                            for px in range(x_lo, x_hi):
                                protected[p_off + px] = 255

    return Image.frombytes("L", (width, height), bytes(protected))


def _estimate_border_noise_floor(max_diff: Image.Image) -> float:
    width, height = max_diff.size
    data = max_diff.tobytes()
    samples: list[int] = []
    step_x = max(1, width // 32)
    step_y = max(1, height // 32)
    for x in range(0, width, step_x):
        samples.append(data[x])
        samples.append(data[(height - 1) * width + x])
    for y in range(0, height, step_y):
        samples.append(data[y * width])
        samples.append(data[y * width + (width - 1)])
    if not samples:
        return 0.0
    samples.sort()
    return float(quantile(samples, 1, 2))


def _apply_region_and_perimeter_taper(
    mask: Image.Image,
    inner_box_px: tuple[int, int, int, int],
    *,
    pad_px: int = 1,
) -> Image.Image:
    width, height = mask.size
    ix0, iy0, ix1, iy1 = inner_box_px
    rx0 = max(1, ix0 - pad_px)
    ry0 = max(1, iy0 - pad_px)
    rx1 = min(width - 1, ix1 + pad_px)
    ry1 = min(height - 1, iy1 + pad_px)
    if rx1 <= rx0 or ry1 <= ry0:
        return Image.new("L", (width, height), 0)
    gate = Image.new("L", (width, height), 0)
    gate.paste(255, (rx0, ry0, rx1, ry1))
    return ImageChops.darker(mask, gate)


def _zero_outer_border(alpha: Image.Image) -> Image.Image:
    width, height = alpha.size
    if width <= 4 or height <= 4:
        return alpha
    data = bytearray(alpha.tobytes())
    for x in range(width):
        data[x] = 0
        data[(height - 1) * width + x] = 0
        data[width + x] = data[width + x] // 2
        data[(height - 2) * width + x] = data[(height - 2) * width + x] // 2
    for y in range(height):
        row_off = y * width
        data[row_off] = 0
        data[row_off + width - 1] = 0
        data[row_off + 1] = data[row_off + 1] // 2
        data[row_off + width - 2] = data[row_off + width - 2] // 2
    return Image.frombytes("L", (width, height), bytes(data))


def inpaint_patch_image(
    patch_rgb: Image.Image,
    inner_box_px: tuple[int, int, int, int],
    *,
    page_background_rgb: tuple[float, float, float] | None = None,
) -> Image.Image:
    """Pure-Pillow local scanned-text inpainting with Coons gradient background & table-line protection."""
    rgb = patch_rgb.convert("RGB")
    width, height = rgb.size
    if width < 4 or height < 4:
        return rgb

    ix0 = max(0, min(width - 1, int(inner_box_px[0])))
    iy0 = max(0, min(height - 1, int(inner_box_px[1])))
    ix1 = max(ix0 + 1, min(width, int(inner_box_px[2])))
    iy1 = max(iy0 + 1, min(height, int(inner_box_px[3])))
    clamped_inner = (ix0, iy0, ix1, iy1)

    fallback_255 = (
        (
            float(page_background_rgb[0]) * 255.0,
            float(page_background_rgb[1]) * 255.0,
            float(page_background_rgb[2]) * 255.0,
        )
        if page_background_rgb is not None
        else (255.0, 255.0, 255.0)
    )

    bg_img = _build_coons_background_image(
        rgb,
        clamped_inner,
        fallback_rgb_255=fallback_255,
    )

    diff_rgb = ImageChops.difference(bg_img, rgb)
    dr, dg, db = diff_rgb.split()
    max_diff = ImageChops.lighter(ImageChops.lighter(dr, dg), db)
    border_noise = _estimate_border_noise_floor(max_diff)
    ink_thresh = max(
        SCAN_INPAINT_MIN_INK_THRESHOLD,
        min(SCAN_INPAINT_MAX_INK_THRESHOLD, int(border_noise * 2.5 + 16)),
    )
    raw_mask = max_diff.point(lambda value: 255 if value >= ink_thresh else 0)
    if raw_mask.getbbox() is None:
        return rgb

    protected_lines = _detect_protected_line_mask(raw_mask, clamped_inner)
    text_mask = ImageChops.subtract(raw_mask, protected_lines)
    text_mask = _apply_region_and_perimeter_taper(text_mask, clamped_inner, pad_px=1)
    if text_mask.getbbox() is None:
        return rgb

    core_mask = text_mask.filter(ImageFilter.MaxFilter(size=3))
    core_mask = _apply_region_and_perimeter_taper(core_mask, clamped_inner, pad_px=1)

    dilated = text_mask.filter(ImageFilter.MaxFilter(size=SCAN_INPAINT_DILATION_KERNEL))
    dilated = _apply_region_and_perimeter_taper(dilated, clamped_inner, pad_px=2)

    protected_lines_guard = protected_lines.filter(ImageFilter.MaxFilter(size=3))
    core_mask = ImageChops.subtract(core_mask, protected_lines_guard)
    dilated = ImageChops.subtract(dilated, protected_lines_guard)
    if dilated.getbbox() is None and core_mask.getbbox() is None:
        return rgb

    feathered = dilated.filter(ImageFilter.GaussianBlur(radius=SCAN_INPAINT_FEATHER_RADIUS_PX))
    alpha = ImageChops.lighter(feathered, core_mask)
    alpha = ImageChops.subtract(alpha, protected_lines)
    alpha = _zero_outer_border(alpha)

    return Image.composite(bg_img, rgb, alpha)


def _rects_touch_or_overlap(left: fitz.Rect, right: fitz.Rect, *, gap_pt: float = 0.0) -> bool:
    return not (
        left.x1 + gap_pt < right.x0
        or right.x1 + gap_pt < left.x0
        or left.y1 + gap_pt < right.y0
        or right.y1 + gap_pt < left.y0
    )


def _cluster_inpaint_targets(
    targets: list[tuple[fitz.Rect, fitz.Rect]],
    *,
    target_scale: float,
    max_dim_px: int = SCAN_INPAINT_MAX_UNION_DIM_PX,
    gap_pt: float = SCAN_INPAINT_CLUSTER_GAP_PT,
) -> list[tuple[fitz.Rect, list[tuple[fitz.Rect, fitz.Rect]]]]:
    """Group overlapping or nearby targets without spanning distant boxes across a wide sheet."""
    if not targets:
        return []
    max_group_span_pt = max(1.0, float(max_dim_px) / max(target_scale, 1e-6))
    clusters: list[tuple[fitz.Rect, list[tuple[fitz.Rect, fitz.Rect]]]] = []
    for item in targets:
        _rect, crop_rect = item
        clusters.append((fitz.Rect(crop_rect), [item]))

    merged = True
    while merged and len(clusters) > 1:
        merged = False
        for i in range(len(clusters)):
            clip_i, items_i = clusters[i]
            for j in range(i + 1, len(clusters)):
                clip_j, items_j = clusters[j]
                overlaps = _rects_touch_or_overlap(clip_i, clip_j, gap_pt=0.0)
                if not overlaps:
                    if not _rects_touch_or_overlap(clip_i, clip_j, gap_pt=gap_pt):
                        continue
                    candidate_union = clip_i | clip_j
                    if max(candidate_union.width, candidate_union.height) > max_group_span_pt:
                        continue
                clusters[i] = (clip_i | clip_j, items_i + items_j)
                clusters.pop(j)
                merged = True
                break
            if merged:
                break
    return clusters


def inpaint_scanned_page_rects(
    page: fitz.Page,
    rects: list[fitz.Rect],
    *,
    dpi: int = SCAN_INPAINT_DPI,
    pad_pt: float = SCAN_INPAINT_PAD_PT,
    page_background_rgb: tuple[float, float, float] | None = None,
) -> int:
    """Inpaint translated text regions on a scanned PDF page using spatially clustered Pillow patches."""
    if not rects:
        return 0
    page_rect = fitz.Rect(page.rect)
    if page_rect.is_empty or page_rect.width <= 0 or page_rect.height <= 0:
        return 0

    targets: list[tuple[fitz.Rect, fitz.Rect]] = []
    for raw_rect in rects:
        rect = fitz.Rect(raw_rect) & page_rect
        if rect.is_empty or rect.width <= 0.5 or rect.height <= 0.5:
            continue
        crop_rect = (
            fitz.Rect(
                rect.x0 - pad_pt,
                rect.y0 - pad_pt,
                rect.x1 + pad_pt,
                rect.y1 + pad_pt,
            )
            & page_rect
        )
        if crop_rect.is_empty or crop_rect.width <= 1.0 or crop_rect.height <= 1.0:
            continue
        targets.append((rect, crop_rect))

    if not targets:
        return 0

    base_scale = max(1.0, float(dpi) / 72.0)
    clusters = _cluster_inpaint_targets(
        targets,
        target_scale=base_scale,
        max_dim_px=SCAN_INPAINT_MAX_UNION_DIM_PX,
    )
    anchor_bg = page_background_rgb if page_background_rgb is not None else estimate_page_background_rgb(page)

    applied = 0
    for union_clip, cluster_targets in clusters:
        if union_clip.is_empty:
            continue
        max_span_pt = max(union_clip.width, union_clip.height, 1.0)
        scale = base_scale
        if max_span_pt * scale > SCAN_INPAINT_MAX_UNION_DIM_PX:
            # Subtract 1px headroom so PyMuPDF's ceil(x1*s)-floor(x0*s) rounding stays <= budget.
            scale = max(SCAN_INPAINT_MIN_SCALE, (SCAN_INPAINT_MAX_UNION_DIM_PX - 1) / max_span_pt)

        try:
            union_pix = page.get_pixmap(
                clip=union_clip,
                matrix=fitz.Matrix(scale, scale),
                colorspace=fitz.csRGB,
                alpha=False,
            )
        except Exception:
            continue
        if union_pix.width < 4 or union_pix.height < 4 or union_pix.n < 3:
            continue

        union_img = Image.frombytes("RGB", (union_pix.width, union_pix.height), union_pix.samples)
        px_per_pt_x = union_pix.width / max(union_clip.width, 1e-6)
        px_per_pt_y = union_pix.height / max(union_clip.height, 1e-6)

        for rect, crop_rect in cluster_targets:
            cx0 = max(0, min(union_pix.width - 1, int((crop_rect.x0 - union_clip.x0) * px_per_pt_x)))
            cy0 = max(0, min(union_pix.height - 1, int((crop_rect.y0 - union_clip.y0) * px_per_pt_y)))
            cx1 = max(cx0 + 1, min(union_pix.width, int((crop_rect.x1 - union_clip.x0) * px_per_pt_x + 0.999)))
            cy1 = max(cy0 + 1, min(union_pix.height, int((crop_rect.y1 - union_clip.y0) * px_per_pt_y + 0.999)))
            if cx1 - cx0 < 4 or cy1 - cy0 < 4:
                continue

            patch_rgb = union_img.crop((cx0, cy0, cx1, cy1))
            ix0 = max(0, int((rect.x0 - crop_rect.x0) * px_per_pt_x))
            iy0 = max(0, int((rect.y0 - crop_rect.y0) * px_per_pt_y))
            ix1 = min(patch_rgb.width, int((rect.x1 - crop_rect.x0) * px_per_pt_x + 0.999))
            iy1 = min(patch_rgb.height, int((rect.y1 - crop_rect.y0) * px_per_pt_y + 0.999))

            inpainted = inpaint_patch_image(
                patch_rgb,
                (ix0, iy0, ix1, iy1),
                page_background_rgb=anchor_bg,
            )
            # Update the shared cluster canvas so overlapping/adjacent patches never re-paste stale ink
            # and inherit cleanly erased margins from already-processed neighbors.
            union_img.paste(inpainted, (cx0, cy0))
            buf = io.BytesIO()
            inpainted.save(buf, format="PNG")
            page.insert_image(crop_rect, stream=buf.getvalue(), keep_proportion=False, overlay=True)
            applied += 1

    return applied


__all__ = [
    "SCAN_INPAINT_DPI",
    "SCAN_INPAINT_PAD_PT",
    "inpaint_patch_image",
    "inpaint_scanned_page_rects",
]
