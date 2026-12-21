from __future__ import annotations

import json
import sys
from pathlib import Path

import fitz
import pytest
from PIL import Image

REPO_SCRIPTS_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_SCRIPTS_ROOT))

from foundation.shared.job_dirs import ensure_job_dirs
from foundation.shared.job_dirs import resolve_job_dirs
from foundation.shared.stage_specs import BOOK_STAGE_SCHEMA_VERSION
from foundation.shared.stage_specs import BookStageSpec
from foundation.shared.stage_specs import PROVIDER_STAGE_SCHEMA_VERSION
from foundation.shared.stage_specs import ProviderStageSpec
from foundation.shared.stage_specs import RENDER_STAGE_SCHEMA_VERSION
from foundation.shared.stage_specs import RenderStageSpec
from services.document_schema import formula_number_ocr
from services.document_schema.adapters import adapt_payload_to_document_v1
from services.document_schema.provider_adapters.mineru_content_list_v2_adapter import build_page_spec
from services.document_schema.provider_adapters.paddle.content_extract import tighten_text_bbox
from services.document_schema.providers import PROVIDER_GENERIC_FLAT_OCR
from services.ocr_provider.paddle_normalize import post_rescale_rebuild_paddle_text_geometry
from services.ocr_provider.paddle_normalize import rescale_document_geometry_to_pdf


class _FakeOcrEngine:
    def __init__(self, words: list[tuple[float, float, float, float, str]], width: float = 600.0) -> None:
        self.words = words
        self.width = width
        self.detect_calls: list[tuple[float, float, float, float]] = []

    def _px(self, image, box):
        scale = image.size[0] / self.width
        return tuple(v * scale for v in box)

    def detect(self, image, region):
        self.detect_calls.append(region)
        found = []
        for x0, y0, x1, y1, _text in self.words:
            box = self._px(image, (x0, y0, x1, y1))
            cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
            if region[0] <= cx <= region[2] and region[1] <= cy <= region[3]:
                found.append(box)
        return found

    def recognize(self, image, region):
        for x0, y0, x1, y1, text in self.words:
            box = self._px(image, (x0, y0, x1, y1))
            if min(box[2], region[2]) > max(box[0], region[0]) and min(box[3], region[3]) > max(box[1], region[1]):
                return text, 0.96
        return "", 0.0


def test_pseudo_editable_scan_allows_ocr_crop_formula_number_recovery(tmp_path: Path, monkeypatch) -> None:
    scan_png = tmp_path / "scan.png"
    img = Image.new("RGB", (600, 400), (250, 248, 240))
    # Non-blank scan content
    for y in range(160, 180):
        for x in range(180, 320):
            img.putpixel((x, y), (20, 20, 20))
    img.save(scan_png)

    pdf_path = tmp_path / "pseudo_scan.pdf"
    with fitz.open() as pdf:
        page = pdf.new_page(width=600, height=400)
        page.insert_image(page.rect, filename=str(scan_png))
        # Rough embedded OCR text layer that missed the formula number
        page.insert_text((30, 40), "hidden ocr body text", fontsize=10, render_mode=3)
        pdf.save(pdf_path)

    doc = adapt_payload_to_document_v1(
        payload={
            "provider": PROVIDER_GENERIC_FLAT_OCR,
            "pages": [
                {
                    "width": 600,
                    "height": 400,
                    "unit": "pt",
                    "blocks": [
                        {
                            "type": "formula",
                            "sub_type": "display_formula",
                            "bbox": [150, 150, 450, 190],
                            "text": "E = mc^2",
                            "lines": [],
                            "segments": [],
                            "tags": [],
                            "metadata": {},
                        }
                    ],
                }
            ],
        },
        provider=PROVIDER_GENERIC_FLAT_OCR,
        document_id="pseudo-scan-formula-num",
        source_json_path=Path("synthetic.json"),
    )

    engine = _FakeOcrEngine([(520, 162, 560, 178, "(3.14)")])
    monkeypatch.setattr(formula_number_ocr, "_ENGINE_CACHE", {})
    monkeypatch.setattr(formula_number_ocr, "load_default_engine", lambda: engine)
    monkeypatch.delenv(formula_number_ocr.ENV_SWITCH, raising=False)

    normalized = rescale_document_geometry_to_pdf(doc, pdf_path)
    formula_block = normalized["pages"][0]["blocks"][0]
    assert formula_block["content"]["formula_number"] == {
        "text": "(3.14)",
        "label": "3.14",
        "source": "ocr_crop",
        "in_latex": False,
    }
    assert len(engine.detect_calls) == 1


