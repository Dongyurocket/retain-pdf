"""Async HTTP client, port rediscovery, capabilities cache, ADR-0008 credential_ref, and streaming downloads."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from .config import (
    ALLOWLISTED_OCR_CREDENTIAL_REFS,
    ALLOWLISTED_TRANSLATION_CREDENTIAL_REF,
    DEFAULT_API_BASE,
    Settings,
    _async_discover_api_base,
    load_settings,
    redact_text,
    reject_safe_storage_value,
    try_launch_desktop_app,
)

LOG = logging.getLogger("retainpdf-mcp")

_TRANSPORT_RETRY_ERRORS = (
    httpx.ConnectError,
    httpx.ConnectTimeout,
    httpx.RemoteProtocolError,
)

_CAPABILITIES_CACHE_TTL_SECONDS = 60.0

# Exact field allowlists matching Rust #[serde(deny_unknown_fields)] structs.
_OCR_INPUT_TOP_FIELDS = frozenset(
    {
        "provider",
        "mineru_token",
        "model_version",
        "paddle_token",
        "credential_ref",
        "paddle_api_url",
        "paddle_model",
        "is_ocr",
        "disable_formula",
        "disable_table",
        "language",
        "page_ranges",
        "data_id",
        "no_cache",
        "cache_tolerance",
        "extra_formats",
        "poll_interval",
        "poll_timeout",
        "options",
    }
)

_TRANSLATION_INPUT_TOP_FIELDS = frozenset(
    {
        "mode",
        "math_mode",
        "skip_title_translation",
        "classify_batch_size",
        "rule_profile_name",
        "custom_rules_text",
        "glossary_id",
        "glossary_entries",
        "context_mode",
        "glossary_mode",
        "memory_mode",
        "api_key",
        "credential_ref",
        "model",
        "base_url",
        "url",
        "temperature",
        "top_p",
        "timeout_seconds",
        "max_retries",
        "reasoning_effort",
        "options",
        "start_page",
        "end_page",
        "batch_size",
        "workers",
    }
)

_RENDER_INPUT_TOP_FIELDS = frozenset(
    {
        "toc_mode",
        "symbol_replace",
        "rpr_font_weight",
        "engine",
        "render_mode",
        "compile_workers",
        "typst_font_family",
        "pdf_compress_dpi",
        "translated_pdf_name",
        "body_font_size_factor",
        "body_leading_factor",
        "inner_bbox_shrink_x",
        "inner_bbox_shrink_y",
        "inner_bbox_dense_shrink_x",
        "inner_bbox_dense_shrink_y",
        "font_unify_mode",
        "source_cleanup_strategy",
    }
)

_GLOSSARY_ENTRY_FIELDS = frozenset(
    {"source", "target", "note", "level", "match_mode", "context"}
)


def encode_path_segment(value: str) -> str:
    return quote(str(value), safe="")


class RetainPdfApiError(RuntimeError):
    """Structured error inheriting RuntimeError for backward compatibility."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        error_code: str = "api_error",
        details: Any = None,
        retryable: bool = False,
        hint: str = "",
    ) -> None:
        self.status_code = status_code
        self.error_code = error_code
        self.details = details
        self.retryable = retryable
        self.hint = hint
        full_msg = message
        if error_code and error_code not in message:
            full_msg = f"[{error_code}] {message}"
        if hint and hint not in full_msg:
            full_msg = f"{full_msg} | Hint: {hint}"
        super().__init__(full_msg)

    def to_dict(self) -> dict[str, Any]:
        return {
            "error": {
                "code": self.error_code,
                "message": str(self),
                "status_code": self.status_code,
                "retryable": self.retryable,
                "hint": self.hint,
                "details": self.details,
            }
        }


