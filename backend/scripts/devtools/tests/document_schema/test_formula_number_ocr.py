from __future__ import annotations

import builtins
import hashlib
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import fitz
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from services.document_schema import formula_number_ocr
from services.document_schema.adapters import adapt_payload_to_document_v1
from services.document_schema.formula_number_ocr import parse_ocr_number
from services.document_schema.formula_numbers import repair_formula_number_separators
from services.document_schema.providers import PROVIDER_GENERIC_FLAT_OCR
from services.document_schema.validator import validate_document_payload
from services.ocr_provider.paddle_normalize import rescale_document_geometry_to_pdf

PDF_WIDTH = 600
PDF_HEIGHT = 400


def _raw_block(block_type: str, sub_type: str, bbox: list[float], text: str) -> dict:
    return {
        "type": block_type,
        "sub_type": sub_type,
        "bbox": bbox,
        "text": text,
        "lines": [],
        "segments": [],
        "tags": [],
        "metadata": {},
    }


def _document(*blocks: dict) -> dict:
    return adapt_payload_to_document_v1(
        payload={
            "provider": PROVIDER_GENERIC_FLAT_OCR,
            "pages": [{"width": PDF_WIDTH, "height": PDF_HEIGHT, "unit": "pt", "blocks": list(blocks)}],
        },
        provider=PROVIDER_GENERIC_FLAT_OCR,
        document_id="formula-number-ocr",
        source_json_path=Path("synthetic-layout.json"),
    )


def _scanned_pdf(path: Path, *, blank: bool = False, text: str = "") -> Path:
    with fitz.open() as pdf:
        page = pdf.new_page(width=PDF_WIDTH, height=PDF_HEIGHT)
        if not blank:
            page.draw_rect(fitz.Rect(20, 350, 40, 370), color=(0, 0, 0), fill=(0, 0, 0))
        if text:
            page.insert_text((30, 40), text, fontsize=10)
        pdf.save(path)
    return path


class FakeEngine:
    """Fake OCR words positioned in PDF points and projected into render pixels."""

    def __init__(self, words: list[tuple[float, float, float, float, str]], score: float = 0.95) -> None:
        self.words = words
        self.score = score
        self.detect_calls: list[tuple[float, float, float, float]] = []
        self.recognize_calls: list[tuple[float, float, float, float]] = []

    @staticmethod
    def _pixels(image, box) -> tuple[float, float, float, float]:
        scale = image.size[0] / PDF_WIDTH
        return tuple(value * scale for value in box)

    def detect(self, image, region):
        self.detect_calls.append(region)
        found = []
        for x0, y0, x1, y1, _text in self.words:
            box = self._pixels(image, (x0, y0, x1, y1))
            center_x, center_y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
            if region[0] <= center_x <= region[2] and region[1] <= center_y <= region[3]:
                found.append(box)
        return found

    def recognize(self, image, region):
        self.recognize_calls.append(region)
        text, best_area = "", 0.0
        for x0, y0, x1, y1, candidate in self.words:
            box = self._pixels(image, (x0, y0, x1, y1))
            width = min(box[2], region[2]) - max(box[0], region[0])
            height = min(box[3], region[3]) - max(box[1], region[1])
            if width > 0 and height > 0 and width * height > best_area:
                text, best_area = candidate, width * height
        return text, self.score if text else 0.0


def _install_engine(monkeypatch, engine: FakeEngine) -> None:
    monkeypatch.setattr(formula_number_ocr, "_ENGINE_CACHE", {})
    monkeypatch.setattr(formula_number_ocr, "load_default_engine", lambda: engine)
    monkeypatch.delenv(formula_number_ocr.ENV_SWITCH, raising=False)


def _normalize(document: dict, pdf_path: Path) -> dict:
    normalized = rescale_document_geometry_to_pdf(document, pdf_path)
    validate_document_payload(normalized)
    return normalized


def _formulas(document: dict) -> list[dict]:
    return [
        block
        for block in document["pages"][0]["blocks"]
        if block["content"]["kind"] == "formula"
    ]


