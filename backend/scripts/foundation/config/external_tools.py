"""Resolve optional external tools used by the Python pipeline."""

from __future__ import annotations

import os
import platform
import shutil
from pathlib import Path

from foundation.config import paths
from foundation.config.runtime_assets import cached_typst_bin

DEFAULT_TYPST_BIN = "/snap/bin/typst"


def _project_roots() -> list[Path]:
    roots: list[Path] = []
    for env_name in ("RETAIN_PDF_PROJECT_ROOT", "RUST_API_PROJECT_ROOT"):
        value = os.environ.get(env_name, "").strip()
        if value:
            roots.append(Path(value).expanduser())
    roots.extend((paths.ROOT_DIR, paths.BACKEND_ROOT))
    unique: list[Path] = []
    for root in roots:
        if root not in unique:
            unique.append(root)
    return unique


def _bundled_typst_bin() -> Path | None:
    executable = "typst.exe" if os.name == "nt" else "typst"
    platform_dir = "typst-win32" if os.name == "nt" else (
        "typst-linux-arm64" if platform.machine().lower() in {"aarch64", "arm64"}
        else "typst-linux-x64"
    )
    for root in _project_roots():
        candidates = (
            root / "backend" / platform_dir / "bin" / executable,
            root / platform_dir / "bin" / executable,
            root / "resources" / platform_dir / "bin" / executable,
        )
        for candidate in candidates:
            if candidate.is_file():
                return candidate
    return None


def resolve_typst_bin() -> str:
    """Resolve Typst in explicit, bundled, downloaded-cache, then system order."""
    for env_name in ("RETAIN_PDF_TYPST_BIN", "TYPST_BIN"):
        explicit = os.environ.get(env_name, "").strip()
        if explicit:
            return explicit

    bundled = _bundled_typst_bin()
    if bundled is not None:
        return str(bundled)

    cached = cached_typst_bin()
    if cached is not None:
        return str(cached)

    discovered = shutil.which("typst")
    if discovered:
        return discovered
    return DEFAULT_TYPST_BIN


__all__ = ["DEFAULT_TYPST_BIN", "resolve_typst_bin"]
