from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from concurrent.futures import as_completed
from dataclasses import dataclass
import os
from pathlib import Path
import time

import fitz
import pikepdf
from pikepdf import Name

from services.rendering.source_cleanup.pdf.stream_engine import strip_bbox_text_from_page
from services.rendering.source_cleanup.types import BBoxTextStripResult

_DEFAULT_STRIP_BBOX_TEXT_FROM_PAGE = strip_bbox_text_from_page


BBOX_TEXT_STRIP_PARALLEL_PAGE_THRESHOLD = 12
BBOX_TEXT_STRIP_PARALLEL_MAX_WORKERS = 6
BBOX_TEXT_STRIP_PAGES_PER_WORKER = 6


@dataclass
class _ApplyTimings:
    elapsed: float = 0.0
    make_stream_elapsed: float = 0.0
    assign_elapsed: float = 0.0
    top_pages: list[tuple[int, int, float]] | None = None


def strip_bbox_text_rects_from_pdf_copy(
    *,
    source_pdf_path: Path,
    output_pdf_path: Path,
    page_rects: dict[int, list[fitz.Rect]],
    page_protected_rects: dict[int, list[fitz.Rect]] | None = None,
    recurse_forms: bool | None = None,
    skip_form_xobject_pages: bool = False,
    skipped_complex: int = 0,
    skipped_no_text_overlap: int = 0,
    skipped_visual_background: int = 0,
    skipped_complex_page_indices: frozenset[int] = frozenset(),
    skipped_no_text_overlap_page_indices: frozenset[int] = frozenset(),
    skipped_visual_background_page_indices: frozenset[int] = frozenset(),
    pre_skipped_form_xobject_page_indices: frozenset[int] = frozenset(),
    pre_strip_no_effect_page_indices: frozenset[int] = frozenset(),
    candidate_elapsed: float = 0.0,
    candidate_source: str = "unknown",
    max_elapsed_seconds: float | None = None,
) -> BBoxTextStripResult:
    page_protected_rects = page_protected_rects or {}
    if not page_rects:
        return BBoxTextStripResult(
            changed=False,
            pages_skipped_complex=skipped_complex,
            pages_skipped_no_text_overlap=skipped_no_text_overlap,
            pages_skipped_visual_background=skipped_visual_background,
            pages_skipped_form_xobject=len(pre_skipped_form_xobject_page_indices),
            pages_strip_no_effect=len(pre_strip_no_effect_page_indices),
            skipped_complex_page_indices=frozenset(skipped_complex_page_indices),
            skipped_no_text_overlap_page_indices=frozenset(skipped_no_text_overlap_page_indices),
            skipped_visual_background_page_indices=frozenset(skipped_visual_background_page_indices),
            skipped_form_xobject_page_indices=frozenset(pre_skipped_form_xobject_page_indices),
            strip_no_effect_page_indices=frozenset(pre_strip_no_effect_page_indices),
        )

    output_pdf_path = Path(output_pdf_path)
    output_pdf_path.parent.mkdir(parents=True, exist_ok=True)
    output_pdf_path.unlink(missing_ok=True)

    pages_changed = 0
    attempted_page_indices = set(page_rects)
    changed_page_indices: set[int] = set()
    removed_total = 0
    forms_changed_total = 0
    open_elapsed = 0.0
    parse_elapsed = 0.0
    apply_timings = _ApplyTimings()
    save_elapsed = 0.0
    close_elapsed = 0.0
    skipped_form_xobject_page_indices: frozenset[int] = frozenset()
    effective_recurse_forms = True if recurse_forms is None else recurse_forms
    deadline = _deadline_from_budget(max_elapsed_seconds)
    open_started = time.perf_counter()
    pdf = pikepdf.Pdf.open(source_pdf_path)
    open_elapsed = time.perf_counter() - open_started
    cid_cover_fallback_rects_by_page: dict[int, list[tuple[float, float, float, float]]] = {}
    try:
        runtime_page_results, parse_elapsed, runtime_skipped_form_xobject_page_indices, chunk_timings = _strip_pages(
            source_pdf_path=source_pdf_path,
            pdf=pdf,
            page_rects=page_rects,
            page_protected_rects=page_protected_rects,
            recurse_forms=effective_recurse_forms,
            skip_form_xobject_pages=skip_form_xobject_pages,
            deadline=deadline,
            cover_fallback_rects_out=cid_cover_fallback_rects_by_page,
        )
        page_results = list(runtime_page_results)
        skipped_form_xobject_page_indices = frozenset(
            pre_skipped_form_xobject_page_indices
            | runtime_skipped_form_xobject_page_indices
        )
        (
            pages_changed,
            removed_total,
            forms_changed_total,
            changed_page_indices,
            apply_timings,
        ) = _apply_page_results(pdf, page_results)

        normalized_cid_fallback = {
            int(page_idx): tuple(rects)
            for page_idx, rects in cid_cover_fallback_rects_by_page.items()
            if rects
        }
        cid_fallback_pages = frozenset(normalized_cid_fallback)

        if pages_changed <= 0:
            output_pdf_path.unlink(missing_ok=True)
            return BBoxTextStripResult(
                changed=False,
                pages_skipped_complex=skipped_complex,
                pages_skipped_no_text_overlap=skipped_no_text_overlap,
                pages_skipped_visual_background=skipped_visual_background,
                pages_skipped_form_xobject=len(skipped_form_xobject_page_indices),
                pages_strip_no_effect=len(attempted_page_indices | pre_strip_no_effect_page_indices),
                skipped_complex_page_indices=frozenset(skipped_complex_page_indices),
                skipped_no_text_overlap_page_indices=frozenset(skipped_no_text_overlap_page_indices),
                skipped_visual_background_page_indices=frozenset(skipped_visual_background_page_indices),
                skipped_form_xobject_page_indices=skipped_form_xobject_page_indices,
                strip_no_effect_page_indices=frozenset(attempted_page_indices | pre_strip_no_effect_page_indices),
                cid_cover_fallback_page_indices=cid_fallback_pages,
                cid_cover_fallback_rects_by_page=normalized_cid_fallback,
            )

        save_started = time.perf_counter()
        _save_pdf_atomic(pdf, output_pdf_path)
        save_elapsed = time.perf_counter() - save_started
    finally:
        close_started = time.perf_counter()
        pdf.close()
        close_elapsed = time.perf_counter() - close_started

    top_apply_pages = _format_top_apply_pages(apply_timings.top_pages or [])
    top_chunks = _format_top_chunks(chunk_timings)
    strip_no_effect_page_indices = frozenset(
        (attempted_page_indices - changed_page_indices) | pre_strip_no_effect_page_indices
    )
    print(
        f"bbox text strip: mode=strip pages={pages_changed} text_show_ops={removed_total} "
        f"forms={forms_changed_total} skipped_complex_pages={skipped_complex} "
        f"skipped_no_text_overlap_pages={skipped_no_text_overlap} "
        f"skipped_visual_background_pages={skipped_visual_background} "
        f"skipped_form_xobject_pages={len(skipped_form_xobject_page_indices)} "
        f"strip_no_effect_pages={len(strip_no_effect_page_indices)} "
        f"candidate_source={candidate_source} candidates={candidate_elapsed:.2f}s open={open_elapsed:.2f}s "
        f"rewrite={parse_elapsed:.2f}s apply={apply_timings.elapsed:.2f}s "
        f"make_stream={apply_timings.make_stream_elapsed:.2f}s assign={apply_timings.assign_elapsed:.2f}s "
        f"save={save_elapsed:.2f}s close={close_elapsed:.2f}s "
        f"top_apply_pages={top_apply_pages} top_chunks={top_chunks} "
        f"output={output_pdf_path}",
        flush=True,
    )
    return BBoxTextStripResult(
        changed=True,
        output_pdf_path=output_pdf_path,
        pages_changed=pages_changed,
        text_show_ops_removed=removed_total,
        pages_skipped_complex=skipped_complex,
        pages_skipped_no_text_overlap=skipped_no_text_overlap,
        pages_skipped_visual_background=skipped_visual_background,
        pages_skipped_form_xobject=len(skipped_form_xobject_page_indices),
        pages_strip_no_effect=len(strip_no_effect_page_indices),
        forms_changed=forms_changed_total,
        changed_page_indices=frozenset(changed_page_indices),
        skipped_complex_page_indices=frozenset(skipped_complex_page_indices),
        skipped_no_text_overlap_page_indices=frozenset(skipped_no_text_overlap_page_indices),
        skipped_visual_background_page_indices=frozenset(skipped_visual_background_page_indices),
        skipped_form_xobject_page_indices=skipped_form_xobject_page_indices,
        strip_no_effect_page_indices=strip_no_effect_page_indices,
        cid_cover_fallback_page_indices=cid_fallback_pages,
        cid_cover_fallback_rects_by_page=normalized_cid_fallback,
    )


