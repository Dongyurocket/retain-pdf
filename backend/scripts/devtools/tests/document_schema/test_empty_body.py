import fitz
import pytest

from services.document_schema.empty_text import inspect_empty_body


@pytest.mark.parametrize("case", ["merged", "independent", "ambiguous", "math", "columns", "unordered", "scan", "rollback"])
def test_empty_body_replay(case):
    prefix = "Earlier discussion."
    suffix = "The following sentence belongs entirely on the second page of this paper."
    original = prefix + suffix
    if case == "independent":
        original = prefix
    if case == "ambiguous":
        original += suffix
    if case == "math":
        original = prefix + "$x$" + suffix
    first = {"sub_type": "body", "text": original, "bbox": [0, 0, 580, 95]}
    second = {"sub_type": "body", "text": "", "bbox": [0, 0, 580, 95]}
    if case == "columns":
        second["bbox"][2] = 220
    if case == "rollback":
        second["segments"] = [{"type": "formula", "text": "x"}]
    document = {"pages": [{"blocks": [first]}, {"blocks": [second]}]}
    with fitz.open() as pdf:
        pdf.new_page().insert_text((20, 50), prefix)
        page = pdf.new_page()
        if case != "scan":
            page.insert_text((20, 50), suffix if case != "unordered" else suffix[::-1])
        records = inspect_empty_body(document, pdf)
        assert records
        if case == "merged":
            assert records[0]["status"] == "paired_review_required"
        if case == "independent":
            assert second["content"]["text"] == second["text"] == suffix
        else:
            assert not second["text"]
        assert first["text"] == original
        before = repr(document)
        inspect_empty_body(document, pdf)
        assert repr(document) == before
