# RetainPDF External Integrations & Orchestration Patterns

Reusable cross-tool workflows, PaperQuay `v0.14.2` attach-back contract, MCP Resources/Prompts, and RetainPDF Lite permission profiles.

## 1. PaperQuay (`v0.14.2`) <-> RetainPDF Lite Translation Loop

Translate a paper managed by PaperQuay and attach the layout-preserving translated PDF (and optional bilingual side-by-side PDF) back to the PaperQuay library entry. Long-term literature management, full-text search, annotations, collections, and AI Q&A belong in PaperQuay.

### Step 1: Check PaperQuay Capabilities & Locate Source PDF

1. Check PaperQuay MCP capabilities via `paperquay://server/capabilities` (or `pq capabilities --json`):
   - **Profile check (`PAPERQUAY_MCP_PROFILE`)**: under `PAPERQUAY_MCP_PROFILE=core` (21 tools), `preview_attachment_change` and `attach_translated_pdf` are **not** registered. Either switch PaperQuay MCP to `PAPERQUAY_MCP_PROFILE=full` (105 tools) or execute Steps 6–7 via the `pq` CLI (`pq attachment preview --json` + `pq attachment attach-translated --json`).
   - **Parallel write mode (ADR-0006)**: when PaperQuay Desktop is open, set `PAPERQUAY_MCP_ALLOW_PARALLEL=1` (or `mcpAllowParallelWrite` / `pq --allow-parallel`) so Class A `attach_translated_pdf` skips `APP_RUNNING_WRITE_BLOCKED`. **Note**: parallel write mode **still strictly enforces** `preview_attachment_change` (`PREVIEW_REQUIRED` if omitted).
2. Look up the target paper in PaperQuay (`get_paper_details` / `search_papers`) and confirm:
   - `paperId`
   - Accessible local source PDF path
   - Original attachment state: if the paper has multiple original PDFs in `ambiguous` state, resolve the primary original first via `set_primary_pdf` before attaching translations.

### Step 2: Pre-Flight & Glossary in RetainPDF Lite

- Call `retainpdf_get_capabilities` to confirm `desktop_credentials` readiness, provider limits, `scan_ocr_installed`, and `render_engines`.
- Call `retainpdf_list_glossaries` to pick a matching domain glossary (or create/update one with `retainpdf_upsert_glossary`).

### Step 3: Translate via RetainPDF MCP

- Call `retainpdf_translate_pdf` with `file_path=<source_pdf>`, `glossary_id=<id>`, `mode="sci"`, `math_mode="direct_typst"`, `workers=0`, and `wait_for_completion=false` (add `render_engine`, `translation_engine`, `ocr_options`, `translation_options`, or `render_options` as needed).
- Poll in bounded segments with `retainpdf_wait_for_job(job_id=..., timeout_seconds=180)` until `succeeded` or `failed`.

### Step 4: Optional Visual Spot-Check & Re-Render

- Call `retainpdf_render_page_preview` on page 1 and a dense equation/table page (`kind="translated"` vs `kind="source"`).
- If layout needs tuning, run a zero-cost in-place re-render via `retainpdf_retry_stage(job_id=..., stage="render", create_new_job=false, overrides={"render": {...}})` and wait for completion.
- Reminder: single-block replay is diagnostic-only and does **not** rewrite the PDF. To deliver a new PDF after any translation or render fix, wait for the actual retry/re-render job to succeed before downloading.

### Step 5: Download Deliverable PDF Locally

- Call `retainpdf_download_artifact(job_id=..., artifact="pdf", output_path=<local_path>)` for the standard translated PDF (`variant="standard"` in PaperQuay).
- Optionally also download `artifact="side-by-side"` to a separate local path if attaching a bilingual side-by-side variant (`variant="sbs"` in PaperQuay).
- Ensure the downloaded file path is readable by both RetainPDF and PaperQuay.

### Step 6: Mandatory Preview-Gated Attach-Back to PaperQuay

Never call `attach_translated_pdf` without a fresh preview (omitting `previewVersion` always fails with `PREVIEW_REQUIRED`):

1. **Preview the attachment change**:
   - MCP (`profile=full`):
     ```json
     preview_attachment_change({
       "action": "attach-translation",
       "paperId": "<paperId>",
       "sourcePath": "<downloaded_pdf_path>",
       "variant": "standard",
       "language": "zh-CN"
     })
     ```
   - CLI fallback (when `PAPERQUAY_MCP_PROFILE=core`):
     `pq attachment preview --input-json @preview.json --json`
   - Inspect the preview response: record `previewVersion`, `expectedUpdatedAt`, `affectedAttachments[].beforeTranslation` / `afterTranslation`, and check whether `duplicateAttachmentId` is present (pass `replaceAttachmentId` if intentionally replacing an existing translation of the same `(language, variant)`).