def _deadline_from_budget(max_elapsed_seconds: float | None) -> float | None:
    if max_elapsed_seconds is None or max_elapsed_seconds <= 0:
        return None
    return time.perf_counter() + float(max_elapsed_seconds)


def _save_pdf_atomic(pdf: pikepdf.Pdf, output_pdf_path: Path) -> None:
    """Save via a short-lived sibling temp file, then replace.

    Helps on Windows when:
    - parent must exist (mkdir already done by caller)
    - qpdf/pikepdf write-temp next to destination fails with opaque FileNotFoundError
    """
    output_pdf_path = Path(output_pdf_path)
    output_pdf_path.parent.mkdir(parents=True, exist_ok=True)
    # Short temp name in the same directory (avoid compounding long titles).
    tmp_path = output_pdf_path.parent / f".{os.getpid()}-{output_pdf_path.stem[:12]}.tmp.pdf"
    # If even that is long, fall back to a fixed short name.
    if len(str(tmp_path)) > 240 and os.name == "nt":
        tmp_path = output_pdf_path.parent / f".rpsave-{os.getpid()}.tmp.pdf"
    try:
        pdf.save(
            tmp_path,
            object_stream_mode=pikepdf.ObjectStreamMode.generate,
            compress_streams=True,
            recompress_flate=False,
        )
        tmp_path.replace(output_pdf_path)
    except FileNotFoundError as exc:
        tmp_path.unlink(missing_ok=True)
        raise FileNotFoundError(
            f"Failed to save cleaned PDF (path may be too long or missing): {output_pdf_path}"
        ) from exc
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _apply_page_results(
    pdf: pikepdf.Pdf,
    page_results: list[tuple[int, bytes | None, int, int]],
) -> tuple[int, int, int, set[int], _ApplyTimings]:
    started = time.perf_counter()
    pages_changed = 0
    removed_total = 0
    forms_changed_total = 0
    changed_page_indices: set[int] = set()
    make_stream_elapsed = 0.0
    assign_elapsed = 0.0
    page_apply_timings: list[tuple[int, int, float]] = []

    for page_idx, content_stream, removed, forms_changed in page_results:
        page_started = time.perf_counter()
        forms_changed_total += forms_changed
        if not content_stream or removed <= 0:
            if forms_changed > 0:
                pages_changed += 1
                changed_page_indices.add(page_idx)
                removed_total += removed
            page_apply_timings.append((page_idx, 0, time.perf_counter() - page_started))
            continue

        make_stream_started = time.perf_counter()
        stream = pdf.make_stream(content_stream)
        make_stream_elapsed += time.perf_counter() - make_stream_started

        assign_started = time.perf_counter()
        pdf.pages[page_idx].obj[Name("/Contents")] = stream
        assign_elapsed += time.perf_counter() - assign_started

        pages_changed += 1
        changed_page_indices.add(page_idx)
        removed_total += removed
        page_apply_timings.append((page_idx, len(content_stream), time.perf_counter() - page_started))

    page_apply_timings.sort(key=lambda item: item[2], reverse=True)
    return (
        pages_changed,
        removed_total,
        forms_changed_total,
        changed_page_indices,
        _ApplyTimings(
            elapsed=time.perf_counter() - started,
            make_stream_elapsed=make_stream_elapsed,
            assign_elapsed=assign_elapsed,
            top_pages=page_apply_timings[:5],
        ),
    )


