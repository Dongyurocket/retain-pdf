from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

import fitz


PagePair = tuple[int | None, int | None]
_PAGE_RANGE_PART_RE = re.compile(r"^\s*(\d+)(?:\s*-\s*(\d+))?\s*$")


def _parse_page_ranges_string(raw: str, *, source_page_count: int) -> list[int] | None:
    text = str(raw or "").strip()
    if not text:
        return None
    indices: list[int] = []
    seen: set[int] = set()
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        match = _PAGE_RANGE_PART_RE.match(part)
        if not match:
            return None
        start_one = int(match.group(1))
        end_one = int(match.group(2) or match.group(1))
        if start_one < 1 or end_one < start_one:
            return None
        for one_based in range(start_one, end_one + 1):
            zero_based = one_based - 1
            if 0 <= zero_based < source_page_count and zero_based not in seen:
                seen.add(zero_based)
                indices.append(zero_based)
    return indices or None


def _extract_source_indices_from_metadata(payload: Any, *, source_page_count: int) -> list[int] | None:
    if isinstance(payload, list):
        if not payload:
            return None
        if all(isinstance(item, int) and not isinstance(item, bool) for item in payload):
            return [int(item) for item in payload]
        return None
    if not isinstance(payload, dict):
        return None

    for key in ("source_page_indices", "page_indices", "selected_pages"):
        value = payload.get(key)
        if isinstance(value, list) and value and all(isinstance(item, int) and not isinstance(item, bool) for item in value):
            return [int(item) for item in value]

    pages = payload.get("pages")
    if isinstance(pages, list) and pages:
        if all(isinstance(item, int) and not isinstance(item, bool) for item in pages):
            return [int(item) for item in pages]
        extracted: list[int] = []
        for entry in pages:
            if isinstance(entry, dict) and entry.get("page_index") is not None:
                try:
                    extracted.append(int(entry["page_index"]))
                except (TypeError, ValueError):
                    return None
        if extracted and len(extracted) == len(pages):
            return extracted

    if isinstance(payload.get("page_ranges"), str):
        parsed = _parse_page_ranges_string(payload["page_ranges"], source_page_count=source_page_count)
        if parsed:
            return parsed

    params = payload.get("params")
    if isinstance(params, dict):
        nested = _extract_source_indices_from_metadata(params, source_page_count=source_page_count)
        if nested:
            return nested
        start_page = params.get("start_page")
        end_page = params.get("end_page")
        if start_page is not None and end_page is not None:
            try:
                start_idx = int(start_page)
                end_idx = int(end_page)
            except (TypeError, ValueError):
                return None
            if end_idx < 0:
                end_idx = source_page_count
            if 0 <= start_idx < end_idx <= source_page_count:
                return list(range(start_idx, end_idx))

    if payload.get("start_page") is not None and payload.get("end_page") is not None:
        try:
            start_idx = int(payload["start_page"])
            end_idx = int(payload["end_page"])
        except (TypeError, ValueError):
            return None
        if end_idx < 0:
            end_idx = source_page_count
        if 0 <= start_idx < end_idx <= source_page_count:
            return list(range(start_idx, end_idx))
    return None


