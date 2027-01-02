from __future__ import annotations

import json
import re
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import fitz
import pytest
import requests

from devtools.inspect_translation_repair_candidates import _load_payload_paths
from devtools.inspect_translation_repair_candidates import inspect_repair_candidates
from foundation.config.external_tools import resolve_typst_bin
from foundation.shared.job_dirs import ensure_job_dirs
from foundation.shared.job_dirs import resolve_job_dirs
from runtime.pipeline.render_stage import run_render_stage
from runtime.pipeline.translation_loader import load_translated_pages
from services.document_schema import adapt_path_to_document_v1_with_report
from services.document_schema import normalize_pipeline
from services.document_schema.validator import validate_document_payload
from services.ocr_provider import paddle_chunk_splitter as splitter
from services.rendering.layout.model.models import RenderPageSpec
from services.rendering.output.typst.compiler import compile_typst_render_pages_pdf
from services.rendering.output.typst.emitter import build_typst_source_from_page_specs
from services.rendering.output.typst.source_builder import build_typst_book_overlay_source
from services.rendering.tools.side_by_side_pdf import build_side_by_side_pdf
from services.rendering.workflow import render_only
from services.rendering.workflow.direct_overlay import render_translated_pages_map
from services.translation.core.payload.manifest import load_translation_manifest_file
from services.translation.core.payload.manifest import write_translation_manifest
from services.translation.entrypoints import translate_only_pipeline
from services.translation.llm.providers.deepseek import client as deepseek_client
from services.translation.llm.shared import cache as translation_cache

BOUNDARY_PAGES = (1, 9, 10, 11, 20, 21, 99, 100, 101, 998, 999, 1000, 1001, 1050, 1168, 1169)
SUBSET_BOUNDARY_PAGES = (501, 502, 750, 998, 999, 1000)
_MOCK_LLM_BASE_URL = "https://mock-llm.local/v1"
_BATCH_ITEM_RE = re.compile(r"原文\s+(p(\d+)-b\d+):")
_SOURCE_MARKER_RE = re.compile(r"SOURCE_PAGE_(\d{4})")


def _typst_binary_path() -> Path | None:
    resolved = resolve_typst_bin()
    if resolved and Path(resolved).is_file():
        return Path(resolved)
    discovered = shutil.which("typst")
    return Path(discovered) if discovered else None


def _build_mock_llm_reply(messages: list[dict[str, str]]) -> str:
    user_text = messages[-1]["content"] if messages else ""
    system_text = messages[0]["content"] if messages else ""
    batch_matches = _BATCH_ITEM_RE.findall(user_text)
    if batch_matches:
        blocks = []
        for item_id, page_str in batch_matches:
            page_num = int(page_str)
            blocks.append(
                f"<<<ITEM item_id={item_id}>>>\n"
                f"第{page_num:04d}页译文 TRANSLATED_PAGE_{page_num:04d}\n"
                "<<<END>>>"
            )
        return "\n".join(blocks)
    marker_match = _SOURCE_MARKER_RE.search(user_text)
    page_num = int(marker_match.group(1)) if marker_match else 1
    translated = f"第{page_num:04d}页译文 TRANSLATED_PAGE_{page_num:04d}"
    if "json" in system_text.lower() and "decision" in system_text.lower():
        return json.dumps({"decision": "translate", "translated_text": translated}, ensure_ascii=False)
    return translated


