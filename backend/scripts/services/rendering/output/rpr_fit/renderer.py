"""rpr_fit 引擎渲染路线：字号由引擎按测量决定，不走 retain-pdf 的 page_specs / Typst 缩字。

字号不走 retain-pdf 的规则（以前的 rpr 路线是 retain-pdf 定字号、引擎只按它排，2026-11-02 删了），这里把任务自己的数据交给
引擎（``bin/rpr-fit.js``，fit-model 的 retain 规则）：

- 输入：document.v1（OCR 框、行盒、块类型）、译文条目、visual_profile（底色 / 文字色）、
  原 PDF 的障碍物扫描（准备步骤 obstacle_scan 的产物，由 workflow 层传进来），以及要渲染的页；
  译文条目带 retain-pdf 量好的首行缩进 ``first_line_indent_pt``（和 Typst 路线同一个值，
  OCR 行框量不出缩进，引擎不再自己估），标题带原文字号 ``source_font_size_pt``（引擎排标题不超过它，2026-11-09）；
- 引擎：按 retain-pdf 的种子估算与正文 / 标题 / 注释规则，用精确测量定字号（全书共享正文
  字号，排不下的段落单独封顶），带碰撞兜底：文字不压文字、不压保留元素（公式、图、表、
  未翻译文字）和矢量图形；
- 叠加层合并到底图：底图就是渲染源（去文字层 PDF；扫描件是原件，由引擎画的底色盖住原文）。
  overlay 模式在原件上叠加、其余页原样保留（与 overlay 路线一致）；typst / typst_visual 模式
  只输出要渲染的页（与 Typst 背景路线一致），书签按页从原文件抄过来（2026-11-22，以前丢了，#146）；
- 查公式（``formula_check.py``，2026-11-02）：合并完看译文 PDF 上有没有看得见的 LaTeX、引擎报没报
  MathJax 失败，有的话这些块改成保留原文、引擎重排一次，再把原件的那一块盖回去（要 ``original_pdf_path``，
  上传的原文件；没给就只记下来不改）。

任何失败都向上抛，由 workflow 层回退 Typst 路线。
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

import fitz
import pikepdf

from foundation.config import fonts
from foundation.config.toc_mode import TOC_MODE_REFLOW
from foundation.config.toc_mode import resolve_toc_mode
from services.rendering.document.metadata import copy_toc_for_page_map
from services.rendering.document.page_map import RenderPageMap
from services.rendering.document.pikepdf_overlay import overlay_pdf_pages_with_pikepdf
from services.rendering.layout.inline_content.mode_router import build_item_render_markdown
from services.rendering.layout.payload.render_item import seed_render_fields
from services.rendering.layout.title_source_size import title_source_font_size_pt
from services.rendering.layout.typography.cover_geometry import clamp_cover_bbox_to_obstacles
from services.rendering.layout.typography.geometry import cover_bbox
from services.rendering.output.rpr.engine_cli import RprEngineFailed
from services.rendering.output.rpr.engine_cli import RprEngineRuntime
from services.rendering.output.rpr.engine_cli import run_engine
from services.rendering.output.rpr.text import markdown_to_engine_text
from services.rendering.output.rpr_fit import formula_check
from services.rendering.output.rpr_fit.reader_layout import save_reader_layout
from services.rendering.output.rpr_fit.report import build_rpr_fit_fit_report_payload
from services.rendering.output.rpr_fit.report import record_fit_report_payload
from services.rendering.output.rpr_fit.toc_entries import toc_entry_layout_document
from services.rendering.output.typst.book_support import prepare_background_work_dir
from services.rendering.source.background.fill import estimate_page_background_rgb
from services.rendering.visual_profile.contracts import VISUAL_PROFILE_ALGORITHM_VERSION
from services.pipeline_shared.events import emit_render_compile_progress

RPR_FIT_INPUT_SCHEMA = "rpr_fit_input_v1"
RPR_FIT_BACKGROUND_MODES = frozenset({"typst", "typst_visual"})
RPR_FIT_SUPPORTED_MODES = RPR_FIT_BACKGROUND_MODES | {"overlay"}
# 引擎要的译文条目字段（其余字段不传，输入文件小一些）
_ITEM_FIELDS = ("page_idx", "block_idx", "item_id", "policy_translate", "translated_text", "source_text", "lines")


def _pdf_page_count(path: Path) -> int:
    import pikepdf

    with pikepdf.Pdf.open(path) as pdf:
        return len(pdf.pages)


def _reset_dir(path: Path) -> Path:
    if path.exists():
        shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _engine_text(item: dict) -> str:
    return _engine_text_and_lines(item)[0]


def _engine_text_and_lines(item: dict) -> tuple[str, bool]:
    """一条译文在 retain-pdf 里真正要排出来的文字，转成引擎的格式。

    与其它路线同一步：seed_render_fields（占位符还原、与原文相同则不排、行间公式跳过……）
    → build_item_render_markdown（HTML 上下标等标记、公式修复）→ 引擎文本（output/rpr/text.py 的
    markdown_to_engine_text）。直接用译文条目的 translated_text 会把 <sup>…</sup> 之类的
    标记原样印出来。没有可排的文字时返回空串：引擎把这一块当保留元素。
    """
    probe = dict(item)
    seed_render_fields(probe)
    render_text = str(probe.get("render_protected_text") or "")
    if not render_text.strip():
        return "", False
    markdown = build_item_render_markdown(
        probe,
        render_text,
        list(probe.get("render_formula_map") or []),
        preserve_full_latex=True,
    )
    # seed_render_fields 判定「逐行排」（目录、列表、术语表……）时写的是 _render_preserve_line_breaks；
    # 以前这里读 preserve_line_breaks（译文条目里没有这个字段），目录整块被压成一段（#133）。
    preserve = bool(probe.get("_render_preserve_line_breaks"))
    return markdown_to_engine_text(markdown, preserve_line_breaks=preserve), preserve


def _joins_with_space(left: str, right: str) -> bool:
    """两块译文接起来时中间要不要空格：两边都是西文（字母、数字、公式的 $）才加，挨着汉字、中文标点不加。"""
    a, b = left[-1:], right[:1]
    return bool(a) and bool(b) and a.isascii() and b.isascii() and not a.isspace() and not b.isspace()


def _continuation_flows(rows: list[tuple[dict, dict, bool]]) -> None:
    """跨栏、跨页接续组（continuation_group）：把各块已经转好的引擎文本按阅读顺序接成整段，标在每个成员的
    ``flow`` 上，引擎按各框的宽度和容量在行末重新切（retain/continuation-balance.js，公式不拆）。翻译阶段按原文
    长度比例、优先句号切的结果照旧放在各块的 translated_text 里，引擎切不了（框不全是正文框、有独立公式、
    $ 不成对）就用它。

    不标的组：成员不全在这次渲染里、有成员没有译文（保留原文等）、成员之间夹着独立公式（翻译阶段已在公式处切开）、
    逐行排的块、文本里有换行（段落、强制换行）。"""
    by_id = {str(item.get("item_id") or ""): (item, entry, preserve) for item, entry, preserve in rows}
    groups: dict[str, list[str]] = {}
    for item, _entry, _preserve in rows:
        group = str(item.get("continuation_group") or "")
        members = [str(m or "") for m in item.get("translation_unit_member_ids") or []]
        if group and len(members) >= 2:
            groups.setdefault(group, members)
    for group, members in groups.items():
        found = [by_id.get(member) for member in members]
        if any(row is None for row in found):
            continue
        if any(
            preserve
            or not entry["translated_text"].strip()
            or "\n" in entry["translated_text"]
            or (index > 0 and str(item.get("translation_unit_formula_before") or "").strip())
            for index, (item, entry, preserve) in enumerate(found)
        ):
            continue
        text = ""
        for _item, entry, _preserve in found:
            piece = entry["translated_text"].strip()
            text = f"{text} {piece}" if text and _joins_with_space(text, piece) else text + piece
        for index, (_item, entry, _preserve) in enumerate(found):
            entry["flow"] = {"group": group, "index": index, "count": len(found), "text": text}


def _translation_items(
    translated_pages: dict[int, list[dict]], first_line_indents: dict[str, float] | None = None
) -> list[dict]:
    indents = first_line_indents or {}
    items: list[dict] = []
    rows: list[tuple[dict, dict, bool]] = []
    for page_idx in sorted(translated_pages):
        for item in translated_pages[page_idx] or []:
            if not isinstance(item, dict):
                continue
            entry = {key: item.get(key) for key in _ITEM_FIELDS}
            if entry.get("page_idx") is None:
                entry["page_idx"] = int(page_idx)
            entry["translated_text"], preserve = _engine_text_and_lines(item)
            entry["source_text"] = str(entry.get("source_text") or "")
            # 标题的原文字号（引擎排标题不超过它）；正文的文字层字号（引擎算正文放大了多少，标题跟着放大）；
            # 图注、脚注和单独排的文字的文字层字号（引擎按它和正文的比例排）
            # The fit engine applies this source cap to titles only; body text remains fit-measured.
            source_size = title_source_font_size_pt(item)
            if source_size is not None:
                entry["source_font_size_pt"] = round(source_size, 2)
            indent = float(indents.get(str(entry.get("item_id") or ""), 0.0) or 0.0)
            if indent > 0:
                entry["first_line_indent_pt"] = round(indent, 2)
            items.append(entry)
            rows.append((item, entry, preserve))
    _continuation_flows(rows)
    return items


# 引擎（Node）一个字符串最长 0x1fffffe8（约 512 MB）个字符，留点余量
DRAWINGS_JSON_MAX_CHARS = 400_000_000


def _extract_page_indices_with_pikepdf(*, source_pdf_path: Path, output_pdf_path: Path, page_indices: list[int]) -> Path:
    output_pdf_path.parent.mkdir(parents=True, exist_ok=True)
    with pikepdf.Pdf.open(source_pdf_path) as source:
        output = pikepdf.Pdf.new()
        for index in page_indices:
            if 0 <= int(index) < len(source.pages):
                output.pages.append(source.pages[int(index)])
        output.save(output_pdf_path, object_stream_mode=pikepdf.ObjectStreamMode.generate, compress_streams=True)
    return output_pdf_path


def _copy_outline(
    *,
    original_pdf_path: Path | None,
    source_pdf_path: Path,
    output_pdf_path: Path,
    output_page_indices: list[int],
) -> int:
    """只输出要渲染的页时，抽页拼出的底图没有书签：从上传的原文件（没有就用渲染源）按页抄过去。

    抄不成只少了书签，不让整次渲染回退 Typst。
    """
    outline_source = Path(original_pdf_path) if original_pdf_path is not None and Path(original_pdf_path).is_file() else source_pdf_path
    temporary = output_pdf_path.with_name(output_pdf_path.name + ".outline.pdf")
    try:
        with fitz.open(outline_source) as source, fitz.open(output_pdf_path) as target:
            copied = copy_toc_for_page_map(
                source,
                target,
                source_page_indices=output_page_indices,
            )
            if copied:
                target.save(temporary, garbage=3, deflate=True)
        if copied:
            temporary.replace(output_pdf_path)
        return copied
    except Exception as exc:  # noqa: BLE001 - 书签是附带产物
        temporary.unlink(missing_ok=True)
        print(f"rpr_fit outline copy failed: {type(exc).__name__}: {exc}", flush=True)
        return 0


def _keep_reader_layout(
    run,
    output_pdf_path: Path,
    engine_info: dict,
    runtime: RprEngineRuntime,
    *,
    source_pdf_path: Path,
    original_pdf_path: Path | None,
    restored_regions: list[tuple[int, list[float]]],
    page_map: RenderPageMap | None = None,
) -> dict[str, object]:
    """最后一遍排版的 layout.json 按页存到译文 PDF 旁边，连同底图（reader_layout.py），给阅读页的 HTML 页照着画。

    公式查不过重排了一遍时，存的是重排那一遍的（改回原文的块不在里面，PDF 上那块盖回了原件，底图也照样盖回）。
    存不成只记一笔。"""
    layout_path = Path(run.overlay_pdf).parent / "layout.json"
    try:
        saved = save_reader_layout(
            layout_path=layout_path,
            output_pdf_path=Path(output_pdf_path),
            engine_version=str(engine_info.get("version") or runtime.engine_version or ""),
            engine_commit=str(engine_info.get("commit") or ""),
            source_pdf_path=Path(source_pdf_path),
            original_pdf_path=Path(original_pdf_path) if original_pdf_path is not None else None,
            restored_regions=restored_regions,
            # 引擎的 --font-path，再加引擎自带的后备字体（engine/data/fonts/fallback，src/output/pdf/fonts.js 的 BUNDLED_FONT_DIRS）
            font_dirs=[*fonts.typst_font_dirs(), Path(runtime.entry).parent.parent / "data" / "fonts" / "fallback"],
            page_map=page_map,
        )
    except Exception as exc:
        print(f"rpr_fit reader layout not kept: {type(exc).__name__}: {exc}", flush=True)
        raise RprEngineFailed(
            "reader_layout_save_failed",
            f"rpr_fit reader-layout save failed: {type(exc).__name__}: {exc}",
        ) from exc
    return {"kept": True, **saved}


def _extract_drawing_obstacle_rects(page_drawings: dict | None) -> list[list[float]]:
    if not isinstance(page_drawings, dict):
        return []
    rects: list[list[float]] = []
    for drawing in page_drawings.get("drawings") or []:
        if not isinstance(drawing, dict):
            continue
        bbox = drawing.get("rect") or drawing.get("bbox")
        if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
            x0, y0, x1, y1 = (float(v) for v in bbox)
            if x1 > x0 or y1 > y0:
                rects.append([x0, y0, max(x1, x0 + 0.5), max(y1, y0 + 0.5)])
    return rects


def _prepare_rpr_fit_visual_profile(
    *,
    engine_dir: Path,
    document_path: Path,
    translated_pages: dict[int, list[dict]],
    page_indices: list[int],
    visual_profile_path: Path | None,
    drawings: dict[str, dict],
    anchor_pdf_path: Path,
) -> Path | None:
    """Ensure rpr_fit receives obstacle/formula-clamped cover boxes and page paper background anchors."""
    raw_profile: dict = {}
    if visual_profile_path is not None and Path(visual_profile_path).is_file():
        try:
            loaded = json.loads(Path(visual_profile_path).read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                raw_profile = loaded
        except Exception:
            raw_profile = {}
    try:
        normalized_doc = json.loads(Path(document_path).read_text(encoding="utf-8"))
    except Exception:
        normalized_doc = {}
    doc_pages_by_index = {
        int(page.get("page_index", -1)): page
        for page in normalized_doc.get("pages") or []
        if isinstance(page, dict)
    }

    existing_pages = raw_profile.get("pages")
    pages_payload: dict[str, dict] = {}
    if isinstance(existing_pages, dict):
        for key, value in existing_pages.items():
            if isinstance(value, dict):
                pages_payload[str(key)] = json.loads(json.dumps(value))
    elif isinstance(existing_pages, list):
        for entry in existing_pages:
            if isinstance(entry, dict) and entry.get("page_index") is not None:
                pages_payload[str(int(entry["page_index"]))] = json.loads(json.dumps(entry))

    anchor_doc = None
    try:
        if Path(anchor_pdf_path).is_file():
            anchor_doc = fitz.open(anchor_pdf_path)
    except Exception:
        anchor_doc = None

    try:
        for page_index in page_indices:
            page_key = str(page_index)
            page_entry = pages_payload.get(page_key)
            if not isinstance(page_entry, dict):
                page_entry = {"page_index": page_index, "items": {}}
            page_bg = page_entry.get("background_rgb")
            if (
                anchor_doc is not None
                and 0 <= page_index < len(anchor_doc)
                and (not isinstance(page_bg, (list, tuple)) or len(page_bg) < 3 or tuple(float(v) for v in page_bg[:3]) == (1.0, 1.0, 1.0))
            ):
                estimated = estimate_page_background_rgb(anchor_doc[page_index])
                page_bg = [round(estimated[0], 4), round(estimated[1], 4), round(estimated[2], 4)]
                page_entry["background_rgb"] = page_bg
            elif not isinstance(page_bg, (list, tuple)) or len(page_bg) < 3:
                page_bg = [1.0, 1.0, 1.0]
                page_entry["background_rgb"] = page_bg

            doc_page = doc_pages_by_index.get(page_index) or {}
            doc_blocks = doc_page.get("blocks") or []
            translated_ids = {
                str(item.get("item_id") or "")
                for item in translated_pages.get(page_index) or []
                if isinstance(item, dict) and str(item.get("translated_text") or "").strip()
            }
            obstacles: list[list[float]] = _extract_drawing_obstacle_rects(drawings.get(page_key))
            for block in doc_blocks:
                if not isinstance(block, dict):
                    continue
                bbox = block.get("bbox")
                if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
                    continue
                block_id = str(block.get("block_id") or "")
                if block.get("type") != "text" or (block_id and block_id not in translated_ids):
                    x0, y0, x1, y1 = (float(v) for v in bbox)
                    if x1 > x0 and y1 > y0:
                        obstacles.append([x0, y0, x1, y1])

            items_map = page_entry.get("items")
            if not isinstance(items_map, dict):
                items_map = {}
                page_entry["items"] = items_map

            for item in translated_pages.get(page_index) or []:
                if not isinstance(item, dict):
                    continue
                item_id = str(item.get("item_id") or "")
                raw_bbox = item.get("bbox")
                if not item_id or not isinstance(raw_bbox, (list, tuple)) or len(raw_bbox) != 4:
                    continue
                existing_item = items_map.get(item_id)
                if isinstance(existing_item, dict):
                    existing_bbox = existing_item.get("bbox")
                    if isinstance(existing_bbox, (list, tuple)) and len(existing_bbox) == 4:
                        clamped = clamp_cover_bbox_to_obstacles(
                            [float(v) for v in raw_bbox],
                            [float(v) for v in existing_bbox],
                            obstacles,
                        )
                        existing_item["bbox"] = clamped
                    if not existing_item.get("background_rgb"):
                        existing_item["background_rgb"] = list(page_bg)
                else:
                    clamped_cover = cover_bbox(item, obstacle_rects=obstacles)
                    items_map[item_id] = {
                        "item_id": item_id,
                        "page_index": page_index,
                        "bbox": clamped_cover,
                        "bbox_space": "page_pt",
                        "bbox_source": "clamped_cover_bbox",
                        "source_item_kind": str(item.get("block_type") or "text"),
                        "background_rgb": list(page_bg),
                        "text_rgb": [0.0, 0.0, 0.0],
                        "confidence": 0.5,
                        "method": "page_anchor_clamped",
                    }
            pages_payload[page_key] = page_entry
    finally:
        if anchor_doc is not None:
            anchor_doc.close()

    enriched = {
        "schema": raw_profile.get("schema") or "visual_profile_v1",
        "algorithm": raw_profile.get("algorithm") or VISUAL_PROFILE_ALGORITHM_VERSION,
        "pages": pages_payload,
    }
    out_path = engine_dir / "rpr-fit-visual-profile.json"
    out_path.write_text(json.dumps(enriched, ensure_ascii=False), encoding="utf-8")
    return out_path


def build_book_rpr_fit_pdf(
    *,
    mode: str,
    runtime: RprEngineRuntime,
    source_pdf_path: Path,
    output_pdf_path: Path,
    translated_pages: dict[int, list[dict]],
    font_family: str,
    document_path: Path | None,
    visual_profile_path: Path | None = None,
    obstacle_scan: dict[str, dict] | None = None,
    first_line_indents: dict[str, float] | None = None,
    original_pdf_path: Path | None = None,
) -> dict[str, object]:
    if mode not in RPR_FIT_SUPPORTED_MODES:
        raise RprEngineFailed("mode_unsupported", f"rpr_fit 引擎不支持渲染模式 {mode!r}")
    if document_path is None or not Path(document_path).is_file():
        raise RprEngineFailed("document_missing", f"rpr_fit 需要 document.v1.json：{document_path}")
    background_mode = mode in RPR_FIT_BACKGROUND_MODES
    total_started = time.perf_counter()
    diagnostics: dict[str, object] = {"mode": mode}
    # 输出的页：translated_pages 里的每一页（和 Typst 路线一样），没有译文条目的页（整页图、代码、不翻译的参考文献）
    # 原样留着，不然译文 PDF 比原文少页，对照阅读从那一页起左右错开（2026-11-02，481 页的书少了 12 页）。
    # 引擎只排有条目的页。
    output_page_indices = sorted(int(page) for page in translated_pages)
    page_indices = sorted(int(page) for page, items in translated_pages.items() if items)
    if not page_indices:
        raise RprEngineFailed("no_pages", "没有可渲染的页面")

    work_dir = prepare_background_work_dir(output_pdf_path, None)
    engine_dir = _reset_dir(work_dir.parent / "rpr-fit-engine")
    items = _translation_items(translated_pages, first_line_indents)
    diagnostics["rpr_fit_indented_blocks"] = sum(1 for item in items if item.get("first_line_indent_pt"))
    # 障碍物扫描（准备步骤 obstacle_scan 的产物，{"<页号>": {...}}）：只取要渲染的页；没有就当
    # 没有障碍物信息（引擎照常排，只是看不到框外的线条）。
    drawings = {str(index): (obstacle_scan or {})[str(index)] for index in page_indices if str(index) in (obstacle_scan or {})}
    diagnostics["rpr_fit_raster_pages"] = sorted(int(page) for page, data in drawings.items() if data.get("raster"))
    diagnostics["rpr_fit_dense_pages"] = sorted(int(page) for page, data in drawings.items() if data.get("dense"))
    drawings_text = json.dumps(drawings)
    if len(drawings_text) > DRAWINGS_JSON_MAX_CHARS:
        # 引擎（Node）一个字符串最长约 512 MB，读不进来会以 cannot read drawings 退出；先说清楚为什么回退
        raise RprEngineFailed(
            "drawings_too_large",
            f"障碍物数据 {len(drawings_text) / 1e6:.0f} MB，超过引擎能读的上限（{DRAWINGS_JSON_MAX_CHARS / 1e6:.0f} MB）",
        )
    (engine_dir / "drawings.json").write_text(drawings_text, encoding="utf-8")
    # 目录条目：原文两行、译文一行放得下的，排在页码那一行（给引擎一份改了框的文档副本）
    engine_document_path = Path(document_path)
    toc_last_line_entries = 0
    if resolve_toc_mode() == TOC_MODE_REFLOW:
        engine_document_path, toc_last_line_entries = toc_entry_layout_document(
            Path(document_path), translated_pages, engine_dir
        )
    diagnostics["rpr_fit_toc_last_line_entries"] = toc_last_line_entries
    effective_visual_profile_path = _prepare_rpr_fit_visual_profile(
        engine_dir=engine_dir,
        document_path=engine_document_path,
        translated_pages=translated_pages,
        page_indices=page_indices,
        visual_profile_path=visual_profile_path,
        drawings=drawings,
        anchor_pdf_path=Path(original_pdf_path)
        if original_pdf_path is not None and Path(original_pdf_path).is_file()
        else source_pdf_path,
    )
    payload = {
        "schema": RPR_FIT_INPUT_SCHEMA,
        "font": {"family": font_family},
        "document_path": str(Path(engine_document_path).resolve()),
        "translations_path": "translations.json",
        "visual_profile_path": str(effective_visual_profile_path.resolve())
        if effective_visual_profile_path is not None and effective_visual_profile_path.is_file()
        else None,
        "drawings_path": "drawings.json",
        "pages": page_indices,
    }
    if payload["visual_profile_path"] is None:
        payload.pop("visual_profile_path")
        payload["visual_profile"] = None
    input_path = engine_dir / "rpr-fit-input.json"
    input_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    def render_pass(out_name: str):
        emit_render_compile_progress(
            current=1,
            total=3,
            message=f"正在用 rpr 引擎测量排版（字号由引擎决定），共 {len(page_indices)} 页",
            payload={"render_stage": "rpr_fit_engine_start", "render_engine": "rpr_fit"},
        )
        (engine_dir / "translations.json").write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
        run = run_engine(runtime, input_path=input_path, out_dir=engine_dir / out_name)
        overlay_pages = _pdf_page_count(run.overlay_pdf)
        if overlay_pages != len(page_indices):
            raise RprEngineFailed(
                "engine_output_invalid",
                f"rpr_fit 叠加层页数 {overlay_pages} 与输入页数 {len(page_indices)} 不一致",
            )
        emit_render_compile_progress(
            current=2,
            total=3,
            message="rpr 引擎测量排版完成，正在合并到底图",
            payload={"render_stage": "rpr_fit_engine_done", "render_engine": "rpr_fit"},
        )

        merge_started = time.perf_counter()
        if background_mode:
            # 只输出 translated_pages 里的页（与 Typst 背景路线一致）：先按页序抽出底图，再把引擎排的页叠上去。
            base_subset = engine_dir / "rpr-fit-base.pdf"
            _extract_page_indices_with_pikepdf(
                source_pdf_path=source_pdf_path,
                output_pdf_path=base_subset,
                page_indices=output_page_indices,
            )
            subset_page_map = RenderPageMap.from_source_page_indices(output_page_indices)
            merge = overlay_pdf_pages_with_pikepdf(
                source_pdf_path=base_subset,
                overlay_pdf_path=run.overlay_pdf,
                output_pdf_path=output_pdf_path,
                source_page_indices=[
                    target_index
                    for page in page_indices
                    if (target_index := subset_page_map.target_page_index_for_source(page)) is not None
                ],
            )
        else:
            # overlay：在渲染源上叠加，其余页原样保留，目录随原件（与 overlay 路线一致）。
            merge = overlay_pdf_pages_with_pikepdf(
                source_pdf_path=source_pdf_path,
                overlay_pdf_path=run.overlay_pdf,
                output_pdf_path=output_pdf_path,
                source_page_indices=page_indices,
            )
        if merge.pages_merged != len(page_indices):
            raise RprEngineFailed("merge_incomplete", f"只合并了 {merge.pages_merged}/{len(page_indices)} 页")
        diagnostics["rpr_merge_elapsed_seconds"] = round(time.perf_counter() - merge_started, 3)
        return run

    def _merge_localized_layout(base_out_dir: Path, patch_out_dir: Path) -> None:
        base_layout_path = base_out_dir / "layout.json"
        patch_layout_path = patch_out_dir / "layout.json"
        if not base_layout_path.is_file() or not patch_layout_path.is_file():
            return
        base_layout = json.loads(base_layout_path.read_text(encoding="utf-8"))
        patch_layout = json.loads(patch_layout_path.read_text(encoding="utf-8"))
        patched_by_index = {
            int(page["index"]): page
            for page in patch_layout.get("pages") or []
            if isinstance(page, dict) and page.get("index") is not None
        }
        merged_pages: list[dict] = []
        seen_indices: set[int] = set()
        for page in base_layout.get("pages") or []:
            idx = int(page["index"])
            seen_indices.add(idx)
            merged_pages.append(patched_by_index.get(idx, page))
        for idx, page in sorted(patched_by_index.items()):
            if idx not in seen_indices:
                merged_pages.append(page)
        base_layout["pages"] = sorted(merged_pages, key=lambda p: int(p["index"]))
        existing_font_keys = {str(f.get("key") or "") for f in base_layout.get("fonts") or [] if isinstance(f, dict)}
        for font in patch_layout.get("fonts") or []:
            if isinstance(font, dict) and str(font.get("key") or "") not in existing_font_keys:
                base_layout.setdefault("fonts", []).append(font)
                existing_font_keys.add(str(font.get("key") or ""))
        patch_math_dir = patch_out_dir / "math"
        if patch_math_dir.is_dir():
            base_math_dir = base_out_dir / "math"
            base_math_dir.mkdir(parents=True, exist_ok=True)
            for svg in patch_math_dir.glob("*.svg"):
                shutil.copy2(svg, base_math_dir / svg.name)
        base_layout_path.write_text(json.dumps(base_layout, ensure_ascii=False), encoding="utf-8")

    def render_localized_pass(out_name: str, subset_pages: list[int]):
        (engine_dir / "translations.json").write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
        subset_input_path = engine_dir / f"rpr-fit-input-{out_name}.json"
        subset_payload = {**payload, "pages": list(subset_pages)}
        subset_input_path.write_text(json.dumps(subset_payload, ensure_ascii=False), encoding="utf-8")
        patch_run = run_engine(runtime, input_path=subset_input_path, out_dir=engine_dir / out_name)
        overlay_pages = _pdf_page_count(patch_run.overlay_pdf)
        if overlay_pages != len(subset_pages):
            raise RprEngineFailed(
                "engine_output_invalid",
                f"rpr_fit 局部重排叠加层页数 {overlay_pages} 与受影响页数 {len(subset_pages)} 不一致",
            )
        patch_base = engine_dir / f"rpr-fit-patch-base-{out_name}.pdf"
        patch_merged = engine_dir / f"rpr-fit-patch-merged-{out_name}.pdf"
        _extract_page_indices_with_pikepdf(
            source_pdf_path=source_pdf_path,
            output_pdf_path=patch_base,
            page_indices=subset_pages,
        )
        patch_merge = overlay_pdf_pages_with_pikepdf(
            source_pdf_path=patch_base,
            overlay_pdf_path=patch_run.overlay_pdf,
            output_pdf_path=patch_merged,
            source_page_indices=list(range(len(subset_pages))),
        )
        if patch_merge.pages_merged != len(subset_pages):
            raise RprEngineFailed("merge_incomplete", f"局部重排只合并了 {patch_merge.pages_merged}/{len(subset_pages)} 页")
        position_of_page = {page: offset for offset, page in output_pages.items()}
        splice_tmp = output_pdf_path.with_name(output_pdf_path.name + ".splice.pdf")
        try:
            with pikepdf.Pdf.open(output_pdf_path) as full_doc, pikepdf.Pdf.open(patch_merged) as patch_doc:
                for patch_idx, source_page_idx in enumerate(subset_pages):
                    target_pos = position_of_page.get(source_page_idx)
                    if target_pos is not None and 0 <= target_pos < len(full_doc.pages):
                        full_doc.pages[target_pos] = patch_doc.pages[patch_idx]
                full_doc.save(
                    splice_tmp,
                    object_stream_mode=pikepdf.ObjectStreamMode.generate,
                    compress_streams=True,
                )
            splice_tmp.replace(output_pdf_path)
        except Exception:
            splice_tmp.unlink(missing_ok=True)
            raise
        _merge_localized_layout(Path(run.overlay_pdf).parent, Path(patch_run.overlay_pdf).parent)
        return patch_run

    run = render_pass("out")
    # 查公式：没排成公式的块改成保留原文、仅局部重排受影响页并合并、盖回原件的那一块
    output_pages = (
        {offset: page for offset, page in enumerate(output_page_indices)} if background_mode else {page: page for page in page_indices}
    )
    bboxes = {
        str(item.get("item_id") or ""): list(item.get("bbox") or [])
        for page_items in translated_pages.values()
        for item in page_items or []
        if isinstance(item, dict)
    }
    first_failed = list((run.report.get("math") or {}).get("failed") or [])
    check_started = time.perf_counter()
    failed = formula_check.failed_formula_items(
        output_pdf_path, output_pages=output_pages, items=items, bboxes=bboxes, mathjax_failed=first_failed
    )
    kept: list[dict] = []
    reflowed_pages: list[int] = []
    if failed and original_pdf_path is not None and Path(original_pdf_path).is_file():
        affected_flows: set[str] = set()
        affected_page_set: set[int] = set()
        for entry in items:
            if str(entry.get("item_id") or "") in failed:
                entry["translated_text"] = ""
                affected_page_set.add(int(entry.get("page_idx") or 0))
                flow = entry.get("flow")
                if isinstance(flow, dict) and flow.get("group"):
                    affected_flows.add(str(flow["group"]))
        if affected_flows:
            for entry in items:
                flow = entry.get("flow")
                if isinstance(flow, dict) and str(flow.get("group") or "") in affected_flows:
                    entry.pop("flow", None)
                    affected_page_set.add(int(entry.get("page_idx") or 0))
        reflowed_pages = [page for page in page_indices if page in affected_page_set]
        if 0 < len(reflowed_pages) < len(page_indices):
            patch_run = render_localized_pass("out-formula-kept", reflowed_pages)
            second_mathjax_failed = list((patch_run.report.get("math") or {}).get("failed") or [])
        else:
            run = render_pass("out-formula-kept")
            second_mathjax_failed = list((run.report.get("math") or {}).get("failed") or [])
        position_of = {page: offset for offset, page in output_pages.items()}
        regions = []
        for entry in items:
            item_id = str(entry.get("item_id") or "")
            if item_id in failed and len(bboxes.get(item_id) or []) == 4:
                page = int(entry.get("page_idx") or 0)
                regions.append((position_of[page], page, bboxes[item_id]))
                kept.append({"item_id": item_id, "page": page + 1, "reasons": failed[item_id]})
        formula_check.restore_original_regions(output_pdf_path, Path(original_pdf_path), regions)
        remaining = formula_check.failed_formula_items(
            output_pdf_path,
            output_pages=output_pages,
            items=items,
            bboxes=bboxes,
            mathjax_failed=second_mathjax_failed,
        )
    else:
        remaining = failed
    diagnostics["rpr_fit_formula_check"] = {
        "elapsed_seconds": round(time.perf_counter() - check_started, 3),
        "mathjax_failed": len(first_failed),
        "kept_origin": kept,
        "reflowed_pages": reflowed_pages,
        "remaining": [{"item_id": item_id, "reasons": reasons} for item_id, reasons in sorted(remaining.items())],
    }
    if background_mode:
        diagnostics["rpr_fit_outline_items"] = _copy_outline(
            original_pdf_path=original_pdf_path,
            source_pdf_path=source_pdf_path,
            output_pdf_path=output_pdf_path,
            output_page_indices=output_page_indices,
        )
    emit_render_compile_progress(
        current=3,
        total=3,
        message="rpr 引擎测量排版渲染完成",
        payload={"render_stage": "rpr_fit_engine_saved", "render_engine": "rpr_fit"},
    )

    report = run.report
    engine_info = dict(report.get("engine") or {})
    # 正文用的字重：引擎报告 font.weight（--pdf-font-weight，细体），没写就是常规体 400
    diagnostics["rpr_fit_pdf_font_weight"] = int((report.get("font") or {}).get("weight") or 400)
    rendered_page_map = (
        RenderPageMap.from_source_page_indices(output_page_indices)
        if background_mode
        else RenderPageMap.from_source_page_indices(range(_pdf_page_count(output_pdf_path)))
    )
    diagnostics["rpr_fit_reader_layout"] = _keep_reader_layout(
        run,
        output_pdf_path,
        engine_info,
        runtime,
        source_pdf_path=source_pdf_path,
        original_pdf_path=original_pdf_path,
        restored_regions=[(int(kept_item["page"]) - 1, bboxes[kept_item["item_id"]]) for kept_item in kept],
        page_map=rendered_page_map,
    )
    fit_payload = build_rpr_fit_fit_report_payload(
        report,
        render_path=f"rpr_fit_{mode}",
        engine_elapsed_seconds=run.elapsed_seconds,
    )
    # 公式：失败数照第一遍算（重排时那些块已经是原文，引擎不会再报），另记哪些块改成了原文、还剩哪些没排成
    fit_payload["math"]["failed"] = first_failed
    fit_payload["math"]["kept_origin"] = kept
    fit_payload["math"]["visible_latex"] = diagnostics["rpr_fit_formula_check"]["remaining"]
    fit_payload["summary"]["math_failed"] = len(first_failed)
    fit_payload["summary"]["math_kept_origin"] = len(kept)
    fit_payload["summary"]["math_visible_latex"] = len(remaining)
    diagnostics.update(record_fit_report_payload(fit_payload, elapsed=run.elapsed_seconds))
    diagnostics.update(
        {
            "render_engine": "rpr_fit",
            "rpr_engine_version": str(engine_info.get("version") or runtime.engine_version or ""),
            "rpr_engine_commit": str(engine_info.get("commit") or ""),
            "rpr_node_version": runtime.node_version,
            "rpr_engine_elapsed_seconds": round(run.elapsed_seconds, 3),
            "rpr_engine_timings": dict(report.get("timings") or {}),
            "rpr_fit_invariants": dict(report.get("invariants") or {}),
            "rpr_fit_body_font": dict(report.get("body_font") or {}),
            "rpr_work_dir": str(engine_dir),
            "rpr_pages": len(page_indices),
            "rpr_fit_untranslated_pages": len(output_page_indices) - len(page_indices),
            "rpr_fit_summary": {
                key: value
                for key, value in fit_payload.get("summary", {}).items()
                if not key.endswith("_item_ids")
            },
            "background_total_elapsed_seconds": time.perf_counter() - total_started,
        }
    )
    return diagnostics


__all__ = [
    "RPR_FIT_BACKGROUND_MODES",
    "RPR_FIT_SUPPORTED_MODES",
    "build_book_rpr_fit_pdf",
]