def _parse_explicit_page_map(
    page_map: list[int] | dict[Any, Any] | list[tuple[int, int]] | Path | str,
    *,
    source_page_count: int,
    translated_page_count: int,
) -> list[PagePair]:
    data: Any = page_map
    if isinstance(page_map, Path):
        data = json.loads(page_map.read_text(encoding="utf-8"))
    elif isinstance(page_map, str):
        raw = page_map.strip()
        if not raw:
            raise ValueError("page_map must not be empty")
        if raw.startswith(("[", "{")):
            data = json.loads(raw)
        else:
            candidate_path = Path(raw)
            if not candidate_path.is_file():
                raise ValueError(f"page_map file not found or invalid JSON: {page_map}")
            data = json.loads(candidate_path.read_text(encoding="utf-8"))

    pairs: list[tuple[int, int]] = []
    if isinstance(data, list):
        if not data:
            raise ValueError("page_map list must not be empty")
        if all(isinstance(item, int) and not isinstance(item, bool) for item in data):
            if len(data) != translated_page_count:
                raise ValueError(
                    f"page_map length ({len(data)}) does not match translated PDF page count ({translated_page_count})"
                )
            pairs = [(int(src), trans_idx) for trans_idx, src in enumerate(data)]
        elif all(isinstance(item, (list, tuple)) and len(item) == 2 for item in data):
            pairs = [(int(src), int(trans)) for src, trans in data]
        else:
            raise ValueError("page_map list must contain 0-based source page indices or [source, translated] pairs")
    elif isinstance(data, dict):
        if isinstance(data.get("page_pairs"), list):
            raw_pairs = data["page_pairs"]
            if not raw_pairs or not all(isinstance(item, (list, tuple)) and len(item) == 2 for item in raw_pairs):
                raise ValueError("page_map.page_pairs must be a non-empty list of [source, translated] pairs")
            pairs = [(int(src), int(trans)) for src, trans in raw_pairs]
        else:
            extracted = _extract_source_indices_from_metadata(data, source_page_count=source_page_count)
            if extracted is not None:
                if len(extracted) != translated_page_count:
                    raise ValueError(
                        f"page_map metadata pages ({len(extracted)}) do not match translated PDF page count ({translated_page_count})"
                    )
                pairs = [(src, trans_idx) for trans_idx, src in enumerate(extracted)]
            else:
                if not data:
                    raise ValueError("page_map dict must not be empty")
                parsed_mapping: list[tuple[int, int]] = []
                for raw_src, raw_trans in data.items():
                    try:
                        src_idx = int(raw_src)
                        trans_idx = int(raw_trans)
                    except (TypeError, ValueError) as exc:
                        raise ValueError(f"invalid page_map entry {raw_src!r}: {raw_trans!r}") from exc
                    parsed_mapping.append((src_idx, trans_idx))
                parsed_mapping.sort(key=lambda item: (item[1], item[0]))
                pairs = parsed_mapping
    else:
        raise ValueError(f"unsupported page_map type: {type(data).__name__}")

    for src_idx, trans_idx in pairs:
        if not (0 <= src_idx < source_page_count):
            raise ValueError(f"page_map source page index {src_idx} out of range (0..{source_page_count - 1})")
        if not (0 <= trans_idx < translated_page_count):
            raise ValueError(f"page_map translated page index {trans_idx} out of range (0..{translated_page_count - 1})")
    return [(src_idx, trans_idx) for src_idx, trans_idx in pairs]


def _candidate_metadata_paths(source_pdf: Path, translated_pdf: Path) -> list[Path]:
    t_dir = translated_pdf.parent
    s_dir = source_pdf.parent
    roots: list[Path] = []
    for candidate_root in (t_dir.parent, s_dir.parent, t_dir, s_dir):
        if candidate_root not in roots:
            roots.append(candidate_root)

    candidates: list[Path] = []
    seen: set[Path] = set()

    def add(path: Path) -> None:
        if path not in seen and path.is_file():
            seen.add(path)
            candidates.append(path)

    # 1. translation-manifest.json (most authoritative for rendered translated pages)
    for root in roots:
        add(root / "translation-manifest.json")
        add(root / "translated" / "translation-manifest.json")
        add(root / "translations" / "translation-manifest.json")

    # 2. normalized document.v1.json
    for root in roots:
        add(root / "document.v1.json")
        add(root / "ocr" / "normalized" / "document.v1.json")

    # 3. stage specs
    spec_names = (
        "render_stage_spec.json",
        "render-stage-spec.json",
        "render.stage.json",
        "book_stage_spec.json",
        "book-stage-spec.json",
        "book.stage.json",
        "stage_spec.json",
        "stage-spec.json",
    )
    for root in roots:
        for name in spec_names:
            add(root / name)
            add(root / "specs" / name)
        specs_dir = root / "specs"
        if specs_dir.is_dir():
            for spec_file in sorted(specs_dir.glob("*.json")):
                add(spec_file)
    return candidates


def _autodetect_source_indices(
    source_pdf: Path,
    translated_pdf: Path,
    *,
    source_page_count: int,
    translated_page_count: int,
) -> list[int] | None:
    # Avoid double-mapping when source_pdf already has the same page count as translated_pdf
    # (full-book, single-page, or already-sliced source PDF).
    if translated_page_count >= source_page_count:
        return None
    for candidate in _candidate_metadata_paths(source_pdf, translated_pdf):
        try:
            payload = json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        indices = _extract_source_indices_from_metadata(payload, source_page_count=source_page_count)
        if not indices or len(indices) != translated_page_count:
            continue
        if len(set(indices)) != len(indices):
            continue
        if all(0 <= idx < source_page_count for idx in indices):
            return indices
    return None