def test_scanned_page_reads_a_number_to_the_right_and_records_geometry(tmp_path: Path, monkeypatch) -> None:
    engine = FakeEngine([(520, 162, 556, 178, "(2.19)")])
    _install_engine(monkeypatch, engine)
    document = _normalize(
        _document(_raw_block("formula", "display_formula", [150, 150, 450, 190], "a = b + c")),
        _scanned_pdf(tmp_path / "scan.pdf"),
    )

    record = _formulas(document)[0]["content"]["formula_number"]
    assert record == {"text": "(2.19)", "label": "2.19", "source": "ocr_crop", "in_latex": False}
    summary = document["derived"]["formula_numbers"]
    assert summary["numbered"]["ocr_crop"] == 1
    assert summary["ocr_crop"] == {"pages": 1, "formulas": 1, "rejected": {}}
    scale = 2000 / PDF_WIDTH
    region = engine.detect_calls[0]
    assert region[0] == pytest.approx(450 * scale + 4)
    assert region[1] == pytest.approx(150 * scale - 0.15 * 40 * scale)
    assert region[3] == pytest.approx(190 * scale + 0.15 * 40 * scale)


def test_pdf_text_layer_page_is_not_sent_to_crop_ocr(tmp_path: Path, monkeypatch) -> None:
    engine = FakeEngine([(520, 162, 556, 178, "(2.19)")])
    _install_engine(monkeypatch, engine)
    document = _normalize(
        _document(_raw_block("formula", "display_formula", [150, 150, 450, 190], "a = b")),
        _scanned_pdf(tmp_path / "text.pdf", text="running head"),
    )
    assert "formula_number" not in _formulas(document)[0]["content"]
    assert engine.detect_calls == []
    assert "ocr_crop" not in document["derived"]["formula_numbers"]


def test_blank_page_does_not_load_engine(tmp_path: Path, monkeypatch) -> None:
    def fail():
        raise AssertionError("blank page should not initialize OCR")

    monkeypatch.setattr(formula_number_ocr, "load_default_engine", fail)
    document = _normalize(
        _document(_raw_block("formula", "display_formula", [150, 150, 450, 190], "a = b")),
        _scanned_pdf(tmp_path / "blank.pdf", blank=True),
    )
    assert "formula_number" not in _formulas(document)[0]["content"]
    assert "ocr_crop" not in document["derived"]["formula_numbers"]


def test_only_unmatched_formulas_are_sent_to_ocr(tmp_path: Path, monkeypatch) -> None:
    engine = FakeEngine([(520, 162, 556, 178, "(9)"), (520, 262, 556, 278, "(3)")])
    _install_engine(monkeypatch, engine)
    document = _normalize(
        _document(
            _raw_block("formula", "display_formula", [150, 150, 450, 190], r"a=b \tag{8}"),
            _raw_block("formula", "display_formula", [150, 250, 450, 290], "c=d"),
        ),
        _scanned_pdf(tmp_path / "tagged.pdf"),
    )
    tagged, plain = _formulas(document)
    assert tagged["content"]["formula_number"]["source"] == "latex_tag"
    assert (plain["content"]["formula_number"]["source"], plain["content"]["formula_number"]["label"]) == (
        "ocr_crop",
        "3",
    )
    assert len(engine.detect_calls) == 1
    assert document["derived"]["formula_numbers"]["ocr_crop"]["formulas"] == 1


def test_nearest_text_crowded_by_more_text_is_rejected(tmp_path: Path, monkeypatch) -> None:
    engine = FakeEngine([(470, 162, 486, 178, "(2)"), (490, 162, 580, 178, "where x is")])
    _install_engine(monkeypatch, engine)
    document = _normalize(
        _document(_raw_block("formula", "display_formula", [150, 150, 450, 190], "a=b")),
        _scanned_pdf(tmp_path / "crowded.pdf"),
    )
    assert "formula_number" not in _formulas(document)[0]["content"]
    assert document["derived"]["formula_numbers"]["ocr_crop"]["rejected"] == {"crowded": 1}


