---
name: retainpdf-ops-and-glossary
description: Build and manage RetainPDF Lite glossaries (CSV/XLSX import/export, merge precedence, and preserve/canonical/preferred levels), run OCR-only document.v1.json extraction, validate provider tokens and DeepSeek balance, install optional runtime assets (rpr_fit/scan_ocr), inspect source documents, and safely delete glossaries. Use for 术语表导入导出/维护, 仅 OCR 提取 document.v1.json, 校验 Token/查 DeepSeek 余额, 下载 rpr_fit/scan_ocr 资产, 查看源文档与封面, and 安全删除术语表.
---

# RetainPDF Operations, Glossary & OCR-Only Playbook

Manage domain glossaries, standalone OCR extraction pipelines, provider health/balances, on-demand runtime assets, minimal source-document retrieval, and confirmation-gated glossary deletion in RetainPDF Lite.

## Workflows

### 1. Glossary Engineering & Merge Precedence

1. **Inspect existing glossaries**: call `retainpdf_list_glossaries` and `retainpdf_get_glossary`.
2. **Assign strict entry levels**:
   - `preserve`: force keep source verbatim (abbreviations, proper nouns, method names such as `Hartree-Fock`; `target` may be empty and defaults to `source`).
   - `canonical`: enforce fixed domain translation for core terminology.
   - `preferred`: soft preference hint for the translator.
   - Set `match_mode` to `exact` (default), `case_insensitive`, or `regex`; optionally supply `context` (triggers only when nearby text matches) and `note`.
3. **Create, update, or import (`retainpdf_upsert_glossary`)**:
   - Parameters: `name`, optional `glossary_id`, `mode` (`"auto"` updates if `glossary_id` else creates, `"create"`, `"update"`, `"import"`), and entry sources via `entries`, `csv_text`, `csv_file_path`, or `xlsx_file_path` (comma or tab delimited, UTF-8 BOM stripped, EN/ZH headers accepted: `source/原词`, `target/译文`, `level/类型`, `match_mode/匹配模式`, `context/上下文`, `note/备注`), plus optional `description`, `source_lang`, `target_lang`, `enabled`, `expected_updated_at`.
   - **Merge precedence rules**:
     - **Within `retainpdf_upsert_glossary`**: entries parsed from `csv_file_path` / `xlsx_file_path` / `csv_text` are loaded first, and inline `entries` are appended after them (inline `entries` take precedence on duplicate keys).
     - **Updating an existing glossary (`PUT`)**: full-replacement semantics — the server replaces the entire saved `entries` array. Always call `retainpdf_get_glossary` first and merge existing entries with new/edited ones before updating unless the user explicitly requests a full overwrite.
     - **At translation time (`glossary_id` + inline `glossary_entries`)**: the named glossary (`glossary_id`) provides the base entries and inline `glossary_entries` merge/override on top for that single job without mutating the saved glossary.
4. **Export (`retainpdf_export_glossary`)**: export a glossary as UTF-8 CSV text or save it directly to `output_path`.
5. **Safe Deletion (`retainpdf_delete_glossary`)**:
   - First run `retainpdf_delete_glossary(glossary_id=..., confirm=false)` (default) to obtain the dry-run preview (`name`, `entry_count`).
   - Only after explicit user confirmation of the exact `glossary_id`, call `retainpdf_delete_glossary(glossary_id=..., confirm=true)`.
- **Completion criterion**: glossary ID, entry count, and level breakdown are verified.

### 2. OCR-Only Extraction (`document.v1.json`)

Use when downstream work needs RetainPDF's normalized layout + formula JSON (`document.v1.json`) without LLM translation:
1. Check providers and limits with `retainpdf_list_ocr_providers` and `retainpdf_get_capabilities`.
2. Create the OCR job directly via `retainpdf_create_ocr_job` with `file_path` or `source_url` (multipart `POST /api/v1/ocr/jobs`; do **not** call `retainpdf_upload_pdf` — this endpoint does not accept `upload_id`). Supports top-level `provider`, `language`, `page_ranges`, `paddle_model`, `no_cache`, `is_ocr`, `disable_formula`, `disable_table`, `ocr_options`.
   - **Standalone OCR credentials vs Desktop `env:RETAIN_*` `credential_ref`**:
     - Normal JSON translation jobs (`retainpdf_translate_pdf` / `retainpdf_create_job` / `retainpdf_translate_document`) automatically use desktop allowlisted `credential_ref` (`env:RETAIN_PADDLE_API_TOKEN`, `env:RETAIN_MINERU_API_TOKEN`, `env:RETAIN_TRANSLATION_API_KEY`) whenever `capabilities.desktop_credentials` reports ready — no plaintext token is needed on the MCP side.
     - By contrast, multipart `POST /api/v1/ocr/jobs` (`retainpdf_create_ocr_job`) does **not** accept `credential_ref`. For remote providers (`paddle`/`mineru`), the MCP server resolves the token in strict order: (1) explicit `paddle_token`/`mineru_token` argument -> (2) MCP config / standard env (`PADDLE_API_KEY` / `MINERU_API_TOKEN`) -> (3) process env (`RETAIN_PADDLE_API_TOKEN` / `RETAIN_MINERU_API_TOKEN`).
     - Keep `paddle_api_url` empty for official PaddleOCR.
