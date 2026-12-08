import json
import subprocess
import sys
from pathlib import Path

REPO_SCRIPTS_ROOT = Path(__file__).resolve().parents[3]
REPO_ROOT = REPO_SCRIPTS_ROOT.parent
sys.path.insert(0, str(REPO_SCRIPTS_ROOT))

from services.document_schema import adapt_path_to_document_v1_with_report
from services.document_schema.provider_adapters.paddle import looks_like_paddle_layout
from services.document_schema.provider_adapters.paddle.column_signals import (
    analyze_page_column_signals,
)
from services.document_schema.provider_adapters.paddle.content_extract import build_lines
from services.document_schema.provider_adapters.paddle.page_reader import build_page_spec
from services.document_schema.provider_adapters.paddle.adapter import build_paddle_document
from services.document_schema.provider_adapters.paddle.relations import classify_page_blocks
from services.translation.core.ocr.json_extractor import extract_text_items
from foundation.shared.job_dirs import ensure_job_dirs
from foundation.shared.job_dirs import resolve_job_dirs

PADDLE_FIXTURE_JSON = REPO_ROOT / "rust_api" / "src" / "ocr_provider" / "paddle" / "json_full.json"
PADDLE_SCI_FIXTURE_JSON = REPO_ROOT / "rust_api" / "src" / "ocr_provider" / "paddle" / "json_sci.json"
PADDLE_FIXTURE_PDF = REPO_ROOT / "rust_api" / "src" / "ocr_provider" / "paddle" / "paddle_ocr_json_split.pdf"
NORMALIZE_ENTRYPOINT = REPO_SCRIPTS_ROOT / "entrypoints" / "run_normalize_ocr.py"

def test_paddle_column_signals_ignore_header_footer_false_positives() -> None:
    signals = analyze_page_column_signals(
        parsing_res_list=[
            {
                "block_label": "header",
                "block_content": "Left header text",
                "block_bbox": [100, 60, 360, 100],
            },
            {
                "block_label": "header_image",
                "block_content": "",
                "block_bbox": [760, 60, 1040, 120],
            },
            {
                "block_label": "footer_image",
                "block_content": "",
                "block_bbox": [120, 1400, 320, 1460],
            },
            {
                "block_label": "footer",
                "block_content": "Right footer text",
                "block_bbox": [360, 1400, 1040, 1460],
            },
        ],
        page_width=1200,
    )

    assert signals["suspected_count"] == 0
    assert signals["suspected_orders"] == []

def test_paddle_column_signals_detect_sparse_double_column_empty_slot() -> None:
    signals = analyze_page_column_signals(
        parsing_res_list=[
            {
                "block_label": "figure_title",
                "block_content": "Figure 2 sample caption",
                "block_bbox": [120, 1282, 1019, 1323],
            },
            {
                "block_label": "text",
                "block_content": "This result is in accordance with the fact that however the donor sentence remains unfinished",
                "block_bbox": [107, 1373, 585, 1472],
            },
            {
                "block_label": "text",
                "block_content": "",
                "block_bbox": [602, 1373, 1083, 1473],
            },
        ],
        page_width=1191,
    )

    assert signals["column_layout_mode"] == "double"
    assert signals["suspected_orders"] == [1, 2]

