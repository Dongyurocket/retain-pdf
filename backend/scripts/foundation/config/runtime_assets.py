"""Read-only access to verified runtime assets downloaded by the Rust API.

The Python pipeline never downloads assets. It reads ``current.json`` from
``<data_root>/runtime-assets`` and ignores malformed records or paths that
resolve outside that cache directory. The optional ``scan_ocr`` helpers also
mount a compatible bundle's ``site-packages`` on ``sys.path`` on demand.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path, PureWindowsPath
from typing import Any

CURRENT_FILE_NAME = "current.json"
RUNTIME_ASSETS_DIR_NAME = "runtime-assets"
SCAN_OCR_ASSET_NAME = "scan_ocr"
SCAN_OCR_BUNDLE_META_NAME = "BUNDLE_META.json"
SCAN_OCR_BUNDLE_SCHEMA = "scan_ocr.bundle.v1"
SCAN_OCR_SITE_PACKAGES_NAME = "site-packages"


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


def _current_python_abi() -> str:
    return f"cp{sys.version_info.major}{sys.version_info.minor}"


def _read_scan_ocr_bundle_meta(directory: Path) -> dict[str, Any] | None:
    meta_path = directory / SCAN_OCR_BUNDLE_META_NAME
    if not _is_within(meta_path, directory):
        return None
    try:
        payload = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError, TypeError):
        return None
    return payload if isinstance(payload, dict) else None


def cached_scan_ocr_site_packages(
    current_abi: str | None = None,
) -> tuple[Path | None, str]:
    """Return the verified bundle's ``site-packages`` and a diagnostic reason.

    The ABI recorded in ``BUNDLE_META.json`` must match the running interpreter;
    a mismatch returns ``(None, "python_abi_mismatch")`` and never mutates
    ``sys.path``. Reason values are stable strings consumed by the capability
    probe (``ready``, ``not_cached``, ``bundle_meta_invalid``,
    ``python_abi_mismatch``, or ``site_packages_missing``).
    """
    directory = cached_asset_dir(SCAN_OCR_ASSET_NAME)
    if directory is None:
        return None, "not_cached"

    meta = _read_scan_ocr_bundle_meta(directory)
    if meta is None or meta.get("schema") != SCAN_OCR_BUNDLE_SCHEMA:
        return None, "bundle_meta_invalid"
    expected_abi = (current_abi or _current_python_abi()).strip().lower()
    recorded_abi = meta.get("python_abi")
    if not isinstance(recorded_abi, str):
        return None, "bundle_meta_invalid"
    if recorded_abi.strip().lower() != expected_abi:
        return None, "python_abi_mismatch"

    site_packages = directory / SCAN_OCR_SITE_PACKAGES_NAME
    if not site_packages.is_dir() or not _is_within(site_packages, directory):
        return None, "site_packages_missing"
    return site_packages.resolve(), "ready"


def ensure_scan_ocr_on_sys_path(
    current_abi: str | None = None,
) -> tuple[Path | None, str]:
    """Mount a compatible cached scan_ocr bundle on ``sys.path`` once.

    The path is appended (never prepended) so host/venv packages keep
    precedence and core libraries are not shadowed.
    """
    site_packages, reason = cached_scan_ocr_site_packages(current_abi)
    if site_packages is None:
        return None, reason

    target = os.path.normcase(os.path.realpath(str(site_packages)))
    existing = {
        os.path.normcase(os.path.realpath(entry))
        for entry in sys.path
        if isinstance(entry, str) and entry
    }
    if target not in existing:
        sys.path.append(str(site_packages))
    return site_packages, "ready"


__all__ = [
    "cached_asset_dir",
    "cached_scan_ocr_site_packages",
    "cached_typst_bin",
    "ensure_scan_ocr_on_sys_path",
    "runtime_assets_root",
]