def _format_top_apply_pages(page_timings: list[tuple[int, int, float]]) -> str:
    if not page_timings:
        return "-"
    return ",".join(
        f"p{page_idx + 1}:{content_size}b/{elapsed:.2f}s"
        for page_idx, content_size, elapsed in page_timings
    )


def _strip_pages(
    *,
    source_pdf_path: Path,
    pdf: pikepdf.Pdf,
    page_rects: dict[int, list[fitz.Rect]],
    page_protected_rects: dict[int, list[fitz.Rect]],
    recurse_forms: bool,
    skip_form_xobject_pages: bool,
    deadline: float | None,
    cover_fallback_rects_out: dict[int, list[tuple[float, float, float, float]]] | None = None,
) -> tuple[list[tuple[int, bytes | None, int, int]], float, frozenset[int], list[tuple[int, int, float]]]:
    if len(page_rects) < BBOX_TEXT_STRIP_PARALLEL_PAGE_THRESHOLD:
        started = time.perf_counter()
        skipped_form_pages: set[int] = set()
        results: list[tuple[int, bytes | None, int, int]] = []
        for page_idx, rects in page_rects.items():
            if deadline is not None and time.perf_counter() >= deadline:
                results.append((page_idx, None, 0, 0))
                continue
            page_fallbacks: list[tuple[float, float, float, float]] = []
            results.append(
                _strip_page_or_skip_form_page(
                    pdf=pdf,
                    page_idx=page_idx,
                    rects=rects,
                    protected_rects=page_protected_rects.get(page_idx, []),
                    recurse_forms=recurse_forms,
                    skip_form_xobject_pages=skip_form_xobject_pages,
                    skipped_form_pages=skipped_form_pages,
                    cover_fallback_rects=page_fallbacks,
                )
            )
            if page_fallbacks and cover_fallback_rects_out is not None:
                cover_fallback_rects_out.setdefault(page_idx, []).extend(page_fallbacks)
        return results, time.perf_counter() - started, frozenset(skipped_form_pages), []

    worker_count = _parallel_worker_count(len(page_rects))
    if worker_count <= 1:
        started = time.perf_counter()
        skipped_form_pages: set[int] = set()
        results = []
        for page_idx, rects in page_rects.items():
            if deadline is not None and time.perf_counter() >= deadline:
                results.append((page_idx, None, 0, 0))
                continue
            page_fallbacks = []
            results.append(
                _strip_page_or_skip_form_page(
                    pdf=pdf,
                    page_idx=page_idx,
                    rects=rects,
                    protected_rects=page_protected_rects.get(page_idx, []),
                    recurse_forms=recurse_forms,
                    skip_form_xobject_pages=skip_form_xobject_pages,
                    skipped_form_pages=skipped_form_pages,
                    cover_fallback_rects=page_fallbacks,
                )
            )
            if page_fallbacks and cover_fallback_rects_out is not None:
                cover_fallback_rects_out.setdefault(page_idx, []).extend(page_fallbacks)
        return results, time.perf_counter() - started, frozenset(skipped_form_pages), []

    started = time.perf_counter()
    results_by_page: dict[int, tuple[int, bytes | None, int, int]] = {}
    plain_page_rects: dict[int, list[fitz.Rect]] = {}
    form_page_rects: dict[int, list[fitz.Rect]] = {}
    skipped_form_pages: set[int] = set()
    for page_idx, rects in page_rects.items():
        if recurse_forms and _page_has_form_xobjects(pdf, page_idx):
            if skip_form_xobject_pages:
                skipped_form_pages.add(page_idx)
                plain_page_rects[page_idx] = rects
            else:
                form_page_rects[page_idx] = rects
        else:
            plain_page_rects[page_idx] = rects

    chunk_timings: list[tuple[int, int, float]] = []
    if plain_page_rects and (deadline is None or time.perf_counter() < deadline):
        page_chunks = _page_chunks(pdf, plain_page_rects, page_protected_rects, worker_count)
        deadline_epoch = (
            None
            if deadline is None
            else time.time() + max(0.0, deadline - time.perf_counter())
        )
        executor = ProcessPoolExecutor(max_workers=worker_count)
        timed_out = False
        try:
            futures = [
                executor.submit(_strip_page_chunk_worker, str(source_pdf_path), chunk, deadline_epoch)
                for chunk in page_chunks
            ]
            initial_remaining = None if deadline is None else max(0.0, deadline - time.perf_counter())
            try:
                for future in as_completed(futures, timeout=initial_remaining):
                    remaining = None if deadline is None else max(0.0, deadline - time.perf_counter())
                    worker_payload = future.result(timeout=remaining)
                    if len(worker_payload) == 5:
                        worker_results, page_count, weight, elapsed, worker_fallbacks = worker_payload
                    else:
                        worker_results, page_count, weight, elapsed = worker_payload
                        worker_fallbacks = {}
                    chunk_timings.append((page_count, weight, elapsed))
                    for page_idx, content_stream, removed, forms_changed in worker_results:
                        results_by_page[page_idx] = (page_idx, content_stream, removed, forms_changed)
                    if worker_fallbacks and cover_fallback_rects_out is not None:
                        for page_idx, rects in worker_fallbacks.items():
                            if rects:
                                cover_fallback_rects_out.setdefault(int(page_idx), []).extend(rects)
            except FuturesTimeoutError:
                timed_out = True
                for future in futures:
                    future.cancel()
        finally:
            executor.shutdown(wait=not timed_out, cancel_futures=timed_out)
    if form_page_rects:
        if skip_form_xobject_pages:
            skipped_form_pages.update(form_page_rects)
        else:
            for page_idx, rects in form_page_rects.items():
                if deadline is not None and time.perf_counter() >= deadline:
                    skipped_form_pages.add(page_idx)
                    continue
                page_fallbacks = []
                results_by_page[page_idx] = _strip_page_in_open_pdf(
                    pdf=pdf,
                    page_idx=page_idx,
                    rects=rects,
                    protected_rects=page_protected_rects.get(page_idx, []),
                    recurse_forms=recurse_forms,
                    cover_fallback_rects=page_fallbacks,
                )
                if page_fallbacks and cover_fallback_rects_out is not None:
                    cover_fallback_rects_out.setdefault(page_idx, []).extend(page_fallbacks)
    for page_idx in set(page_rects) - set(results_by_page):
        results_by_page[page_idx] = (page_idx, None, 0, 0)
    results = [results_by_page[page_idx] for page_idx in page_rects]
    return results, time.perf_counter() - started, frozenset(skipped_form_pages), chunk_timings


