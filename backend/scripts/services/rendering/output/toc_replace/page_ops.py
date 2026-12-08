from __future__ import annotations

from collections import Counter

from services.rendering.output.toc_replace.text import MARKUP_RE
from services.rendering.output.toc_replace.text import CharIndex
from services.rendering.output.toc_replace.text import median
from services.rendering.output.toc_replace.text import page_chars
from services.rendering.output.toc_replace.text import squash

SAMPLE_SCALE = 2.0
INK_LEVEL = 80
RESIDUAL_INK_RATIO = 0.03


def _rect(values):
    import fitz

    return fitz.Rect(*values)


def _pixmap(page, rect):
    import fitz

    clip = _rect(rect) & page.rect
    if clip.is_empty or clip.width < 0.5 or clip.height < 0.5:
        return None
    return page.get_pixmap(
        matrix=fitz.Matrix(SAMPLE_SCALE, SAMPLE_SCALE),
        clip=clip,
        colorspace=fitz.csRGB,
        alpha=False,
    )


def _dominant(pixmap) -> tuple[int, int, int]:
    samples, channels = pixmap.samples, pixmap.n
    bins: Counter = Counter()
    sums: dict[tuple[int, int, int], list[int]] = {}
    for offset in range(0, len(samples) - channels + 1, channels):
        rgb = (samples[offset] >> 4, samples[offset + 1] >> 4, samples[offset + 2] >> 4)
        bins[rgb] += 1
        total = sums.setdefault(rgb, [0, 0, 0])
        total[0] += samples[offset]
        total[1] += samples[offset + 1]
        total[2] += samples[offset + 2]
    if not bins:
        return (255, 255, 255)
    key, count = bins.most_common(1)[0]
    return tuple(round(value / count) for value in sums[key])


def surrounding_fill(page, rect: list[float], margin: float = 3.0) -> list[float]:
    pixmap = _pixmap(page, [rect[0] - margin, rect[1] - margin, rect[2] + margin, rect[3] + margin])
    if pixmap is None:
        return [1.0, 1.0, 1.0]
    return [round(value / 255, 3) for value in _dominant(pixmap)]


def _ink_ratio(page, rect) -> float:
    pixmap = _pixmap(page, rect)
    if pixmap is None:
        return 0.0
    background = _dominant(pixmap)
    samples, channels = pixmap.samples, pixmap.n
    total = ink = 0
    for offset in range(0, len(samples) - channels + 1, channels):
        total += 1
        if max(
            abs(samples[offset] - background[0]),
            abs(samples[offset + 1] - background[1]),
            abs(samples[offset + 2] - background[2]),
        ) > INK_LEVEL:
            ink += 1
    return ink / total if total else 0.0


def erase(page, page_plan) -> None:
    import fitz

    probes = [probe for entry in page_plan.replaced() for probe in entry.probes]
    for probe in probes:
        page.add_redact_annot(_rect(probe), fill=False)
    if probes:
        page.apply_redactions(
            images=fitz.PDF_REDACT_IMAGE_NONE,
            graphics=fitz.PDF_REDACT_LINE_ART_NONE,
            text=fitz.PDF_REDACT_TEXT_REMOVE,
        )
    for entry in page_plan.replaced():
        for cover in entry.covers:
            page.draw_rect(
                _rect(cover["rect"]),
                color=None,
                fill=tuple(cover["fill"]),
                width=0,
                overlay=True,
            )


def erase_and_check(page, page_plan) -> dict:
    replaced = page_plan.replaced()
    before = page_chars(page)
    owned_keys = {key for entry in replaced for key in entry.title_keys}
    other_chars = [char for char in before if not char.c.isspace() and char.key() not in owned_keys]
    erase(page, page_plan)
    after = page_chars(page)
    after_index = CharIndex(char.key() for char in after if not char.c.isspace())
    lost = [char for char in other_chars if not after_index.has(char.key())]
    failed: dict[str, str] = {}
    residual_chars = residual_ink_lines = 0
    for entry in replaced:
        left = sum(after_index.has(key) for key in entry.title_keys)
        residual_chars += left
        inked = [
            rect
            for rect in entry.title_rects
            if _ink_ratio(page, [rect[0] + 0.3, rect[1] + 0.3, rect[2] - 0.3, rect[3] - 0.3])
            > RESIDUAL_INK_RATIO
        ]
        residual_ink_lines += len(inked)
        if left or inked:
            failed[entry.block_id] = "kept_erase_residual"
        for line in entry.lines:
            if any(
                line.rect()[0] <= char.cx <= line.rect()[2]
                and line.rect()[1] <= char.cy <= line.rect()[3]
                for char in after
                if not char.c.isspace()
            ):
                failed.setdefault(entry.block_id, "kept_overlap")
    if lost:
        for char in lost:
            owner = next(
                (
                    entry
                    for entry in replaced
                    if any(rect[1] - 1 <= char.base <= rect[3] + 1 for rect in entry.title_rects)
                ),
                None,
            )
            if owner:
                failed.setdefault(owner.block_id, "kept_erase_collateral")

    statuses = Counter(entry.status for entry in page_plan.entries)
    return {
        "summary": {
            "mode": page_plan.mode,
            "entries": len(page_plan.entries),
            "statuses": dict(statuses),
            "R1_title_chars_left": residual_chars,
            "R1_residual_ink_lines": residual_ink_lines,
            "R2_other_chars_lost": len(lost),
            "R3_overlap_chars": sum(reason == "kept_overlap" for reason in failed.values()),
            "R4_placed": statuses.get("placed", 0),
            "R4_shrunk": statuses.get("shrunk", 0),
            "R4_kept_does_not_fit": statuses.get("kept_does_not_fit", 0),
            "R5_multiline": sum(entry.src_lines > 1 for entry in replaced),
            "R6_by_lines": sum(entry.split_mode == "by_lines" for entry in replaced),
            "R7_text_mismatch": sum(
                squash("".join(line.text for line in entry.lines)) != squash(entry.title)
                for entry in replaced
            ),
            "R8_markup": sum(
                bool(MARKUP_RE.search(line.text))
                for entry in replaced
                for line in entry.lines
            ),
            "R9_gap_src_em": round(median(entry.gap_src_em for entry in replaced if entry.gap_src_em is not None), 2),
            "R9_gap_new_em": round(median(entry.gap_new_em for entry in replaced if entry.gap_new_em is not None), 2),
            "failed": len(failed),
        },
        "failed": failed,
    }


__all__ = ["erase", "erase_and_check", "surrounding_fill"]
