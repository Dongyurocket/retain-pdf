"""Zero-config desktop discovery, CLI/env settings, ADR-0008 credential guards, and redaction."""

from __future__ import annotations

import argparse
import ctypes
import ipaddress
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
from urllib.parse import urlparse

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


def _is_loopback_api_base(raw_base: str) -> bool:
    try:
        parsed = urlparse(str(raw_base or "").strip())
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    host = (parsed.hostname or "").strip().lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _is_pid_alive(pid: int) -> bool:
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    if sys.platform == "win32":
        kernel32 = getattr(ctypes, "windll", None)
        if kernel32 is None:
            return True
        k32 = kernel32.kernel32
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        ERROR_ACCESS_DENIED = 5
        handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return k32.GetLastError() == ERROR_ACCESS_DENIED
        try:
            exit_code = ctypes.c_ulong(0)
            ok = k32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
            return (not ok) or exit_code.value == STILL_ACTIVE
        finally:
            k32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def _candidate_discovery_targets() -> list[tuple[str, str]]:
    targets: list[tuple[str, str]] = []
    seen: set[str] = set()
    for data in read_runtime_ports_entries():
        base = str(data.get("api_base") or "").strip().rstrip("/")
        if not base:
            api_port = data.get("api_port")
            if isinstance(api_port, int) and not isinstance(api_port, bool) and 0 < api_port < 65536:
                base = f"http://127.0.0.1:{api_port}"
        if not base or base in seen:
            continue
        if not _is_loopback_api_base(base):
            LOG.warning("Skipping non-loopback runtime-ports candidate: %s", base)
            continue
        entry_pid = data.get("backend_pid") or data.get("api_pid") or data.get("pid")
        if isinstance(entry_pid, int) and not isinstance(entry_pid, bool) and entry_pid > 0:
            if not _is_pid_alive(entry_pid):
                LOG.warning(
                    "Skipping stale runtime-ports candidate %s (dead pid=%s)", base, entry_pid
                )
                continue
        seen.add(base)
        expected_edition = str(data.get("edition") or "").strip().lower()
        targets.append((base, expected_edition))
    if DEFAULT_API_BASE not in seen:
        targets.append((DEFAULT_API_BASE, ""))
    return targets


def _candidate_api_bases() -> list[str]:
    return [base for base, _ in _candidate_discovery_targets()]


def _is_valid_health_response(response: httpx.Response, *, expected_edition: str = "") -> bool:
    if response.status_code != 200:
        return False
    try:
        body = response.json()
    except ValueError:
        return False
    if not isinstance(body, dict):
        return False
    data = body.get("data") if isinstance(body.get("data"), dict) else body
    status = str(data.get("status") or "").strip().lower()
    if status not in ("up", "degraded"):
        return False
    has_valid_edition = False
    edition_raw = data.get("edition")
    if edition_raw is not None and str(edition_raw).strip() != "":
        edition = str(edition_raw).strip().lower()
        if edition not in ("lite", "classic"):
            return False
        if expected_edition and edition != expected_edition:
            return False
        has_valid_edition = True
    db_raw = data.get("db")
    has_valid_db = isinstance(db_raw, str) and db_raw.strip().lower() in ("ok", "error")
    queue_depth = data.get("queue_depth")
    has_valid_queue = isinstance(queue_depth, int) and not isinstance(queue_depth, bool) and queue_depth >= 0
    running_jobs = data.get("running_jobs")
    has_valid_running = isinstance(running_jobs, int) and not isinstance(running_jobs, bool) and running_jobs >= 0
    has_full_runtime_stats = has_valid_db and has_valid_queue and has_valid_running
    if not (has_valid_edition or has_full_runtime_stats):
        return False
    return True


def _discover_api_base(_api_key: str) -> str | None:
    """Resolve the desktop API base via keyless /health identity probing.

    Returns None when no verified RetainPDF backend responds; callers must NOT
    silently fall back to sending API keys to an unverified default port.
    """
    for base, expected_edition in _candidate_discovery_targets():
        try:
            with httpx.Client(
                base_url=base,
                headers={},
                timeout=2.0,
                trust_env=False,
            ) as client:
                response = client.get("/health")
                if _is_valid_health_response(response, expected_edition=expected_edition):
                    LOG.info("RetainPDF MCP discovered API base %s", base)
                    return base
        except httpx.HTTPError:
            continue
    LOG.warning("RetainPDF MCP found no verified RetainPDF API via auto-discovery")
    return None


async def _async_discover_api_base(_api_key: str) -> str | None:
    """Async port rediscovery after a transport failure on a dynamic desktop port."""
    for base, expected_edition in _candidate_discovery_targets():
        try:
            async with httpx.AsyncClient(
                base_url=base,
                headers={},
                timeout=2.0,
                trust_env=False,
            ) as probe_client:
                response = await probe_client.get("/health")
                if _is_valid_health_response(response, expected_edition=expected_edition):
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


def try_launch_desktop_app(_api_key: str, wait_seconds: float = 45.0) -> str | None:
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
        for base, expected_edition in _candidate_discovery_targets():
            try:
                with httpx.Client(
                    base_url=base,
                    headers={},
                    timeout=1.5,
                    trust_env=False,
                ) as client:
                    if _is_valid_health_response(
                        client.get("/health"), expected_edition=expected_edition
                    ):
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
        # Stay in unverified ("") state if discovery fails so authenticated
        # requests are never sent to an unverified default port (41000).
        api_base = (_discover_api_base(api_key) or "") if discover_now else ""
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