@pytest.mark.parametrize(
    ("text", "score", "reason"),
    [("by Eq.", 0.95, "not_a_number"), ("(4)", 0.2, "not_a_number")],
)
def test_non_number_or_low_confidence_is_rejected(
    tmp_path: Path, monkeypatch, text: str, score: float, reason: str
) -> None:
    _install_engine(monkeypatch, FakeEngine([(520, 162, 556, 178, text)], score=score))
    document = _normalize(
        _document(_raw_block("formula", "display_formula", [150, 150, 450, 190], "a=b")),
        _scanned_pdf(tmp_path / "rejected.pdf"),
    )
    assert "formula_number" not in _formulas(document)[0]["content"]
    assert document["derived"]["formula_numbers"]["ocr_crop"]["rejected"] == {reason: 1}


def test_number_inside_another_block_is_rejected(tmp_path: Path, monkeypatch) -> None:
    _install_engine(monkeypatch, FakeEngine([(530, 162, 550, 178, "(5)")]))
    document = _normalize(
        _document(
            _raw_block("formula", "display_formula", [150, 150, 450, 190], "a=b"),
            _raw_block("text", "body", [500, 140, 590, 220], "(5) followed by text"),
        ),
        _scanned_pdf(tmp_path / "covered.pdf"),
    )
    assert "formula_number" not in _formulas(document)[0]["content"]
    assert document["derived"]["formula_numbers"]["ocr_crop"]["rejected"] == {"other_block": 1}


def test_two_formulas_claiming_the_same_crop_are_both_rejected(tmp_path: Path, monkeypatch) -> None:
    _install_engine(monkeypatch, FakeEngine([(520, 176, 556, 192, "(4)")]))
    document = _normalize(
        _document(
            _raw_block("formula", "display_formula", [150, 150, 450, 180], "a=b"),
            _raw_block("formula", "display_formula", [150, 184, 450, 214], "c=d"),
        ),
        _scanned_pdf(tmp_path / "contested.pdf"),
    )
    assert all("formula_number" not in block["content"] for block in _formulas(document))
    assert document["derived"]["formula_numbers"]["ocr_crop"]["rejected"] == {"contested": 2}


def test_left_number_is_used_when_right_side_is_empty(tmp_path: Path, monkeypatch) -> None:
    _install_engine(monkeypatch, FakeEngine([(60, 162, 96, 178, "(A.1)")]))
    document = _normalize(
        _document(_raw_block("formula", "display_formula", [150, 150, 450, 190], "a=b")),
        _scanned_pdf(tmp_path / "left.pdf"),
    )
    record = _formulas(document)[0]["content"]["formula_number"]
    assert (record["text"], record["label"], record["source"]) == ("(A.1)", "A.1", "ocr_crop")


def test_left_list_marker_is_not_used_if_right_side_has_text(tmp_path: Path, monkeypatch) -> None:
    engine = FakeEngine([(60, 162, 80, 178, "(1)"), (500, 162, 580, 178, "c = d")])
    _install_engine(monkeypatch, engine)
    document = _normalize(
        _document(_raw_block("formula", "display_formula", [150, 150, 450, 190], "a=b")),
        _scanned_pdf(tmp_path / "list-marker.pdf"),
    )
    assert "formula_number" not in _formulas(document)[0]["content"]
    assert len(engine.detect_calls) == 1


@pytest.mark.parametrize("failure_type", [ImportError, OSError])
def test_missing_or_unloadable_rapidocr_is_gracefully_skipped(
    tmp_path: Path, monkeypatch, failure_type: type[Exception]
) -> None:
    monkeypatch.setattr(formula_number_ocr, "_ENGINE_CACHE", {})
    monkeypatch.delenv(formula_number_ocr.ENV_SWITCH, raising=False)
    original_import = builtins.__import__

    def fail_rapidocr(name, *args, **kwargs):
        if name == "rapidocr":
            raise failure_type("optional OCR package unavailable")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fail_rapidocr)
    document = _document(
        _raw_block("formula", "display_formula", [150, 150, 450, 190], r"a=b \tag{7}"),
        _raw_block("formula", "display_formula", [150, 250, 450, 290], "c=d"),
        _raw_block("formula", "display_formula", [150, 300, 450, 340], r"e=f \tag{8}"),
        _raw_block("text", "formula_number", [470, 154, 500, 186], "(6)"),
    )
    normalized = _normalize(document, _scanned_pdf(tmp_path / "unavailable.pdf"))

    formulas = _formulas(normalized)
    assert formulas[0]["content"]["formula_number"]["source"] == "layout_block"
    assert formulas[1]["content"].get("formula_number") is None
    assert (formulas[2]["content"]["formula_number"]["source"], formulas[2]["content"]["formula_number"]["label"]) == (
        "latex_tag",
        "8",
    )
    stats = normalized["derived"]["formula_numbers"]["ocr_crop"]
    assert stats == {
        "pages": 1,
        "formulas": 1,
        "rejected": {},
        "skipped": "ocr_engine_unavailable",
    }
    assert normalized["derived"]["formula_numbers"]["numbered"]["ocr_crop"] == 0
    assert formulas[0]["content"]["formula_number"]["label"] == "6"
    validate_document_payload(normalized)