def _strip_page_or_skip_form_page(
    *,
    pdf: pikepdf.Pdf,
    page_idx: int,
    rects: list[fitz.Rect],
    protected_rects: list[fitz.Rect],
    recurse_forms: bool,
    skip_form_xobject_pages: bool,
    skipped_form_pages: set[int],
    cover_fallback_rects: list[tuple[float, float, float, float]] | None = None,
) -> tuple[int, bytes | None, int, int]:
    if recurse_forms and skip_form_xobject_pages and _page_has_form_xobjects(pdf, page_idx):
        skipped_form_pages.add(page_idx)
        return _strip_page_in_open_pdf(
            pdf=pdf,
            page_idx=page_idx,
            rects=rects,
            protected_rects=protected_rects,
            recurse_forms=False,
            cover_fallback_rects=cover_fallback_rects,
        )
    return _strip_page_in_open_pdf(
        pdf=pdf,
        page_idx=page_idx,
        rects=rects,
        protected_rects=protected_rects,
        recurse_forms=recurse_forms,
        cover_fallback_rects=cover_fallback_rects,
    )


def _strip_page_in_open_pdf(
    *,
    pdf: pikepdf.Pdf,
    page_idx: int,
    rects: list[fitz.Rect],
    protected_rects: list[fitz.Rect],
    recurse_forms: bool,
    cover_fallback_rects: list[tuple[float, float, float, float]] | None = None,
) -> tuple[int, bytes | None, int, int]:
    kwargs: dict[str, object] = {
        "pdf": pdf,
        "protected_rects": protected_rects,
        "recurse_forms": recurse_forms,
    }
    if strip_bbox_text_from_page is _DEFAULT_STRIP_BBOX_TEXT_FROM_PAGE and cover_fallback_rects is not None:
        kwargs["cover_fallback_rects"] = cover_fallback_rects
    content_stream, removed, forms_changed = strip_bbox_text_from_page(
        pdf.pages[page_idx],
        rects,
        **kwargs,
    )
    return page_idx, content_stream, removed, forms_changed


