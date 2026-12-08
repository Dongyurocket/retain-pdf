"""rpr_fit：原文两行、译文一行放得下的目录条目排在页码那一行（toc_entries.py，2026-11-25）。"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import json

import fitz
import pytest

from devtools.tests.rendering_support.fake_rpr_engine import install_fake_rpr_engine
from services.rendering.output.rpr_fit.toc_entries import toc_entry_layout_document


def _entry(block_id, lines):
    return {
        "block_id": block_id, "type": "text", "structure_role": "toc_entry", "text": "Begin each new sentence",
        "bbox": [70, lines[0][1], 360, lines[-1][3]], "geometry": {"bbox": [70, lines[0][1], 360, lines[-1][3]]},
        "metadata": {"toc_entry_source_font_size": 11.0},
        "lines": [{"bbox": list(box), "spans": [{"text": "x", "bbox": list(box)}]} for box in lines],
    }


def _write(tmp_path, blocks):
    path = tmp_path / "document.v1.json"
    path.write_text(json.dumps({"pages": [{"page_index": 0, "blocks": blocks}]}), encoding="utf-8")
    return path


def _items(*texts):
    return {0: [{"item_id": f"p001-b{index:03d}", "structure_role": "toc_entry", "translated_text": text}
                for index, text in enumerate(texts)]}


def test_short_translation_moves_to_the_last_line(tmp_path):
    path = _write(tmp_path, [_entry("p001-b0000", [[70, 100, 360, 112], [70, 114, 300, 126]])])
    out, changed = toc_entry_layout_document(path, _items("每个新句子都要衔接"), tmp_path)
    assert changed == 1 and out != path
    block = json.loads(out.read_text(encoding="utf-8"))["pages"][0]["blocks"][0]
    assert block["bbox"] == [70, 114, 300, 126] and block["geometry"]["bbox"] == [70, 114, 300, 126]
    assert len(block["lines"]) == 1
    # 原文档不动（擦原文、阅读页都按整条）
    assert json.loads(path.read_text(encoding="utf-8"))["pages"][0]["blocks"][0]["bbox"][1] == 100


def test_long_translation_and_single_line_entries_are_left_alone(tmp_path):
    path = _write(tmp_path, [
        _entry("p001-b0000", [[70, 100, 360, 112], [70, 114, 160, 126]]),
        _entry("p001-b0001", [[70, 130, 360, 142]]),
    ])
    out, changed = toc_entry_layout_document(path, _items("这是一条很长很长很长很长很长的译文标题", "短"), tmp_path)
    assert (out, changed) == (path, 0)


@pytest.mark.parametrize(("toc_mode", "expected_changed"), [(None, 1), ("replace", 0)])
def test_fit_input_uses_toc_reflow_document_only_in_reflow_mode(tmp_path, monkeypatch, toc_mode, expected_changed):
    from services.rendering.workflow.context import RenderExecutionContext
    from services.rendering.workflow.engine_dispatch import dispatch_with_render_engine

    install_fake_rpr_engine(tmp_path / "engine", monkeypatch)
    monkeypatch.delenv("RETAIN_RENDER_ENGINE", raising=False)
    if toc_mode is None:
        monkeypatch.delenv("RETAIN_TOC_MODE", raising=False)
    else:
        monkeypatch.setenv("RETAIN_TOC_MODE", toc_mode)

    source_pdf = tmp_path / "source.pdf"
    with fitz.open() as source:
        source.new_page(width=400, height=300)
        source.save(source_pdf)
    document_path = tmp_path / "document.v1.json"
    block = _entry("p001-b0001", [[70, 100, 350, 112], [70, 114, 280, 126]])
    document_path.write_text(
        json.dumps({"schema": "normalized_document_v1", "pages": [{"page_index": 0, "width": 400, "height": 300, "blocks": [block]}]}),
        encoding="utf-8",
    )
    item = {
        "item_id": "p001-b001", "page_idx": 0, "block_idx": 1, "block_type": "text",
        "structure_role": "toc_entry", "policy_translate": True, "should_translate": True,
        "source_text": "A long original title that wraps onto a second line",
        "translated_text": "译文标题", "protected_translated_text": "译文标题", "bbox": [70, 100, 350, 126],
    }
    translated_pages = {0: [item]}
    context = RenderExecutionContext(
        output_pdf_path=tmp_path / "out.pdf", start_page=0, end_page=0, render_engine="rpr_fit",
        document_path=document_path, indent_detection_pdf_path=source_pdf,
    )
    pages, diagnostics = dispatch_with_render_engine(
        mode="overlay", source_pdf_path=source_pdf, translated_pages=translated_pages, context=context,
        extract_selected_pages=False, typst_dispatch=lambda: pytest.fail("rpr_fit should run in the fake-engine test"),
    )
    assert pages == 1 and diagnostics["rpr_fit_toc_last_line_entries"] == expected_changed
    payload = json.loads((Path(diagnostics["rpr_work_dir"]) / "rpr-fit-input.json").read_text(encoding="utf-8"))
    engine_document_path = Path(payload["document_path"])
    if expected_changed:
        assert engine_document_path != document_path.resolve()
        [engine_block] = json.loads(engine_document_path.read_text(encoding="utf-8"))["pages"][0]["blocks"]
        assert engine_block["bbox"] == [70, 114, 280, 126]
    else:
        assert engine_document_path == document_path.resolve()