def test_paddle_scanned_page_skips_heuristic_tighten_text_bbox_truncation(tmp_path: Path) -> None:
    scan_png = tmp_path / "scan.png"
    Image.new("RGB", (600, 800), (245, 240, 225)).save(scan_png)
    scan_pdf = tmp_path / "scan.pdf"
    with fitz.open() as pdf:
        page = pdf.new_page(width=600, height=800)
        page.insert_image(page.rect, filename=str(scan_png))
        pdf.save(scan_pdf)

    original_bbox = [40.0, 100.0, 500.0, 220.0]  # 120pt tall loose-leading scanned paragraph
    text = (
        "This scanned paragraph has generous line spacing across four lines so heuristic twelve point "
        "line pitch tightening would otherwise slice off the bottom line of text."
    )
    doc = {
        "pages": [
            {
                "page_index": 0,
                "blocks": [
                    {
                        "type": "text",
                        "sub_type": "body",
                        "bbox": list(original_bbox),
                        "geometry": {"bbox": list(original_bbox)},
                        "text": text,
                        "lines": [],
                        "segments": [],
                        "source": {"raw_type": "text", "raw_bbox": list(original_bbox)},
                        "metadata": {},
                    }
                ],
            }
        ]
    }
    rebuilt = post_rescale_rebuild_paddle_text_geometry(doc, source_pdf_path=scan_pdf)
    assert rebuilt["pages"][0]["blocks"][0]["bbox"] == original_bbox
    assert not rebuilt["pages"][0]["blocks"][0]["metadata"].get("provider_bbox_tightened")

    # Direct tighten_text_bbox also respects is_scanned_page=True and inline math paragraphs
    assert tighten_text_bbox(
        bbox=original_bbox,
        text=text,
        block_type="text",
        sub_type="body",
        is_scanned_page=True,
    ) == original_bbox
    assert tighten_text_bbox(
        bbox=original_bbox,
        text=text + " where $E = mc^2$",
        block_type="text",
        sub_type="body",
    ) == original_bbox


def test_mineru_content_list_v2_anchors_page_canvas_to_1000() -> None:
    page_spec = build_page_spec(
        [
            {
                "type": "paragraph",
                "bbox": [100, 120, 820, 640],
                "content": {"paragraph_content": [{"type": "text", "content": "Hello"}]},
            }
        ],
        page_idx=0,
    )
    assert page_spec["width"] == 1000.0
    assert page_spec["height"] == 1000.0


def test_stage_specs_unified_defaults(tmp_path: Path) -> None:
    job_root = tmp_path / "defaults-job"
    ensure_job_dirs(resolve_job_dirs(job_root))
    source_pdf = tmp_path / "source.pdf"
    source_json = tmp_path / "document.v1.json"
    translations_dir = job_root / "translated"
    source_pdf.write_bytes(b"%PDF-1.4\n")
    source_json.write_text("{}", encoding="utf-8")
    translations_dir.mkdir(parents=True, exist_ok=True)

    render_spec_path = job_root / "specs" / "render.spec.json"
    render_spec_path.parent.mkdir(parents=True, exist_ok=True)
    render_spec_path.write_text(
        json.dumps(
            {
                "schema_version": RENDER_STAGE_SCHEMA_VERSION,
                "stage": "render",
                "job": {"job_id": "defaults-job", "job_root": str(job_root), "workflow": "render"},
                "inputs": {"source_pdf": str(source_pdf), "translations_dir": str(translations_dir)},
                "params": {},
            }
        ),
        encoding="utf-8",
    )
    render_spec = RenderStageSpec.load(render_spec_path)
    assert render_spec.params.render_mode == "auto"
    assert render_spec.params.body_font_size_factor == pytest.approx(0.95)
    assert render_spec.params.body_leading_factor == pytest.approx(1.08)

    provider_spec_path = job_root / "specs" / "provider.spec.json"
    provider_spec_path.write_text(
        json.dumps(
            {
                "schema_version": PROVIDER_STAGE_SCHEMA_VERSION,
                "stage": "provider",
                "job": {"job_id": "defaults-job", "job_root": str(job_root), "workflow": "book"},
                "source": {"file_url": "", "file_path": str(source_pdf)},
                "ocr": {},
                "translation": {},
                "render": {},
            }
        ),
        encoding="utf-8",
    )
    provider_spec = ProviderStageSpec.load(provider_spec_path)
    assert provider_spec.ocr.provider == "paddle"
    assert provider_spec.translation.mode == "sci"
    assert provider_spec.translation.batch_size == 1
    assert provider_spec.render.render_mode == "auto"
    assert provider_spec.render.body_font_size_factor == pytest.approx(0.95)
    assert provider_spec.render.body_leading_factor == pytest.approx(1.08)

    book_spec_path = job_root / "specs" / "book.spec.json"
    book_spec_path.write_text(
        json.dumps(
            {
                "schema_version": BOOK_STAGE_SCHEMA_VERSION,
                "stage": "book",
                "job": {"job_id": "defaults-job", "job_root": str(job_root), "workflow": "book"},
                "inputs": {"source_json": str(source_json), "source_pdf": str(source_pdf)},
                "translation": {},
                "render": {},
            }
        ),
        encoding="utf-8",
    )
    book_spec = BookStageSpec.load(book_spec_path)
    assert book_spec.translation.mode == "sci"
    assert book_spec.translation.batch_size == 1
    assert book_spec.render.render_mode == "auto"
    assert book_spec.render.body_font_size_factor == pytest.approx(0.95)
    assert book_spec.render.body_leading_factor == pytest.approx(1.08)