def _strip_page_chunk_worker(
    source_pdf_path: str,
    chunk: list[tuple[int, int, tuple[tuple[float, float, float, float], ...], tuple[tuple[float, float, float, float], ...]]],
    deadline_epoch: float | None = None,
) -> tuple[
    list[tuple[int, bytes | None, int, int]],
    int,
    int,
    float,
    dict[int, list[tuple[float, float, float, float]]],
]:
    started = time.perf_counter()
    results: list[tuple[int, bytes | None, int, int]] = []
    fallbacks_by_page: dict[int, list[tuple[float, float, float, float]]] = {}
    with pikepdf.Pdf.open(source_pdf_path) as pdf:
        for page_idx, _weight, rects, protected_rects in chunk:
            if deadline_epoch is not None and time.time() >= deadline_epoch:
                results.append((page_idx, None, 0, 0))
                continue
            page_fallbacks: list[tuple[float, float, float, float]] = []
            content_stream, removed, forms_changed = strip_bbox_text_from_page(
                pdf.pages[page_idx],
                [fitz.Rect(rect) for rect in rects],
                pdf=pdf,
                protected_rects=[fitz.Rect(rect) for rect in protected_rects],
                recurse_forms=False,
                cover_fallback_rects=page_fallbacks,
            )
            if page_fallbacks:
                fallbacks_by_page[page_idx] = page_fallbacks
            results.append((page_idx, content_stream, removed, forms_changed))
    return (
        results,
        len(chunk),
        sum(weight for _page_idx, weight, _rects, _protected_rects in chunk),
        time.perf_counter() - started,
        fallbacks_by_page,
    )