def test_environment_switch_disables_crop_ocr(tmp_path: Path, monkeypatch) -> None:
    engine = FakeEngine([(520, 162, 556, 178, "(2)")])
    _install_engine(monkeypatch, engine)
    monkeypatch.setenv(formula_number_ocr.ENV_SWITCH, "0")
    document = _normalize(
        _document(_raw_block("formula", "display_formula", [150, 150, 450, 190], "a=b")),
        _scanned_pdf(tmp_path / "disabled.pdf"),
    )
    assert "formula_number" not in _formulas(document)[0]["content"]
    assert document["derived"]["formula_numbers"]["ocr_crop"]["skipped"] == "disabled"
    assert engine.detect_calls == []


def test_separator_is_repaired_from_adjacent_formula_numbers(tmp_path: Path, monkeypatch) -> None:
    engine = FakeEngine(
        [
            (520, 162, 556, 178, "(5.6)"),
            (520, 262, 556, 278, "(5 7)"),
            (520, 362, 556, 378, "(5.8)"),
        ]
    )
    _install_engine(monkeypatch, engine)
    document = _normalize(
        _document(
            _raw_block("formula", "display_formula", [150, 150, 450, 190], "a=b"),
            _raw_block("formula", "display_formula", [150, 250, 450, 290], "c=d"),
            _raw_block("formula", "display_formula", [150, 350, 450, 390], "e=f"),
        ),
        _scanned_pdf(tmp_path / "repair.pdf"),
    )
    middle = _formulas(document)[1]["content"]["formula_number"]
    assert middle == {
        "text": "(5.7)",
        "label": "5.7",
        "source": "ocr_crop",
        "in_latex": False,
        "repaired": True,
        "repaired_from": "(5 7)",
    }
    assert document["derived"]["formula_numbers"]["repaired"] == 1
    assert document["derived"]["formula_numbers"]["numbered"]["ocr_crop"] == 3
    validate_document_payload(document)


def test_ocr_number_parsing() -> None:
    assert parse_ocr_number("(1.2)") == ("(1.2)", "1.2")
    assert parse_ocr_number("(1.3a)") == ("(1.3a)", "1.3a")
    assert parse_ocr_number("(A.1)") == ("(A.1)", "A.1")
    assert parse_ocr_number("(5-37)") == ("(5-37)", "5-37")
    assert parse_ocr_number("（3.4）") == ("（3.4）", "3.4")
    assert parse_ocr_number("(5·7)") == ("(5.7)", "5.7")
    assert parse_ocr_number("( 5. 7 )") == ("(5.7)", "5.7")
    assert parse_ocr_number("(57)") == ("(57)", "57")
    assert parse_ocr_number("(5 20)") == ("(5 20)", "5 20")
    assert parse_ocr_number("(5,20)") == ("(5 20)", "5 20")
    for text in ("5.7", "[4]", "(a)", "(i)", "(x+y)", "(5.7", "by Eq. (5.7)", "(5.7) where", ""):
        assert parse_ocr_number(text) is None


def _numbered(*items: tuple[str, str]) -> dict:
    blocks = []
    source_counts: dict[str, int] = {}
    for index, (label, source) in enumerate(items):
        source_counts[source] = source_counts.get(source, 0) + 1
        blocks.append(
            {
                "block_id": f"p001-b{index:04d}",
                "reading_order": index,
                "content": {
                    "kind": "formula",
                    "text": "x",
                    "formula_number": {
                        "text": f"({label})",
                        "label": label,
                        "source": source,
                        "in_latex": False,
                    },
                },
            }
        )
    return {
        "pages": [{"blocks": blocks}],
        "derived": {"formula_numbers": {"numbered": source_counts, "repaired": 0}},
    }