def test_overlap_dedup_removes_nested_duplicate_captions_and_preserves_distinct_blocks() -> None:
    from services.document_schema.overlap_dedup import deduplicate_overlapping_duplicate_blocks

    doc = {
        "pages": [
            {
                "page_index": 1,
                "reading_order": ["b_fig1_a", "b_fig1_b", "b_fig2_sub", "b_fig2_full", "b_fig3_sub", "b_fig3_full", "b_short"],
                "blocks": [
                    # Distinct bilingual subtitle pair (Fig. 1) -> MUST BOTH BE KEPT
                    {
                        "block_id": "b_fig1_a",
                        "type": "text",
                        "sub_type": "figure_caption",
                        "bbox": [53.0, 218.0, 135.5, 229.0],
                        "geometry": {"bbox": [53.0, 218.0, 135.5, 229.0]},
                        "text": "Fig. 1 座標系と符号",
                        "policy": {"translate": True},
                        "metadata": {},
                    },
                    {
                        "block_id": "b_fig1_b",
                        "type": "text",
                        "sub_type": "figure_caption",
                        "bbox": [82.5, 227.0, 225.5, 239.5],
                        "geometry": {"bbox": [82.5, 227.0, 225.5, 239.5]},
                        "text": "(Coordinate system and notations)",
                        "policy": {"translate": True},
                        "metadata": {},
                    },
                    # Exact nested duplicate (Fig. 2) -> drop b_fig2_sub, union bbox onto b_fig2_full
                    {
                        "block_id": "b_fig2_sub",
                        "type": "text",
                        "sub_type": "figure_caption",
                        "bbox": [52.5, 440.0, 191.0, 450.5],
                        "geometry": {"bbox": [52.5, 440.0, 191.0, 450.5]},
                        "text": "Fig. 2 接近流の平均速度の鉛直分布",
                        "policy": {"translate": True},
                        "metadata": {},
                    },
                    {
                        "block_id": "b_fig2_full",
                        "type": "text",
                        "sub_type": "figure_caption",
                        "bbox": [53.0, 443.5, 227.0, 470.5],
                        "geometry": {"bbox": [53.0, 443.5, 227.0, 470.5]},
                        "text": "Fig. 2 接近流の平均速度の鉛直分布 ( Mean velocity profiles of the incident flow)",
                        "policy": {"translate": True},
                        "metadata": {},
                    },
                    # 1-char OCR typo nested duplicate (Fig. 3: 鉛直 vs 鉛値) -> drop b_fig3_sub
                    {
                        "block_id": "b_fig3_sub",
                        "type": "text",
                        "sub_type": "figure_caption",
                        "bbox": [276.5, 616.5, 414.5, 627.5],
                        "geometry": {"bbox": [276.5, 616.5, 414.5, 627.5]},
                        "text": "Fig. 3 接近流の変動速度の鉛直分布",
                        "policy": {"translate": True},
                        "metadata": {},
                    },
                    {
                        "block_id": "b_fig3_full",
                        "type": "text",
                        "sub_type": "figure_caption",
                        "bbox": [276.5, 621.5, 451.0, 648.0],
                        "geometry": {"bbox": [276.5, 621.5, 451.0, 648.0]},
                        "text": "Fig. 3 接近流の変動速度の鉛値分布 (Turbulent velocity profiles of the incident flow)",
                        "policy": {"translate": True},
                        "metadata": {},
                    },
                    # Short label (< 6 chars) overlapping b_fig3_full -> MUST NOT be dropped
                    {
                        "block_id": "b_short",
                        "type": "text",
                        "sub_type": "body",
                        "bbox": [277.0, 622.0, 305.0, 632.0],
                        "geometry": {"bbox": [277.0, 622.0, 305.0, 632.0]},
                        "text": "Fig.3",
                        "policy": {"translate": True},
                        "metadata": {},
                    },
                ],
            }
        ]
    }
    out = deduplicate_overlapping_duplicate_blocks(doc)
    page = out["pages"][0]
    kept_ids = [b["block_id"] for b in page["blocks"]]
    assert kept_ids == ["b_fig1_a", "b_fig1_b", "b_fig2_full", "b_fig3_full", "b_short"]
    assert page["reading_order"] == ["b_fig1_a", "b_fig1_b", "b_fig2_full", "b_fig3_full", "b_short"]
    fig2_full = next(b for b in page["blocks"] if b["block_id"] == "b_fig2_full")
    assert fig2_full["bbox"] == [52.5, 440.0, 227.0, 470.5]
    assert fig2_full["metadata"]["deduped_overlapping_block_ids"] == ["b_fig2_sub"]
    fig3_full = next(b for b in page["blocks"] if b["block_id"] == "b_fig3_full")
    assert fig3_full["bbox"] == [276.5, 616.5, 451.0, 648.0]
    assert fig3_full["metadata"]["deduped_overlapping_block_ids"] == ["b_fig3_sub"]
