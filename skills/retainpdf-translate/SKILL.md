---
name: retainpdf-translate
description: Translate PDF papers, technical books, scanned documents, or batches while preserving layout and inline math via RetainPDF MCP. Use for PDF 保留排版翻译, 翻译论文/书籍/扫描件, 批量翻译 PDF, 带术语表翻译, switching render engine (typst/rpr_fit) or translation engine (classic/agent), and delivering translated PDF, side-by-side bilingual PDF, or Markdown.
---

# RetainPDF Translation Playbook

Drive end-to-end PDF translation through the RetainPDF MCP server with pre-flight capability checks, zero-plaintext credentials, timeout-safe polling, and verified artifact delivery.

## Disclosed References

- Full `ocr`, `translation`, `render`, and `runtime` parameter tables & defaults: read [references/parameters.md](references/parameters.md) before changing non-default options.
- Cross-tool orchestration (including PaperQuay source-to-translated attachment loop), MCP Resources/Prompts, and permission profiles: read [references/integrations.md](references/integrations.md).

## Workflow

### 1. Pre-Flight Check

Call `retainpdf_get_capabilities` (and `retainpdf_health` if connection state is unknown).

Confirm before submitting:
- **Credentials**: check `desktop_credentials` (`has_paddle_token`, `has_mineru_token`, `has_translation_api_key`). When ready, omit plaintext keys so the MCP automatically uses allowlisted `credential_ref` (`env:RETAIN_*`).
- **Optional engines & scan OCR**:
  - Enable `render_engine="rpr_fit"` only when `render_engines.rpr_fit.available` is `true`.
  - For scanned PDFs with equation numbers, check `ocr.scan_ocr_installed`; if `false`, notify the user or trigger `retainpdf_download_runtime_assets` (`asset_ids=["scan_ocr"]`) via `retainpdf-ops-and-glossary`.
- **Provider limits**: inspect `ocr.providers.<provider>` (`max_bytes`, `max_pages`, `supports_auto_chunking`).
- **Completion criterion**: required credentials, chosen engine, and provider limits are verified.

### 2. Optional Glossary Preparation

- If domain terminology matters, call `retainpdf_list_glossaries` (and `retainpdf_get_glossary` to inspect entries) and pass `glossary_id`.
- For a handful of ad-hoc terms, pass inline `glossary_entries` directly on the translation call.
- For CSV/XLSX bulk import or full glossary authoring, call `retainpdf_upsert_glossary` (see `retainpdf-ops-and-glossary`).

### 3. Submit the Translation Job

Pick the entry tool matching the source:

| Source | Tool | Notes |
| :--- | :--- | :--- |
| Single local PDF | `retainpdf_translate_pdf` | Uploads + creates job in one step. Set `wait_for_completion=false` for multi-page books. |
| PDF already in library | `retainpdf_translate_document` | Reuses existing `document_id` (find via `retainpdf_list_documents`), avoiding re-upload. |
| Multiple PDFs / folder glob | `retainpdf_batch_translate_pdfs` | Pass `file_paths` or `directory` + `glob_pattern` (optional `idempotency_key_prefix`). Queues sequentially and returns per-file `{file_path, upload_id, job_id, error}`. |
| Existing `upload_id` or `artifact_job_id` | `retainpdf_upload_pdf` + `retainpdf_create_job` | Supports `workflow="book"` (full), `"translate"` (no PDF render), or `"render"` (render-only). |

Recommended baseline defaults (flat MCP tool parameters on `retainpdf_translate_pdf` / `retainpdf_create_job` / `retainpdf_translate_document` / `retainpdf_batch_translate_pdfs`):
- `provider="paddle"`, `mode="sci"`, `batch_size=1`, `workers=0` (auto), `render_engine="typst"`, `render_mode="auto"`, `translation_engine="classic"`.
- Pass advanced/nested settings via `ocr_options`, `translation_options`, and `render_options` dicts (see [references/parameters.md](references/parameters.md)).
- Pass an `idempotency_key` (or `idempotency_key_prefix` for batches) on automated retries to prevent duplicate jobs.
- **Completion criterion**: every target file has a recorded `job_id` (and `upload_id` / `document_id` when returned).

### 4. Monitor Progress (Segmented Polling)

Long books take 10–30 minutes; never hold a single tool call open long enough to hit the host client timeout.

1. Call `retainpdf_wait_for_job` with a bounded segment (e.g., `timeout_seconds=180`).
2. If the response reports `timed_out`, surface the latest `display_stage` and `progress.percent` to the user and call `retainpdf_wait_for_job` again until a terminal status (`succeeded`, `failed`, `canceled`) is reached.
3. For non-blocking checks, call `retainpdf_get_job` with `compact=true` (default); read `display_stage`, `status`, `progress`, `actions`, and `artifacts_display`.
4. For fine-grained event inspection, call `retainpdf_get_job_events` and read `lane="main"` (do not let `background`, `artifact`, or `diagnostic` lane events overwrite main stage reporting).
5. To stop a wrong or stalled run, call `retainpdf_cancel_job`.
- **Completion criterion**: job reaches a terminal status.

### 5. Recover From Failures

If the job ends in `failed`:
1. Call `retainpdf_get_job_diagnostics` and `retainpdf_get_stage_actions`.
2. For transient or restart-recovered failures (`retryable=true`, `resume_available=true`, e.g., `worker_process_missing`), call `retainpdf_resume_or_rerun_job` with `action="resume"` (or `action="rerun"` to replay the original snapshot).
3. For `translation_unresolved_items`, translation defects, or layout/masking issues, switch to `retainpdf-quality-and-rerender`.

### 6. Deliver Artifacts

1. Call `retainpdf_get_artifacts_manifest` to verify target artifacts have `ready=true`.
2. Download requested outputs to local disk via `retainpdf_download_artifact`:
   - `artifact="pdf"` — layout-preserving translated PDF
   - `artifact="side-by-side"` — source + translated bilingual side-by-side PDF
   - `artifact="markdown"` — translated Markdown
   - `artifact="download"` — full ZIP bundle
3. **Completion criterion**: report the `job_id`, `document_id` (if applicable), local output path(s), file size in bytes, and SHA-256.

## Critical Guardrails

- **Credentials (ADR-0008)**: rely on server-injected `desktop_credentials` (`credential_ref`) or explicit user-provided plaintext keys. Never read or pass `safe:v1:` ciphertext from desktop `desktop-config.json` (rejected with HTTP 400 `encrypted_credential_rejected`).
- **Paddle auto-chunking**: keep `paddle_api_url` unset when using official PaddleOCR. Explicitly filling the official default URL disables automatic chunking and re-enables the 100 MiB single-file limit.
- **Auto concurrency**: set `workers=0` so the backend selects optimal concurrency (64 official DeepSeek / 16 third-party public / 4 local/private), and omit deprecated `compile_workers`.
- **Capability gating**: verify `render_engines.rpr_fit.available` and `ocr.scan_ocr_installed` via `retainpdf_get_capabilities` before requesting `rpr_fit` or scan OCR.
- **Timeout safety**: keep `wait_for_completion=false` on multi-page books and poll in bounded `retainpdf_wait_for_job` segments.