def _labels(document: dict) -> list[str | None]:
    return [
        (block["content"].get("formula_number") or {}).get("label")
        for block in document["pages"][0]["blocks"]
    ]


def test_repair_restores_a_run_of_missing_separators() -> None:
    document = _numbered(
        ("5.6", "ocr_crop"),
        ("57", "ocr_crop"),
        ("5 8", "ocr_crop"),
        ("59", "ocr_crop"),
        ("510", "ocr_crop"),
        ("5.11", "ocr_crop"),
    )
    assert repair_formula_number_separators(document) == (4, 0)
    assert _labels(document) == ["5.6", "5.7", "5.8", "5.9", "5.10", "5.11"]
    assert document["pages"][0]["blocks"][4]["content"]["formula_number"]["repaired_from"] == "(510)"


def test_unrepairable_suspicious_ocr_numbers_are_dropped_and_counted() -> None:
    document = _numbered(("5.6", "ocr_crop"), ("58", "ocr_crop"), ("5.9", "ocr_crop"))
    assert repair_formula_number_separators(document) == (0, 1)
    assert _labels(document) == ["5.6", None, "5.9"]
    summary = document["derived"]["formula_numbers"]
    assert summary["numbered"]["ocr_crop"] == 2
    assert summary["ocr_crop"]["rejected"]["unrepaired"] == 1

    layout_document = _numbered(("5.6", "layout_block"), ("58", "layout_block"), ("5.9", "layout_block"))
    assert repair_formula_number_separators(layout_document) == (0, 0)
    assert _labels(layout_document) == ["5.6", "58", "5.9"]


def test_unanchored_spaced_ocr_number_is_dropped() -> None:
    document = _numbered(("5 20", "ocr_crop"))
    assert repair_formula_number_separators(document) == (0, 1)
    assert _labels(document) == [None]


def test_text_layer_numbers_are_never_rewritten() -> None:
    document = _numbered(("5.6", "pdf_text_layer"), ("57", "pdf_text_layer"), ("5.8", "pdf_text_layer"))
    assert repair_formula_number_separators(document) == (0, 0)
    assert _labels(document) == ["5.6", "57", "5.8"]


def test_rapidocr_loader_uses_explicit_hashed_model_paths(tmp_path: Path, monkeypatch) -> None:
    model_dir = tmp_path / "models"
    model_dir.mkdir()
    model_map = {}
    for key, (name, _old_hash) in formula_number_ocr.RAPIDOCR_MODELS.items():
        path = model_dir / name
        path.write_bytes(f"synthetic-{key}".encode())
        model_map[key] = (name, hashlib.sha256(path.read_bytes()).hexdigest())
    monkeypatch.setattr(formula_number_ocr, "RAPIDOCR_MODELS", model_map)
    rapidocr_module = ModuleType("rapidocr")
    rapidocr_module.__file__ = str(tmp_path / "rapidocr" / "__init__.py")
    (tmp_path / "rapidocr").mkdir()
    (tmp_path / "rapidocr" / "models").mkdir()
    for _key, (name, _hash) in model_map.items():
        (tmp_path / "rapidocr" / "models" / name).write_bytes((model_dir / name).read_bytes())
    captured = {}

    class FakeRapidOCR:
        def __init__(self, *, params):
            captured["params"] = params

        def __call__(self, _image, **_kwargs):
            return SimpleNamespace(boxes=[], txts=[], scores=[])

    rapidocr_module.__file__ = str(tmp_path / "rapidocr" / "__init__.py")
    rapidocr_module.RapidOCR = FakeRapidOCR
    monkeypatch.setitem(sys.modules, "rapidocr", rapidocr_module)
    monkeypatch.setattr(formula_number_ocr, "_ENGINE_CACHE", {})
    engine = formula_number_ocr.load_default_engine()
    assert isinstance(engine, formula_number_ocr.RapidOcrEngine)
    params = captured["params"]
    assert params["Det.model_path"].endswith("PP-OCRv6_det_small.onnx")
    assert params["Rec.model_path"].endswith("PP-OCRv6_rec_small.onnx")
    assert params["Det.limit_side_len"] == 960
