from __future__ import annotations

import sys
from pathlib import Path

import fitz


REPO_SCRIPTS_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_SCRIPTS_ROOT))


from services.rendering.source.background.detect import page_has_large_background_image
from services.rendering.source.background.detect import page_has_tiled_background_images
from services.rendering.source.background.detect import pick_primary_background_image


def test_tiled_background_images_are_detected(tmp_path) -> None:
    image_path = tmp_path / "band.png"
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 20, 20), False)
    pix.clear_with(230)
    pix.save(image_path)

    doc = fitz.open()
    page = doc.new_page(width=200, height=300)
    for top in range(0, 300, 25):
        page.insert_image(fitz.Rect(0, top, 200, min(top + 25, 300)), filename=image_path)

    assert page_has_tiled_background_images(page)
    assert page_has_large_background_image(page)


def test_sparse_images_are_not_treated_as_tiled_background(tmp_path) -> None:
    image_path = tmp_path / "figure.png"
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 20, 20), False)
    pix.clear_with(230)
    pix.save(image_path)

    doc = fitz.open()
    page = doc.new_page(width=200, height=300)
    page.insert_image(fitz.Rect(20, 20, 120, 100), filename=image_path)
    page.insert_image(fitz.Rect(80, 160, 180, 240), filename=image_path)

    assert not page_has_tiled_background_images(page)
    assert not page_has_large_background_image(page)


def test_primary_background_image_falls_back_to_image_rects_when_info_xref_is_zero() -> None:
    xref_queries: list[bool] = []

    class FakePage:
        rect = fitz.Rect(0, 0, 200, 300)

        def get_image_info(self, *, hashes: bool = False, xrefs: bool = False) -> list[dict]:
            assert hashes is False
            xref_queries.append(xrefs)
            return [
                {"xref": 0, "bbox": (0, 0, 200, 300)},
                {"xref": 0, "bbox": (10, 10, 40, 40)},
            ]

        def get_images(self, full: bool = False) -> list[tuple]:
            assert full is True
            return [
                (42, 0, 200, 300, 8, "DeviceRGB", "", "Im0", "DCTDecode", 0),
                (43, 0, 30, 30, 8, "DeviceRGB", "", "Im1", "DCTDecode", 0),
            ]

        def get_image_rects(self, xref: int) -> list[fitz.Rect]:
            return {
                42: [fitz.Rect(0, 0, 200, 300)],
                43: [fitz.Rect(10, 10, 40, 40)],
            }[xref]

    page = FakePage()

    assert page_has_large_background_image(page) is True
    assert xref_queries == [False, True]
    xref_queries.clear()
    assert pick_primary_background_image(page) == (42, fitz.Rect(0, 0, 200, 300))
    assert xref_queries == [False, True]


def test_small_image_does_not_trigger_xref_or_full_image_lookups() -> None:
    class FakePage:
        rect = fitz.Rect(0, 0, 200, 300)

        def get_image_info(self, *, hashes: bool = False, xrefs: bool = False) -> list[dict]:
            assert hashes is False
            assert xrefs is False
            return [{"bbox": (20, 20, 60, 60)}]

        def get_images(self, full: bool = False) -> list[tuple]:
            raise AssertionError("small images do not need xref lookups")

    assert pick_primary_background_image(FakePage()) is None


def test_single_full_page_image_uses_bbox_without_xref_decoding_or_pixmap(tmp_path, monkeypatch) -> None:
    image_path = tmp_path / "scan.png"
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 40, 60), False)
    pix.clear_with(200)
    pix.save(image_path)
    doc = fitz.open()
    page = doc.new_page(width=200, height=300)
    page.insert_image(fitz.Rect(0, 0, 200, 300), filename=image_path)

    xref_queries: list[bool] = []
    image_list_queries: list[bool] = []
    original_get_image_info = fitz.Page.get_image_info
    original_get_images = fitz.Page.get_images

    def record_image_info(self, *, hashes: bool = False, xrefs: bool = False):
        xref_queries.append(xrefs)
        return original_get_image_info(self, hashes=hashes, xrefs=xrefs)

    def record_get_images(self, full: bool = False):
        image_list_queries.append(full)
        return original_get_images(self, full=full)

    def reject_pixmap(*_args, **_kwargs):
        raise AssertionError("background analysis must not raster-decode the page")

    monkeypatch.setattr(fitz.Page, "get_image_info", record_image_info)
    monkeypatch.setattr(fitz.Page, "get_images", record_get_images)
    monkeypatch.setattr(fitz.Page, "get_pixmap", reject_pixmap)

    try:
        xref, rect = pick_primary_background_image(page)
        assert xref > 0
        assert rect == fitz.Rect(0, 0, 200, 300)
        assert xref_queries == [False]
        assert image_list_queries == [True]
    finally:
        doc.close()