3. Monitor with `retainpdf_list_ocr_jobs` and `retainpdf_get_ocr_job` (`include_events=true`, `include_manifest=true`).
4. Manage or download outputs via `retainpdf_manage_ocr_job` using exact `action` values:
   - `action="cancel"` [Write] — cancel a queued/running OCR job
   - `action="list_artifacts"` [Read] — inspect available artifacts and manifest
   - `action="download_normalized_document"` [Read] — save `document.v1.json` (optional `output_path`)
   - `action="download_normalization_report"` [Read] — save normalization report JSON
   - `action="download_artifact"` [Read] — save a registered artifact by `artifact_key`
- **Completion criterion**: `document.v1.json` (and report if requested) is saved locally and its path is reported.

### 3. Provider Validation, Balance & Runtime Assets

- **System & credentials check**: call `retainpdf_health` and `retainpdf_get_capabilities`.
  - In RetainPDF Lite, `retainpdf_health(include_ai_probe=true)` reports `ai_service.status="retired"` with `translation_affected=false` — this is expected and does not degrade PDF OCR, translation, or rendering.
- **Validate tokens & check DeepSeek balance (`retainpdf_validate_provider`)**:
  - `provider`: `"paddle"` | `"mineru"` | `"deepseek"`.
  - `action`: `"validate"` (all three) or `"balance"` (`"deepseek"`).
  - Note: Rust validate/balance endpoints require a credential in the request body; if none is supplied via `token`/`api_key` or MCP config/env, the tool returns `status="credential_required_for_probe"` with `desktop_credential_configured`. Report normalized status (`valid`, `unauthorized`, `expired`, `network_error`, `provider_error`) and balance summary without echoing raw tokens/keys.
- **On-demand runtime assets**:
  1. Call `retainpdf_list_runtime_assets` to inspect `fonts`, `typst`, `rpr_fit`, and `scan_ocr` (`state`: `bundled`, `ready`, `missing`, `downloading`, `failed`).
  2. Call `retainpdf_download_runtime_assets` with explicit `asset_ids` (e.g., `["rpr_fit"]` or `["scan_ocr"]`) when optional assets are `missing` or `failed`. Downloads use the server's fixed verified manifest (never supply external URLs).
  3. Re-check `retainpdf_list_runtime_assets` until `state="ready"`, then confirm via `retainpdf_get_capabilities`.

### 4. Source-Document Lookup & Media Retrieval

RetainPDF Lite retains a minimal source-document catalog for deduplication, direct re-translation, and retrieving cached originals (long-term library curation, search, collections, favorites, and AI Q&A belong in PaperQuay):
- `retainpdf_list_documents`: list cached source documents (supports reverse lookup by `job_id` or client-side substring `query` over title, filename, and DOI).
- `retainpdf_get_document`: read one source document record and its `active_job_id`.
- `retainpdf_download_document_media`: download `source.pdf`, `cover`, or `thumbnail` for a `document_id`.

### 5. Optional Raw API Escape Hatch

`retainpdf_api_request` is available only when the MCP server runs under `profile="full"` with `--allow-raw-api` / `RETAINPDF_MCP_ALLOW_RAW_API=1`. Use it solely for newly added `/api/v1/*` routes not yet wrapped by a typed tool. Never pass `..` path traversal or `safe:v1:` ciphertext; raw `DELETE` calls require `confirm=true`.

## Guardrails

- **Zero secret exposure (ADR-0008)**: never read, log, or transmit `safe:v1:` ciphertext from desktop `desktop-config.json`, and never echo plaintext API keys or tokens in responses.
- **Explicit confirmation**: `retainpdf_delete_glossary` and raw `DELETE` calls require user approval and explicit `confirm=true`.
- **Merge before glossary PUT**: always read an existing glossary via `retainpdf_get_glossary` before updating it to avoid dropping existing entries.
