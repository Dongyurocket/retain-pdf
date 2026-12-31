"""Zero-config desktop discovery, CLI/env settings, ADR-0008 credential guards, and redaction."""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

LOG = logging.getLogger("retainpdf-mcp")

DEFAULT_API_BASE = "http://127.0.0.1:41000"
DEFAULT_DESKTOP_API_KEY = "retain-pdf-desktop"
SAFE_STORAGE_PREFIX = "safe:v1:"

ALLOWLISTED_OCR_CREDENTIAL_REFS: dict[str, str] = {
    "paddle": "env:RETAIN_PADDLE_API_TOKEN",
    "mineru": "env:RETAIN_MINERU_API_TOKEN",
}
ALLOWLISTED_TRANSLATION_CREDENTIAL_REF = "env:RETAIN_TRANSLATION_API_KEY"

VALID_PERMISSION_PROFILES = ("full", "standard", "readonly")

# Prefer RetainPDF Lite userData first, falling back to Classic RetainPDF for backward compatibility.
_USERDATA_DIR_NAMES = ("retain-pdf-lite-desktop", "RetainPDF Lite", "retain-pdf-desktop", "RetainPDF")

_SECRET_KEY_SUBSTRINGS = (
    "api_key",
    "apikey",
    "token",
    "secret",
    "password",
    "authorization",
    "x-api-key",
    "credential",
)

# Allow safe metadata / reference keys to pass through unredacted.
_SAFE_KEY_NAMES = {
    "credential_ref",
    "ocr_env_refs",
    "translation_env_ref",
    "supports_desktop_credential_ref",
    "has_paddle_token",
    "has_mineru_token",
    "has_translation_api_key",
    "max_tokens",
    "max_completion_tokens",
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "tokens",
    "token_count",
}

_SECRET_VALUE_PATTERNS = (
    re.compile(r"safe:v1:[A-Za-z0-9+/=_-]+"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{12,}\b"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{8,}"),
)


def parse_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off", ""):
        return False
    return default


def contains_safe_storage_ciphertext(value: Any) -> str | None:
    """Return the offending path if any string starts with safe:v1:."""
    if isinstance(value, str):
        if value.strip().startswith(SAFE_STORAGE_PREFIX):
            return "<value>"
        return None
    if isinstance(value, dict):
        for k, v in value.items():
            hit = contains_safe_storage_ciphertext(v)
            if hit is not None:
                return f"{k}" if hit == "<value>" else f"{k}.{hit}"
        return None
    if isinstance(value, (list, tuple)):
        for idx, item in enumerate(value):
            hit = contains_safe_storage_ciphertext(item)
            if hit is not None:
                return f"[{idx}]" if hit == "<value>" else f"[{idx}].{hit}"
        return None
    return None


def reject_safe_storage_value(value: Any, field_name: str = "payload") -> None:
    """Reject Electron safeStorage ciphertext before sending to the Rust API (ADR-0008)."""
    hit = contains_safe_storage_ciphertext(value)
    if hit is not None:
        where = field_name if hit == "<value>" else f"{field_name}.{hit}"
        raise ValueError(
            f"encrypted_credential_rejected: {where} contains a desktop safe:v1: encrypted value. "
            "Never pass ciphertext from desktop-config.json; omit the token to use desktop credential_ref "
            "or pass a plaintext token explicitly."
        )


def redact_text(text: str, extra_secrets: tuple[str, ...] = ()) -> str:
    result = str(text)
    for secret in extra_secrets:
        s = str(secret or "").strip()
        if len(s) >= 6:
            result = result.replace(s, "[REDACTED]")
    for pattern in _SECRET_VALUE_PATTERNS:
        result = pattern.sub("[REDACTED]", result)
    return result


def redact_secrets(data: Any, extra_secrets: tuple[str, ...] = ()) -> Any:
    """Recursively redact sensitive fields and secret patterns from dicts/lists/strings."""
    if isinstance(data, str):
        return redact_text(data, extra_secrets)
    if isinstance(data, dict):
        cleaned: dict[str, Any] = {}
        for key, val in data.items():
            key_lower = str(key).lower()
            if key_lower not in _SAFE_KEY_NAMES and any(tok in key_lower for tok in _SECRET_KEY_SUBSTRINGS):
                if isinstance(val, str) and val.strip():
                    cleaned[key] = "[REDACTED]"
                elif isinstance(val, dict):
                    cleaned[key] = redact_secrets(val, extra_secrets)
                else:
                    cleaned[key] = val
            else:
                cleaned[key] = redact_secrets(val, extra_secrets)
        return cleaned
    if isinstance(data, list):
        return [redact_secrets(item, extra_secrets) for item in data]
    if isinstance(data, tuple):
        return tuple(redact_secrets(item, extra_secrets) for item in data)
    return data


