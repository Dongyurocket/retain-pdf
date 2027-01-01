"""Domain B: PDF upload, translation/render job creation, batch submission, polling, and stage control."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..client import RetainPdfApiError, RetainPdfClient, encode_path_segment
from ..config import reject_safe_storage_value
from ..permissions import PermissionTier, require_permission
from . import (
    Context,
    FastMCP,
    compact_job_view,
    download_job_artifact,
    normalize_artifact_name,
    register_tool,
)

_TERMINAL_STATUSES = frozenset({"succeeded", "failed", "canceled", "cancelled"})


async def _wait_for_job_impl(
    client: RetainPdfClient,
    job_id: str,
    *,
    timeout_seconds: int = 180,
    poll_interval_seconds: float = 5.0,
    compact: bool = True,
    ctx: Context | None = None,
) -> dict[str, Any]:
    normalized_job_id = str(job_id or "").strip()
    if not normalized_job_id:
        raise RetainPdfApiError("job_id is required", error_code="invalid_argument")
    bounded_timeout = max(1, min(int(timeout_seconds), 86400))
    interval = max(0.5, float(poll_interval_seconds))
    deadline = asyncio.get_running_loop().time() + bounded_timeout
    encoded = encode_path_segment(normalized_job_id)

    last: Any = None
    last_reported: tuple[float | None, str] = (None, "")
    while True:
        last = await client.json("GET", f"/api/v1/jobs/{encoded}")
        status = str(last.get("status", "")).lower() if isinstance(last, dict) else ""
        snapshot = last.get("stage_snapshot") if isinstance(last, dict) and isinstance(last.get("stage_snapshot"), dict) else {}
        stage_label = str(snapshot.get("display_stage") or snapshot.get("stage") or status or "running")
        progress_obj = snapshot.get("progress") if isinstance(snapshot.get("progress"), dict) else {}
        percent = progress_obj.get("percent")

        if ctx is not None and hasattr(ctx, "report_progress"):
            prog_val = float(percent) if isinstance(percent, (int, float)) else 0.0
            msg = f"{stage_label} ({status})"
            if (prog_val, msg) != last_reported:
                try:
                    await ctx.report_progress(progress=prog_val, total=100.0, message=msg)
                    last_reported = (prog_val, msg)
                except Exception:
                    pass

        if status in _TERMINAL_STATUSES:
            return compact_job_view(last) if compact else last

        if asyncio.get_running_loop().time() >= deadline:
            view = compact_job_view(last) if compact else last
            return {
                "timed_out": True,
                "job_id": normalized_job_id,
                "status": status,
                "display_stage": snapshot.get("display_stage") or snapshot.get("stage"),
                "progress": progress_obj or None,
                "job": view,
                "hint": "Job is still running. Call retainpdf_wait_for_job again to continue segmented polling.",
            }
        await asyncio.sleep(interval)


def _normalize_glob_pattern(glob_pattern: str) -> str:
    raw = str(glob_pattern or "*.pdf").strip().replace("\\", "/")
    if not raw:
        return "*.pdf"
    if raw.startswith("/") or (len(raw) >= 2 and raw[1] == ":"):
        raise RetainPdfApiError(
            f"glob_pattern must be relative to directory: {glob_pattern!r}",
            error_code="invalid_glob_pattern",
        )
    parts = [seg for seg in raw.split("/") if seg and seg != "."]
    if any(seg == ".." for seg in parts):
        raise RetainPdfApiError(
            f"glob_pattern must not contain '..': {glob_pattern!r}",
            error_code="invalid_glob_pattern",
        )
    return "/".join(parts) if parts else "*.pdf"


def list_matching_files(root_dir: Path, glob_pattern: str = "*.pdf") -> list[Path]:
    """Match files relative to root_dir with deterministic POSIX relative-path sorting."""
    norm_pattern = _normalize_glob_pattern(glob_pattern)
    matched: list[Path] = []
    seen: set[Path] = set()
    for candidate in root_dir.glob(norm_pattern):
        if candidate.is_file():
            resolved = candidate.resolve()
            if resolved not in seen:
                seen.add(resolved)
                matched.append(resolved)
    matched.sort(key=lambda p: p.relative_to(root_dir).as_posix())
    return matched


def _normalize_retry_stage(stage: str) -> str:
    raw = str(stage or "").strip().lower()
    if raw in ("translate", "translation"):
        return "translation"
    if raw in ("ocr", "render"):
        return raw
    raise RetainPdfApiError(
        f"Invalid stage {stage!r}; expected 'ocr', 'translation' (or 'translate'), or 'render'.",
        error_code="invalid_stage",
    )


def register_job_tools(
    server: FastMCP,
    client: RetainPdfClient,
    registry: dict[str, Callable[..., Any]],
) -> None:
    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_upload_pdf",
        tier=PermissionTier.WRITE,
        read_only=False,
    )
    async def retainpdf_upload_pdf(file_path: str, developer_mode: bool = False) -> dict[str, Any]:
        """Upload a local PDF and return its RetainPDF upload metadata (upload_id, page_count, bytes)."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.WRITE,
            "retainpdf_upload_pdf",
        )
        return await client.upload_pdf(file_path, developer_mode)

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_create_job",
        tier=PermissionTier.WRITE,
        read_only=False,
        idempotent=True,
    )
    async def retainpdf_create_job(
        upload_id: str = "",
        workflow: str = "book",
        provider: str = "paddle",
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
        artifact_job_id: str = "",
        source_url: str = "",
        ocr_options: dict[str, Any] | None = None,
        translation_options: dict[str, Any] | None = None,
        render_options: dict[str, Any] | None = None,
        idempotency_key: str = "",
    ) -> dict[str, Any]:
        """Create a book/translate/render job from an existing upload_id, source_url, or artifact_job_id."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.WRITE,
            "retainpdf_create_job",
        )
        caps = await client.get_capabilities_best_effort()
        payload = client.build_job_payload(
            upload_id=upload_id,
            source_url=source_url,
            artifact_job_id=artifact_job_id,
            workflow=workflow,
            provider=provider,
            model=model,
            base_url=base_url,
            mode=mode,
            math_mode=math_mode,
            language=language,
            page_ranges=page_ranges,
            render_mode=render_mode,
            render_engine=render_engine,
            translation_engine=translation_engine,
            glossary_id=glossary_id,
            glossary_entries=glossary_entries,
            rule_profile_name=rule_profile_name,
            custom_rules_text=custom_rules_text,
            skip_title_translation=skip_title_translation,
            reasoning_effort=reasoning_effort,
            context_mode=context_mode,
            glossary_mode=glossary_mode,
            memory_mode=memory_mode,
            temperature=temperature,
            top_p=top_p,
            max_retries=max_retries,
            start_page=start_page,
            end_page=end_page,
            workers=workers,
            batch_size=batch_size,
            compile_workers=compile_workers,
            timeout_seconds=timeout_seconds,
            ocr_options=ocr_options,
            translation_options=translation_options,
            render_options=render_options,
            capabilities=caps,
        )
        return await client.json("POST", "/api/v1/jobs", json=payload, idempotency_key=idempotency_key)

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_translate_pdf",
        tier=PermissionTier.WRITE,
        read_only=False,
        idempotent=True,
    )
    async def retainpdf_translate_pdf(
        file_path: str,
        workflow: str = "book",
        provider: str = "paddle",
        model: str = "",
        base_url: str = "",
        mode: str = "sci",
        math_mode: str = "direct_typst",
        page_ranges: str = "",
        language: str = "ch",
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
        idempotency_key: str = "",
        wait_for_completion: bool = False,
        wait_timeout_seconds: int = 0,
        output_path: str = "",
        download_artifacts: list[str] | None = None,
        output_dir: str = "",
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        """Upload a local PDF and submit a RetainPDF OCR/translation/render job.

        Defaults to asynchronous submission (wait_for_completion=False) and auto concurrency (workers=0).
        Automatically uses desktop allowlisted credential_ref when available.
        """
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.WRITE,
            "retainpdf_translate_pdf",
        )
        s = client.get_settings()
        upload = await client.upload_pdf(file_path)
        upload_id = str(upload.get("upload_id", "")) if isinstance(upload, dict) else ""
        if not upload_id:
            raise RetainPdfApiError(
                "RetainPDF upload response did not contain upload_id",
                error_code="missing_upload_id",
            )

        caps = await client.get_capabilities_best_effort()
        payload = client.build_job_payload(
            upload_id=upload_id,
            workflow=workflow,
            provider=provider,
            model=model,
            base_url=base_url,
            mode=mode,
            math_mode=math_mode,
            language=language,
            page_ranges=page_ranges,
            render_mode=render_mode,
            render_engine=render_engine,
            translation_engine=translation_engine,
            glossary_id=glossary_id,
            glossary_entries=glossary_entries,
            rule_profile_name=rule_profile_name,
            custom_rules_text=custom_rules_text,
            skip_title_translation=skip_title_translation,
            reasoning_effort=reasoning_effort,
            context_mode=context_mode,
            glossary_mode=glossary_mode,
            memory_mode=memory_mode,
            temperature=temperature,
            top_p=top_p,
            max_retries=max_retries,
            start_page=start_page,
            end_page=end_page,
            workers=workers,
            batch_size=batch_size,
            compile_workers=compile_workers,
            timeout_seconds=timeout_seconds,
            ocr_options=ocr_options,
            translation_options=translation_options,
            render_options=render_options,
            capabilities=caps,
        )
        job = await client.json("POST", "/api/v1/jobs", json=payload, idempotency_key=idempotency_key)
        result: dict[str, Any] = {"upload": upload, "job": job}
        job_id = str(job.get("job_id", "")) if isinstance(job, dict) else ""

        if wait_for_completion and job_id:
            wait_limit = wait_timeout_seconds if wait_timeout_seconds > 0 else timeout_seconds
            final = await _wait_for_job_impl(
                client,
                job_id,
                timeout_seconds=wait_limit,
                poll_interval_seconds=s.poll_interval_seconds,
                compact=True,
                ctx=ctx,
            )
            result["final"] = final
            if isinstance(final, dict) and final.get("status") == "succeeded":
                if download_artifacts:
                    downloads: list[dict[str, Any]] = []
                    base_dir = Path(output_dir).expanduser().resolve() if output_dir else None
                    stem = Path(file_path).stem
                    for art in download_artifacts:
                        norm_art = normalize_artifact_name(art)
                        target_path = ""
                        if base_dir is not None:
                            ext_map = {
                                "pdf": ".pdf",
                                "side-by-side": "-side-by-side.pdf",
                                "markdown": ".md",
                                "download": ".zip",
                                "normalized-document": ".normalized.json",
                                "normalization-report": ".report.json",
                                "cover": ".cover.jpg",
                                "thumbnail": ".thumb.jpg",
                            }
                            ext = ext_map.get(norm_art, f"-{norm_art}")
                            target_path = str(base_dir / f"{stem}{ext}")
                        downloads.append(await download_job_artifact(client, job_id, norm_art, target_path))
                    result["downloads"] = downloads
                elif output_path:
                    result["download"] = await download_job_artifact(client, job_id, "download", output_path)
        return result

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_batch_translate_pdfs",
        tier=PermissionTier.WRITE,
        read_only=False,
        idempotent=True,
    )
    async def retainpdf_batch_translate_pdfs(
        file_paths: list[str] | None = None,
        directory: str = "",
        glob_pattern: str = "*.pdf",
        workflow: str = "book",
        provider: str = "paddle",
        model: str = "",
        base_url: str = "",
        mode: str = "sci",
        math_mode: str = "direct_typst",
        language: str = "ch",
        render_mode: str = "auto",
        render_engine: str = "",
        translation_engine: str = "",
        glossary_id: str = "",
        glossary_entries: list[dict[str, Any]] | None = None,
        rule_profile_name: str = "",
        custom_rules_text: str = "",
        skip_title_translation: bool = False,
        reasoning_effort: str = "",
        workers: int = 0,
        batch_size: int = 1,
        timeout_seconds: int = 1800,
        ocr_options: dict[str, Any] | None = None,
        translation_options: dict[str, Any] | None = None,
        render_options: dict[str, Any] | None = None,
        idempotency_key_prefix: str = "",
    ) -> dict[str, Any]:
        """Batch-upload and submit translation jobs for multiple local PDFs or a directory glob."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.WRITE,
            "retainpdf_batch_translate_pdfs",
        )
        targets: list[Path] = []
        if file_paths:
            for item in file_paths:
                if str(item).strip():
                    targets.append(Path(item).expanduser().resolve())
        if directory.strip():
            root = Path(directory).expanduser().resolve()
            if not root.is_dir():
                raise RetainPdfApiError(
                    f"Directory does not exist: {root}",
                    error_code="directory_not_found",
                )
            targets.extend(list_matching_files(root, glob_pattern))

        # Deduplicate preserving order
        unique_targets: list[Path] = []
        seen: set[Path] = set()
        for t in targets:
            if t not in seen:
                seen.add(t)
                unique_targets.append(t)

        if not unique_targets:
            raise RetainPdfApiError(
                "Provide non-empty file_paths or a directory matching PDF files.",
                error_code="no_files_matched",
            )

        caps = await client.get_capabilities_best_effort()
        results: list[dict[str, Any]] = []
        succeeded = 0
        failed = 0
        for idx, pdf_path in enumerate(unique_targets, start=1):
            idem = f"{idempotency_key_prefix.strip()}-{idx}" if idempotency_key_prefix.strip() else ""
            try:
                upload = await client.upload_pdf(str(pdf_path))
                upload_id = str(upload.get("upload_id", "")) if isinstance(upload, dict) else ""
                payload = client.build_job_payload(
                    upload_id=upload_id,
                    workflow=workflow,
                    provider=provider,
                    model=model,
                    base_url=base_url,
                    mode=mode,
                    math_mode=math_mode,
                    language=language,
                    render_mode=render_mode,
                    render_engine=render_engine,
                    translation_engine=translation_engine,
                    glossary_id=glossary_id,
                    glossary_entries=glossary_entries,
                    rule_profile_name=rule_profile_name,
                    custom_rules_text=custom_rules_text,
                    skip_title_translation=skip_title_translation,
                    reasoning_effort=reasoning_effort,
                    workers=workers,
                    batch_size=batch_size,
                    timeout_seconds=timeout_seconds,
                    ocr_options=ocr_options,
                    translation_options=translation_options,
                    render_options=render_options,
                    capabilities=caps,
                )
                job = await client.json("POST", "/api/v1/jobs", json=payload, idempotency_key=idem)
                results.append(
                    {
                        "file_path": str(pdf_path),
                        "upload_id": upload_id,
                        "job_id": job.get("job_id") if isinstance(job, dict) else "",
                        "status": job.get("status") if isinstance(job, dict) else "",
                        "error": None,
                    }
                )
                succeeded += 1
            except Exception as exc:
                results.append(
                    {
                        "file_path": str(pdf_path),
                        "upload_id": "",
                        "job_id": "",
                        "status": "error",
                        "error": str(exc),
                    }
                )
                failed += 1

        return {
            "total": len(unique_targets),
            "submitted": succeeded,
            "failed": failed,
            "items": results,
        }

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_list_jobs",
        tier=PermissionTier.READ,
        read_only=True,
        idempotent=True,
    )
    async def retainpdf_list_jobs(
        limit: int = 20,
        offset: int = 0,
        status: str = "",
        workflow: str = "",
        provider: str = "",
        query: str = "",
        job_ids: list[str] | None = None,
    ) -> Any:
        """List recent RetainPDF jobs, optionally filtered by status, workflow, provider, query, or job_ids."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.READ,
            "retainpdf_list_jobs",
        )
        params: dict[str, Any] = {"limit": max(1, min(int(limit), 100)), "offset": max(0, int(offset))}
        for key, value in (
            ("status", status),
            ("workflow", workflow),
            ("provider", provider),
            ("q", query),
        ):
            if str(value or "").strip():
                params[key] = str(value).strip()
        if job_ids:
            joined = ",".join(str(j).strip() for j in job_ids if str(j).strip())
            if joined:
                params["job_ids"] = joined
        return await client.json("GET", "/api/v1/jobs", params=params)

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_get_job",
        tier=PermissionTier.READ,
        read_only=True,
        idempotent=True,
    )
    async def retainpdf_get_job(job_id: str, compact: bool = True) -> Any:
        """Read status and runtime details for a job. Defaults to compact=True to protect LLM context."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.READ,
            "retainpdf_get_job",
        )
        normalized_job_id = str(job_id or "").strip()
        if not normalized_job_id:
            raise RetainPdfApiError("job_id is required", error_code="invalid_argument")
        detail = await client.json("GET", f"/api/v1/jobs/{encode_path_segment(normalized_job_id)}")
        return compact_job_view(detail) if compact else detail

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_wait_for_job",
        tier=PermissionTier.READ,
        read_only=True,
        idempotent=True,
    )
    async def retainpdf_wait_for_job(
        job_id: str,
        timeout_seconds: int = 180,
        poll_interval_seconds: float = 5.0,
        compact: bool = True,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        """Poll a job until terminal state or timeout_seconds (default 180s for safe segmented polling, max 86400s)."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.READ,
            "retainpdf_wait_for_job",
        )
        return await _wait_for_job_impl(
            client,
            job_id,
            timeout_seconds=timeout_seconds,
            poll_interval_seconds=poll_interval_seconds,
            compact=compact,
            ctx=ctx,
        )

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_get_job_events",
        tier=PermissionTier.READ,
        read_only=True,
        idempotent=True,
    )
    async def retainpdf_get_job_events(
        job_id: str,
        limit: int = 200,
        offset: int = 0,
        lane: str = "",
    ) -> Any:
        """Read the canonical event stream for a job, with optional lane filtering (e.g. 'main')."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.READ,
            "retainpdf_get_job_events",
        )
        normalized_job_id = str(job_id or "").strip()
        if not normalized_job_id:
            raise RetainPdfApiError("job_id is required", error_code="invalid_argument")
        data = await client.json(
            "GET",
            f"/api/v1/jobs/{encode_path_segment(normalized_job_id)}/events",
            params={"limit": max(1, min(int(limit), 1000)), "offset": max(0, int(offset))},
        )
        lane_filter = str(lane or "").strip().lower()
        if lane_filter and isinstance(data, dict) and isinstance(data.get("items"), list):
            items = data["items"]
            filtered = [
                ev
                for ev in items
                if isinstance(ev, dict) and str(ev.get("lane") or "").strip().lower() == lane_filter
            ]
            result = dict(data)
            result["items"] = filtered
            result["lane_filter"] = lane_filter
            result["total_fetched"] = len(items)
            return result
        return data

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_cancel_job",
        tier=PermissionTier.WRITE,
        read_only=False,
        idempotent=True,
    )
    async def retainpdf_cancel_job(job_id: str) -> Any:
        """Cancel a queued or running RetainPDF job (and propagate cancellation to any child OCR job)."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.WRITE,
            "retainpdf_cancel_job",
        )
        normalized_job_id = str(job_id or "").strip()
        if not normalized_job_id:
            raise RetainPdfApiError("job_id is required", error_code="invalid_argument")
        return await client.json("POST", f"/api/v1/jobs/{encode_path_segment(normalized_job_id)}/cancel")

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_get_stage_actions",
        tier=PermissionTier.READ,
        read_only=True,
        idempotent=True,
    )
    async def retainpdf_get_stage_actions(job_id: str) -> dict[str, Any]:
        """Inspect available stage-retry actions and the resume plan for a job."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.READ,
            "retainpdf_get_stage_actions",
        )
        normalized_job_id = str(job_id or "").strip()
        if not normalized_job_id:
            raise RetainPdfApiError("job_id is required", error_code="invalid_argument")
        encoded = encode_path_segment(normalized_job_id)
        stage_actions, resume_plan = await asyncio.gather(
            client.json("GET", f"/api/v1/jobs/{encoded}/stage-actions"),
            client.json("GET", f"/api/v1/jobs/{encoded}/resume-plan"),
        )
        return {
            "job_id": normalized_job_id,
            "stage_actions": stage_actions,
            "resume_plan": resume_plan,
        }

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_retry_stage",
        tier=PermissionTier.WRITE,
        read_only=False,
        idempotent=True,
    )
    async def retainpdf_retry_stage(
        job_id: str,
        stage: str,
        mode: str = "from_stage",
        create_new_job: bool = True,
        force_full_reprocess: bool = False,
        bypass_cache: bool = False,
        overrides: dict[str, Any] | None = None,
        idempotency_key: str = "",
    ) -> Any:
        """Retry a job from a specific stage ('ocr', 'translation'/'translate', or 'render').

        For zero-cost in-place layout tuning, call with stage='render', create_new_job=False,
        and overrides={'render': {...}} (automatically backs up .previous.pdf).
        """
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.WRITE,
            "retainpdf_retry_stage",
        )
        normalized_job_id = str(job_id or "").strip()
        if not normalized_job_id:
            raise RetainPdfApiError("job_id is required", error_code="invalid_argument")
        normalized_stage = _normalize_retry_stage(stage)
        reject_safe_storage_value(overrides, "overrides")

        body: dict[str, Any] = {
            "stage": normalized_stage,
            "mode": str(mode or "from_stage").strip() or "from_stage",
            "create_new_job": bool(create_new_job),
            "force_full_reprocess": bool(force_full_reprocess),
            "bypass_cache": bool(bypass_cache),
            "overrides": overrides if isinstance(overrides, dict) else {},
        }
        return await client.json(
            "POST",
            f"/api/v1/jobs/{encode_path_segment(normalized_job_id)}/retry-stage",
            json=body,
            idempotency_key=idempotency_key,
        )

    @register_tool(
        server,
        client,
        registry,
        name="retainpdf_resume_or_rerun_job",
        tier=PermissionTier.WRITE,
        read_only=False,
        idempotent=True,
    )
    async def retainpdf_resume_or_rerun_job(
        job_id: str,
        action: str = "resume",
        idempotency_key: str = "",
    ) -> Any:
        """Resume a failed/interrupted job from reusable artifacts (action='resume') or rerun from the latest reusable checkpoint — e.g. in-place rerender when translations exist, or derived resume from normalized OCR (action='rerun'). For a full from-scratch rerun bypassing OCR and translation caches, call retainpdf_retry_stage with stage='ocr', create_new_job=True, force_full_reprocess=True."""
        require_permission(
            client.get_settings().permission_profile,
            PermissionTier.WRITE,
            "retainpdf_resume_or_rerun_job",
        )
        normalized_job_id = str(job_id or "").strip()
        if not normalized_job_id:
            raise RetainPdfApiError("job_id is required", error_code="invalid_argument")
        act = str(action or "resume").strip().lower()
        if act not in ("resume", "rerun"):
            raise RetainPdfApiError(
                f"Invalid action {action!r}; expected 'resume' or 'rerun'.",
                error_code="invalid_action",
            )
        return await client.json(
            "POST",
            f"/api/v1/jobs/{encode_path_segment(normalized_job_id)}/{act}",
            idempotency_key=idempotency_key,
        )
