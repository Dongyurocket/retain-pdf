"""Read-only access to verified runtime assets downloaded by the Rust API.

The Python pipeline never downloads assets. It reads ``current.json`` from
``<data_root>/runtime-assets`` and ignores malformed records or paths that
resolve outside that cache directory.
"""

from __future__ import annotations

import json
import os
from pathlib import Path, PureWindowsPath
from typing import Any

CURRENT_FILE_NAME = "current.json"
RUNTIME_ASSETS_DIR_NAME = "runtime-assets"


def runtime_assets_root() -> Path | None:
    explicit_dir = os.environ.get("RETAIN_PDF_RUNTIME_ASSETS_DIR", "").strip()
    if explicit_dir:
        return Path(explicit_dir).expanduser()
    for env_name in ("RUST_API_DATA_ROOT", "RUST_API_DATA_DIR", "RETAIN_PDF_DATA_ROOT"):
        value = os.environ.get(env_name, "").strip()
        if value:
            return Path(value).expanduser() / RUNTIME_ASSETS_DIR_NAME
    return None


def _is_within(path: Path, root: Path) -> bool:
    try:
        resolved_root = root.resolve(strict=True)
        resolved_path = path.resolve(strict=True)
        common = os.path.commonpath((str(resolved_root), str(resolved_path)))
        return os.path.normcase(common) == os.path.normcase(str(resolved_root))
    except (OSError, ValueError, RuntimeError):
        return False


def _safe_relative_path(value: str) -> bool:
    if not value or "\x00" in value or "\\" in value:
        return False
    posix = Path(value)
    windows = PureWindowsPath(value)
    if posix.is_absolute() or windows.is_absolute() or windows.drive:
        return False
    parts = value.replace("\\", "/").split("/")
    return all(part not in ("", ".", "..") for part in parts)


def _current(root: Path) -> dict[str, Any]:
    current_path = root / CURRENT_FILE_NAME
    if not _is_within(current_path, root):
        return {}
    try:
        payload = json.loads(current_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError, TypeError):
        return {}
    assets = payload.get("assets") if isinstance(payload, dict) else None
    return assets if isinstance(assets, dict) else {}


def cached_asset_dir(name: str) -> Path | None:
    """Return a recorded asset directory when it exists inside the cache."""
    if not name or "/" in name or "\\" in name or name in {".", ".."}:
        return None
    root = runtime_assets_root()
    if root is None:
        return None
    entry = _current(root).get(name)
    if not isinstance(entry, dict):
        return None
    relative = entry.get("dir")
    if not isinstance(relative, str) or not _safe_relative_path(relative):
        return None
    if Path(relative).parts[0] != name:
        return None
    directory = root / relative
    return directory if directory.is_dir() and _is_within(directory, root) else None


def cached_typst_bin() -> Path | None:
    """Return the cached Typst executable when its recorded path is contained."""
    root = runtime_assets_root()
    directory = cached_asset_dir("typst")
    if root is None or directory is None:
        return None
    entry = _current(root).get("typst")
    entry = entry if isinstance(entry, dict) else {}
    name = entry.get("bin") or ("typst.exe" if os.name == "nt" else "typst")
    if (
        not isinstance(name, str)
        or not name
        or name in {".", ".."}
        or "/" in name
        or "\\" in name
        or PureWindowsPath(name).drive
    ):
        return None
    candidate = directory / name
    if not candidate.is_file() or not _is_within(candidate, directory):
        return None
    if os.name != "nt" and not os.access(candidate, os.X_OK):
        return None
    return candidate


__all__ = ["cached_asset_dir", "cached_typst_bin", "runtime_assets_root"]
