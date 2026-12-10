"""Offline tests for the scan_ocr bundle builder (no pip and no network)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import sys
import tarfile
from pathlib import Path, PurePosixPath

import pytest

REPO_ROOT = Path(__file__).resolve().parents[4]
SCRIPT_PATH = (
    REPO_ROOT / "backend" / "scripts" / "devtools" / "build_scan_ocr_bundle.py"
)
SCRIPTS_ROOT = REPO_ROOT / "backend" / "scripts"
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))


def _load_module():
    spec = importlib.util.spec_from_file_location("build_scan_ocr_bundle", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _write_dist_info(site_packages: Path, name: str, version: str) -> None:
    directory = site_packages / f"{name}-{version}.dist-info"
    directory.mkdir(parents=True)
    (directory / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n",
        encoding="utf-8",
    )


def _make_staging(
    root: Path,
    *,
    rapidocr_version: str = "3.10.0",
    onnxruntime_version: str = "1.32.0",
) -> dict[str, tuple[str, str]]:
    site_packages = root / "site-packages"
    models_dir = site_packages / "rapidocr" / "models"
    models_dir.mkdir(parents=True)
    (site_packages / "rapidocr" / "__init__.py").write_text("", encoding="utf-8")
    (site_packages / "onnxruntime").mkdir()
    (site_packages / "onnxruntime" / "__init__.py").write_text("", encoding="utf-8")

    hashes: dict[str, tuple[str, str]] = {}
    for key, name in {
        "det": "PP-OCRv6_det_small.onnx",
        "rec": "PP-OCRv6_rec_small.onnx",
    }.items():
        body = f"synthetic-{key}-model".encode()
        (models_dir / name).write_bytes(body)
        hashes[key] = (name, hashlib.sha256(body).hexdigest())

    _write_dist_info(site_packages, "rapidocr", rapidocr_version)
    _write_dist_info(site_packages, "onnxruntime", onnxruntime_version)

    # Noise the builder must remove.
    (site_packages / "rapidocr" / "__pycache__").mkdir()
    (site_packages / "rapidocr" / "__pycache__" / "cached.pyc").write_bytes(b"cache")
    (site_packages / "rapidocr" / "stale.pyc").write_bytes(b"stale")
    (site_packages / "rapidocr" / "tests").mkdir()
    (site_packages / "rapidocr" / "tests" / "test_models.py").write_text(
        "assert True\n", encoding="utf-8"
    )
    return hashes


def _build(module, staging: Path, output: Path, **overrides):
    kwargs = {
        "platform": "win32-x64",
        "python_version": "3.11",
        "output": output,
        "rapidocr_version": "3.10.0",
        "onnxruntime_version": "1.32.0",
        "staging_dir": staging,
    }
    kwargs.update(overrides)
    return module.build_bundle(**kwargs)


def test_staging_is_cleaned_verified_and_packaged(tmp_path, monkeypatch, capsys) -> None:
    module = _load_module()
    staging = tmp_path / "staging"
    hashes = _make_staging(staging)
    monkeypatch.setattr(module, "load_rapidocr_models", lambda: hashes)
    output = tmp_path / "scan-ocr.tgz"

    exit_code = module.main(
        [
            "--staging-dir",
            str(staging),
            "--output",
            str(output),
            "--python-version",
            "3.11",
            "--onnxruntime-version",
            "1.32.0",
        ]
    )

    assert exit_code == 0
    summary = json.loads(capsys.readouterr().out)
    assert set(summary) == {
        "archive_path",
        "archive_sha256",
        "archive_size",
        "unpacked_bytes",
        "required_entries",
    }
    assert summary["archive_path"] == str(output.resolve())
    assert summary["archive_sha256"] == hashlib.sha256(output.read_bytes()).hexdigest()
    assert summary["archive_size"] == output.stat().st_size
    assert summary["required_entries"] == list(module.REQUIRED_ENTRIES)

    with tarfile.open(output) as archive:
        members = [member for member in archive.getmembers() if member.isfile()]
        names = [member.name for member in members]
        assert summary["unpacked_bytes"] == sum(member.size for member in members)
        assert all(module._safe_archive_name(name) for name in names)
        assert "BUNDLE_META.json" in names
        for entry in module.REQUIRED_ENTRIES:
            assert entry in names
        assert not any("__pycache__" in PurePosixPath(name).parts for name in names)
        assert not any(name.endswith((".pyc", ".pyo")) for name in names)
        assert not any("tests" in PurePosixPath(name).parts for name in names)
        assert not any(
            PurePosixPath(name).is_absolute() or ".." in PurePosixPath(name).parts
            for name in names
        )
        meta = json.loads(archive.extractfile("BUNDLE_META.json").read())
    assert meta == {
        "schema": "scan_ocr.bundle.v1",
        "platform": "win32-x64",
        "python_abi": "cp311",
        "rapidocr_version": "3.10.0",
        "onnxruntime_version": "1.32.0",
        "models": {key: digest for key, (_name, digest) in hashes.items()},
    }


def test_archive_is_byte_reproducible(tmp_path, monkeypatch) -> None:
    module = _load_module()
    staging = tmp_path / "staging"
    hashes = _make_staging(staging)
    monkeypatch.setattr(module, "load_rapidocr_models", lambda: hashes)

    first = _build(module, staging, tmp_path / "first.tgz")
    second = _build(module, staging, tmp_path / "second.tgz")

    assert first["archive_sha256"] == second["archive_sha256"]
    assert first["archive_size"] == second["archive_size"]
    assert first["unpacked_bytes"] == second["unpacked_bytes"]


def test_model_sha256_mismatch_aborts_without_archive(tmp_path, monkeypatch) -> None:
    module = _load_module()
    staging = tmp_path / "staging"
    hashes = _make_staging(staging)
    tampered = dict(hashes)
    tampered["det"] = (tampered["det"][0], "00" * 32)
    monkeypatch.setattr(module, "load_rapidocr_models", lambda: tampered)
    output = tmp_path / "scan-ocr.tgz"

    with pytest.raises(module.BundleError, match="sha256 mismatch"):
        _build(module, staging, output)
    assert not output.exists()


def test_missing_required_entry_aborts_without_archive(tmp_path, monkeypatch) -> None:
    module = _load_module()
    staging = tmp_path / "staging"
    hashes = _make_staging(staging)
    (staging / "site-packages" / "onnxruntime" / "__init__.py").unlink()
    monkeypatch.setattr(module, "load_rapidocr_models", lambda: hashes)
    output = tmp_path / "scan-ocr.tgz"

    with pytest.raises(module.BundleError, match="required entry"):
        _build(module, staging, output)
    assert not output.exists()


def test_staging_meta_platform_mismatch_is_rejected(tmp_path, monkeypatch) -> None:
    module = _load_module()
    staging = tmp_path / "staging"
    hashes = _make_staging(staging)
    (staging / "BUNDLE_META.json").write_text(
        json.dumps(
            {
                "schema": "scan_ocr.bundle.v1",
                "platform": "linux-x64",
                "python_abi": "cp311",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(module, "load_rapidocr_models", lambda: hashes)

    with pytest.raises(module.BundleError, match="platform"):
        _build(module, staging, tmp_path / "scan-ocr.tgz")


def test_missing_distribution_metadata_is_rejected(tmp_path, monkeypatch) -> None:
    module = _load_module()
    staging = tmp_path / "staging"
    hashes = _make_staging(staging)
    for dist_info in (staging / "site-packages").glob("onnxruntime-*.dist-info"):
        shutil.rmtree(dist_info)
    monkeypatch.setattr(module, "load_rapidocr_models", lambda: hashes)

    with pytest.raises(module.BundleError, match="onnxruntime version"):
        _build(module, staging, tmp_path / "scan-ocr.tgz", onnxruntime_version=None)


def test_staging_dir_bypasses_pip(tmp_path, monkeypatch) -> None:
    module = _load_module()
    staging = tmp_path / "staging"
    hashes = _make_staging(staging)
    monkeypatch.setattr(module, "load_rapidocr_models", lambda: hashes)

    def fail(*_args, **_kwargs):
        raise AssertionError("--staging-dir must not invoke pip")

    monkeypatch.setattr(module, "_run_pip", fail)
    summary = _build(module, staging, tmp_path / "scan-ocr.tgz")
    assert Path(summary["archive_path"]).is_file()


def test_model_contract_is_read_from_formula_number_ocr(monkeypatch) -> None:
    module = _load_module()
    contract = {
        "det": ("PP-OCRv6_det_small.onnx", "a" * 64),
        "rec": ("PP-OCRv6_rec_small.onnx", "b" * 64),
    }
    monkeypatch.setattr(module.formula_number_ocr, "RAPIDOCR_MODELS", contract)
    assert module.load_rapidocr_models() == contract

    renamed = {
        "det": ("other_det.onnx", "a" * 64),
        "rec": ("PP-OCRv6_rec_small.onnx", "b" * 64),
    }
    monkeypatch.setattr(module.formula_number_ocr, "RAPIDOCR_MODELS", renamed)
    with pytest.raises(module.BundleError, match="bundle contract"):
        module.load_rapidocr_models()


def test_pip_command_carries_target_platform_abi_and_versions(tmp_path) -> None:
    module = _load_module()
    command = module._pip_install_command(
        python_version="3.11",
        platform="linux-x64",
        staging_dir=tmp_path,
        rapidocr_version="3.10.0",
        onnxruntime_version="1.32.0",
        index_url="https://mirror.example/simple",
    )

    assert command[:4] == [sys.executable, "-m", "pip", "install"]
    assert "--only-binary=:all:" in command
    assert command[command.index("--python-version") + 1] == "3.11"
    platforms = [command[index + 1] for index, value in enumerate(command) if value == "--platform"]
    assert platforms == ["manylinux_2_28_x86_64", "manylinux2014_x86_64"]
    assert command[command.index("--implementation") + 1] == "cp"
    assert command[command.index("--abi") + 1] == "cp311"
    assert Path(command[command.index("--target") + 1]) == (
        tmp_path / "site-packages"
    )
    assert command[command.index("--index-url") + 1] == "https://mirror.example/simple"
    assert command[-2:] == ["rapidocr==3.10.0", "onnxruntime==1.32.0"]

    unpinned = module._pip_install_command(
        python_version="3.11",
        platform="win32-x64",
        staging_dir=tmp_path,
        rapidocr_version="3.10.0",
        onnxruntime_version=None,
    )
    assert unpinned[unpinned.index("--platform") + 1] == "win_amd64"
    assert unpinned[-1] == "onnxruntime"


@pytest.mark.parametrize(
    "name",
    [
        "",
        "/absolute",
        "../escape",
        "tree/../escape",
        "tree\\escape",
        "C:/drive",
        "tree//empty",
        "tree/.",
        "tree/trailing.",
        "tree/trailing ",
    ],
)
def test_unsafe_archive_names_are_rejected(name) -> None:
    module = _load_module()
    assert not module._safe_archive_name(name)


def test_safe_archive_names_accept_nested_package_paths() -> None:
    module = _load_module()
    assert module._safe_archive_name("BUNDLE_META.json")
    assert module._safe_archive_name("site-packages/rapidocr/models/PP-OCRv6_det_small.onnx")