def _runtime_ports_files() -> list[Path]:
    """Candidate locations of the desktop runtime-ports.json port file."""
    paths: list[Path] = []
    override = os.environ.get("RETAINPDF_RUNTIME_PORTS_FILE", "").strip()
    if override:
        paths.append(Path(override).expanduser())
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA", "").strip()
        if appdata:
            for name in _USERDATA_DIR_NAMES:
                paths.append(Path(appdata) / name / "runtime-ports.json")
    elif sys.platform == "darwin":
        for name in _USERDATA_DIR_NAMES:
            paths.append(Path.home() / "Library" / "Application Support" / name / "runtime-ports.json")
    else:
        config_home = os.environ.get("XDG_CONFIG_HOME", "").strip()
        base = Path(config_home) if config_home else Path.home() / ".config"
        for name in _USERDATA_DIR_NAMES:
            paths.append(base / name / "runtime-ports.json")
    return paths


def read_runtime_ports_entries() -> list[dict[str, Any]]:
    """Read valid runtime-ports.json documents with their file paths."""
    entries: list[dict[str, Any]] = []
    for path in _runtime_ports_files():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            entry = dict(data)
            entry["_source_file"] = str(path)
            entries.append(entry)
    return entries


def _candidate_api_bases() -> list[str]:
    candidates: list[str] = []
    for data in read_runtime_ports_entries():
        base = str(data.get("api_base") or "").strip().rstrip("/")
        if base:
            candidates.append(base)
        else:
            api_port = data.get("api_port")
            if isinstance(api_port, int) and 0 < api_port < 65536:
                candidates.append(f"http://127.0.0.1:{api_port}")
    candidates.append(DEFAULT_API_BASE)
    deduped: list[str] = []
    seen: set[str] = set()
    for base in candidates:
        if base not in seen:
            seen.add(base)
            deduped.append(base)
    return deduped


def _discover_api_base(api_key: str) -> str:
    """Resolve the desktop API base when ports are assigned dynamically."""
    for base in _candidate_api_bases():
        try:
            with httpx.Client(
                base_url=base,
                headers={"X-API-Key": api_key},
                timeout=2.0,
                trust_env=False,
            ) as client:
                if client.get("/health").status_code == 200:
                    LOG.info("RetainPDF MCP discovered API base %s", base)
                    return base
        except httpx.HTTPError:
            continue
    LOG.warning("RetainPDF MCP found no healthy API via discovery; using %s", DEFAULT_API_BASE)
    return DEFAULT_API_BASE


async def _async_discover_api_base(api_key: str) -> str | None:
    """Async port rediscovery after a transport failure on a dynamic desktop port."""
    for base in _candidate_api_bases():
        try:
            async with httpx.AsyncClient(
                base_url=base,
                headers={"X-API-Key": api_key},
                timeout=2.0,
                trust_env=False,
            ) as probe_client:
                response = await probe_client.get("/health")
                if response.status_code == 200:
                    LOG.info("RetainPDF MCP rediscovered API base %s", base)
                    return base
        except httpx.HTTPError:
            continue
    return None


def _candidate_desktop_executables() -> list[Path]:
    candidates: list[Path] = []
    explicit = os.environ.get("RETAINPDF_DESKTOP_EXE", "").strip()
    if explicit:
        candidates.append(Path(explicit).expanduser())
    if sys.platform == "win32":
        local_appdata = os.environ.get("LOCALAPPDATA", "").strip()
        program_files = os.environ.get("ProgramFiles", "").strip()
        program_files_x86 = os.environ.get("ProgramFiles(x86)", "").strip()
        for root in (local_appdata, program_files, program_files_x86):
            if not root:
                continue
            base = Path(root)
            candidates.extend(
                [
                    base / "Programs" / "RetainPDF Lite" / "RetainPDF Lite.exe",
                    base / "Programs" / "retain-pdf-lite-desktop" / "RetainPDF Lite.exe",
                    base / "RetainPDF Lite" / "RetainPDF Lite.exe",
                    base / "Programs" / "RetainPDF" / "RetainPDF.exe",
                    base / "Programs" / "retain-pdf-desktop" / "RetainPDF.exe",
                    base / "RetainPDF" / "RetainPDF.exe",
                ]
            )
    return candidates


