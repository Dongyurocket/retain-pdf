from __future__ import annotations

import os
from pathlib import Path

from foundation.config.runtime_assets import cached_asset_dir

BACKEND_ROOT = Path(__file__).resolve().parents[3]
PROJECT_ROOT = BACKEND_ROOT.parent
BACKEND_FONTS_DIR = BACKEND_ROOT / "fonts"
SOURCE_HAN_SERIF_SC_REGULAR_FONT_NAME = "SourceHanSerifSC-Regular.otf"
SOURCE_HAN_SERIF_SC_BOLD_FONT_NAME = "SourceHanSerifSC-Bold.otf"


def _configured_font_dirs() -> list[Path]:
    dirs: list[Path] = []
    raw = os.environ.get("RETAIN_PDF_FONTS_DIR", "").strip()
    if raw:
        normalized = raw.replace(os.pathsep, ",").replace(";", ",")
        dirs.extend(
            Path(part.strip()).expanduser()
            for part in normalized.split(",")
            if part.strip()
        )
    dirs.append(BACKEND_FONTS_DIR)
    cached = cached_asset_dir("fonts")
    if cached is not None:
        dirs.append(cached)

    unique: list[Path] = []
    for directory in dirs:
        if directory not in unique:
            unique.append(directory)
    return unique


BACKEND_FONTS_DIRS = _configured_font_dirs()


def _override(name: str) -> Path | None:
    value = os.environ.get(name, "").strip()
    return Path(value).expanduser() if value else None


def _find_font_file(name: str) -> Path | None:
    return next(
        (directory / name for directory in BACKEND_FONTS_DIRS if (directory / name).is_file()),
        None,
    )


def _fallback_font_path() -> Path | None:
    bundled = _find_font_file("DroidSansFallbackFull.ttf")
    if bundled is not None:
        return bundled
    system_fallback = Path("/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf")
    return system_fallback if system_fallback.is_file() else None


def _default_font_path() -> Path:
    explicit = _override("RETAIN_PDF_FONT_PATH")
    if explicit is not None:
        return explicit
    return (
        _find_font_file(SOURCE_HAN_SERIF_SC_REGULAR_FONT_NAME)
        or _fallback_font_path()
        or BACKEND_FONTS_DIR / SOURCE_HAN_SERIF_SC_REGULAR_FONT_NAME
    )


SOURCE_HAN_SERIF_SC_REGULAR_FONT_PATH = (
    _override("RETAIN_PDF_FONT_PATH")
    or _find_font_file(SOURCE_HAN_SERIF_SC_REGULAR_FONT_NAME)
    or BACKEND_FONTS_DIR / SOURCE_HAN_SERIF_SC_REGULAR_FONT_NAME
)
DEFAULT_FONT_PATH = _default_font_path()
USING_FALLBACK_CJK_FONT = DEFAULT_FONT_PATH.name == "DroidSansFallbackFull.ttf"
TITLE_REGULAR_FONT_PATH = (
    _override("RETAIN_PDF_TITLE_REGULAR_FONT_PATH")
    or _find_font_file(SOURCE_HAN_SERIF_SC_REGULAR_FONT_NAME)
    or DEFAULT_FONT_PATH
)
TITLE_BOLD_FONT_PATH = (
    _override("RETAIN_PDF_TITLE_BOLD_FONT_PATH")
    or _find_font_file(SOURCE_HAN_SERIF_SC_BOLD_FONT_NAME)
    or (DEFAULT_FONT_PATH if USING_FALLBACK_CJK_FONT else BACKEND_FONTS_DIR / SOURCE_HAN_SERIF_SC_BOLD_FONT_NAME)
)
SOURCE_HAN_SERIF_SC_BOLD_FONT_PATH = TITLE_BOLD_FONT_PATH
DEFAULT_FONT_SIZE = 11.4
MIN_FONT_SIZE = 8.5
FALLBACK_CJK_FONT_FAMILY = "Droid Sans Fallback"
TYPST_DEFAULT_FONT_FAMILY = os.environ.get("RETAIN_PDF_TYPST_FONT_FAMILY", "").strip() or (
    FALLBACK_CJK_FONT_FAMILY if USING_FALLBACK_CJK_FONT else "Source Han Serif SC"
)


def typst_font_dirs(extra_dirs: list[Path] | None = None) -> list[Path]:
    """Return font search paths in explicit, bundled, then cached order."""
    dirs: list[Path] = []
    for env_name in (
        "RETAIN_PDF_FONT_PATH",
        "RETAIN_PDF_TITLE_REGULAR_FONT_PATH",
        "RETAIN_PDF_TITLE_BOLD_FONT_PATH",
    ):
        value = os.environ.get(env_name, "").strip()
        if value:
            parent = Path(value).expanduser().parent
            if parent not in dirs:
                dirs.append(parent)

    raw = os.environ.get("RETAIN_PDF_TYPST_FONT_DIRS", "").strip()
    if raw:
        normalized = raw.replace(";", os.pathsep).replace(",", os.pathsep)
        for part in normalized.split(os.pathsep):
            value = part.strip()
            if value:
                directory = Path(value).expanduser()
                if directory not in dirs:
                    dirs.append(directory)

    for directory in BACKEND_FONTS_DIRS:
        if directory not in dirs:
            dirs.append(directory)
    for directory in extra_dirs or []:
        if directory not in dirs:
            dirs.append(directory)
    return dirs