def _parallel_worker_count(page_count: int) -> int:
    raw = str(os.environ.get("RETAIN_BBOX_TEXT_STRIP_WORKERS", "") or "").strip()
    if raw:
        try:
            return max(1, int(raw))
        except ValueError:
            pass
    cpu_count = os.cpu_count() or 1
    page_limited_workers = max(1, (page_count + BBOX_TEXT_STRIP_PAGES_PER_WORKER - 1) // BBOX_TEXT_STRIP_PAGES_PER_WORKER)
    return max(1, min(BBOX_TEXT_STRIP_PARALLEL_MAX_WORKERS, cpu_count, page_count, page_limited_workers))


def _rect_tuples(rects: list[fitz.Rect]) -> tuple[tuple[float, float, float, float], ...]:
    return tuple((float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1)) for rect in rects)


def _page_chunks(
    pdf: pikepdf.Pdf,
    page_rects: dict[int, list[fitz.Rect]],
    page_protected_rects: dict[int, list[fitz.Rect]],
    worker_count: int,
) -> list[list[tuple[int, int, tuple[tuple[float, float, float, float], ...], tuple[tuple[float, float, float, float], ...]]]]:
    chunks: list[list[tuple[int, int, tuple[tuple[float, float, float, float], ...], tuple[tuple[float, float, float, float], ...]]]] = [
        [] for _ in range(max(1, worker_count))
    ]
    chunk_weights = [0 for _ in chunks]
    page_weights = {
        page_idx: _page_content_stream_weight(pdf, page_idx)
        for page_idx in page_rects
    }
    for page_idx, rects in sorted(page_rects.items(), key=lambda item: page_weights[item[0]], reverse=True):
        chunk_index = min(range(len(chunks)), key=lambda index: chunk_weights[index])
        chunks[chunk_index].append(
            (
                page_idx,
                page_weights[page_idx],
                _rect_tuples(rects),
                _rect_tuples(page_protected_rects.get(page_idx, [])),
            )
        )
        chunk_weights[chunk_index] += page_weights[page_idx]
    return [chunk for chunk in chunks if chunk]


def _format_top_chunks(chunk_timings: list[tuple[int, int, float]]) -> str:
    if not chunk_timings:
        return "-"
    return ",".join(
        f"{page_count}p/{weight}b/{elapsed:.2f}s"
        for page_count, weight, elapsed in sorted(chunk_timings, key=lambda item: item[2], reverse=True)[:5]
    )


def _page_content_stream_weight(pdf: pikepdf.Pdf, page_idx: int) -> int:
    try:
        contents = pdf.pages[page_idx].obj.get(Name("/Contents"))
    except Exception:
        return 1
    total = 0
    for stream in _content_stream_objects(contents):
        try:
            total += len(stream.read_bytes())
        except Exception:
            total += _stream_declared_length(stream)
    return max(total, 1)


def _content_stream_objects(contents: object) -> list[object]:
    if contents is None:
        return []
    if isinstance(contents, pikepdf.Array):
        return list(contents)
    return [contents]


def _stream_declared_length(stream: object) -> int:
    try:
        return max(int(stream.get(Name("/Length"))), 1)
    except Exception:
        return 1


def _page_has_form_xobjects(pdf: pikepdf.Pdf, page_idx: int) -> bool:
    try:
        page = pdf.pages[page_idx]
        resources = page.obj.get(Name("/Resources"))
        if resources is None:
            return False
        xobjects = resources.get(Name("/XObject"))
        if xobjects is None:
            return False
        for xobject in xobjects.values():
            if str(xobject.get(Name("/Subtype"))) == "/Form":
                return True
    except Exception:
        return True
    return False
