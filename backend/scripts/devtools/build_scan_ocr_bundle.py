#!/usr/bin/env python3
"""Build the reproducible RapidOCR offline bundle for the ``scan_ocr`` asset.

The generated ``.tgz`` follows the Rust ``archive_tree`` contract: a
``BUNDLE_META.json`` at the archive root plus a ``site-packages/`` tree. It is
consumed by ``backend/rust_api/src/runtime_assets`` and mounted on demand by
``foundation.config.runtime_assets``.

Examples::

    python backend/scripts/devtools/build_scan_ocr_bundle.py \
        --platform win32-x64 --output dist/scan-ocr.tgz

    python backend/scripts/devtools/build_scan_ocr_bundle.py \
        --staging-dir build/scan-ocr-staging --output dist/scan-ocr.tgz

The builder has no third-party dependencies; the model SHA-256 values are read
from ``services.document_schema.formula_number_ocr.RAPIDOCR_MODELS`` so the
bundle and the runtime check can never disagree.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from collections.abc import Iterator
from pathlib import Path, PurePosixPath

SCRIPT_DIR = Path(__file__).resolve().parent
SCRIPTS_ROOT = SCRIPT_DIR.parent
_SCRIPTS_ROOT_TEXT = str(SCRIPTS_ROOT)
if _SCRIPTS_ROOT_TEXT in sys.path:
    sys.path.remove(_SCRIPTS_ROOT_TEXT)
# The source checkout must win over an installed retainpdf-core when reading
# the model contract; this process only builds the bundle.
sys.path.insert(0, _SCRIPTS_ROOT_TEXT)

from services.document_schema import formula_number_ocr  # noqa: E402

BUNDLE_SCHEMA = "scan_ocr.bundle.v1"
BUNDLE_META_NAME = "BUNDLE_META.json"
SITE_PACKAGES_DIR_NAME = "site-packages"
DEFAULT_PLATFORM = "win32-x64"
DEFAULT_PYTHON_VERSION = "3.11"
DEFAULT_RAPIDOCR_VERSION = "3.10.0"
MODEL_FILE_NAMES = {
    "det": "PP-OCRv6_det_small.onnx",
    "rec": "PP-OCRv6_rec_small.onnx",
}
MODEL_ENTRIES = {
    key: f"{SITE_PACKAGES_DIR_NAME}/rapidocr/models/{name}"
    for key, name in MODEL_FILE_NAMES.items()
}
REQUIRED_ENTRIES = (
    BUNDLE_META_NAME,
    f"{SITE_PACKAGES_DIR_NAME}/rapidocr/__init__.py",
    MODEL_ENTRIES["det"],
    MODEL_ENTRIES["rec"],
    f"{SITE_PACKAGES_DIR_NAME}/onnxruntime/__init__.py",
)
# Linux lists both glibc baselines: onnxruntime ships manylinux_2_27/2_28
# wheels while some rapidocr dependencies only publish manylinux2014 wheels.
PIP_PLATFORMS = {
    "win32-x64": ("win_amd64",),
    "linux-x64": ("manylinux_2_28_x86_64", "manylinux2014_x86_64"),
}
REDUNDANT_DIR_NAMES = frozenset({"__pycache__", "tests", "test"})
REDUNDANT_FILE_SUFFIXES = (".pyc", ".pyo")


class BundleError(RuntimeError):
    """The staging tree cannot produce a valid scan_ocr bundle."""


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_rapidocr_models() -> dict[str, tuple[str, str]]:
    """Return the model names and digests enforced by the OCR runtime."""
    raw = getattr(formula_number_ocr, "RAPIDOCR_MODELS", None)
    if not isinstance(raw, dict) or set(raw) != set(MODEL_FILE_NAMES):
        raise BundleError("RAPIDOCR_MODELS must define exactly det and rec")
    models: dict[str, tuple[str, str]] = {}
    for key, expected_name in MODEL_FILE_NAMES.items():
        value = raw.get(key)
        if not isinstance(value, (tuple, list)) or len(value) != 2:
            raise BundleError(f"RAPIDOCR_MODELS[{key!r}] must be a (name, sha256) pair")
        name, digest = value
        if name != expected_name:
            raise BundleError(
                f"RAPIDOCR_MODELS[{key!r}] names {name!r}; the bundle contract requires {expected_name!r}"
            )
        if not isinstance(digest, str) or len(digest) != 64 or any(
            char not in "0123456789abcdef" for char in digest.lower()
        ):
            raise BundleError(f"RAPIDOCR_MODELS[{key!r}] has an invalid SHA-256")
        models[key] = (name, digest.lower())
    return models


def _normalized_python_version(python_version: str) -> tuple[int, int]:
    parts = str(python_version).strip().split(".")
    if len(parts) < 2 or not parts[0].isdigit() or not parts[1].isdigit():
        raise BundleError(f"invalid --python-version: {python_version!r}")
    return int(parts[0]), int(parts[1])


def _python_abi(python_version: str) -> str:
    major, minor = _normalized_python_version(python_version)
    return f"cp{major}{minor}"


def _pip_platforms(platform: str) -> tuple[str, ...]:
    try:
        return PIP_PLATFORMS[platform]
    except KeyError as exc:
        raise BundleError(f"unsupported platform: {platform!r}") from exc


def _pip_install_command(
    *,
    python_version: str,
    platform: str,
    staging_dir: Path,
    rapidocr_version: str,
    onnxruntime_version: str | None,
    index_url: str | None = None,
) -> list[str]:
    """Build the cross-platform ``pip install --target`` invocation."""
    site_packages = Path(staging_dir) / SITE_PACKAGES_DIR_NAME
    major, minor = _normalized_python_version(python_version)
    command = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--disable-pip-version-check",
        "--no-input",
        "--only-binary=:all:",
        "--python-version",
        f"{major}.{minor}",
    ]
    for pip_platform in _pip_platforms(platform):
        command.extend(["--platform", pip_platform])
    command.extend(
        [
            "--implementation",
            "cp",
            "--abi",
            _python_abi(python_version),
            "--target",
            str(site_packages),
        ]
    )
    if index_url:
        command.extend(["--index-url", index_url])
    command.append(f"rapidocr=={rapidocr_version}")
    command.append(
        f"onnxruntime=={onnxruntime_version}" if onnxruntime_version else "onnxruntime"
    )
    return command


def _run_pip(command: list[str]) -> None:
    try:
        completed = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError as exc:
        raise BundleError(f"failed to run pip: {exc}") from exc
    if completed.returncode != 0:
        output = (completed.stdout or "").strip()
        if output:
            print(output, file=sys.stderr)
        raise BundleError(f"pip install failed with exit code {completed.returncode}")


def _clean_site_packages(site_packages: Path) -> None:
    """Drop bytecode, caches, and package test trees to shrink the archive."""
    for root, dirs, files in os.walk(site_packages, topdown=True):
        root_path = Path(root)
        keep: list[str] = []
        for name in dirs:
            if name in REDUNDANT_DIR_NAMES:
                shutil.rmtree(root_path / name)
            else:
                keep.append(name)
        dirs[:] = sorted(keep)
        for name in files:
            if name.endswith(REDUNDANT_FILE_SUFFIXES):
                (root_path / name).unlink()


def _normalize_distribution(name: str) -> str:
    return name.strip().lower().replace("_", "-").replace(".", "-")


def _distribution_version(site_packages: Path, distribution: str) -> str:
    wanted = _normalize_distribution(distribution)
    for candidate in sorted(site_packages.glob("*.dist-info")):
        metadata = candidate / "METADATA"
        if not metadata.is_file():
            continue
        try:
            lines = metadata.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        name = version = None
        for line in lines:
            if name is None and line.startswith("Name:"):
                name = line.split(":", 1)[1].strip()
            elif version is None and line.startswith("Version:"):
                version = line.split(":", 1)[1].strip()
            if name and version:
                break
        if name and version and _normalize_distribution(name) == wanted:
            return version
    raise BundleError(
        f"cannot determine installed {distribution} version under {site_packages}"
    )


def _read_existing_bundle_meta(staging_dir: Path) -> dict | None:
    path = staging_dir / BUNDLE_META_NAME
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as exc:
        raise BundleError(f"existing {BUNDLE_META_NAME} is not valid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise BundleError(f"existing {BUNDLE_META_NAME} must contain an object")
    return payload


def _check_existing_bundle_meta(staging_dir: Path, platform: str, python_abi: str) -> None:
    payload = _read_existing_bundle_meta(staging_dir)
    if payload is None:
        return
    for key, expected in (
        ("schema", BUNDLE_SCHEMA),
        ("platform", platform),
        ("python_abi", python_abi),
    ):
        value = payload.get(key)
        if value is not None and value != expected:
            raise BundleError(
                f"staging {BUNDLE_META_NAME} has {key}={value!r}; expected {expected!r}"
            )


def _verify_models(site_packages: Path, models: dict[str, tuple[str, str]]) -> dict[str, str]:
    model_dir = site_packages / "rapidocr" / "models"
    verified: dict[str, str] = {}
    for key, (name, expected) in models.items():
        path = model_dir / name
        if path.is_symlink() or not path.is_file():
            raise BundleError(f"rapidocr model is missing: {path}")
        actual = _sha256_file(path)
        if actual != expected:
            raise BundleError(
                f"rapidocr model sha256 mismatch for {name}: expected {expected}, got {actual}"
            )
        verified[key] = actual
    return verified


def _write_bundle_meta(
    staging_dir: Path,
    *,
    platform: str,
    python_abi: str,
    rapidocr_version: str,
    onnxruntime_version: str,
    models: dict[str, str],
) -> dict:
    payload = {
        "schema": BUNDLE_SCHEMA,
        "platform": platform,
        "python_abi": python_abi,
        "rapidocr_version": rapidocr_version,
        "onnxruntime_version": onnxruntime_version,
        "models": {key: models[key] for key in MODEL_FILE_NAMES},
    }
    path = staging_dir / BUNDLE_META_NAME
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return payload


def _verify_required_entries(staging_dir: Path) -> None:
    for entry in REQUIRED_ENTRIES:
        path = staging_dir / entry
        if path.is_symlink() or not path.is_file():
            raise BundleError(f"bundle is missing required entry: {entry}")


def _safe_archive_name(name: str) -> bool:
    """Accept only portable POSIX relative archive paths."""
    if not name or "\x00" in name or "\\" in name or name.startswith("/"):
        return False
    if PurePosixPath(name).is_absolute():
        return False
    return all(
        part not in ("", ".", "..")
        and ":" not in part
        and not part.endswith((".", " "))
        for part in name.split("/")
    )


def _iter_archive_files(staging_dir: Path) -> Iterator[tuple[Path, str]]:
    """Yield ``(path, posix_relative_name)`` in stable sorted order."""
    for path in sorted(
        staging_dir.rglob("*"),
        key=lambda item: item.relative_to(staging_dir).as_posix(),
    ):
        if path.is_symlink():
            raise BundleError(f"symlinks are not allowed in the bundle: {path}")
        if path.is_dir():
            continue
        if not path.is_file():
            raise BundleError(f"unsupported bundle entry: {path}")
        relative = path.relative_to(staging_dir).as_posix()
        if not relative.isascii():
            raise BundleError(f"non-ASCII bundle path is not portable: {relative!r}")
        if not _safe_archive_name(relative):
            raise BundleError(f"unsafe bundle path: {relative!r}")
        yield path, relative


def _unpacked_bytes(staging_dir: Path) -> int:
    return sum(path.stat().st_size for path, _relative in _iter_archive_files(staging_dir))


def _write_archive(staging_dir: Path, output: Path) -> str:
    """Write a deterministic gzip tar and return its SHA-256."""
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(f".{output.name}.{os.getpid()}.tmp")
    try:
        with temporary.open("wb") as raw:
            with gzip.GzipFile(
                filename="",
                mode="wb",
                fileobj=raw,
                mtime=0,
                compresslevel=9,
            ) as gzip_stream:
                with tarfile.open(
                    fileobj=gzip_stream,
                    mode="w",
                    format=tarfile.PAX_FORMAT,
                ) as archive:
                    for path, relative in _iter_archive_files(staging_dir):
                        info = tarfile.TarInfo(relative)
                        info.size = path.stat().st_size
                        info.mode = 0o644
                        info.mtime = 0
                        info.uid = 0
                        info.gid = 0
                        info.uname = ""
                        info.gname = ""
                        with path.open("rb") as handle:
                            archive.addfile(info, handle)
        os.replace(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)
    return _sha256_file(output)


def _finalize_staging(
    staging_dir: Path,
    *,
    platform: str,
    python_abi: str,
    output: Path,
    rapidocr_version: str,
    onnxruntime_version: str | None,
    models: dict[str, tuple[str, str]],
) -> dict:
    site_packages = staging_dir / SITE_PACKAGES_DIR_NAME
    if not site_packages.is_dir():
        raise BundleError(f"staging directory has no {SITE_PACKAGES_DIR_NAME}: {staging_dir}")

    detected_rapidocr = _distribution_version(site_packages, "rapidocr")
    if detected_rapidocr != rapidocr_version:
        raise BundleError(
            f"staging contains rapidocr {detected_rapidocr}; expected {rapidocr_version}"
        )
    detected_onnxruntime = _distribution_version(site_packages, "onnxruntime")
    if onnxruntime_version and detected_onnxruntime != onnxruntime_version:
        raise BundleError(
            f"staging contains onnxruntime {detected_onnxruntime}; expected {onnxruntime_version}"
        )

    verified_models = _verify_models(site_packages, models)
    _write_bundle_meta(
        staging_dir,
        platform=platform,
        python_abi=python_abi,
        rapidocr_version=detected_rapidocr,
        onnxruntime_version=detected_onnxruntime,
        models=verified_models,
    )
    _verify_required_entries(staging_dir)
    unpacked_bytes = _unpacked_bytes(staging_dir)
    archive_sha256 = _write_archive(staging_dir, output)
    return {
        "archive_path": str(output.resolve()),
        "archive_sha256": archive_sha256,
        "archive_size": output.stat().st_size,
        "unpacked_bytes": unpacked_bytes,
        "required_entries": list(REQUIRED_ENTRIES),
    }


def build_bundle(
    *,
    platform: str,
    python_version: str,
    output: Path,
    rapidocr_version: str = DEFAULT_RAPIDOCR_VERSION,
    onnxruntime_version: str | None = None,
    staging_dir: Path | None = None,
    index_url: str | None = None,
) -> dict:
    """Validate or install a staging tree, then write the ``.tgz`` bundle."""
    _pip_platforms(platform)
    python_abi = _python_abi(python_version)
    output = Path(output)
    if output.suffix.lower() != ".tgz":
        raise BundleError(f"--output must end with .tgz: {output}")
    models = load_rapidocr_models()

    if staging_dir is not None:
        staging = Path(staging_dir).expanduser().resolve()
        if not staging.is_dir():
            raise BundleError(f"--staging-dir is not a directory: {staging}")
        _check_existing_bundle_meta(staging, platform, python_abi)
        if not (staging / SITE_PACKAGES_DIR_NAME).is_dir():
            raise BundleError(f"staging directory has no {SITE_PACKAGES_DIR_NAME}: {staging}")
        if _is_within(output, staging):
            raise BundleError("--output must be outside the staging directory")
        _clean_site_packages(staging / SITE_PACKAGES_DIR_NAME)
        return _finalize_staging(
            staging,
            platform=platform,
            python_abi=python_abi,
            output=output,
            rapidocr_version=rapidocr_version,
            onnxruntime_version=onnxruntime_version,
            models=models,
        )

    with tempfile.TemporaryDirectory(prefix="scan-ocr-bundle-") as temporary:
        staging = Path(temporary)
        if _is_within(output, staging):
            raise BundleError("--output must be outside the staging directory")
        _run_pip(
            _pip_install_command(
                python_version=python_version,
                platform=platform,
                staging_dir=staging,
                rapidocr_version=rapidocr_version,
                onnxruntime_version=onnxruntime_version,
                index_url=index_url,
            )
        )
        _clean_site_packages(staging / SITE_PACKAGES_DIR_NAME)
        return _finalize_staging(
            staging,
            platform=platform,
            python_abi=python_abi,
            output=output,
            rapidocr_version=rapidocr_version,
            onnxruntime_version=onnxruntime_version,
            models=models,
        )


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except (OSError, ValueError):
        return False
    return True


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Build the scan_ocr (RapidOCR + onnxruntime) runtime asset .tgz.",
    )
    parser.add_argument(
        "--platform",
        choices=tuple(PIP_PLATFORMS),
        default=DEFAULT_PLATFORM,
        help=f"target platform (default: {DEFAULT_PLATFORM})",
    )
    parser.add_argument(
        "--python-version",
        default=DEFAULT_PYTHON_VERSION,
        help=f"target CPython version (default: {DEFAULT_PYTHON_VERSION})",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="output .tgz path (default: scan-ocr-runtime-v<version>-<abi>-<platform>.tgz)",
    )
    parser.add_argument(
        "--rapidocr-version",
        default=DEFAULT_RAPIDOCR_VERSION,
        help=f"rapidocr version to install (default: {DEFAULT_RAPIDOCR_VERSION})",
    )
    parser.add_argument(
        "--onnxruntime-version",
        default=None,
        help="optional onnxruntime version pin",
    )
    parser.add_argument(
        "--staging-dir",
        type=Path,
        default=None,
        help="validate and package an existing staging directory instead of running pip",
    )
    parser.add_argument(
        "--index-url",
        default=None,
        help="optional pip index mirror (--index-url)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        python_abi = _python_abi(args.python_version)
        output = args.output or Path.cwd() / (
            f"scan-ocr-runtime-v{args.rapidocr_version}-{python_abi}-{args.platform}.tgz"
        )
        summary = build_bundle(
            platform=args.platform,
            python_version=args.python_version,
            output=output,
            rapidocr_version=args.rapidocr_version,
            onnxruntime_version=args.onnxruntime_version,
            staging_dir=args.staging_dir,
            index_url=args.index_url,
        )
    except BundleError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(summary, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
