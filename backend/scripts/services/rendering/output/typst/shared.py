from __future__ import annotations

import hashlib
import os
import shutil
from pathlib import Path

from foundation.config import fonts
from foundation.config.external_tools import DEFAULT_TYPST_BIN
from foundation.config.external_tools import resolve_typst_bin
from foundation.config.output_layout import RENDERED_DIR_NAME
from foundation.config.output_layout import TYPST_DIR_NAME
from foundation.config import paths
from services.rendering.layout.inline_content.fallback.latex_normalizer import aggressively_simplify_formula_for_latex_math
from services.rendering.layout.payload.shared import get_render_formula_map

TYPST_OVERLAY_DIR = paths.OUTPUT_DIR / "typst_overlay"
TYPST_FALLBACK_FONT_FAMILIES: tuple[str, ...] = (
    "Source Han Serif SC",
    "Noto Serif CJK SC",
    "Droid Sans Fallback",
    "DejaVu Sans",
    "New Computer Modern Math",
)


def _resolve_typst_bin() -> str:
    return resolve_typst_bin()


TYPST_BIN = _resolve_typst_bin()


def escape_typst_string(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def typst_font_family_expr(font_family: str) -> str:
    primary = str(font_family or "").strip() or fonts.TYPST_DEFAULT_FONT_FAMILY
    ordered: list[str] = []
    seen: set[str] = set()
    for candidate in (primary, *TYPST_FALLBACK_FONT_FAMILIES):
        cleaned = str(candidate or "").strip()
        if not cleaned:
            continue
        key = cleaned.lower()
        if key in seen:
            continue
        seen.add(key)
        ordered.append(cleaned)
    quoted = ", ".join(f'"{escape_typst_string(name)}"' for name in ordered)
    return f"({quoted})"


def resolve_typst_asset_relpath(asset_path: Path, work_dir: Path) -> str:
    """Return a POSIX relative path from ``work_dir`` to ``asset_path``.

    On Windows, ``os.path.relpath`` raises ``ValueError`` when the asset and
    ``work_dir`` reside on different drives. In that case, stage a local copy
    inside ``work_dir/_staged_assets`` so Typst ``image()`` can load it cleanly.
    """
    source = Path(asset_path)
    target_work_dir = Path(work_dir)
    try:
        rel_path = os.path.relpath(source, target_work_dir)
    except ValueError:
        staged_dir = target_work_dir / "_staged_assets"
        staged_dir.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256(str(source).encode("utf-8")).hexdigest()[:12]
        staged_path = staged_dir / f"{digest}_{source.name}"
        if source.is_file():
            needs_copy = not staged_path.is_file()
            if not needs_copy:
                try:
                    src_stat = source.stat()
                    dst_stat = staged_path.stat()
                    needs_copy = (
                        src_stat.st_size != dst_stat.st_size
                        or src_stat.st_mtime_ns != dst_stat.st_mtime_ns
                    )
                except OSError:
                    needs_copy = True
            if needs_copy:
                shutil.copy2(source, staged_path)
        rel_path = os.path.relpath(staged_path, target_work_dir)
    return rel_path.replace("\\", "/")


def force_plain_text_items(translated_items: list[dict]) -> list[dict]:
    forced: list[dict] = []
    for item in translated_items:
        cloned = dict(item)
        cloned["_force_plain_line"] = True
        forced.append(cloned)
    return forced


def force_plain_text_item_at_index(translated_items: list[dict], target_index: int) -> list[dict]:
    forced: list[dict] = []
    for index, item in enumerate(translated_items):
        cloned = dict(item)
        if index == target_index:
            cloned["_force_plain_line"] = True
        forced.append(cloned)
    return forced


def strip_formula_commands_for_item_at_index(translated_items: list[dict], target_index: int) -> list[dict]:
    patched: list[dict] = []
    for index, item in enumerate(translated_items):
        cloned = dict(item)
        if index == target_index:
            formula_map = get_render_formula_map(cloned)
            simplified_formula_map: list[dict] = []
            for entry in formula_map:
                simplified_entry = dict(entry)
                simplified_entry["formula_text"] = aggressively_simplify_formula_for_latex_math(
                    str(entry.get("formula_text", ""))
                )
                simplified_formula_map.append(simplified_entry)
            if "render_formula_map" in cloned:
                cloned["render_formula_map"] = simplified_formula_map
            if "translation_unit_formula_map" in cloned:
                cloned["translation_unit_formula_map"] = simplified_formula_map
            cloned["formula_map"] = simplified_formula_map
        patched.append(cloned)
    return patched


def default_compile_workers(page_count: int) -> int:
    cpu_count = os.cpu_count() or 1
    return max(1, min(page_count, cpu_count, 24))


def default_typst_temp_root(output_pdf_path: Path) -> Path:
    for parent in output_pdf_path.parents:
        if parent.name == RENDERED_DIR_NAME and parent.parent != parent:
            return parent / TYPST_DIR_NAME

    # Snap-installed Typst cannot reliably access inputs under /tmp. When the
    # output path is outside the structured job tree, keep temporary Typst
    # artifacts under the project output root instead of beside the target PDF.
    try:
        resolved_output = output_pdf_path.resolve(strict=False)
    except Exception:
        resolved_output = output_pdf_path
    try:
        resolved_output.relative_to(paths.ROOT_DIR)
        return output_pdf_path.parent / TYPST_DIR_NAME
    except Exception:
        stem = output_pdf_path.stem.strip() or "adhoc"
        return paths.OUTPUT_DIR / TYPST_DIR_NAME / "_adhoc" / stem


def prepare_typst_work_dir(base_dir: Path, *parts: str) -> Path:
    work_dir = base_dir.joinpath(*parts)
    if work_dir.exists():
        if work_dir.is_dir():
            shutil.rmtree(work_dir)
        else:
            work_dir.unlink()
    work_dir.mkdir(parents=True, exist_ok=True)
    return work_dir
