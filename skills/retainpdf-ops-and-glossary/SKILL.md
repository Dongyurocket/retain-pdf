---
name: retainpdf-ops-and-glossary
description: Build and manage RetainPDF glossaries (CSV/XLSX import/export and preserve/canonical/preferred levels), run OCR-only document.v1.json extraction, validate provider tokens and DeepSeek balance, install optional runtime assets (rpr_fit/scan_ocr), and safely delete library data. Use for 术语表导入导出/维护, 仅 OCR 提取 document.v1.json, 校验 Token/查 DeepSeek 余额, 下载 rpr_fit/scan_ocr 资产, and 安全删除书籍或文档.
---

# RetainPDF Operations, Glossary & OCR-Only Playbook

Manage domain glossaries, standalone OCR extraction pipelines, provider health/balances, on-demand runtime assets, and confirmation-gated cleanup.

## Workflows

### 1. Glossary Engineering

1. **Inspect existing glossaries**: call `retainpdf_list_glossaries` and `retainpdf_get_glossary`.
2. **Assign strict entry levels**:
   - `preserve`: force keep source verbatim (abbreviations, proper nouns, method names such as `Hartree-Fock`; `target` may be empty and defaults to `source`).
   - `canonical`: enforce fixed domain translation for core terminology.
   - `preferred`: soft preference hint for the translator.
   - Set `match_mode` to `exact` (default), `case_insensitive`, or `regex`; optionally supply `context` (triggers only when nearby text matches) and `note`.
3. **Create, update, or import (`retainpdf_upsert_glossary`)**:
   - Parameters: `name`, optional `glossary_id`, `mode` (`"auto"` updates if `glossary_id` else creates, `"create"`, `"update"`, `"import"`), and entry sources via `entries`, `csv_text`, `csv_file_path`, or `xlsx_file_path` (comma or tab delimited, UTF-8 BOM stripped, EN/ZH headers accepted: `source/原词`, `target/译文`, `level/类型`, `match_mode/匹配模式`, `context/上下文`, `note/备注`), plus optional `description`, `source_lang`, `target_lang`, `enabled`, `expected_updated_at`.
   - **Full-replacement caution**: updating an existing glossary replaces its entire `entries` array. Always call `retainpdf_get_glossary` first and merge entries before updating unless the user explicitly wants a full overwrite.
4. **Export (`retainpdf_export_glossary`)**: export a glossary to CSV text or write directly to a local `output_path`.
5. **Delete (`retainpdf_delete_glossary`)**: run with `confirm=false` first (or show glossary summary), then pass `confirm=true` only after explicit user confirmation.
- **Completion criterion**: glossary ID, entry count, and level breakdown are verified.

### 2. OCR-Only Extraction (`document.v1.json`)

Use when downstream work needs RetainPDF's normalized layout + formula JSON (`document.v1.json`) without LLM translation:
1. Check providers and limits with `retainpdf_list_ocr_providers` and `retainpdf_get_capabilities`.
2. Create the OCR job directly via `retainpdf_create_ocr_job` with `file_path` or `source_url` (multipart `POST /api/v1/ocr/jobs`; do **not** call `retainpdf_upload_pdf` — this endpoint does not accept `upload_id`). Supports top-level `provider`, `language`, `page_ranges`, `paddle_model`, `no_cache`, `is_ocr`, `disable_formula`, `disable_table`, `ocr_options`.
   - **Credential note**: multipart `/api/v1/ocr/jobs` does not accept `credential_ref`; for remote providers (`paddle`/`mineru`), pass `paddle_token`/`mineru_token` or ensure it is configured in MCP settings / `RETAIN_PADDLE_API_TOKEN` / `RETAIN_MINERU_API_TOKEN`. Keep `paddle_api_url` empty for official PaddleOCR.