def try_launch_desktop_app(api_key: str, wait_seconds: float = 10.0) -> str | None:
    """Attempt to launch the installed Windows desktop app and wait for /health."""
    if sys.platform != "win32":
        return None
    exe_path: Path | None = None
    for candidate in _candidate_desktop_executables():
        if candidate.is_file():
            exe_path = candidate
            break
    if exe_path is None:
        return None
    try:
        creationflags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
        subprocess.Popen(
            [str(exe_path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            creationflags=creationflags,
        )
    except OSError as exc:
        LOG.warning("Failed to auto-launch RetainPDF desktop executable %s: %s", exe_path, exc)
        return None

    deadline = time.monotonic() + max(1.0, wait_seconds)
    while time.monotonic() < deadline:
        for base in _candidate_api_bases():
            try:
                with httpx.Client(
                    base_url=base,
                    headers={"X-API-Key": api_key},
                    timeout=1.5,
                    trust_env=False,
                ) as client:
                    if client.get("/health").status_code == 200:
                        return base
            except httpx.HTTPError:
                continue
        time.sleep(0.5)
    return None


@dataclass(frozen=True)
class Settings:
    api_base: str
    api_key: str
    paddle_token: str = ""
    deepseek_api_key: str = ""
    deepseek_model: str = ""
    deepseek_base_url: str = ""
    download_dir: Path = Path("./output/mcp-downloads")
    timeout_seconds: float = 120.0
    poll_interval_seconds: float = 5.0
    mineru_token: str = ""
    api_base_auto: bool = True
    permission_profile: str = "full"
    allow_raw_api: bool = False
    auto_launch_desktop: bool = False
    config_path: Path | None = None

    def secret_values(self) -> tuple[str, ...]:
        return tuple(
            v
            for v in (self.api_key, self.paddle_token, self.mineru_token, self.deepseek_api_key)
            if v and v != DEFAULT_DESKTOP_API_KEY
        )


def parse_cli_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--config", default=None)
    parser.add_argument("--permission-profile", default=None)
    parser.add_argument("--allow-raw-api", action="store_true", default=None)
    parser.add_argument("--auto-launch-desktop", action="store_true", default=None)
    args, _ = parser.parse_known_args(argv)
    return args


def load_settings(argv: list[str] | None = None, *, discover_now: bool = True) -> Settings:
    """Load MCP settings with zero-config desktop defaults and optional JSON overrides."""
    args = parse_cli_args(argv)
    config_value = args.config or os.environ.get("RETAINPDF_MCP_CONFIG", "").strip()
    raw: dict[str, Any] = {}
    resolved_config_path: Path | None = None

    if config_value:
        resolved_config_path = Path(config_value).expanduser().resolve()
        try:
            parsed = json.loads(resolved_config_path.read_text(encoding="utf-8"))
        except OSError as exc:
            raise RuntimeError(f"cannot read MCP config: {resolved_config_path}") from exc
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"invalid MCP config JSON: {resolved_config_path}") from exc
        if not isinstance(parsed, dict):
            raise RuntimeError(f"MCP config must be a JSON object: {resolved_config_path}")
        raw = parsed
        reject_safe_storage_value(raw, "config")

    def value(name: str, env_name: str, default: str = "") -> str:
        raw_val = raw.get(name)
        if raw_val is not None and str(raw_val).strip():
            return str(raw_val).strip()
        env_val = os.environ.get(env_name, "").strip()
        if env_val:
            return env_val
        return default

    profile_raw = (
        args.permission_profile
        or value("permission_profile", "RETAINPDF_MCP_PROFILE", "full")
    ).strip().lower()
    if profile_raw not in VALID_PERMISSION_PROFILES:
        raise RuntimeError(
            f"invalid permission profile {profile_raw!r}; expected one of {', '.join(VALID_PERMISSION_PROFILES)}"
        )

    allow_raw_api = (
        True
        if args.allow_raw_api is True
        else parse_bool(
            raw.get("allow_raw_api", os.environ.get("RETAINPDF_MCP_ALLOW_RAW_API", "")),
            default=False,
        )
    )
    auto_launch_desktop = (
        True
        if args.auto_launch_desktop is True
        else parse_bool(
            raw.get("auto_launch_desktop", os.environ.get("RETAINPDF_MCP_AUTO_LAUNCH_DESKTOP", "")),
            default=False,
        )
    )

    api_key = value("api_key", "RETAINPDF_API_KEY", DEFAULT_DESKTOP_API_KEY)
    configured_base = value("api_base", "RETAINPDF_API_BASE", "").rstrip("/")
    api_base_auto = not configured_base or configured_base.lower() == "auto"
    if api_base_auto:
        api_base = _discover_api_base(api_key) if discover_now else DEFAULT_API_BASE
    else:
        api_base = configured_base

    paddle_token = value("paddle_token", "PADDLE_API_KEY", "")
    mineru_token = value("mineru_token", "MINERU_API_TOKEN", "")
    deepseek_api_key = value("deepseek_api_key", "DEEPSEEK_API_KEY", "")

    for field_name, field_val in (
        ("paddle_token", paddle_token),
        ("mineru_token", mineru_token),
        ("deepseek_api_key", deepseek_api_key),
    ):
        reject_safe_storage_value(field_val, field_name)

    download_dir = Path(
        value("download_dir", "RETAINPDF_MCP_DOWNLOAD_DIR", "./output/mcp-downloads")
    )
    return Settings(
        api_base=api_base,
        api_key=api_key,
        paddle_token=paddle_token,
        mineru_token=mineru_token,
        deepseek_api_key=deepseek_api_key,
        deepseek_model=value("deepseek_model", "RETAINPDF_AI_MODEL", ""),
        deepseek_base_url=value("deepseek_base_url", "RETAINPDF_AI_BASE_URL", "").rstrip("/"),
        download_dir=download_dir,
        timeout_seconds=float(raw.get("timeout_seconds", os.environ.get("RETAINPDF_MCP_TIMEOUT", 120))),
        poll_interval_seconds=float(raw.get("poll_interval_seconds", 5)),
        api_base_auto=api_base_auto,
        permission_profile=profile_raw,
        allow_raw_api=allow_raw_api,
        auto_launch_desktop=auto_launch_desktop,
        config_path=resolved_config_path,
    )
