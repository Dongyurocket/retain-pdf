import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import fitz

from services.rendering.document.link_relocation import relocate_translated_links

REPO_ROOT = Path(__file__).resolve().parents[5]
CJK_FONT = REPO_ROOT / "backend" / "fonts" / "SourceHanSerifSC-Regular.otf"


def _source_pdf(path: Path, *, missing_anchor: bool = False) -> None:
    with fitz.open() as document:
        page = document.new_page(width=420, height=300)
        page.insert_text((30, 52), "Figure 1", fontsize=12)
        page.insert_text((30, 76), "[1]", fontsize=12)
        page.insert_text((30, 100), "[2]" if not missing_anchor else "[3]", fontsize=12)
        document.new_page(width=420, height=300).insert_text((30, 60), "Destination", fontsize=12)
        page = document[0]
        page.insert_link(
            {
                "kind": fitz.LINK_URI,
                "from": page.search_for("Figure 1")[0],
                "uri": "https://example.org/figure/1",
            }
        )
        page.insert_link(
            {
                "kind": fitz.LINK_URI,
                "from": page.search_for("[1]")[0],
                "uri": "https://example.org/doi/1",
            }
        )
        page.insert_link(
            {
                "kind": fitz.LINK_GOTO,
                "from": page.search_for("[2]" if not missing_anchor else "[3]")[0],
                "page": 1,
                "to": fitz.Point(30, 60),
            }
        )
        document.save(path)


def _target_with_translated_text(source: Path, target: Path, *, unmatched: bool = False) -> None:
    with fitz.open(source) as document:
        page = document[0]
        page.add_redact_annot(fitz.Rect(20, 30, 100, 110), fill=False)
        page.apply_redactions()
        page = document[0]
        page.insert_text(
            (30, 180),
            "图 9 [8] [9]" if unmatched else "图 1 [1] [2]",
            fontsize=12,
            fontfile=str(CJK_FONT),
            fontname="SourceHan",
        )
        document.save(target)


def _translated_item() -> dict:
    return {
        "item_id": "p001-b001",
        "bbox": [20, 30, 220, 190],
        "source_text": "Figure 1 [1] [2]",
        "translated_text": "图 1 [1] [2]",
        "should_translate": True,
    }


def test_uri_and_internal_links_move_to_translated_anchors_with_cached_page_reads(
    tmp_path: Path,
    monkeypatch,
) -> None:
    import services.rendering.document.link_relocation as relocation

    source = tmp_path / "source.pdf"
    target = tmp_path / "translated.pdf"
    _source_pdf(source)
    _target_with_translated_text(source, target)

    read_pages = []
    original_characters = relocation._characters

    def counted_characters(page, regions):
        read_pages.append(page.number)
        return original_characters(page, regions)

    monkeypatch.setattr(relocation, "_characters", counted_characters)
    result = relocate_translated_links(target, source, {0: [_translated_item()]})

    assert result["moved"] == 3
    assert result["unchanged"] == 0
    assert result["unresolved"] == []
    # Source and output page text each get one rawdict scan despite three links.
    assert read_pages == [0, 0]

    with fitz.open(target) as document:
        links = document[0].get_links()
        assert len(links) == 3
        uri_links = {link["uri"]: link for link in links if link["kind"] == fitz.LINK_URI}
        figure = uri_links["https://example.org/figure/1"]
        doi = uri_links["https://example.org/doi/1"]
        assert "图" in document[0].get_textbox(figure["from"])
        assert "[1]" in document[0].get_textbox(doi["from"])
        internal = next(link for link in links if link["kind"] == fitz.LINK_GOTO)
        assert internal["page"] == 1
        assert "[2]" in document[0].get_textbox(internal["from"])


def test_unmatched_link_keeps_its_original_rectangle_and_destination(tmp_path: Path) -> None:
    source = tmp_path / "source.pdf"
    target = tmp_path / "translated.pdf"
    _source_pdf(source)
    _target_with_translated_text(source, target, unmatched=True)
    with fitz.open(source) as document:
        original_rect = fitz.Rect(document[0].get_links()[0]["from"])

    item = _translated_item()
    item["translated_text"] = "图 9 [8] [9]"
    result = relocate_translated_links(target, source, {0: [item]})

    assert result["moved"] == 0
    assert result["unchanged"] == 3
    assert len(result["unresolved"]) == 3
    with fitz.open(target) as document:
        links = document[0].get_links()
        assert len(links) == 3
        assert links[0]["uri"] == "https://example.org/figure/1"
        assert fitz.Rect(links[0]["from"]) == original_rect


def test_jfm_ligatures_and_named_destination_must_agree():
    import re
    from services.rendering.document.link_relocation import _anchor_pattern

    for anchor in ("ﬁgure 1", "ﬁgures 1", "1"):
        pattern = _anchor_pattern(anchor, "f1")
        assert len(list(re.finditer(pattern, "图10 表1 图1 和图1"))) == 2
        assert not re.search(_anchor_pattern(anchor, "f10"), "图1 图10")
    for anchor in ("Table 1", "(1)", "[1]"):
        assert not re.search(_anchor_pattern(anchor, "f1"), "图1 表1 (1) [1]")