class _MockHttpResponse:
    status_code = 200
    headers = {"content-type": "application/json"}

    def __init__(self, content: str) -> None:
        self._content = content
        self.text = json.dumps(
            {
                "choices": [{"message": {"content": content}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 12, "total_tokens": 24},
            },
            ensure_ascii=False,
        )

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return json.loads(self.text)

    def iter_lines(self, decode_unicode: bool = False):
        chunk = json.dumps(
            {
                "choices": [{"delta": {"content": self._content}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 12, "total_tokens": 24},
            },
            ensure_ascii=False,
        )
        for line in (f"data: {chunk}", "data: [DONE]"):
            yield line if decode_unicode else line.encode("utf-8")

    def iter_content(self, chunk_size: int = 8192):
        del chunk_size
        chunk = json.dumps(
            {
                "choices": [{"delta": {"content": self._content}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 12, "total_tokens": 24},
            },
            ensure_ascii=False,
        )
        yield f"data: {chunk}\n\ndata: [DONE]\n\n".encode("utf-8")

    def close(self) -> None:
        return None


class _OfflineMockLlmSession:
    def __init__(self) -> None:
        self.calls = 0

    def post(self, url: str, headers=None, json=None, timeout=None, stream: bool = False, **_kwargs):
        del headers, timeout, stream
        assert str(url).startswith(_MOCK_LLM_BASE_URL), f"Unexpected real network URL in offline test: {url}"
        self.calls += 1
        return _MockHttpResponse(_build_mock_llm_reply(json["messages"]))


@dataclass(frozen=True)
class _Downstream1169Run:
    job_root: Path
    source_pdf: Path
    split_manifest: dict
    raw_json_path: Path
    normalized_json_path: Path
    normalization_report_path: Path
    translated_dir: Path
    translation_manifest_path: Path
    translation_summary_path: Path
    llm_calls: int
    split_seconds: float
    normalize_seconds: float
    translate_seconds: float


def _run_translate_stage_offline(
    *,
    job_root: Path,
    source_json: Path,
    source_pdf: Path,
    unit_cache_dir: Path,
    start_page: int,
    end_page: int,
    workers: int = 4,
) -> tuple[int, float]:
    spec_path = job_root / f"translate_{start_page}_{end_page}.spec.json"
    spec_path.write_text(
        json.dumps(
            {
                "schema_version": "translate.stage.v1",
                "stage": "translate",
                "job": {"job_id": job_root.name, "job_root": str(job_root), "workflow": "translate"},
                "inputs": {"source_json": str(source_json), "source_pdf": str(source_pdf)},
                "params": {
                    "start_page": start_page,
                    "end_page": end_page,
                    "batch_size": 1,
                    "workers": workers,
                    "mode": "fast",
                    "math_mode": "direct_typst",
                    "model": "mock-offline-model",
                    "base_url": _MOCK_LLM_BASE_URL,
                    "context_mode": "off",
                    "glossary_mode": "off",
                    "memory_mode": "off",
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    mock_session = _OfflineMockLlmSession()

    def _reject_real_http(self, method, url, *_args, **_kwargs):
        raise AssertionError(f"Real network call blocked in offline test: {method} {url}")

    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("PDF_TRANSLATOR_DEEPSEEK_STREAM", "0")
        mp.setattr(requests.Session, "request", _reject_real_http)
        mp.setattr(deepseek_client, "get_session", lambda: mock_session)
        mp.setattr(deepseek_client, "_prewarm_dns", lambda *_a, **_kw: None)
        mp.setattr(translation_cache.paths, "TRANSLATION_UNIT_CACHE_DIR", unit_cache_dir)
        mp.setattr(translation_cache, "_ENSURED_SHARD_DIRS", set())
        mp.setattr(translate_only_pipeline, "parse_args", lambda: SimpleNamespace(spec=str(spec_path)))
        mp.setattr(translate_only_pipeline, "enable_job_log_capture", lambda *_a, **_kw: None)
        mp.setattr(
            translate_only_pipeline,
            "run_post_translation_render_prewarm",
            lambda **_kw: {"ready": False, "reason": "skipped_in_test"},
        )
        started = time.perf_counter()
        translate_only_pipeline.main()
        elapsed = time.perf_counter() - started
    return mock_session.calls, elapsed


@pytest.fixture(scope="module")
def downstream_1169_run(
    long_document_1169_pdf: Path,
    tmp_path_factory: pytest.TempPathFactory,
) -> _Downstream1169Run:
    """Execute real Split -> Merged Paddle -> normalize_pipeline -> translate_only_pipeline once for 1169 pages."""
    workspace = tmp_path_factory.mktemp("downstream_1169")
    job_root = workspace / "job-1169-e2e"
    dirs = resolve_job_dirs(job_root)
    ensure_job_dirs(dirs)

    source_pdf = dirs.source_dir / "source.pdf"
    shutil.copy2(long_document_1169_pdf, source_pdf)

    # 1. Real 1169-page chunk split via paddle_chunk_splitter (59 chunks).
    chunks_dir = dirs.ocr_dir / "chunks"
    split_started = time.perf_counter()
    split_manifest = splitter.split_pdf_to_chunk_files(source_pdf, chunks_dir)
    split_seconds = time.perf_counter() - split_started

    # 2. Construct merged Paddle payload directly from the 59 split chunk PDFs + .source-pages.json mapping.
    layout_results: list[dict] = []
    source_pages: list[int] = []
    for chunk in split_manifest["chunks"]:
        chunk_pdf = chunks_dir / chunk["rel_path"]
        with fitz.open(chunk_pdf) as chunk_doc:
            assert chunk_doc.page_count == chunk["page_count"]
            for local_idx in range(chunk_doc.page_count):
                global_idx = chunk["start_page"] + local_idx
                page_number = global_idx + 1
                marker_text = chunk_doc[local_idx].get_text().strip()
                source_pages.append(page_number)
                layout_results.append(
                    {
                        "pageIndex": global_idx,
                        "prunedResult": {
                            "width": 300,
                            "height": 400,
                            "parsing_res_list": [
                                {
                                    "block_label": "text",
                                    "block_content": (
                                        f"{marker_text}: Synthetic technical paragraph for page {page_number:04d}."
                                    ),
                                    "block_bbox": [20, 24, 260, 56],
                                    "global_block_id": page_number,
                                }
                            ],
                        },
                    }
                )
    source_pdf.with_suffix(".source-pages.json").write_text(json.dumps(source_pages), encoding="utf-8")
    raw_json_path = dirs.ocr_dir / "result.json"
    raw_json_path.write_text(
        json.dumps(
            {
                "dataInfo": {"numPages": 1169, "pages": [{"width": 300, "height": 400} for _ in range(1169)]},
                "layoutParsingResults": layout_results,
            }
        ),
        encoding="utf-8",
    )

    # 3. Run real normalize_pipeline.main() producing ocr/normalized/document.v1.json.
    norm_spec_path = job_root / "normalize.spec.json"
    norm_spec_path.write_text(
        json.dumps(
            {
                "schema_version": "normalize.stage.v1",
                "stage": "normalize",
                "job": {"job_id": job_root.name, "job_root": str(job_root), "workflow": "normalize"},
                "inputs": {
                    "provider": "paddle",
                    "source_json": str(raw_json_path),
                    "source_pdf": str(source_pdf),
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(normalize_pipeline, "parse_args", lambda: SimpleNamespace(spec=str(norm_spec_path)))
        norm_started = time.perf_counter()
        normalize_pipeline.main()
        normalize_seconds = time.perf_counter() - norm_started

    normalized_json_path = dirs.ocr_dir / "normalized" / "document.v1.json"
    normalization_report_path = dirs.ocr_dir / "normalized" / "document.v1.report.json"

    # 4. Run real translate_only_pipeline.main() with offline mock LLM client.
    llm_calls, translate_seconds = _run_translate_stage_offline(
        job_root=job_root,
        source_json=normalized_json_path,
        source_pdf=source_pdf,
        unit_cache_dir=workspace / "unit-cache-full",
        start_page=0,
        end_page=-1,
        workers=4,
    )

    return _Downstream1169Run(
        job_root=job_root,
        source_pdf=source_pdf,
        split_manifest=split_manifest,
        raw_json_path=raw_json_path,
        normalized_json_path=normalized_json_path,
        normalization_report_path=normalization_report_path,
        translated_dir=dirs.translated_dir,
        translation_manifest_path=dirs.translated_dir / "translation-manifest.json",
        translation_summary_path=dirs.artifacts_dir / "pipeline_summary.json",
        llm_calls=llm_calls,
        split_seconds=split_seconds,
        normalize_seconds=normalize_seconds,
        translate_seconds=translate_seconds,
    )


def test_1169_page_merged_paddle_payload_normalizes_without_index_or_id_loss(tmp_path: Path) -> None:
    raw_path = tmp_path / "result.json"
    raw_path.write_text(json.dumps({
        "dataInfo": {"numPages": 1169, "pages": [{"width": 300, "height": 400} for _ in range(1169)]},
        "_source_pages": list(range(1, 1170)),
        "layoutParsingResults": [{
            "pageIndex": number - 1,
            "prunedResult": {"width": 300, "height": 400, "parsing_res_list": [{
                "block_label": "text", "block_content": f"SOURCE_PAGE_{number:04d}",
                "block_bbox": [20, 30, 250, 50], "global_block_id": number,
            }]},
        } for number in range(1, 1170)],
    }), encoding="utf-8")
    document, report = adapt_path_to_document_v1_with_report(source_json_path=raw_path, document_id="synthetic-1169", provider="paddle")
    validate_document_payload(document)
    normalized_path = tmp_path / "document.v1.json"
    normalized_path.write_text(json.dumps(document), encoding="utf-8")
    saved = json.loads(normalized_path.read_text(encoding="utf-8"))
    assert len(saved["pages"]) == 1169
    assert [p["page_index"] for p in saved["pages"]] == list(range(1169))
    assert [p["metadata"]["source_page_index"] for p in saved["pages"]] == list(range(1169))
    assert report["detected_provider"] == "paddle"
    for number in range(1, 1170):
        block = saved["pages"][number - 1]["blocks"][0]
        assert block["block_id"] == f"p{number:03d}-b0000"
        assert block["content"]["text"] == f"SOURCE_PAGE_{number:04d}"
    assert saved["pages"][998]["blocks"][0]["block_id"] == "p999-b0000"
    assert saved["pages"][999]["blocks"][0]["block_id"] == "p1000-b0000"


def test_real_1169_split_merged_paddle_and_normalize_pipeline(
    downstream_1169_run: _Downstream1169Run,
) -> None:
    assert downstream_1169_run.split_manifest["source_total_pages"] == 1169
    assert len(downstream_1169_run.split_manifest["chunks"]) == 59
    assert downstream_1169_run.split_manifest["chunks"][-1]["page_count"] == 9
    assert downstream_1169_run.normalized_json_path.is_file()
    assert downstream_1169_run.normalization_report_path.is_file()

    document = json.loads(downstream_1169_run.normalized_json_path.read_text(encoding="utf-8"))
    report = json.loads(downstream_1169_run.normalization_report_path.read_text(encoding="utf-8"))
    validate_document_payload(document)

    assert len(document["pages"]) == 1169
    assert [page["page_index"] for page in document["pages"]] == list(range(1169))
    assert [page["metadata"]["source_page_index"] for page in document["pages"]] == list(range(1169))
    assert report["detected_provider"] == "paddle"
    assert report["validation"]["page_count"] == 1169
    assert report["validation"]["block_count"] == 1169

    assert document["pages"][998]["blocks"][0]["block_id"] == "p999-b0000"
    assert document["pages"][999]["blocks"][0]["block_id"] == "p1000-b0000"
    assert document["pages"][1168]["blocks"][0]["block_id"] == "p1169-b0000"

    for number in BOUNDARY_PAGES:
        page = document["pages"][number - 1]
        block = page["blocks"][0]
        assert page["page_index"] == number - 1
        assert page["metadata"]["source_page_index"] == number - 1
        assert block["block_id"] == f"p{number:03d}-b0000"
        assert f"SOURCE_PAGE_{number:04d}" in block["content"]["text"]


def test_real_1169_translation_pipeline_and_repair_candidate_ordering(
    downstream_1169_run: _Downstream1169Run,
    tmp_path: Path,
) -> None:
    assert downstream_1169_run.llm_calls == 1169
    assert downstream_1169_run.translation_manifest_path.is_file()
    summary = json.loads(downstream_1169_run.translation_summary_path.read_text(encoding="utf-8"))
    assert summary["pages_processed"] == 1169
    assert summary["translated_items_total"] == 1169
    assert summary["translation_partial_export"] is False

    manifest_paths = load_translation_manifest_file(
        downstream_1169_run.translation_manifest_path,
        translations_dir=downstream_1169_run.translated_dir,
    )
    assert list(manifest_paths) == list(range(1169))
    assert manifest_paths[0].name == "page-001-deepseek.json"
    assert manifest_paths[998].name == "page-999-deepseek.json"
    assert manifest_paths[999].name == "page-1000-deepseek.json"
    assert manifest_paths[1168].name == "page-1169-deepseek.json"
    assert all(path.is_file() for path in manifest_paths.values())

    # Verify inspect_translation_repair_candidates orders all 1169 pages numerically
    # both via translation-manifest.json and via manifest-free glob fallback.
    from_job_root = _load_payload_paths(job_root=downstream_1169_run.job_root, translated_dir=None)
    assert list(from_job_root) == list(range(1169))
    assert from_job_root[998].name == "page-999-deepseek.json"
    assert from_job_root[999].name == "page-1000-deepseek.json"
    assert from_job_root[1168].name == "page-1169-deepseek.json"

    fallback_dir = tmp_path / "translated-no-manifest"
    fallback_dir.mkdir()
    for page_idx, src_path in manifest_paths.items():
        if (page_idx + 1) in BOUNDARY_PAGES:
            shutil.copy2(src_path, fallback_dir / src_path.name)
    fallback_paths = _load_payload_paths(job_root=None, translated_dir=fallback_dir)
    assert list(fallback_paths) == [number - 1 for number in BOUNDARY_PAGES]
    assert fallback_paths[998].name == "page-999-deepseek.json"
    assert fallback_paths[999].name == "page-1000-deepseek.json"

    loaded_pages = load_translated_pages(
        downstream_1169_run.translated_dir,
        manifest_path=downstream_1169_run.translation_manifest_path,
    )
    assert list(sorted(loaded_pages)) == list(range(1169))
    for number in BOUNDARY_PAGES:
        item = loaded_pages[number - 1][0]
        assert item["item_id"] == f"p{number:03d}-b000"
        assert item["page_idx"] == number - 1
        assert f"TRANSLATED_PAGE_{number:04d}" in item["translated_text"]

    repair_report = inspect_repair_candidates(job_root=downstream_1169_run.job_root)
    assert repair_report["page_payload_count"] == 1169
    assert repair_report["counts"]["items"] == 1169
    assert repair_report["counts"]["reviewed_items"] == 1169
    assert repair_report["counts"].get("load_errors", 0) == 0
    assert repair_report["counts"].get("empty_translation", 0) == 0
    assert repair_report["counts"].get("blocking_items", 0) == 0


def test_real_subset_10_to_19_translates_only_ten_pages(
    downstream_1169_run: _Downstream1169Run,
    tmp_path: Path,
) -> None:
    subset_job_root = tmp_path / "job-subset-10-19"
    dirs = resolve_job_dirs(subset_job_root)
    ensure_job_dirs(dirs)

    llm_calls, _elapsed = _run_translate_stage_offline(
        job_root=subset_job_root,
        source_json=downstream_1169_run.normalized_json_path,
        source_pdf=downstream_1169_run.source_pdf,
        unit_cache_dir=tmp_path / "unit-cache-subset-10-19",
        start_page=10,
        end_page=19,
        workers=2,
    )
    assert llm_calls == 10

    page_files = sorted(p.name for p in dirs.translated_dir.glob("page-*-deepseek.json"))
    assert page_files == [f"page-{number:03d}-deepseek.json" for number in range(11, 21)]

    manifest_paths = load_translation_manifest_file(
        dirs.translated_dir / "translation-manifest.json",
        translations_dir=dirs.translated_dir,
    )
    assert list(manifest_paths) == list(range(10, 20))

    summary = json.loads((dirs.artifacts_dir / "pipeline_summary.json").read_text(encoding="utf-8"))
    assert summary["pages_processed"] == 10
    assert summary["translated_items_total"] == 10

    loaded = load_translated_pages(
        dirs.translated_dir,
        manifest_path=dirs.translated_dir / "translation-manifest.json",
    )
    assert sorted(loaded) == list(range(10, 20))
    for page_idx in range(10, 20):
        item = loaded[page_idx][0]
        assert item["item_id"] == f"p{page_idx + 1:03d}-b000"
        assert item["page_idx"] == page_idx
        assert f"TRANSLATED_PAGE_{page_idx + 1:04d}" in item["translated_text"]


def test_real_1169_render_overlay_and_typst_source_without_stack_overflow(
    downstream_1169_run: _Downstream1169Run,
    tmp_path: Path,
) -> None:
    # Verify both Typst overlay and Typst background emitters use flat sibling #page(...)[...]
    # blocks rather than recursive top-level #set page(...) chains (which overflow Typst's
    # Windows main-thread stack at >= ~600 pages).
    overlay_source = build_typst_book_overlay_source(
        [(300.0, 400.0, []) for _ in range(1169)],
        include_cover_rect=False,
    )
    assert overlay_source.count("#page(width: 300.0pt, height: 400.0pt, margin: 0pt, fill: none)[") == 1169
    assert "#set page(" not in overlay_source

    background_specs = [
        RenderPageSpec(
            page_index=idx,
            page_width_pt=300.0,
            page_height_pt=400.0,
            background_pdf_path=downstream_1169_run.source_pdf,
            blocks=[],
        )
        for idx in range(1169)
    ]
    background_source = build_typst_source_from_page_specs(
        background_pdf_path=downstream_1169_run.source_pdf,
        page_specs=background_specs,
        work_dir=tmp_path,
    )
    assert background_source.count("#page(width: 300.0pt, height: 400.0pt, margin: 0pt, fill: none)[") == 1169
    assert "#set page(" not in background_source

    typst_bin = _typst_binary_path()
    if typst_bin is not None:
        # Directly compile the 1169-page background Typst source with the real typst binary
        # to prove emitter.py compiles >600 pages cleanly without Windows stack overflow.
        compiled_bg_pdf = compile_typst_render_pages_pdf(
            background_pdf_path=downstream_1169_run.source_pdf,
            page_specs=background_specs,
            stem="book-background-1169-check",
            work_dir=tmp_path / "typst-bg-1169",
        )
        with fitz.open(compiled_bg_pdf) as bg_doc:
            assert bg_doc.page_count == 1169
            for number in BOUNDARY_PAGES:
                assert f"SOURCE_PAGE_{number:04d}" in bg_doc[number - 1].get_text()

        # Run real render_only.main() across all 1169 pages (overlay mode -> Typst compile + pikepdf merge).
        render_spec_path = tmp_path / "render_overlay_1169.spec.json"
        render_spec_path.write_text(
            json.dumps(
                {
                    "schema_version": "render.stage.v1",
                    "stage": "render",
                    "job": {
                        "job_id": downstream_1169_run.job_root.name,
                        "job_root": str(downstream_1169_run.job_root),
                        "workflow": "render",
                    },
                    "inputs": {
                        "source_pdf": str(downstream_1169_run.source_pdf),
                        "translations_dir": str(downstream_1169_run.translated_dir),
                        "translation_manifest": str(downstream_1169_run.translation_manifest_path),
                    },
                    "params": {
                        "start_page": 0,
                        "end_page": -1,
                        "render_mode": "overlay",
                        "engine": "typst",
                        "translated_pdf_name": "book-overlay-1169.pdf",
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                render_only,
                "parse_args",
                lambda: SimpleNamespace(spec=str(render_spec_path), render_engine=None),
            )
            mp.setattr(render_only, "enable_job_log_capture", lambda *_a, **_kw: None)
            render_only.main()

        output_pdf = downstream_1169_run.job_root / "rendered" / "book-overlay-1169.pdf"
        assert output_pdf.is_file()
        render_summary = json.loads(
            (downstream_1169_run.job_root / "artifacts" / "pipeline_summary.json").read_text(encoding="utf-8")
        )
        assert render_summary["pages_processed"] == 1169
        assert render_summary["effective_render_mode"] == "overlay"
        assert render_summary["render_engine"]["effective"] == "typst"
        assert render_summary["render_diagnostics"]["mode"] == "book_overlay_pikepdf"
        assert render_summary["render_diagnostics"]["compile_errors"] == []
    else:
        output_pdf = tmp_path / "rendered" / "book-direct-overlay-1169.pdf"
        output_pdf.parent.mkdir(parents=True, exist_ok=True)
        loaded_pages = load_translated_pages(
            downstream_1169_run.translated_dir,
            manifest_path=downstream_1169_run.translation_manifest_path,
        )
        rendered_count = render_translated_pages_map(
            source_pdf_path=downstream_1169_run.source_pdf,
            translated_pages_map=loaded_pages,
            output_pdf_path=output_pdf,
        )
        assert rendered_count == 1169

    with fitz.open(output_pdf) as rendered_doc:
        assert rendered_doc.page_count == 1169
        for number in BOUNDARY_PAGES:
            page_text = rendered_doc[number - 1].get_text()
            assert f"TRANSLATED_PAGE_{number:04d}" in page_text
            assert f"SOURCE_PAGE_{number:04d}" not in page_text


def test_real_501_to_1000_subset_renders_exact_500_pages_and_side_by_side(
    downstream_1169_run: _Downstream1169Run,
    tmp_path: Path,
) -> None:
    typst_bin = _typst_binary_path()

    subset_overlay_pdf = tmp_path / "rendered" / "subset-501-1000-overlay.pdf"
    subset_typst_pdf = tmp_path / "rendered" / "subset-501-1000-typst.pdf"

    if typst_bin is not None:
        # 1. Render 501-1000 subset via real run_render_stage (overlay + extract_selected_pages=True).
        overlay_result = run_render_stage(
            source_pdf_path=downstream_1169_run.source_pdf,
            output_pdf_path=subset_overlay_pdf,
            translations_dir=downstream_1169_run.translated_dir,
            translation_manifest_path=downstream_1169_run.translation_manifest_path,
            start_page=500,
            end_page=999,
            render_mode="overlay",
            render_engine="typst",
            extract_selected_pages=True,
        )
        assert overlay_result["pages_rendered"] == 500
        assert overlay_result["render_engine"]["effective"] == "typst"
        with fitz.open(subset_overlay_pdf) as rendered_overlay:
            assert rendered_overlay.page_count == 500
            for number in SUBSET_BOUNDARY_PAGES:
                text = rendered_overlay[number - 501].get_text()
                assert f"TRANSLATED_PAGE_{number:04d}" in text
                assert f"SOURCE_PAGE_{number:04d}" not in text

        # 2. Render 501-1000 subset via real run_render_stage (typst background mode -> exact 500 pages).
        typst_result = run_render_stage(
            source_pdf_path=downstream_1169_run.source_pdf,
            output_pdf_path=subset_typst_pdf,
            translations_dir=downstream_1169_run.translated_dir,
            translation_manifest_path=downstream_1169_run.translation_manifest_path,
            start_page=500,
            end_page=999,
            render_mode="typst",
            render_engine="typst",
            extract_selected_pages=False,
        )
        assert typst_result["pages_rendered"] == 500
        assert typst_result["effective_render_mode"] == "typst"
        assert typst_result["render_engine"]["effective"] == "typst"
        with fitz.open(subset_typst_pdf) as rendered_typst:
            assert rendered_typst.page_count == 500
            for number in SUBSET_BOUNDARY_PAGES:
                text = rendered_typst[number - 501].get_text()
                assert f"TRANSLATED_PAGE_{number:04d}" in text
                assert f"SOURCE_PAGE_{number:04d}" not in text
    else:
        subset_overlay_pdf.parent.mkdir(parents=True, exist_ok=True)
        sliced_tmp = tmp_path / "sliced-source-501-1000.pdf"
        with fitz.open(downstream_1169_run.source_pdf) as full_src, fitz.open() as sliced_src:
            sliced_src.insert_pdf(full_src, from_page=500, to_page=999)
            sliced_src.save(sliced_tmp)
        loaded_pages = load_translated_pages(
            downstream_1169_run.translated_dir,
            manifest_path=downstream_1169_run.translation_manifest_path,
        )
        remapped = {idx - 500: loaded_pages[idx] for idx in range(500, 1000)}
        assert render_translated_pages_map(
            source_pdf_path=sliced_tmp,
            translated_pages_map=remapped,
            output_pdf_path=subset_overlay_pdf,
        ) == 500
        shutil.copy2(subset_overlay_pdf, subset_typst_pdf)

    # 3A. Side-by-side against FULL 1169-page source PDF with 500..999 manifest -> exact 500 pages mapped (500+i, i).
    sbs_full_root = tmp_path / "sbs-full-source"
    (sbs_full_root / "translated").mkdir(parents=True)
    (sbs_full_root / "rendered").mkdir(parents=True)
    (sbs_full_root / "translated" / "translation-manifest.json").write_text(
        json.dumps({"schema": "translation_manifest_v1", "pages": [{"page_index": i} for i in range(500, 1000)]}),
        encoding="utf-8",
    )
    staged_translated = sbs_full_root / "rendered" / "translated-501-1000.pdf"
    shutil.copy2(subset_typst_pdf, staged_translated)
    sbs_full_output = sbs_full_root / "artifacts" / "side-by-side-full.pdf"
    full_pairs = build_side_by_side_pdf(downstream_1169_run.source_pdf, staged_translated, sbs_full_output)
    assert full_pairs == [(500 + i, i) for i in range(500)]
    with fitz.open(sbs_full_output) as sbs_full_doc:
        assert sbs_full_doc.page_count == 500
        for number in SUBSET_BOUNDARY_PAGES:
            text = sbs_full_doc[number - 501].get_text()
            assert f"SOURCE_PAGE_{number:04d}" in text
            assert f"TRANSLATED_PAGE_{number:04d}" in text

    # 3B. Side-by-side against ALREADY-SLICED 500-page source PDF with 500..999 manifest -> NO double-mapping!
    sbs_sliced_root = tmp_path / "sbs-sliced-source"
    (sbs_sliced_root / "source").mkdir(parents=True)
    (sbs_sliced_root / "translated").mkdir(parents=True)
    (sbs_sliced_root / "rendered").mkdir(parents=True)
    sliced_source_pdf = sbs_sliced_root / "source" / "subset-501-1000.pdf"
    with fitz.open(downstream_1169_run.source_pdf) as full_src, fitz.open() as sliced_src:
        sliced_src.insert_pdf(full_src, from_page=500, to_page=999)
        sliced_src.save(sliced_source_pdf)
    (sbs_sliced_root / "translated" / "translation-manifest.json").write_text(
        json.dumps({"schema": "translation_manifest_v1", "pages": [{"page_index": i} for i in range(500, 1000)]}),
        encoding="utf-8",
    )
    staged_sliced_translated = sbs_sliced_root / "rendered" / "translated-501-1000.pdf"
    shutil.copy2(subset_overlay_pdf, staged_sliced_translated)
    sbs_sliced_output = sbs_sliced_root / "artifacts" / "side-by-side-sliced.pdf"
    sliced_pairs = build_side_by_side_pdf(sliced_source_pdf, staged_sliced_translated, sbs_sliced_output)
    assert sliced_pairs == [(i, i) for i in range(500)]
    with fitz.open(sbs_sliced_output) as sbs_sliced_doc:
        assert sbs_sliced_doc.page_count == 500
        for number in SUBSET_BOUNDARY_PAGES:
            text = sbs_sliced_doc[number - 501].get_text()
            assert f"SOURCE_PAGE_{number:04d}" in text
            assert f"TRANSLATED_PAGE_{number:04d}" in text


def _write_translation(path: Path, number: int) -> None:
    path.write_text(json.dumps([{
        "item_id": f"p{number:03d}-b0000", "page_idx": number - 1,
        "block_kind": "text", "layout_role": "paragraph", "semantic_role": "body",
        "structure_role": "body", "policy_translate": True, "asset_id": "", "reading_order": 0,
        "raw_block_type": "text", "normalized_sub_type": "body", "translated_text": f"TRANSLATED_PAGE_{number:04d}",
    }]), encoding="utf-8")


def test_translation_manifest_and_numeric_fallback_preserve_four_digit_page_numbers(tmp_path: Path) -> None:
    translated_dir = tmp_path / "translated"
    translated_dir.mkdir()
    paths = {}
    for number in (1169, 1000, 100, 999, 998, 1001):
        path = translated_dir / f"page-{number:03d}-deepseek.json"
        _write_translation(path, number)
        paths[number - 1] = path
    fallback = _load_payload_paths(job_root=None, translated_dir=translated_dir)
    assert list(fallback) == [99, 997, 998, 999, 1000, 1168]
    assert fallback == paths
    manifest_path = write_translation_manifest(translated_dir, paths)
    assert load_translation_manifest_file(manifest_path) == paths
    assert _load_payload_paths(job_root=tmp_path, translated_dir=None) == paths
    assert _load_payload_paths(job_root=None, translated_dir=translated_dir) == paths
    loaded = load_translated_pages(translated_dir)
    assert sorted(loaded) == sorted(paths)
    for page_idx in paths:
        assert loaded[page_idx][0]["item_id"] == f"p{page_idx + 1:03d}-b0000"
        assert loaded[page_idx][0]["translated_text"] == f"TRANSLATED_PAGE_{page_idx + 1:04d}"


def test_numeric_fallback_handles_nonstandard_names_without_losing_real_pages(tmp_path: Path) -> None:
    for name in ("page-001-deepseek.json", "page-1000-deepseek.json", "page-custom-deepseek.json"):
        (tmp_path / name).write_text("[]", encoding="utf-8")
    paths = _load_payload_paths(job_root=None, translated_dir=tmp_path)
    assert len(paths) == 3
    assert paths[0].name == "page-001-deepseek.json"
    assert paths[999].name == "page-1000-deepseek.json"
    assert {p.name for p in paths.values()} == {p.name for p in tmp_path.glob("*.json")}


def test_501_to_1000_subset_side_by_side_has_exactly_500_pages_without_double_mapping(
    long_document_1169_pdf: Path, tmp_path: Path,
) -> None:
    source_pdf = tmp_path / "source" / "subset.pdf"
    translated_pdf = tmp_path / "rendered" / "translated.pdf"
    output_pdf = tmp_path / "artifacts" / "side-by-side.pdf"
    source_pdf.parent.mkdir()
    translated_pdf.parent.mkdir()
    with fitz.open(long_document_1169_pdf) as source, fitz.open() as subset:
        subset.insert_pdf(source, from_page=500, to_page=999)
        subset.save(source_pdf)
    with fitz.open() as translated:
        for number in range(501, 1001):
            translated.new_page(width=300, height=400).insert_text((20, 40), f"TRANSLATED_PAGE_{number:04d}")
        translated.save(translated_pdf)
    manifest = tmp_path / "translated" / "translation-manifest.json"
    manifest.parent.mkdir()
    manifest.write_text(json.dumps({"schema": "translation_manifest_v1", "pages": [{"page_index": i} for i in range(500, 1000)]}), encoding="utf-8")
    pairs = build_side_by_side_pdf(source_pdf, translated_pdf, output_pdf)
    assert pairs == [(i, i) for i in range(500)]
    with fitz.open(output_pdf) as output:
        assert output.page_count == 500
        for i in range(500):
            text = output[i].get_text()
            assert f"SOURCE_PAGE_{i + 501:04d}" in text
            assert f"TRANSLATED_PAGE_{i + 501:04d}" in text
