/**
 * Workflow MCP Prompts for academic PDF translation, job repair, and layout re-rendering.
 * Mirrors mcp/retainpdf_mcp/prompts.py 100%.
 */

export function registerPrompts(server) {
  server.addPrompt({
    name: "translate-academic-pdf",
    description:
      "End-to-end academic PDF translation workflow with capability check, glossary reuse, segmented polling, and QA.",
    arguments: [
      { name: "file_path", description: "Local PDF path to translate", required: false },
      { name: "glossary_id", description: "Optional existing glossary_id to reuse", required: false },
      { name: "render_engine", description: "Render engine ('typst' or 'rpr_fit')", required: false },
      { name: "output_dir", description: "Optional output directory for downloaded artifacts", required: false },
    ],
    handler: ({ file_path = "", glossary_id = "", render_engine = "typst", output_dir = "" } = {}) => {
      const targetFile = String(file_path || "").trim() || "<PDF_PATH>";
      const gid = String(glossary_id || "").trim();
      const engine = String(render_engine || "typst").trim() || "typst";
      const outDir = String(output_dir || "").trim();

      const glossaryHint = gid
        ? `Reuse glossary_id='${gid}'.`
        : "Call retainpdf_list_glossaries first to see if a matching domain glossary exists.";
      const outHint = outDir
        ? `Save delivered artifacts into '${outDir}'.`
        : "Deliver translated PDF (and optional side-by-side PDF / Markdown) via retainpdf_download_artifact.";

      return (
        `Translate the academic PDF at ${targetFile} using RetainPDF MCP tools:\n` +
        `1. Call retainpdf_get_capabilities to verify desktop_credentials, provider limits, scan_ocr, and render engine '${engine}'.\n` +
        `2. ${glossaryHint}\n` +
        "3. Submit asynchronously with retainpdf_translate_pdf(file_path=..., mode='sci', math_mode='direct_typst', " +
        `render_engine='${engine}', workers=0, wait_for_completion=false). ` +
        "Do NOT pass an official default paddle_api_url (preserves auto-chunking), and never pass safe:v1: ciphertext.\n" +
        "4. Poll with retainpdf_wait_for_job(job_id=..., timeout_seconds=180) in segments until succeeded/failed.\n" +
        "5. On completion, inspect retainpdf_get_job_diagnostics and optionally spot-check key pages via retainpdf_render_page_preview.\n" +
        `6. ${outHint}`
      );
    },
  });

  server.addPrompt({
    name: "diagnose-and-repair-job",
    description:
      "Triage failed or imperfect RetainPDF jobs and apply the lowest-cost repair (diagnostic replay, cached/bypassed stage retry, or resume).",
    arguments: [
      { name: "job_id", description: "RetainPDF job_id to diagnose", required: true },
      { name: "symptom", description: "Optional reported symptom or failure description", required: false },
    ],
    handler: ({ job_id, symptom = "" } = {}) => {
      const jid = String(job_id || "").trim();
      const sym = String(symptom || "").trim();
      const symptomLine = sym ? `Reported symptom: ${sym}\n` : "";
      return (
        `Diagnose and repair RetainPDF job '${jid}'.\n` +
        symptomLine +
        "1. Call retainpdf_get_job(job_id=..., compact=true), retainpdf_get_job_diagnostics(job_id=...), " +
        "and retainpdf_get_stage_actions(job_id=...).\n" +
        "2. Classify the root cause: OCR issue vs translation issue vs rendering/layout issue. " +
        "Use retainpdf_read_markdown (with offset_chars/max_chars) and retainpdf_get_reader_regions " +
        "(with page_start/page_end) for job-scoped text/coordinate inspection.\n" +
        "3. If only isolated blocks failed or remained untranslated, inspect them with " +
        "retainpdf_list_translation_items / retainpdf_get_translation_item and optionally test a single block with " +
        "retainpdf_replay_translation_item (diagnostic-only: replay does NOT rewrite the published PDF).\n" +
        "4. To deliver an updated PDF after translation/glossary/model fixes, call retainpdf_retry_stage(" +
        "stage='translation', create_new_job=true, bypass_cache=true, overrides=...) and track the new job_id. " +
        "For layout-only fixes, call retainpdf_retry_stage(stage='render', create_new_job=false, overrides={'render': {...}}).\n" +
        "5. If the job failed mid-pipeline with reusable OCR/translation artifacts, prefer retainpdf_resume_or_rerun_job(action='resume'). " +
        "Under the 'readonly' permission profile, report diagnosis and note that 'standard' or 'full' profile is required for write/retry actions.\n" +
        "6. Poll the active/new job_id to completion with retainpdf_wait_for_job, verify via retainpdf_render_page_preview, " +
        "and re-download the updated deliverable via retainpdf_download_artifact."
      );
    },
  });

  server.addPrompt({
    name: "rerender-layout-tuning",
    description: "Zero-cost in-place PDF layout tuning using page previews and render stage overrides.",
    arguments: [
      { name: "job_id", description: "Completed RetainPDF job_id to re-render", required: true },
      { name: "issue", description: "Optional layout issue description", required: false },
      { name: "sample_pages", description: "Comma-separated sample pages to preview (default '1,2')", required: false },
    ],
    handler: ({ job_id, issue = "", sample_pages = "1,2" } = {}) => {
      const jid = String(job_id || "").trim();
      const iss = String(issue || "").trim();
      const pages = String(sample_pages || "1,2").trim() || "1,2";
      const issueLine = iss ? `Layout issue to fix: ${iss}\n` : "";
      return (
        `Tune PDF layout in-place for RetainPDF job '${jid}' without re-running OCR or translation.\n` +
        issueLine +
        `1. Render source and translated previews for pages [${pages}] using retainpdf_render_page_preview ` +
        "(kind='source' and kind='translated') to inspect overlap, font sizing, line spacing, or source text bleed-through.\n" +
        "2. Adjust render parameters (e.g., engine='typst'|'rpr_fit', body_font_size_factor, body_leading_factor, " +
        "source_cleanup_strategy='pikepdf_text_strip'|'typst_fill'|'bbox_text_strip'|'redact_restore_formulas', " +
        "toc_mode, symbol_replace, rpr_font_weight).\n" +
        "3. Trigger zero-cost in-place re-render via retainpdf_retry_stage(job_id=..., stage='render', " +
        "create_new_job=false, overrides={'render': {...}}) — this preserves .previous.pdf backup automatically.\n" +
        "4. Poll with retainpdf_wait_for_job, re-render previews of the same pages to confirm visual improvement, " +
        "and re-download the updated PDF via retainpdf_download_artifact."
      );
    },
  });
}
