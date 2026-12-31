import json
import subprocess
import sys
from pathlib import Path

import fitz
import pytest


REPO_SCRIPTS_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_SCRIPTS_ROOT))

from services.rendering.tools.side_by_side_pdf import build_side_by_side_pdf


def _write_pdf(path: Path, page_sizes: list[tuple[int, int]], label: str) -> None:
    doc = fitz.open()
    for index, (width, height) in enumerate(page_sizes):
        page = doc.new_page(width=width, height=height)
        page.insert_text((24, 36), f"{label} {index + 1}")
    doc.save(path)
    doc.close()


def _write_labeled_pdf(path: Path, labels: list[str], *, width: int = 200, height: int = 300) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = fitz.open()
    for label in labels:
        page = doc.new_page(width=width, height=height)
        page.insert_text((24, 36), label)
    doc.save(path)
    doc.close()


def test_build_side_by_side_pdf_places_source_and_translation_pages(tmp_path: Path) -> None:
    source_pdf = tmp_path / "source.pdf"
    translated_pdf = tmp_path / "translated.pdf"
    output_pdf = tmp_path / "side-by-side.pdf"
    _write_pdf(source_pdf, [(200, 300), (200, 300)], "source")
    _write_pdf(translated_pdf, [(250, 320)], "translated")

    build_side_by_side_pdf(source_pdf, translated_pdf, output_pdf)

    with fitz.open(output_pdf) as doc:
        assert doc.page_count == 2
        assert round(doc[0].rect.width) == 450
        assert round(doc[0].rect.height) == 320
        assert round(doc[1].rect.width) == 400
        assert round(doc[1].rect.height) == 300
        assert "source 1" in doc[0].get_text()
        assert "translated 1" in doc[0].get_text()
        assert "source 2" in doc[1].get_text()


def test_side_by_side_explicit_page_map_list_and_dict_and_manifest(tmp_path: Path) -> None:
    source_pdf = tmp_path / "source.pdf"
    translated_pdf = tmp_path / "translated.pdf"
    _write_labeled_pdf(source_pdf, ["S1", "S2", "S3", "S4", "S5"])
    _write_labeled_pdf(translated_pdf, ["T2", "T5"])

    # 1. Explicit list of 0-based source indices [1, 4] -> S2/T2, S5/T5 (2 pages, zero orphan pages)
    out_list = tmp_path / "sbs-list.pdf"
    build_side_by_side_pdf(source_pdf, translated_pdf, out_list, page_map=[1, 4])
    with fitz.open(out_list) as doc:
        assert doc.page_count == 2
        assert "S2" in doc[0].get_text() and "T2" in doc[0].get_text()
        assert "S1" not in doc[0].get_text()
        assert "S5" in doc[1].get_text() and "T5" in doc[1].get_text()

    # 2. Explicit {source_page: translated_page} JSON object via CLI --page-map
    out_cli = tmp_path / "sbs-cli.pdf"
    script = REPO_SCRIPTS_ROOT / "services" / "rendering" / "tools" / "side_by_side_pdf.py"
    subprocess.run(
        [
            sys.executable,
            str(script),
            "--source-pdf",
            str(source_pdf),
            "--translated-pdf",
            str(translated_pdf),
            "--output-pdf",
            str(out_cli),
            "--page-map",
            json.dumps({"1": 0, "4": 1}),
        ],
        check=True,
    )
    with fitz.open(out_cli) as doc:
        assert doc.page_count == 2
        assert "S2" in doc[0].get_text() and "T2" in doc[0].get_text()
        assert "S5" in doc[1].get_text() and "T5" in doc[1].get_text()

    # 3. Explicit manifest JSON file path via --page-map
    manifest_path = tmp_path / "custom-manifest.json"
    manifest_path.write_text(
        json.dumps({"schema": "translation_manifest_v1", "pages": [{"page_index": 1}, {"page_index": 4}]}),
        encoding="utf-8",
    )
    out_manifest = tmp_path / "sbs-manifest.pdf"
    build_side_by_side_pdf(source_pdf, translated_pdf, out_manifest, page_map=str(manifest_path))
    with fitz.open(out_manifest) as doc:
        assert doc.page_count == 2
        assert "S2" in doc[0].get_text() and "T2" in doc[0].get_text()
        assert "S5" in doc[1].get_text() and "T5" in doc[1].get_text()


