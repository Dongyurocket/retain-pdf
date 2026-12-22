# RetainPDF External Integrations & Orchestration Patterns

Reusable cross-tool workflows, MCP Resources/Prompts, and permission profiles for external agents driving RetainPDF.

## 1. PaperQuay <-> RetainPDF Translation Loop

Translate a paper managed by PaperQuay and attach the layout-preserving translated PDF back to the PaperQuay library entry:

1. **Locate source PDF in PaperQuay**:
   - Search or look up the target paper in PaperQuay and obtain its local source PDF path and paper identifier.
2. **Pre-flight & Glossary in RetainPDF**:
   - Call `retainpdf_get_capabilities` to confirm credentials and engine readiness.
   - Call `retainpdf_list_glossaries` to pick a matching discipline glossary (or create/update one with `retainpdf_upsert_glossary`).
3. **Translate via RetainPDF MCP**:
   - Call `retainpdf_translate_pdf` with `file_path=<source_pdf>`, `glossary_id=<id>`, `mode="sci"`, `workers=0`, and `wait_for_completion=false` (add `render_engine`, `translation_engine`, `ocr_options`, `translation_options`, or `render_options` as needed).
   - Poll in bounded segments with `retainpdf_wait_for_job(timeout_seconds=180)` until `succeeded`.
4. **Optional Visual Spot-Check**:
   - Call `retainpdf_render_page_preview` on page 1 and a dense equation/table page (`kind="translated"` vs `kind="source"`).
   - If layout needs tuning, run an in-place re-render via `retainpdf_retry_stage(stage="render", create_new_job=false, overrides={"render": ...})` before exporting.
5. **Download Translated PDF**:
   - Call `retainpdf_download_artifact(job_id=..., artifact="pdf", output_path=...)` (or `artifact="side-by-side"` if the user prefers bilingual side-by-side).
6. **Attach Back to PaperQuay**:
   - Call PaperQuay's `attach_translated_pdf` tool with the paper ID and the downloaded translated PDF path.
   - Confirm attachment status and report both the RetainPDF `job_id` and PaperQuay attachment result.

## 2. Batch Folder Translation + Library Curating

1. Call `retainpdf_batch_translate_pdfs` with `file_paths=[...]` or `directory=<dir>` + `glob_pattern="*.pdf"`.
2. Track progress via `retainpdf_list_jobs` and segmented `retainpdf_wait_for_job` calls.
3. For succeeded jobs, resolve each `document_id` via `retainpdf_list_documents(job_id=...)`.
4. Create or select a collection via `retainpdf_manage_collections` (`action="create"`, then `action="add_documents"` with `collection_id` and `document_ids=[...]`) and tag documents via `retainpdf_update_document`.

## 3. MCP Resources & Prompts

When the host client supports MCP Resources and Prompts, prefer reading lightweight resources before broad tool calls:

### Read-Only Resources
- `retainpdf://capabilities` — live capabilities, desktop credential readiness, defaults, provider limits, and runtime asset status.
- `retainpdf://glossaries` — saved glossary index.
- `retainpdf://jobs/{job_id}/summary` — compact job state, progress, diagnostics, and artifact readiness.
- `retainpdf://documents/{document_id}/overview` — document metadata, tags, active job, and favorites count.

### Built-In Prompts
- `translate-academic-pdf` — guided academic paper translation (glossary check, scan check, `sci` mode, post-translation spot-check).
- `diagnose-and-repair-job` — structured failure/quality triage, single-item replay, and stage retry.
- `rerender-layout-tuning` — iterative preview-driven in-place re-render tuning.

## 4. Permission Profiles & Escape Hatch

Configure via `--permission-profile` or `RETAINPDF_MCP_PROFILE`:

| Profile | Capabilities | Destructive Guard |
| :--- | :--- | :--- |
| `full` (default) | All read, write, translate, retry, glossary/library/collection/favorite/conversation CRUD, and deletion tools. | All irreversible deletes require explicit `confirm=true` (omitting returns a dry-run preview). |
| `standard` | Upload, translate, OCR, stage retry/re-render, glossary create/update, collections/favorites write, search, and AI Q&A. | Disables all `DELETE` tools, `force=true` deletes, and raw API escape hatch. |
| `readonly` | Health, capabilities, status/diagnostics, library/glossary read, search, artifact download, page previews, and AI Q&A. | Disables all write and job-creation tools. |

- **Raw API escape hatch (`retainpdf_api_request`)**: disabled by default; available only when `profile="full"` and `RETAINPDF_MCP_ALLOW_RAW_API=1`. Restricted strictly to `/api/v1/*`, rejects `..` traversal and `safe:v1:` ciphertext, and redacts secrets.