2. **Commit with matching options, fence, and stable `requestId`**:
   - MCP (`profile=full`):
     ```json
     attach_translated_pdf({
       "paperId": "<paperId>",
       "sourcePath": "<downloaded_pdf_path>",
       "variant": "standard",
       "language": "zh-CN",
       "previewVersion": "<from_preview>",
       "expectedUpdatedAt": "<from_preview>",
       "requestId": "<stable_uuid_per_attempt>"
     })
     ```
   - CLI fallback (`profile=core`):
     `pq attachment attach-translated --input-json @attach.json --json --allow-parallel`
   - Keep the **same** `paperId`, `sourcePath`, `variant`, `language`, and options used in preview; reuse the same `requestId` on transport retries.
   - **Expiry & concurrency conflicts**: previews expire after 10 minutes (`PREVIEW_EXPIRED`). If the paper changed concurrently (including `v0.14.2+` RAG membership toggles that advance `updatedAt`) and PaperQuay returns `PAPER_CONFLICT` or `PREVIEW_CONFLICT`, re-run `preview_attachment_change` and commit with the refreshed `previewVersion` and `expectedUpdatedAt`.

#### PaperQuay `v0.13.5+` Language & Uniqueness Rules

| Input `language` | Behavior in PaperQuay `v0.13.5+` |
| :--- | :--- |
| Omitted on a **new** translation | Defaults to `"zh-CN"` (no longer `"und"`). **Always pass an explicit valid BCP 47 tag** (e.g., `"en"`, `"ja"`, `"fr"`) when attaching non-Chinese translations. |
| Omitted when **replacing** a single existing translation | Inherits the replaced attachment's existing `language`. |
| Explicit `null` | Clears `language` to "language pending confirmation". |
| Empty string `""` | **Rejected** as invalid BCP 47. |
| Duplicate `(language, variant)` on the same paper | **Rejected** with `TRANSLATION_CONFLICT` unless replacing the existing attachment (check `duplicateAttachmentId` in preview). |

### Step 7: Verify Attached Result

- Call `get_paper_details(paperId="<paperId>")` and verify the attached translation's attachment ID, `language`, and `variant` (`"standard"` / `"sbs"`).
- Report the RetainPDF `job_id`, local downloaded file path + SHA-256, and verified PaperQuay attachment ID / `language` / `variant`.

## 2. Batch Folder Translation Workflow

1. Call `retainpdf_batch_translate_pdfs` with `file_paths=[...]` or `directory=<dir>` + `glob_pattern` (e.g., `"*.pdf"`, `"selected/*.pdf"`, or `"selected/**/*.pdf"`) and an optional `idempotency_key_prefix`.
2. Track progress via `retainpdf_list_jobs` and segmented `retainpdf_wait_for_job` calls.
3. For each succeeded job, download deliverables via `retainpdf_download_artifact` and optionally resolve its `document_id` via `retainpdf_list_documents(job_id=...)`.
4. To organize translated papers into categories, tags, annotations, or research Q&A, attach the delivered PDFs into PaperQuay via Section 1.

## 3. MCP Resources & Prompts

When the host client supports MCP Resources and Prompts, prefer reading lightweight resources before broad tool calls:

### Read-Only Resources (4)
- `retainpdf://capabilities` — live capabilities, desktop credential readiness, defaults, provider limits, and runtime asset status.
- `retainpdf://glossaries` — saved glossary index.
- `retainpdf://jobs/{job_id}/summary` — compact job state, progress, diagnostics, and artifact readiness.
- `retainpdf://documents/{document_id}/overview` — source document metadata and `active_job_id` summary.

### Built-In Prompts (3)
- `translate-academic-pdf` — guided academic paper translation (glossary check, scan check, `sci` mode, post-translation spot-check).
- `diagnose-and-repair-job` — structured failure/quality triage, Markdown/region inspection, diagnostic replay vs stage retry, and re-download verification.
- `rerender-layout-tuning` — iterative preview-driven in-place re-render tuning and artifact re-download.

## 4. RetainPDF Lite Permission Profiles & Escape Hatch

Configure via `--permission-profile` or `RETAINPDF_MCP_PROFILE`:

| Profile | Registered Tools | Capabilities | Destructive Guard |
| :--- | :---: | :--- | :--- |
| `full` *(default)* | 41 *(42 with `--allow-raw-api`)* | All RetainPDF Lite read, write, translate, OCR, retry/re-render, glossary CRUD, and source-document tools. | `retainpdf_delete_glossary` (and raw `DELETE`) require explicit `confirm=true` (omitting returns a dry-run preview). |
| `standard` | 40 | Upload, translate, batch translate, OCR, stage retry/re-render, single-block replay, glossary create/update/import, runtime asset download, and all read/download tools. | Disables `retainpdf_delete_glossary` and raw API escape hatch. |
| `readonly` | 28 | Health, capabilities, job/diagnostic/item/event inspection, Markdown/regions/previews, artifact download, glossary read/export, source-document read/media download, and OCR read actions. | Blocks all write, job-creation, cancel, retry, and delete actions (including `retainpdf_manage_ocr_job(action="cancel")`). |

- **Raw API escape hatch (`retainpdf_api_request`)**: disabled by default; available only when `profile="full"` and `--allow-raw-api` / `RETAINPDF_MCP_ALLOW_RAW_API=1`. Restricted strictly to `/api/v1/*`, rejects `..` traversal and `safe:v1:` ciphertext, gates `DELETE` on `confirm=true`, and redacts secrets.