def test_side_by_side_autodetects_from_sibling_job_metadata(tmp_path: Path) -> None:
    # Job layout: <job>/source/in.pdf, <job>/rendered/out.pdf, <job>/translated/translation-manifest.json
    job_root = tmp_path / "job-1"
    source_pdf = job_root / "source" / "in.pdf"
    translated_pdf = job_root / "rendered" / "out.pdf"
    output_pdf = job_root / "artifacts" / "sbs.pdf"
    _write_labeled_pdf(source_pdf, ["S1", "S2", "S3", "S4", "S5"])
    _write_labeled_pdf(translated_pdf, ["T2", "T5"])
    manifest = job_root / "translated" / "translation-manifest.json"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(
        json.dumps(
            {
                "schema": "translation_manifest_v1",
                "pages": [
                    {"page_index": 1, "page_number": 2, "path": "page-0002.json"},
                    {"page_index": 4, "page_number": 5, "path": "page-0005.json"},
                ],
            }
        ),
        encoding="utf-8",
    )

    build_side_by_side_pdf(source_pdf, translated_pdf, output_pdf)
    with fitz.open(output_pdf) as doc:
        assert doc.page_count == 2
        assert "S2" in doc[0].get_text() and "T2" in doc[0].get_text()
        assert "S5" in doc[1].get_text() and "T5" in doc[1].get_text()

    # Fallback to document.v1.json when manifest is absent
    manifest.unlink()
    doc_v1 = job_root / "ocr" / "normalized" / "document.v1.json"
    doc_v1.parent.mkdir(parents=True, exist_ok=True)
    doc_v1.write_text(
        json.dumps({"pages": [{"page_index": 1}, {"page_index": 4}]}),
        encoding="utf-8",
    )
    out_doc = job_root / "artifacts" / "sbs-doc.pdf"
    build_side_by_side_pdf(source_pdf, translated_pdf, out_doc)
    with fitz.open(out_doc) as doc:
        assert doc.page_count == 2
        assert "S2" in doc[0].get_text() and "T2" in doc[0].get_text()
        assert "S5" in doc[1].get_text() and "T5" in doc[1].get_text()

    # Fallback to stage_spec when both manifest and document.v1.json are absent
    doc_v1.unlink()
    stage_spec = job_root / "specs" / "render_stage_spec.json"
    stage_spec.parent.mkdir(parents=True, exist_ok=True)
    stage_spec.write_text(json.dumps({"params": {"page_ranges": "2,5"}}), encoding="utf-8")
    out_spec = job_root / "artifacts" / "sbs-spec.pdf"
    build_side_by_side_pdf(source_pdf, translated_pdf, out_spec)
    with fitz.open(out_spec) as doc:
        assert doc.page_count == 2
        assert "S2" in doc[0].get_text() and "T2" in doc[0].get_text()
        assert "S5" in doc[1].get_text() and "T5" in doc[1].get_text()


def test_side_by_side_preserves_full_book_single_page_and_already_sliced_without_double_mapping(tmp_path: Path) -> None:
    # Already-sliced source PDF (2 pages S2, S5) + translated (2 pages T2, T5) with manifest [1, 4]:
    # must NOT double-map (indices 1, 4 would fail or misalign).
    job_root = tmp_path / "sliced"
    source_pdf = job_root / "source" / "sliced.pdf"
    translated_pdf = job_root / "rendered" / "out.pdf"
    output_pdf = job_root / "artifacts" / "sbs.pdf"
    _write_labeled_pdf(source_pdf, ["S2", "S5"])
    _write_labeled_pdf(translated_pdf, ["T2", "T5"])
    manifest = job_root / "translated" / "translation-manifest.json"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(
        json.dumps({"schema": "translation_manifest_v1", "pages": [{"page_index": 1}, {"page_index": 4}]}),
        encoding="utf-8",
    )
    build_side_by_side_pdf(source_pdf, translated_pdf, output_pdf)
    with fitz.open(output_pdf) as doc:
        assert doc.page_count == 2
        assert "S2" in doc[0].get_text() and "T2" in doc[0].get_text()
        assert "S5" in doc[1].get_text() and "T5" in doc[1].get_text()

    # Single-page selection from 5-page source
    single_root = tmp_path / "single"
    src5 = single_root / "source" / "in.pdf"
    trans1 = single_root / "rendered" / "out.pdf"
    out1 = single_root / "artifacts" / "sbs.pdf"
    _write_labeled_pdf(src5, ["S1", "S2", "S3", "S4", "S5"])
    _write_labeled_pdf(trans1, ["T3"])
    m1 = single_root / "translated" / "translation-manifest.json"
    m1.parent.mkdir(parents=True, exist_ok=True)
    m1.write_text(json.dumps({"pages": [{"page_index": 2}]}), encoding="utf-8")
    build_side_by_side_pdf(src5, trans1, out1)
    with fitz.open(out1) as doc:
        assert doc.page_count == 1
        assert "S3" in doc[0].get_text() and "T3" in doc[0].get_text()

    # Out-of-range explicit page_map fails clearly
    with pytest.raises(ValueError, match="out of range"):
        build_side_by_side_pdf(src5, trans1, single_root / "bad.pdf", page_map=[9])
