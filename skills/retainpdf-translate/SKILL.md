---
name: retainpdf-translate
description: Translate PDF papers, technical books, scanned documents, or batches while preserving layout and inline math via RetainPDF Lite MCP. Use for PDF 保留排版翻译, 翻译论文/书籍/扫描件, 批量翻译 PDF, 带术语表翻译, switching render engine (typst/rpr_fit) or translation engine (classic/agent), delivering translated PDF, side-by-side bilingual PDF, or Markdown, and attaching outputs back to PaperQuay.
---

# RetainPDF Translation Playbook

Drive end-to-end PDF translation through the RetainPDF Lite MCP server with pre-flight capability checks, zero-plaintext credentials, timeout-safe polling, and verified artifact delivery.

## Disclosed References

- Exact per-tool flat parameters, single vs batch differences, defaults, and `ocr`/`translation`/`render`/`runtime` option tables: read [references/parameters.md](references/parameters.md) before changing non-default options.
- Cross-tool orchestration (including the PaperQuay `v0.14.2` preview-gated attach-back loop, `v0.13.5+` language rules, ADR-0006 parallel writes, and `PAPERQUAY_MCP_PROFILE=core` CLI fallback), MCP Resources/Prompts, and RetainPDF Lite permission profiles: read [references/integrations.md](references/integrations.md).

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
- For ad-hoc overrides, pass inline `glossary_entries` directly on the translation call (inline entries merge/override on top of any referenced `glossary_id` for that job without modifying the saved glossary).
- For CSV/XLSX bulk import or full glossary authoring, call `retainpdf_upsert_glossary` (see `retainpdf-ops-and-glossary`).

### 3. Submit the Translation Job

Pick the entry tool matching the source (see [references/parameters.md](references/parameters.md) for exact per-tool flat parameter lists and concrete call examples):

| Source | Tool | Notes |
| :--- | :--- | :--- |
| Single local PDF | `retainpdf_translate_pdf` | Uploads + creates job in one step. Supports full flat params plus `wait_for_completion` (default `false`), `wait_timeout_seconds` (default `0` -> falls back to `timeout_seconds`), `output_path`, `download_artifacts`, `output_dir`. |
| Source PDF already in RetainPDF | `retainpdf_translate_document` | Reuses existing `document_id` (find via `retainpdf_list_documents`), avoiding re-upload. Supports `wait_for_completion` (default `false`), `wait_timeout_seconds` (default `180`), `download_artifacts`. |
| Multiple PDFs / folder glob | `retainpdf_batch_translate_pdfs` | Pass `file_paths` and/or `directory` + `glob_pattern` (default `"*.pdf"`, relative to `directory` with deterministic POSIX-path sorting: `"*.pdf"` matches direct children only, `"selected/*.pdf"` matches direct children in `selected/`, `"selected/**/*.pdf"` matches recursively strictly under `selected/`). Always submits asynchronously and returns per-file `{file_path, upload_id, job_id, status, error}`. Pass `page_ranges`, `temperature`, `context_mode`, etc. inside `ocr_options` / `translation_options` / `render_options`. |
| Existing `upload_id`, `source_url`, or `artifact_job_id` | `retainpdf_upload_pdf` + `retainpdf_create_job` | Supports `workflow="book"` (full), `"translate"` (no PDF render), or `"render"` (render-only). |

Recommended baseline defaults:
- `provider="paddle"`, `mode="sci"`, `math_mode="direct_typst"`, `batch_size=1`, `workers=0` (auto), `render_mode="auto"`, `render_engine=""` (inherits server default, typically `"typst"`), `translation_engine=""` (classic).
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
3. If attaching back to PaperQuay, follow the mandatory preview-gated attach-back workflow in [references/integrations.md](references/integrations.md).
4. **Completion criterion**: report the `job_id`, `document_id` (if applicable), local output path(s), file size in bytes, and SHA-256.

## Critical Guardrails

- **Credentials (ADR-0008)**: rely on server-injected `desktop_credentials` (`credential_ref`) or explicit user-provided plaintext keys. Never read or pass `safe:v1:` ciphertext from desktop `desktop-config.json` (rejected with HTTP 400 `encrypted_credential_rejected`).
- **Paddle auto-chunking**: keep `paddle_api_url` unset when using official PaddleOCR. Explicitly filling the official default URL disables automatic chunking and re-enables the 100 MiB single-file limit.
- **Auto concurrency**: set `workers=0` so the backend selects optimal concurrency (64 official DeepSeek / 16 third-party public / 4 local/private), and omit deprecated `compile_workers`.
- **Capability gating**: verify `render_engines.rpr_fit.available` and `ocr.scan_ocr_installed` via `retainpdf_get_capabilities` before requesting `rpr_fit` or scan OCR.
- **Timeout safety**: keep `wait_for_completion=false` on multi-page books and poll in bounded `retainpdf_wait_for_job` segments.
