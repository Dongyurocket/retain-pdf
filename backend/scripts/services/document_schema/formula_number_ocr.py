"""Read equation numbers from scanned PDF page crops with optional local OCR.

The detector and recognizer use the PP-OCRv6 small ONNX files bundled in the
pinned ``rapidocr`` wheel. Explicit model paths and hashes prevent runtime
downloads; importing ``rapidocr`` is deferred until a scanned formula needs OCR.
"""

from __future__ import annotations

import hashlib
import os
import re
import time
from pathlib import Path
from typing import Callable, Protocol

from foundation.config.runtime_assets import ensure_scan_ocr_on_sys_path
from services.document_schema.formula_numbers import SOURCE_OCR_CROP
from services.document_schema.formula_numbers import attach_found_number
from services.document_schema.formula_numbers import block_bbox
from services.document_schema.formula_numbers import count_numbered
from services.document_schema.formula_numbers import number_position_blocked
from services.document_schema.formula_numbers import page_size
from services.document_schema.formula_numbers import pending_formulas

TARGET_PAGE_WIDTH_PX = 2000
STRIP_PAD_RATIO = 0.15
STRIP_MIN_PAD_PX = 4
STRIP_GAP_PX = 4
STRIP_EDGE_RATIO = 0.97
STRIP_MIN_WIDTH_PX = 16
CROP_PAD_PX = 6
CROWDED_GAP_RATIO = 1.5
MIN_TEXT_SCORE = 0.5
GLYPH_INSET_RATIO = 0.2
ENV_SWITCH = "RETAINPDF_FORMULA_NUMBER_OCR"

# rapidocr 3.10.0 wheel-bundled files. A mismatch disables OCR instead of
# allowing the package to resolve or download a different model.
RAPIDOCR_MODELS = {
    "det": ("PP-OCRv6_det_small.onnx", "090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f"),
    "rec": ("PP-OCRv6_rec_small.onnx", "6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884"),
}

Box = tuple[float, float, float, float]
_OPEN = "(（"
_CLOSE = ")）"
_CERTAIN_LABEL_RE = re.compile(r"^(?:[A-Z]{1,3}[.\-]?)?\d{1,4}(?:[.\-]\d{1,4}){0,3}[a-z]?$")
_UNCERTAIN_LABEL_RE = re.compile(r"^(\d{1,3})(?:\s*,\s*|\s+)(\d{1,4})([a-z]?)$")