def test_paddle_page_spec_marks_text_title_and_vision_footnote_translation_candidates() -> None:
    page_payload = {
        "prunedResult": {
            "width": 1200,
            "height": 1600,
            "parsing_res_list": [
                {
                    "block_label": "text",
                    "block_content": "Body paragraph text.",
                    "block_bbox": [100, 100, 420, 160],
                },
                {
                    "block_label": "abstract",
                    "block_content": "Abstract paragraph text.",
                    "block_bbox": [100, 180, 420, 240],
                },
                {
                    "block_label": "paragraph_title",
                    "block_content": "Introduction",
                    "block_bbox": [100, 260, 420, 300],
                },
                {
                    "block_label": "vision_footnote",
                    "block_content": "Note: Values are averaged over three runs.",
                    "block_bbox": [100, 320, 420, 360],
                },
                {
                    "block_label": "footnote",
                    "block_content": "Ordinary provider footnote.",
                    "block_bbox": [100, 380, 420, 420],
                },
                {
                    "block_label": "footer",
                    "block_content": "Page footer",
                    "block_bbox": [100, 1480, 420, 1520],
                },
            ],
            "layout_det_res": {"boxes": []},
        },
        "markdown": {"text": "", "images": {}},
        "outputImages": {},
        "inputImage": "",
    }
    page_spec = build_page_spec(
        page_payload=page_payload,
        page_index=0,
        page_meta={"width": 1200, "height": 1600},
        preprocessed_image="",
    )

    text_block, abstract_block, heading_block, vision_footnote_block, footnote_block, footer_block = page_spec["blocks"]
    assert text_block["policy"] == {"translate": True, "translate_reason": "provider_body_whitelist:body"}
    assert text_block["structure_role"] == "body"
    assert text_block["semantic_role"] == "body"
    assert abstract_block["policy"] == {"translate": True, "translate_reason": "provider_body_whitelist:abstract"}
    assert abstract_block["structure_role"] == "body"
    assert abstract_block["semantic_role"] == "abstract"
    assert heading_block["policy"] == {"translate": True, "translate_reason": "provider_heading_candidate"}
    assert heading_block["structure_role"] == "heading"
    assert vision_footnote_block["policy"] == {
        "translate": True,
        "translate_reason": "provider_footnote_whitelist:vision_footnote",
    }
    assert vision_footnote_block["structure_role"] == "footnote"
    assert footnote_block["policy"] == {"translate": False, "translate_reason": "provider_non_body:footnote"}
    assert footnote_block["structure_role"] == "footnote"
    assert footer_block["policy"]["translate"] is False

    document = build_paddle_document(
        {
            "layoutParsingResults": [page_payload],
            "dataInfo": {"pages": [{"width": 1200, "height": 1600}]},
            "preprocessedImages": [""],
        },
        document_id="body-policy-doc",
        source_json_path=PADDLE_FIXTURE_JSON,
        provider_version="PaddleOCR-VL",
    )
    items = extract_text_items(document, 0)

    assert [item.text for item in items] == [
        "Body paragraph text.",
        "Abstract paragraph text.",
        "Introduction",
        "Note: Values are averaged over three runs.",
    ]

def test_paddle_content_label_becomes_translatable_toc() -> None:
    page_payload = {
        "prunedResult": {
            "width": 1200,
            "height": 1600,
            "parsing_res_list": [
                {
                    "block_label": "content",
                    "block_content": (
                        "1 Introduction ..... 1\n"
                        "2 Foundations of Density Functional Theory ..... 11\n"
                        "2.1 Hohenberg-Kohn Theorem ..... 11"
                    ),
                    "block_bbox": [100, 200, 780, 290],
                },
            ],
            "layout_det_res": {"boxes": []},
        },
        "markdown": {"text": "", "images": {}},
        "outputImages": {},
        "inputImage": "",
    }

    document = build_paddle_document(
        {
            "layoutParsingResults": [page_payload],
            "dataInfo": {"pages": [{"width": 1200, "height": 1600}]},
            "preprocessedImages": [""],
        },
        document_id="toc-doc",
        source_json_path=PADDLE_FIXTURE_JSON,
        provider_version="PaddleOCR-VL",
    )
    block = document["pages"][0]["blocks"][0]

    assert block["layout_role"] == "toc"
    assert block["semantic_role"] == "table_of_contents"
    assert block["structure_role"] == "table_of_contents"
    assert block["policy"] == {"translate": True, "translate_reason": "provider_toc_whitelist:content"}
    assert block["content"]["text_flow"] == "preserve_lines"
    assert block["content"]["toc_entries"][1]["number"] == "2"
    assert block["content"]["toc_entries"][1]["title"] == "Foundations of Density Functional Theory"
    assert block["content"]["toc_entries"][1]["page_label"] == "11"

    items = extract_text_items(document, 0)

    assert len(items) == 1
    assert items[0].structure_role == "table_of_contents"
    assert items[0].toc_entries

def test_paddle_body_numbered_line_block_preserves_text_flow() -> None:
    page_payload = {
        "prunedResult": {
            "width": 1200,
            "height": 1600,
            "parsing_res_list": [
                {
                    "block_label": "text",
                    "block_content": (
                        "1. University of California, Berkeley\n"
                        "2. Independent Contributor\n"
                        "3. Stanford University\n"
                        "4. University of Michigan"
                    ),
                    "block_bbox": [100, 200, 360, 260],
                },
            ],
            "layout_det_res": {"boxes": []},
        },
        "markdown": {"text": "", "images": {}},
        "outputImages": {},
        "inputImage": "",
    }

    document = build_paddle_document(
        {
            "layoutParsingResults": [page_payload],
            "dataInfo": {"pages": [{"width": 1200, "height": 1600}]},
            "preprocessedImages": [""],
        },
        document_id="numbered-lines-doc",
        source_json_path=PADDLE_FIXTURE_JSON,
        provider_version="PaddleOCR-VL",
    )
    block = document["pages"][0]["blocks"][0]

    assert block["semantic_role"] == "body"
    assert block["content"]["line_texts"] == [
        "1. University of California, Berkeley",
        "2. Independent Contributor",
        "3. Stanford University",
        "4. University of Michigan",
    ]
    assert block["content"]["text_flow"] == "preserve_lines"
