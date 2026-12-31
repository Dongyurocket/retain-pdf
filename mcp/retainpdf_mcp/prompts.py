"""Workflow MCP Prompts for academic PDF translation, job repair, and layout re-rendering."""

from __future__ import annotations

from .tools import FastMCP


def register_prompts(server: FastMCP) -> None:
    @server.prompt(
        name="translate-academic-pdf",
        description="End-to-end academic PDF translation workflow with capability check, glossary reuse, segmented polling, and QA.",
    )
    def translate_academic_pdf(
        file_path: str = "",
        glossary_id: str = "",
        render_engine: str = "typst",
        output_dir: str = "",
    ) -> str:
        target_file = file_path.strip() or "<PDF_PATH>"
        glossary_hint = (
            f"Reuse glossary_id={glossary_id!r}."
            if glossary_id.strip()
            else "Call retainpdf_list_glossaries first to see if a matching domain glossary exists."
        )
        out_hint = f"Save delivered artifacts into {output_dir!r}." if output_dir.strip() else "Deliver translated PDF (and optional side-by-side PDF / Markdown) via retainpdf_download_artifact."
        return (
            f"Translate the academic PDF at {target_file} using RetainPDF MCP tools:\n"
            f"1. Call retainpdf_get_capabilities to verify desktop_credentials, provider limits, scan_ocr, and render engine '{render_engine}'.\n"
            f"2. {glossary_hint}\n"
            "3. Submit asynchronously with retainpdf_translate_pdf(file_path=..., mode='sci', math_mode='direct_typst', "
            f"render_engine='{render_engine}', workers=0, wait_for_completion=False). "
            "Do NOT pass an official default paddle_api_url (preserves auto-chunking), and never pass safe:v1: ciphertext.\n"
            "4. Poll with retainpdf_wait_for_job(job_id=..., timeout_seconds=180) in segments until succeeded/failed.\n"
            "5. On completion, inspect retainpdf_get_job_diagnostics and optionally spot-check key pages via retainpdf_render_page_preview.\n"
            f"6. {out_hint}"
        )

    @server.prompt(
        name="diagnose-and-repair-job",
        description="Triage failed or imperfect RetainPDF jobs and apply the lowest-cost repair (diagnostic replay, cached/bypassed stage retry, or resume).",
    )
    def diagnose_and_repair_job(job_id: str, symptom: str = "") -> str:
        symptom_line = f"Reported symptom: {symptom}\n" if symptom.strip() else ""
        return (
            f"Diagnose and repair RetainPDF job {job_id!r}.\n"
            f"{symptom_line}"
            "1. Call retainpdf_get_job(job_id=..., compact=True), retainpdf_get_job_diagnostics(job_id=...), "
            "and retainpdf_get_stage_actions(job_id=...).\n"
            "2. Classify the root cause: OCR issue vs translation issue vs rendering/layout issue. "
            "Use retainpdf_read_markdown (with offset_chars/max_chars) and retainpdf_get_reader_regions "
            "(with page_start/page_end) for job-scoped text/coordinate inspection.\n"
            "3. If only isolated blocks failed or remained untranslated, inspect them with "
            "retainpdf_list_translation_items / retainpdf_get_translation_item and optionally test a single block with "
            "retainpdf_replay_translation_item (diagnostic-only: replay does NOT rewrite the published PDF).\n"
            "4. To deliver an updated PDF after translation/glossary/model fixes, call retainpdf_retry_stage("
            "stage='translation', create_new_job=True, bypass_cache=True, overrides=...) and track the new job_id. "
            "For layout-only fixes, call retainpdf_retry_stage(stage='render', create_new_job=False, overrides={'render': {...}}).\n"
            "5. If the job failed mid-pipeline with reusable OCR/translation artifacts, prefer retainpdf_resume_or_rerun_job(action='resume'). "
            "Under the 'readonly' permission profile, report diagnosis and note that 'standard' or 'full' profile is required for write/retry actions.\n"
            "6. Poll the active/new job_id to completion with retainpdf_wait_for_job, verify via retainpdf_render_page_preview, "
            "and re-download the updated deliverable via retainpdf_download_artifact."
        )

    @server.prompt(
        name="rerender-layout-tuning",
        description="Zero-cost in-place PDF layout tuning using page previews and render stage overrides.",
    )
    def rerender_layout_tuning(
        job_id: str,
        issue: str = "",
        sample_pages: str = "1,2",
    ) -> str:
        issue_line = f"Layout issue to fix: {issue}\n" if issue.strip() else ""
        return (
            f"Tune PDF layout in-place for RetainPDF job {job_id!r} without re-running OCR or translation.\n"
            f"{issue_line}"
            f"1. Render source and translated previews for pages [{sample_pages}] using retainpdf_render_page_preview "
            "(kind='source' and kind='translated') to inspect overlap, font sizing, line spacing, or source text bleed-through.\n"
            "2. Adjust render parameters (e.g., engine='typst'|'rpr_fit', body_font_size_factor, body_leading_factor, "
            "source_cleanup_strategy='pikepdf_text_strip'|'typst_fill'|'bbox_text_strip'|'redact_restore_formulas', "
            "toc_mode, symbol_replace, rpr_font_weight).\n"
            "3. Trigger zero-cost in-place re-render via retainpdf_retry_stage(job_id=..., stage='render', "
            "create_new_job=False, overrides={'render': {...}}) — this preserves .previous.pdf backup automatically.\n"
            "4. Poll with retainpdf_wait_for_job, re-render previews of the same pages to confirm visual improvement, "
            "and re-download the updated PDF via retainpdf_download_artifact."
        )