3. Monitor with `retainpdf_list_ocr_jobs` and `retainpdf_get_ocr_job` (`include_events=true`, `include_manifest=true`).
4. Manage or download outputs via `retainpdf_manage_ocr_job` using exact `action` values:
   - `action="cancel"` — cancel a queued/running OCR job
   - `action="list_artifacts"` — inspect available artifacts and manifest
   - `action="download_normalized_document"` — save `document.v1.json` (optional `output_path`)
   - `action="download_normalization_report"` — save normalization report JSON
   - `action="download_artifact"` — save a registered artifact by `artifact_key`
- **Completion criterion**: `document.v1.json` (and report if requested) is saved locally and its path is reported.

### 3. Provider Validation, Balance & Runtime Assets

- **System & credentials check**: call `retainpdf_health` and `retainpdf_get_capabilities`.
- **Validate tokens & check DeepSeek balance (`retainpdf_validate_provider`)**:
  - `provider`: `"paddle"` | `"mineru"` | `"deepseek"`.
  - `action`: `"validate"` (all three) or `"balance"` (`"deepseek"`).
  - Note: Rust validate/balance endpoints require a credential in the request body; if none is supplied via `token`/`api_key` or MCP config/env, the tool returns `status="credential_required_for_probe"` with `desktop_credential_configured`. Report normalized status (`valid`, `unauthorized`, `expired`, `network_error`, `provider_error`) and balance summary without echoing raw tokens/keys.
- **On-demand runtime assets**:
  1. Call `retainpdf_list_runtime_assets` to inspect `fonts`, `typst`, `rpr_fit`, and `scan_ocr` (`state`: `bundled`, `ready`, `missing`, `downloading`, `failed`).
  2. Call `retainpdf_download_runtime_assets` with explicit `asset_ids` (e.g., `["rpr_fit"]` or `["scan_ocr"]`) when optional assets are `missing` or `failed`. Downloads use the server's fixed verified manifest (never supply external URLs).
  3. Re-check `retainpdf_list_runtime_assets` until `state="ready"`, then confirm via `retainpdf_get_capabilities`.

### 4. Safe Deletion & Cleanup

Deletion via `retainpdf_delete_document_or_books` permanently removes job records, artifacts, `jobs/{job_id}`, download ZIPs, and `{job_id}-ocr` subjobs (original `uploads` files are kept by default).

Follow this mandatory 3-step safety gate:
1. **Preview**: call `retainpdf_delete_document_or_books` with `confirm=false` (default) to inspect the target summary, or list targets via `retainpdf_list_documents` / `retainpdf_list_library_books`.
2. **Handle HTTP 409 favorites protection & running jobs**:
   - If a book has saved favorites, the backend blocks deletion with HTTP 409 and returns the favorite count. Report the exact count to the user and inspect via `retainpdf_manage_favorites`; never delete favorites silently just to force book removal.
   - If a job is `queued` or `running`, prefer `retainpdf_cancel_job` first; never pass `force=true` without explicit user approval.
3. **Execute**: only after explicit user confirmation of the exact IDs, call `retainpdf_delete_document_or_books` with `confirm=true`.

### 5. Optional Raw API Escape Hatch

`retainpdf_api_request` is available only when the MCP server runs under `profile="full"` with `RETAINPDF_MCP_ALLOW_RAW_API=1`. Use it solely for newly added `/api/v1/*` routes not yet wrapped by a typed tool. Never pass `..` path traversal or `safe:v1:` ciphertext.

## Guardrails

- **Zero secret exposure (ADR-0008)**: never read, log, or transmit `safe:v1:` ciphertext from desktop `desktop-config.json`, and never echo plaintext API keys or tokens in responses.
- **Explicit confirmation**: every destructive delete (`retainpdf_delete_glossary`, `retainpdf_delete_document_or_books`, or `delete` actions) requires user approval and explicit `confirm=true`.
- **Merge before glossary PUT**: always read an existing glossary before updating it to avoid dropping existing entries.