class RetainPdfClient:
    """Manages HTTP connections, dynamic port discovery, capabilities caching, and credentials."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings: Settings | None = settings
        self._active_api_base: str = settings.api_base.rstrip("/") if settings else ""
        self._shared_client: httpx.AsyncClient | None = None
        self._shared_client_base: str = ""
        self._shared_client_key: str = ""
        self._shared_client_timeout: float = 0.0
        self._shared_client_loop: asyncio.AbstractEventLoop | None = None
        self._capabilities_cache: dict[str, Any] | None = None
        self._capabilities_cached_at: float = 0.0
        # Optional backward-compatibility shim bound by mcp/retainpdf_mcp.py
        self._compat_module: Any = None

    def bind_compat_module(self, module: Any) -> None:
        self._compat_module = module

    def _sync_from_compat(self) -> None:
        mod = self._compat_module
        if mod is None:
            return
        mod_settings = getattr(mod, "_settings", None)
        if mod_settings is not self._settings:
            self._settings = mod_settings
            self._capabilities_cache = None
            self._capabilities_cached_at = 0.0
        mod_base = getattr(mod, "_active_api_base", "")
        if mod_base != self._active_api_base:
            self._active_api_base = mod_base
        mod_client = getattr(mod, "_shared_client", None)
        if mod_client is not self._shared_client:
            self._shared_client = mod_client
            self._shared_client_base = getattr(mod, "_shared_client_base", "")
            self._shared_client_key = getattr(mod, "_shared_client_key", "")
            self._shared_client_timeout = getattr(mod, "_shared_client_timeout", 0.0)
            self._shared_client_loop = getattr(mod, "_shared_client_loop", None)

    def _sync_to_compat(self) -> None:
        mod = self._compat_module
        if mod is None:
            return
        mod._settings = self._settings
        mod._active_api_base = self._active_api_base
        mod._shared_client = self._shared_client
        mod._shared_client_base = self._shared_client_base
        mod._shared_client_key = self._shared_client_key
        mod._shared_client_timeout = self._shared_client_timeout
        mod._shared_client_loop = self._shared_client_loop

    def reset(self, settings: Settings | None) -> None:
        self._settings = settings
        self._active_api_base = settings.api_base.rstrip("/") if settings else ""
        self._shared_client = None
        self._shared_client_base = ""
        self._shared_client_key = ""
        self._shared_client_timeout = 0.0
        self._shared_client_loop = None
        self._capabilities_cache = None
        self._capabilities_cached_at = 0.0
        self._sync_to_compat()

    def get_settings(self) -> Settings:
        self._sync_from_compat()
        if self._settings is None:
            self._settings = load_settings()
            self._active_api_base = self._settings.api_base.rstrip("/")
            self._sync_to_compat()
        return self._settings

    @property
    def active_api_base(self) -> str:
        s = self.get_settings()
        if s.api_base_auto:
            return (self._active_api_base or "").rstrip("/")
        return (self._active_api_base or s.api_base or DEFAULT_API_BASE).rstrip("/")

    async def _invalidate_connection_state(self) -> None:
        s = self.get_settings()
        if s.api_base_auto:
            self._active_api_base = ""
        self._capabilities_cache = None
        self._capabilities_cached_at = 0.0
        await self.close_shared_client()

    async def _ensure_verified_base(self) -> None:
        s = self.get_settings()
        if s.api_base_auto and not self.active_api_base:
            if not await self.rediscover_api_base():
                raise self._unreachable_error(
                    RuntimeError("no verified RetainPDF backend discovered")
                )

    def _headers(self, current: Settings | None = None, *, idempotency_key: str = "") -> dict[str, str]:
        s = current or self.get_settings()
        headers = {"X-API-Key": s.api_key}
        key = str(idempotency_key or "").strip()
        if key:
            headers["Idempotency-Key"] = key
        return headers

    def _httpx_module(self) -> Any:
        if self._compat_module is not None and hasattr(self._compat_module, "httpx"):
            return self._compat_module.httpx
        return httpx

    async def close_shared_client(self) -> None:
        self._sync_from_compat()
        client = self._shared_client
        self._shared_client = None
        self._shared_client_base = ""
        self._shared_client_key = ""
        self._shared_client_timeout = 0.0
        self._shared_client_loop = None
        self._sync_to_compat()
        if client is not None and not getattr(client, "is_closed", True):
            try:
                await client.aclose()
            except Exception:
                pass

    async def get_client(self) -> httpx.AsyncClient:
        s = self.get_settings()
        base = self.active_api_base
        loop = asyncio.get_running_loop()
        if (
            self._shared_client is not None
            and not self._shared_client.is_closed
            and self._shared_client_base == base
            and self._shared_client_key == s.api_key
            and self._shared_client_timeout == s.timeout_seconds
            and self._shared_client_loop is loop
        ):
            return self._shared_client
        await self.close_shared_client()
        http_mod = self._httpx_module()
        self._shared_client = http_mod.AsyncClient(
            base_url=base,
            headers=self._headers(s),
            timeout=s.timeout_seconds,
            trust_env=False,
        )
        self._shared_client_base = base
        self._shared_client_key = s.api_key
        self._shared_client_timeout = s.timeout_seconds
        self._shared_client_loop = loop
        self._sync_to_compat()
        return self._shared_client

    async def rediscover_api_base(self) -> bool:
        s = self.get_settings()
        if not s.api_base_auto:
            return False
        discover_fn = _async_discover_api_base
        if self._compat_module is not None and hasattr(self._compat_module, "_async_discover_api_base"):
            discover_fn = self._compat_module._async_discover_api_base
        discovered = await discover_fn(s.api_key)
        if not discovered and s.auto_launch_desktop:
            discovered = await asyncio.to_thread(try_launch_desktop_app, s.api_key)
        if not discovered:
            return False
        self._active_api_base = discovered.rstrip("/")
        self._capabilities_cache = None
        self._capabilities_cached_at = 0.0
        self._sync_to_compat()
        await self.close_shared_client()
        return True

    def _unreachable_error(self, exc: Exception) -> RetainPdfApiError:
        s = self.get_settings()
        base = self.active_api_base
        hint = (
            "Start the RetainPDF desktop application (or local Rust API server) and retry. "
            "If using a non-default URL or key, set RETAINPDF_API_BASE / RETAINPDF_API_KEY or pass --config. "
            "For unattended Windows setups, pass --auto-launch-desktop or RETAINPDF_MCP_AUTO_LAUNCH_DESKTOP=1."
        )
        target_label = (
            f"at {base}"
            if base
            else "(auto-discovery failed; no verified RetainPDF backend found)"
        )
        return RetainPdfApiError(
            f"RetainPDF API unreachable {target_label}: {redact_text(str(exc), s.secret_values())}",
            error_code="desktop_unreachable",
            retryable=True,
            hint=hint,
            details={"api_base": base, "api_base_auto": s.api_base_auto, "verified": bool(base)},
        )

    def unwrap(self, response: httpx.Response) -> Any:
        s = self.get_settings()
        secrets = s.secret_values()
        try:
            payload = response.json()
        except ValueError as exc:
            detail = redact_text(response.text[:300].replace("\n", " "), secrets)
            raise RetainPdfApiError(
                f"RetainPDF returned non-JSON HTTP {response.status_code}: {detail}",
                status_code=response.status_code,
                error_code="invalid_json_response",
            ) from exc

        if response.status_code >= 400:
            message = "request failed"
            error_code = f"http_{response.status_code}"
            details: Any = None
            if isinstance(payload, dict):
                raw_msg = payload.get("message") or payload.get("detail") or "request failed"
                message = redact_text(str(raw_msg), secrets)
                err_obj = payload.get("error")
                if isinstance(err_obj, dict):
                    if err_obj.get("code"):
                        error_code = str(err_obj["code"])
                    details = err_obj.get("details")
            raise RetainPdfApiError(
                f"RetainPDF HTTP {response.status_code}: {message}",
                status_code=response.status_code,
                error_code=error_code,
                details=details,
                retryable=response.status_code in (429, 502, 503, 504),
            )

        if isinstance(payload, dict) and "code" in payload:
            code = payload.get("code")
            if code not in (0, "0", None):
                msg = redact_text(str(payload.get("message", "request failed")), secrets)
                raise RetainPdfApiError(
                    f"RetainPDF API error {code}: {msg}",
                    status_code=response.status_code,
                    error_code=str(code),
                )
            return payload.get("data", payload)
        return payload

    async def request(
        self,
        method: str,
        path: str,
        *,
        idempotency_key: str = "",
        **kwargs: Any,
    ) -> httpx.Response:
        await self._ensure_verified_base()
        if idempotency_key:
            headers = dict(kwargs.pop("headers", None) or {})
            headers["Idempotency-Key"] = str(idempotency_key).strip()
            kwargs["headers"] = headers
        client = await self.get_client()
        try:
            return await client.request(method, path, **kwargs)
        except _TRANSPORT_RETRY_ERRORS as exc:
            await self._invalidate_connection_state()
            if not await self.rediscover_api_base():
                raise self._unreachable_error(exc) from exc
            client = await self.get_client()
            try:
                return await client.request(method, path, **kwargs)
            except _TRANSPORT_RETRY_ERRORS as retry_exc:
                await self._invalidate_connection_state()
                raise self._unreachable_error(retry_exc) from retry_exc

    async def json(
        self,
        method: str,
        path: str,
        *,
        idempotency_key: str = "",
        **kwargs: Any,
    ) -> Any:
        # Honor legacy monkeypatching of retainpdf_mcp._json if active.
        mod = self._compat_module
        if mod is not None:
            compat_json = getattr(mod, "_json", None)
            compat_orig = getattr(mod, "_orig_json", None)
            if compat_json is not None and compat_orig is not None and compat_json is not compat_orig:
                call_kwargs = dict(kwargs)
                if idempotency_key:
                    headers = dict(call_kwargs.get("headers") or {})
                    headers["Idempotency-Key"] = str(idempotency_key).strip()
                    call_kwargs["headers"] = headers
                return await compat_json(method, path, **call_kwargs)
        response = await self.request(method, path, idempotency_key=idempotency_key, **kwargs)
        return self.unwrap(response)

    async def get_capabilities(self, *, refresh: bool = False) -> dict[str, Any]:
        now = time.monotonic()
        if (
            not refresh
            and self._capabilities_cache is not None
            and (now - self._capabilities_cached_at) < _CAPABILITIES_CACHE_TTL_SECONDS
        ):
            return self._capabilities_cache
        data = await self.json("GET", "/api/v1/capabilities")
        if isinstance(data, dict):
            self._capabilities_cache = data
            self._capabilities_cached_at = now
            return data
        return {}

    async def get_capabilities_best_effort(self) -> dict[str, Any] | None:
        try:
            return await self.get_capabilities(refresh=False)
        except Exception as exc:
            LOG.debug("Skipping capabilities auto-probe: %s", exc)
            return None

    async def upload_pdf(self, file_path: str, developer_mode: bool = False) -> Any:
        source = Path(file_path).expanduser().resolve()
        if not source.is_file():
            raise RetainPdfApiError(
                f"PDF file does not exist: {source}",
                error_code="file_not_found",
            )
        if source.suffix.lower() != ".pdf":
            raise RetainPdfApiError(
                f"RetainPDF expects a .pdf file: {source}",
                error_code="invalid_file_type",
            )
        await self._ensure_verified_base()
        with source.open("rb") as handle:
            client = await self.get_client()
            try:
                response = await client.post(
                    "/api/v1/uploads",
                    files={"file": (source.name, handle, "application/pdf")},
                    data={"developer_mode": str(developer_mode).lower()},
                )
            except _TRANSPORT_RETRY_ERRORS as exc:
                await self._invalidate_connection_state()
                if not await self.rediscover_api_base():
                    raise self._unreachable_error(exc) from exc
                handle.seek(0)
                client = await self.get_client()
                try:
                    response = await client.post(
                        "/api/v1/uploads",
                        files={"file": (source.name, handle, "application/pdf")},
                        data={"developer_mode": str(developer_mode).lower()},
                    )
                except _TRANSPORT_RETRY_ERRORS as retry_exc:
                    await self._invalidate_connection_state()
                    raise self._unreachable_error(retry_exc) from retry_exc
        return self.unwrap(response)

    async def download_stream(
        self,
        endpoint: str,
        *,
        output_path: str = "",
        default_filename: str,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        s = self.get_settings()
        if output_path:
            destination = Path(output_path).expanduser().resolve()
        else:
            destination = (s.download_dir / default_filename).expanduser().resolve()
        destination.parent.mkdir(parents=True, exist_ok=True)

        async def _stream_once(client: httpx.AsyncClient) -> tuple[int, str]:
            async with client.stream("GET", endpoint, params=params) as response:
                if response.status_code >= 400:
                    raw_body = (await response.aread()).decode("utf-8", "replace")[:300]
                    body = redact_text(raw_body, s.secret_values())
                    raise RetainPdfApiError(
                        f"RetainPDF download HTTP {response.status_code}: {body}",
                        status_code=response.status_code,
                        error_code=f"http_{response.status_code}",
                    )
                written = 0
                digest = hashlib.sha256()
                with destination.open("wb") as handle:
                    async for chunk in response.aiter_bytes():
                        handle.write(chunk)
                        digest.update(chunk)
                        written += len(chunk)
                return written, digest.hexdigest()

        await self._ensure_verified_base()
        client = await self.get_client()
        try:
            size, sha256_hex = await _stream_once(client)
        except _TRANSPORT_RETRY_ERRORS as exc:
            await self._invalidate_connection_state()
            if not await self.rediscover_api_base():
                raise self._unreachable_error(exc) from exc
            client = await self.get_client()
            try:
                size, sha256_hex = await _stream_once(client)
            except _TRANSPORT_RETRY_ERRORS as retry_exc:
                await self._invalidate_connection_state()
                raise self._unreachable_error(retry_exc) from retry_exc

        return {"path": str(destination), "bytes": size, "sha256": sha256_hex}

    def build_job_payload(
        self,
        *,
        upload_id: str = "",
        source_url: str = "",
        artifact_job_id: str = "",
        workflow: str = "book",
        provider: str = "paddle",
        paddle_token: str = "",
        mineru_token: str = "",
        ocr_credential_ref: str = "",
        translation_api_key: str = "",
        translation_credential_ref: str = "",
        model: str = "",
        base_url: str = "",
        mode: str = "sci",
        math_mode: str = "direct_typst",
        language: str = "ch",
        page_ranges: str = "",
        render_mode: str = "auto",
        render_engine: str = "",
        translation_engine: str = "",
        glossary_id: str = "",
        glossary_entries: list[dict[str, Any]] | None = None,
        rule_profile_name: str = "",
        custom_rules_text: str = "",
        skip_title_translation: bool = False,
        reasoning_effort: str = "",
        context_mode: str = "",
        glossary_mode: str = "",
        memory_mode: str = "",
        temperature: float | None = None,
        top_p: float | None = None,
        max_retries: int | None = None,
        start_page: int | None = None,
        end_page: int | None = None,
        workers: int = 0,
        batch_size: int = 1,
        compile_workers: int = 0,
        timeout_seconds: int = 1800,
        ocr_options: dict[str, Any] | None = None,
        translation_options: dict[str, Any] | None = None,
        render_options: dict[str, Any] | None = None,
        capabilities: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Build a Rust CreateJobInput-compliant payload with ADR-0008 credential_ref preference."""
        s = self.get_settings()

        # Reject any Electron safe:v1: ciphertext up front.
        for fname, fval in (
            ("paddle_token", paddle_token),
            ("mineru_token", mineru_token),
            ("translation_api_key", translation_api_key),
            ("ocr_options", ocr_options),
            ("translation_options", translation_options),
            ("render_options", render_options),
        ):
            reject_safe_storage_value(fval, fname)

        caps = capabilities if isinstance(capabilities, dict) else {}
        desktop_creds = caps.get("desktop_credentials") if isinstance(caps.get("desktop_credentials"), dict) else {}
        cap_defaults = caps.get("defaults") if isinstance(caps.get("defaults"), dict) else {}

        resolved_provider = (provider or str(cap_defaults.get("ocr_provider") or "") or "paddle").strip()
        provider_lower = resolved_provider.lower()

        # --- OCR section ---
        ocr: dict[str, Any] = {"provider": resolved_provider, "language": language}
        if page_ranges:
            ocr["page_ranges"] = page_ranges

        nested_ocr_opts: dict[str, Any] = {}
        if isinstance(ocr_options, dict):
            for k, v in ocr_options.items():
                if v is None:
                    continue
                if k == "options" and isinstance(v, dict):
                    nested_ocr_opts.update(v)
                elif k in _OCR_INPUT_TOP_FIELDS:
                    # Never inject empty paddle_api_url (preserves auto-chunking).
                    if k == "paddle_api_url" and not str(v).strip():
                        continue
                    ocr[k] = v
                else:
                    nested_ocr_opts[k] = v
        if nested_ocr_opts:
            ocr["options"] = nested_ocr_opts

        # OCR credentials: explicit token/ref > desktop credential_ref > local config token.
        explicit_ocr_ref = str(ocr_credential_ref or ocr.get("credential_ref") or "").strip()
        if provider_lower == "paddle":
            explicit_token = str(paddle_token or ocr.get("paddle_token") or "").strip()
            if explicit_token:
                ocr["paddle_token"] = explicit_token
            elif explicit_ocr_ref:
                ocr["credential_ref"] = explicit_ocr_ref
            elif desktop_creds.get("has_paddle_token"):
                ocr_env_refs = desktop_creds.get("ocr_env_refs") or {}
                ocr["credential_ref"] = str(
                    ocr_env_refs.get("paddle") or ALLOWLISTED_OCR_CREDENTIAL_REFS["paddle"]
                )
            elif s.paddle_token:
                ocr["paddle_token"] = s.paddle_token
            elif "paddle_token" not in ocr:
                ocr["paddle_token"] = ""
            # Never leak mineru_token into paddle request.
            ocr.pop("mineru_token", None)
        elif provider_lower == "mineru":
            explicit_token = str(mineru_token or ocr.get("mineru_token") or "").strip()
            if explicit_token:
                ocr["mineru_token"] = explicit_token
            elif explicit_ocr_ref:
                ocr["credential_ref"] = explicit_ocr_ref
            elif desktop_creds.get("has_mineru_token"):
                ocr_env_refs = desktop_creds.get("ocr_env_refs") or {}
                ocr["credential_ref"] = str(
                    ocr_env_refs.get("mineru") or ALLOWLISTED_OCR_CREDENTIAL_REFS["mineru"]
                )
            elif s.mineru_token:
                ocr["mineru_token"] = s.mineru_token
            elif "mineru_token" not in ocr:
                ocr["mineru_token"] = ""
            # Never fallback to paddle_token when provider is mineru.
            ocr.pop("paddle_token", None)
        else:
            if explicit_ocr_ref:
                ocr["credential_ref"] = explicit_ocr_ref

        # Guard: never leave empty paddle_api_url in payload.
        if "paddle_api_url" in ocr and not str(ocr["paddle_api_url"]).strip():
            ocr.pop("paddle_api_url", None)

        # --- Translation section ---
        resolved_model = (
            str(model or "").strip()
            or str(s.deepseek_model or "").strip()
            or str(cap_defaults.get("translation_model") or "").strip()
        )
        resolved_base_url = (
            str(base_url or "").strip()
            or str(s.deepseek_base_url or "").strip()
            or str(cap_defaults.get("translation_base_url") or "").strip()
        ).rstrip("/")

        translation: dict[str, Any] = {
            "mode": mode,
            "math_mode": math_mode,
            "batch_size": batch_size,
            "workers": workers,
        }
        if resolved_model:
            translation["model"] = resolved_model
        if resolved_base_url:
            translation["base_url"] = resolved_base_url
        if glossary_id:
            translation["glossary_id"] = glossary_id
        if glossary_entries:
            sanitized_entries: list[dict[str, Any]] = []
            for entry in glossary_entries:
                if not isinstance(entry, dict):
                    continue
                clean_entry = {
                    k: str(v) for k, v in entry.items() if k in _GLOSSARY_ENTRY_FIELDS and v is not None
                }
                if clean_entry.get("source"):
                    sanitized_entries.append(clean_entry)
            if sanitized_entries:
                translation["glossary_entries"] = sanitized_entries
        if rule_profile_name:
            translation["rule_profile_name"] = rule_profile_name
        if custom_rules_text:
            translation["custom_rules_text"] = custom_rules_text
        if skip_title_translation:
            translation["skip_title_translation"] = True
        if reasoning_effort:
            translation["reasoning_effort"] = reasoning_effort
        if context_mode:
            translation["context_mode"] = context_mode
        if glossary_mode:
            translation["glossary_mode"] = glossary_mode
        if memory_mode:
            translation["memory_mode"] = memory_mode
        if temperature is not None:
            translation["temperature"] = float(temperature)
        if top_p is not None:
            translation["top_p"] = float(top_p)
        if max_retries is not None:
            translation["max_retries"] = int(max_retries)
        if start_page is not None:
            translation["start_page"] = int(start_page)
        if end_page is not None:
            translation["end_page"] = int(end_page)

        nested_trans_opts: dict[str, Any] = {}
        if isinstance(translation_options, dict):
            for k, v in translation_options.items():
                if v is None:
                    continue
                if k == "options" and isinstance(v, dict):
                    nested_trans_opts.update(v)
                elif k in _TRANSLATION_INPUT_TOP_FIELDS:
                    translation[k] = v
                else:
                    nested_trans_opts[k] = v
        if translation_engine:
            nested_trans_opts["engine"] = translation_engine.strip()
        if nested_trans_opts:
            translation["options"] = nested_trans_opts

        # Translation credentials: explicit key/ref > desktop credential_ref > local config key.
        explicit_trans_key = str(translation_api_key or translation.get("api_key") or "").strip()
        explicit_trans_ref = str(translation_credential_ref or translation.get("credential_ref") or "").strip()
        if explicit_trans_key:
            translation["api_key"] = explicit_trans_key
        elif explicit_trans_ref:
            translation["credential_ref"] = explicit_trans_ref
        elif desktop_creds.get("has_translation_api_key"):
            translation["credential_ref"] = str(
                desktop_creds.get("translation_env_ref") or ALLOWLISTED_TRANSLATION_CREDENTIAL_REF
            )
            translation.pop("api_key", None)
        elif s.deepseek_api_key:
            translation["api_key"] = s.deepseek_api_key

        # --- Source section ---
        source: dict[str, Any] = {}
        if upload_id:
            source["upload_id"] = upload_id
        if source_url:
            source["source_url"] = source_url
        if artifact_job_id:
            source["artifact_job_id"] = artifact_job_id

        payload: dict[str, Any] = {"workflow": workflow, "source": source, "ocr": ocr}
        if workflow != "render":
            payload["translation"] = translation

        # --- Render section ---
        if workflow in ("book", "render"):
            render: dict[str, Any] = {"render_mode": render_mode}
            resolved_engine = (
                str(render_engine or "").strip()
                or str(cap_defaults.get("render_engine") or "").strip()
            )
            if resolved_engine:
                render["engine"] = resolved_engine
            if compile_workers and compile_workers > 0:
                render["compile_workers"] = int(compile_workers)
            if isinstance(render_options, dict):
                for k, v in render_options.items():
                    if v is None:
                        continue
                    if k not in _RENDER_INPUT_TOP_FIELDS:
                        raise RetainPdfApiError(
                            f"Unknown render_options field: {k!r}. Allowed fields: {sorted(_RENDER_INPUT_TOP_FIELDS)}",
                            error_code="invalid_render_option",
                        )
                    if k == "compile_workers" and int(v) <= 0:
                        continue
                    render[k] = v
            payload["render"] = render

        payload["runtime"] = {"timeout_seconds": int(timeout_seconds)}
        return payload


default_client = RetainPdfClient()