class EngineUnavailable(RuntimeError):
    """The optional OCR engine or its bundled model cannot be used."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason


class FormulaNumberOcrEngine(Protocol):
    def detect(self, page_image, region: Box) -> list[Box]:
        """Return text boxes in full-page pixel coordinates."""

    def recognize(self, page_image, region: Box) -> tuple[str, float]:
        """Return text and confidence for a crop."""


class RapidOcrEngine:
    """CPU OCR using the detector and recognizer shipped in rapidocr."""

    def __init__(self) -> None:
        try:
            ensure_scan_ocr_on_sys_path()
        except Exception:  # An unreadable optional bundle must not hide a host install.
            pass
        try:
            import rapidocr
            from rapidocr import RapidOCR
        except Exception as exc:  # Handles absent packages and native-library load failures.
            raise EngineUnavailable("ocr_engine_unavailable", f"{type(exc).__name__}: {exc}") from exc

        model_dir = Path(rapidocr.__file__).resolve().parent / "models"
        paths: dict[str, str] = {}
        for task, (name, expected_hash) in RAPIDOCR_MODELS.items():
            path = model_dir / name
            if not path.is_file() or _sha256(path) != expected_hash:
                raise EngineUnavailable("ocr_model_unavailable", f"{name} missing or sha256 mismatch")
            paths[task] = str(path)
        try:
            self._ocr = RapidOCR(
                params={
                    "Global.log_level": "error",
                    "Global.use_cls": False,
                    "Det.model_path": paths["det"],
                    "Rec.model_path": paths["rec"],
                    "Det.limit_type": "max",
                    "Det.limit_side_len": 960,
                }
            )
            from PIL import Image

            blank = Image.new("L", (64, 32), 255)
            self._ocr(blank, use_det=True, use_cls=False, use_rec=False)
            self._ocr(blank, use_det=False, use_cls=False, use_rec=True)
        except Exception as exc:  # Native runtime and model initialization failures are optional failures.
            raise EngineUnavailable("ocr_engine_failed", f"{type(exc).__name__}: {exc}") from exc

    def detect(self, page_image, region: Box) -> list[Box]:
        x0, y0 = int(region[0]), int(region[1])
        result = self._ocr(
            page_image.crop(tuple(int(value) for value in region)),
            use_det=True,
            use_cls=False,
            use_rec=False,
        )
        polygons = getattr(result, "boxes", None)
        if polygons is None:
            return []
        found = []
        for polygon in polygons:
            xs = [float(point[0]) for point in polygon]
            ys = [float(point[1]) for point in polygon]
            found.append((x0 + min(xs), y0 + min(ys), x0 + max(xs), y0 + max(ys)))
        return found

    def recognize(self, page_image, region: Box) -> tuple[str, float]:
        result = self._ocr(
            page_image.crop(tuple(int(value) for value in region)),
            use_det=False,
            use_cls=False,
            use_rec=True,
        )
        texts = list(getattr(result, "txts", None) or [])
        scores = [float(score) for score in (getattr(result, "scores", None) or [])]
        return "".join(str(text) for text in texts), min(scores) if scores else 0.0


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


_ENGINE_CACHE: dict[str, object] = {}


def load_default_engine() -> FormulaNumberOcrEngine:
    """Load the optional engine once per process, caching failures as well."""
    if "engine" not in _ENGINE_CACHE:
        try:
            _ENGINE_CACHE["engine"] = RapidOcrEngine()
        except EngineUnavailable as exc:
            _ENGINE_CACHE["engine"] = exc
    engine = _ENGINE_CACHE["engine"]
    if isinstance(engine, EngineUnavailable):
        raise engine
    return engine  # type: ignore[return-value]


def parse_ocr_number(text: str) -> tuple[str, str] | None:
    """Parse a parenthesized equation number, retaining likely lost separators."""
    raw = str(text or "").strip()
    if len(raw) < 3 or len(raw) > 24 or raw[0] not in _OPEN or raw[-1] not in _CLOSE:
        return None
    inner = raw[1:-1].strip()
    inner = inner.replace("·", ".").replace("．", ".").replace("–", "-").replace("—", "-").replace("－", "-")
    certain = re.sub(r"\s*([.\-])\s*", r"\1", inner)
    if _CERTAIN_LABEL_RE.fullmatch(certain):
        return f"{raw[0]}{certain}{raw[-1]}", certain
    uncertain = _UNCERTAIN_LABEL_RE.fullmatch(inner)
    if uncertain:
        label = f"{uncertain.group(1)} {uncertain.group(2)}{uncertain.group(3)}"
        return f"{raw[0]}{label}{raw[-1]}", label
    return None


def _render_page(pdf_page):
    import fitz
    from PIL import Image

    zoom = TARGET_PAGE_WIDTH_PX / max(float(pdf_page.rect.width), 1.0)
    pixmap = pdf_page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), colorspace=fitz.csGRAY, alpha=False)
    return Image.frombytes("L", (pixmap.width, pixmap.height), pixmap.samples)


def _blank(image) -> bool:
    from PIL import ImageOps

    return ImageOps.invert(image).getbbox() is None


def _crowded(nearest: Box, boxes: list[Box]) -> bool:
    height = nearest[3] - nearest[1]
    for other in boxes:
        if other is nearest:
            continue
        vertical = min(other[3], nearest[3]) - max(other[1], nearest[1])
        if vertical <= 0.5 * min(height, other[3] - other[1]):
            continue
        gap = max(other[0] - nearest[2], nearest[0] - other[2], 0.0)
        if gap < CROWDED_GAP_RATIO * height:
            return True
    return False


def _strip(side: str, formula_px: Box, image_size: tuple[int, int]) -> Box | None:
    width, height = image_size
    fx0, fy0, fx1, fy1 = formula_px
    pad = max(STRIP_MIN_PAD_PX, STRIP_PAD_RATIO * (fy1 - fy0))
    top, bottom = max(0.0, fy0 - pad), min(float(height), fy1 + pad)
    if side == "right":
        left, right = fx1 + STRIP_GAP_PX, STRIP_EDGE_RATIO * width
    else:
        left, right = (1 - STRIP_EDGE_RATIO) * width, fx0 - STRIP_GAP_PX
    if right - left < STRIP_MIN_WIDTH_PX or bottom - top < 1:
        return None
    return left, top, right, bottom


def _read_side(
    engine: FormulaNumberOcrEngine,
    image,
    side: str,
    formula_px: Box,
) -> tuple[str, Box | None, tuple[str, str] | None]:
    region = _strip(side, formula_px, image.size)
    if region is None:
        return "no_text", None, None
    boxes = [box for box in engine.detect(image, region) if box[2] > box[0] and box[3] > box[1]]
    if not boxes:
        return "no_text", None, None
    nearest = min(boxes, key=lambda box: box[0]) if side == "right" else max(boxes, key=lambda box: box[2])
    if _crowded(nearest, boxes):
        return "crowded", nearest, None
    crop = (
        max(0.0, nearest[0] - CROP_PAD_PX),
        max(0.0, nearest[1] - CROP_PAD_PX),
        min(float(image.size[0]), nearest[2] + CROP_PAD_PX),
        min(float(image.size[1]), nearest[3] + CROP_PAD_PX),
    )
    text, score = engine.recognize(image, crop)
    parsed = parse_ocr_number(text) if score >= MIN_TEXT_SCORE else None
    if parsed is None:
        return "not_a_number", nearest, None
    return "found", nearest, parsed


def _glyph_box(box: list[float]) -> list[float]:
    inset = GLYPH_INSET_RATIO * (box[3] - box[1])
    inset_x = min(inset, 0.25 * (box[2] - box[0]))
    return [box[0] + inset_x, box[1] + inset, box[2] - inset_x, box[3] - inset]


def _overlaps(left: list[float], right: list[float]) -> bool:
    return min(left[2], right[2]) > max(left[0], right[0]) and min(left[3], right[3]) > max(left[1], right[1])


def _page_has_scan_background_image(pdf_page) -> bool:
    try:
        page_rect = pdf_page.rect
        page_area = max(float(page_rect.width) * float(page_rect.height), 1.0)
        page_width = max(float(page_rect.width), 1.0)
        infos = list(pdf_page.get_image_info(hashes=False, xrefs=False))
    except Exception:
        return False
    wide_bands: list[tuple[float, float, float, float]] = []
    for info in infos:
        bbox = info.get("bbox")
        if not bbox or len(bbox) != 4:
            continue
        x0 = max(float(page_rect.x0), float(bbox[0]))
        y0 = max(float(page_rect.y0), float(bbox[1]))
        x1 = min(float(page_rect.x1), float(bbox[2]))
        y1 = min(float(page_rect.y1), float(bbox[3]))
        if x1 <= x0 or y1 <= y0:
            continue
        if ((x1 - x0) * (y1 - y0)) / page_area >= 0.75:
            return True
        if (x1 - x0) / page_width >= 0.60:
            wide_bands.append((x0, y0, x1, y1))
    if len(wide_bands) < 8:
        return False
    wide_bands.sort(key=lambda rect: (round(rect[1], 3), round(rect[0], 3)))
    merged: list[list[float]] = []
    for x0, y0, x1, y1 in wide_bands:
        if merged and y0 <= merged[-1][3] + 1.0:
            merged[-1][0] = min(merged[-1][0], x0)
            merged[-1][2] = max(merged[-1][2], x1)
            merged[-1][3] = max(merged[-1][3], y1)
        else:
            merged.append([x0, y0, x1, y1])
    covered = sum(max(0.0, rect[2] - rect[0]) * max(0.0, rect[3] - rect[1]) for rect in merged)
    return (covered / page_area) >= 0.65


def _page_allows_ocr_crop(pdf_page) -> bool:
    if not pdf_page.get_text("words"):
        return True
    # Allow pseudo_editable_scan pages (scanned page image with a hidden/rough OCR text layer)
    # to recover formula numbers that the embedded text layer missed.
    return _page_has_scan_background_image(pdf_page)


def attach_formula_numbers_from_page_images(
    document: dict,
    pdf,
    *,
    engine_loader: Callable[[], FormulaNumberOcrEngine] | None = None,
) -> int:
    """Use page crops on scanned pages to number still-unmatched display formulas."""
    summary = (document.get("derived") or {}).get("formula_numbers")
    stats: dict = {"pages": 0, "formulas": 0, "rejected": {}}
    engine = None
    attached = 0
    started = time.perf_counter()
    for page_index, page in enumerate(document.get("pages", []) or []):
        if page_index >= len(pdf):
            break
        blocks = [block for block in page.get("blocks", []) or [] if isinstance(block, dict)]
        pending = [formula for formula in pending_formulas(blocks) if block_bbox(formula)]
        if not pending:
            continue
        pdf_page = pdf[page_index]
        if not _page_allows_ocr_crop(pdf_page):
            continue
        if "skipped" in stats:
            stats["pages"] += 1
            stats["formulas"] += len(pending)
            continue
        image = _render_page(pdf_page)
        if _blank(image):
            continue
        stats["pages"] += 1
        stats["formulas"] += len(pending)
        if engine is None:
            if os.environ.get(ENV_SWITCH, "").strip().lower() in {"0", "off", "false", "no"}:
                stats["skipped"] = "disabled"
                continue
            try:
                engine = (engine_loader or load_default_engine)()
            except EngineUnavailable as exc:
                stats["skipped"] = exc.reason
                print(f"normalize: formula number OCR skipped ({exc})", flush=True)
                continue
            except (ImportError, OSError) as exc:
                stats["skipped"] = "ocr_engine_unavailable"
                print(f"normalize: formula number OCR skipped ({type(exc).__name__}: {exc})", flush=True)
                continue
        attached += _attach_on_page(engine, image, page, blocks, pending, stats["rejected"])
    if stats["pages"] and isinstance(summary, dict):
        if "skipped" not in stats:
            print(
                f"normalize: formula number OCR read {attached} of {stats['formulas']} formulas "
                f"on {stats['pages']} scanned pages in {time.perf_counter() - started:.1f}s",
                flush=True,
            )
        summary[SOURCE_OCR_CROP] = stats
    count_numbered(document, SOURCE_OCR_CROP, attached)
    return attached


def _reject(rejected: dict, reason: str) -> None:
    rejected[reason] = int(rejected.get(reason, 0)) + 1


def _attach_on_page(
    engine: FormulaNumberOcrEngine,
    image,
    page: dict,
    blocks: list[dict],
    pending: list[dict],
    rejected: dict,
) -> int:
    _page_width, page_height = page_size(page)
    scale = image.size[0] / max(page_size(page)[0], 1e-6)
    found: list[tuple[dict, list[float], tuple[str, str]]] = []
    for formula in pending:
        formula_box = block_bbox(formula)
        if formula_box is None:
            continue
        formula_px = tuple(value * scale for value in formula_box)
        try:
            result, box_px, parsed = _read_side(engine, image, "right", formula_px)
            side = "right"
            if result == "no_text":
                result, box_px, parsed = _read_side(engine, image, "left", formula_px)
                side = "left"
        except Exception:  # One bad crop must not interrupt normalization.
            _reject(rejected, "ocr_error")
            continue
        if result != "found" or box_px is None or parsed is None:
            _reject(rejected, result)
            continue
        box = _glyph_box([value / scale for value in box_px])
        if number_position_blocked(
            box=box,
            side=side,
            formula=formula,
            blocks=blocks,
            page_height=page_height,
        ):
            _reject(rejected, "other_block")
            continue
        found.append((formula, box, parsed))

    attached = 0
    for index, (formula, box, parsed) in enumerate(found):
        if any(_overlaps(box, other) for other_index, (_other_formula, other, _other_parsed) in enumerate(found) if other_index != index):
            _reject(rejected, "contested")
            continue
        text, label = parsed
        attach_found_number(formula, text=text, label=label, source=SOURCE_OCR_CROP)
        attached += 1
    return attached


__all__ = [
    "ENV_SWITCH",
    "EngineUnavailable",
    "FormulaNumberOcrEngine",
    "RAPIDOCR_MODELS",
    "RapidOcrEngine",
    "attach_formula_numbers_from_page_images",
    "load_default_engine",
    "parse_ocr_number",
]