def resolve_side_by_side_page_pairs(
    source_pdf: Path,
    translated_pdf: Path,
    *,
    source_page_count: int,
    translated_page_count: int,
    page_map: list[int] | dict[Any, Any] | list[tuple[int, int]] | Path | str | None = None,
) -> list[PagePair]:
    if page_map is not None:
        return _parse_explicit_page_map(
            page_map,
            source_page_count=source_page_count,
            translated_page_count=translated_page_count,
        )
    detected = _autodetect_source_indices(
        source_pdf,
        translated_pdf,
        source_page_count=source_page_count,
        translated_page_count=translated_page_count,
    )
    if detected is not None:
        return [(src_idx, trans_idx) for trans_idx, src_idx in enumerate(detected)]
    page_count = max(source_page_count, translated_page_count)
    return [
        (
            page_index if page_index < source_page_count else None,
            page_index if page_index < translated_page_count else None,
        )
        for page_index in range(page_count)
    ]


def build_side_by_side_pdf(
    source_pdf: Path,
    translated_pdf: Path,
    output_pdf: Path,
    *,
    page_map: list[int] | dict[Any, Any] | list[tuple[int, int]] | Path | str | None = None,
) -> list[PagePair]:
    with fitz.open(source_pdf) as source_doc, fitz.open(translated_pdf) as translated_doc:
        if source_doc.page_count < 1:
            raise RuntimeError(f"source pdf has no pages: {source_pdf}")
        if translated_doc.page_count < 1:
            raise RuntimeError(f"translated pdf has no pages: {translated_pdf}")
        pairs = resolve_side_by_side_page_pairs(
            source_pdf,
            translated_pdf,
            source_page_count=source_doc.page_count,
            translated_page_count=translated_doc.page_count,
            page_map=page_map,
        )
        output_pdf.parent.mkdir(parents=True, exist_ok=True)
        with fitz.open() as out_doc:
            for source_index, translated_index in pairs:
                source_rect = _page_rect(source_doc, source_index)
                translated_rect = _page_rect(translated_doc, translated_index)
                if source_rect is None and translated_rect is None:
                    continue
                left_width = source_rect.width if source_rect is not None else translated_rect.width
                right_width = translated_rect.width if translated_rect is not None else source_rect.width
                page_height = max(
                    source_rect.height if source_rect is not None else 0.0,
                    translated_rect.height if translated_rect is not None else 0.0,
                )
                out_page = out_doc.new_page(width=left_width + right_width, height=page_height)
                if source_index is not None and 0 <= source_index < source_doc.page_count:
                    out_page.show_pdf_page(
                        fitz.Rect(0, 0, left_width, page_height),
                        source_doc,
                        source_index,
                        keep_proportion=True,
                    )
                if translated_index is not None and 0 <= translated_index < translated_doc.page_count:
                    out_page.show_pdf_page(
                        fitz.Rect(left_width, 0, left_width + right_width, page_height),
                        translated_doc,
                        translated_index,
                        keep_proportion=True,
                    )
            out_doc.save(output_pdf, garbage=4, deflate=True)
        return pairs


def _page_rect(doc: fitz.Document, page_index: int | None) -> fitz.Rect | None:
    if page_index is None or page_index < 0 or page_index >= doc.page_count:
        return None
    return doc[page_index].rect


def main() -> None:
    parser = argparse.ArgumentParser(description="Build a left/right source-vs-translated PDF.")
    parser.add_argument("--source-pdf", type=Path, required=True)
    parser.add_argument("--translated-pdf", type=Path, required=True)
    parser.add_argument("--output-pdf", type=Path, required=True)
    parser.add_argument(
        "--page-map",
        type=str,
        default=None,
        help="Optional explicit page mapping: JSON list of 0-based source indices, {source: translated} JSON object, or path to a JSON mapping/manifest file.",
    )
    args = parser.parse_args()
    build_side_by_side_pdf(args.source_pdf, args.translated_pdf, args.output_pdf, page_map=args.page_map)


if __name__ == "__main__":
    main()
