---
name: retainpdf-quality-and-rerender
description: Diagnose RetainPDF job failures or translation/layout defects, inspect job-scoped Markdown/images/regions, run diagnostic single-block replay, re-translate with bypassed cache, run zero-cost in-place re-renders, visually verify pages via JPEG previews, and re-download updated PDFs. Use for 翻译失败诊断, 修复漏译/乱码/术语漂移, 单块重放诊断, 核查作业 Markdown 与区域坐标, 原地重渲染, 调整字号/行距/遮盖/目录排版, and 译后视觉验收.
---

# RetainPDF Quality Diagnosis & Re-Render Playbook

Fix translation and layout issues at the lowest possible cost by diagnosing the exact failing layer first, inspecting job-scoped Markdown/regions/items, applying the right stage retry or zero-cost in-place re-render, verifying visually, and re-downloading the updated deliverable.

## Workflow

### 1. Triage by Layer (Diagnose Before Acting)

Call `retainpdf_get_job` (`compact=true`), `retainpdf_get_job_diagnostics`, and `retainpdf_get_stage_actions`.

Classify the problem into one layer before taking action:

| Symptom | Root Layer | Lowest-Cost Fix |
| :--- | :--- | :--- |
| Missing pages, broken reading order, garbled OCR formulas/tables | **OCR** | Retry from `stage="ocr"` (Step 3d). |
| `translation_unresolved_items`, untranslated blocks, wrong terminology, broken math placeholders, hallucinations | **Translation** | Inspect items/Markdown (Step 2) -> diagnostic single-block replay (Step 3a) -> `stage="translation"` retry with `create_new_job=true`, `bypass_cache=true` (Step 3b) + re-download. |
| Text overflow, tight leading, residual source text, over-masking, broken TOC dot leaders, `render_diagnostics` cover fallbacks | **Render** | Zero-cost in-place `stage="render"` retry with `create_new_job=false` (Step 3c) + re-download. |
| Transient crash / interrupted run (`resume_available=true`) | **Runtime** | Call `retainpdf_resume_or_rerun_job(action="resume")` and continue polling. |

- **Read-only permission profile**: under `--permission-profile=readonly`, complete Steps 1–2 (including Markdown, region, and preview inspection), report the exact root cause and recommended fix parameters, and inform the user that `standard` or `full` profile is required before invoking write/retry tools.
- **Completion criterion**: root layer identified and `can_retry` confirmed from `retainpdf_get_stage_actions`.

### 2. Inspect Failing Blocks, Job Markdown & Aligned Regions

Never dump an entire book into context at once; always scope by page or character offset:

1. **Translation debug items**:
   - Call `retainpdf_list_translation_items` with filters (`page`, `final_status`, `error_type`, `route`, `query`, `limit`, `offset`) to locate unresolved, failed, or suspect blocks.
   - Call `retainpdf_get_translation_item` on representative `item_id`s to inspect original source text, translated text, routing trace, and repair metadata.
2. **Job-scoped translated Markdown & figures**:
   - Call `retainpdf_read_markdown` with bounded `offset_chars` and `max_chars` (default `50000`) to inspect translated prose and math formatting. Set `include_images_manifest=true` to list extracted images.
   - Call `retainpdf_download_markdown_image` to save a referenced Markdown image locally for multimodal inspection.
3. **Aligned source/translated bbox regions**:
   - Call `retainpdf_get_reader_regions` scoped with `page_start` and `page_end` (plus `limit`/`offset` and `include_metadata=true`) to inspect source-to-translated block alignment and PDF-point coordinates (`top-left` origin) when diagnosing misplaced, overlapping, or missing blocks.
- **Completion criterion**: concrete `item_id`(s), affected page(s), and defect pattern (missing glossary term, placeholder mismatch, model truncation, or layout box conflict) are identified.

### 3. Apply the Lowest-Cost Repair

#### 3a. Single-Block Replay (Diagnostic-Only)
- Call `retainpdf_replay_translation_item(job_id=..., item_id=...)` to test whether a failing/untranslated block translates cleanly right now without re-translating the entire document.
- **Critical limitation — diagnostic-only**: `retainpdf_replay_translation_item` is synchronous debugging. It does **NOT** create a new job, does **NOT** update the published PDF, and must **NEVER** be reported as having produced a fixed PDF. To deliver a new PDF file, proceed to Step 3b (or Step 3c) and re-download via `retainpdf_download_artifact`.

#### 3b. Re-Translate With Cache Bypass (Produces New `job_id`)
Use when fixing terminology (`glossary_id` / `glossary_entries`), switching model/engine (`options.engine="agent"`), raising repair quality (`options.repair_profile="quality"`), or fixing `translation_unresolved_items`:
- Call `retainpdf_retry_stage` with:
  - `stage="translation"`
  - `mode="from_stage"`
  - `create_new_job=true` (required for translation retries — **track the newly returned `job_id`**)
  - `bypass_cache=true` (or `overrides.translation.options.bypass_cache=true`)
  - `overrides.translation` containing only the updated fields.
- **Partial-export fallback**: only when the user explicitly accepts untranslated fallbacks after `translation_unresolved_items`, set `overrides.translation.options.allow_partial_export=true` (adds `〔未翻译〕` markers and writes `artifacts/translation_partial_export.json`).

#### 3c. Zero-Cost In-Place Re-Render (Keeps Same `job_id`)
Use when translations are good and only PDF layout needs tuning:
- Confirm `stage="render"` has `can_retry=true` (job must not be `queued` or `running`).
- If switching to `engine="rpr_fit"`, verify `render_engines.rpr_fit.available=true` via `retainpdf_get_capabilities` first.
- Call `retainpdf_retry_stage` with:
  - `stage="render"`
  - `mode="from_stage"`
  - `create_new_job=false`
  - `overrides={"render": {...}}` (send only changed fields).
- This reuses existing source PDF and translations, stays on the **same `job_id`**, backs up the prior output as `*.previous.pdf`, and costs **zero** OCR/LLM tokens.

Targeted render levers:
- **Overflow / crowded paragraphs**: reduce `body_font_size_factor` (e.g., `0.95` -> `0.90`) and/or `body_leading_factor` (e.g., `1.08` -> `1.04`), or switch `engine="rpr_fit"`.
- **Residual English glyphs or partial text stripping**: switch `source_cleanup_strategy` between `"pikepdf_text_strip"` and `"typst_fill"` (inspect `render_diagnostics.typst_cover_fallback_pages` from diagnostics).
- **Broken TOC dot leaders / page alignment**: set `toc_mode="replace"` (default `"reflow"`).
- **Symbol table glitches**: toggle `symbol_replace` (`false` to disable).
- **`rpr_fit` body text too thin**: set `rpr_font_weight=400` (default `300`).
- **Tight boxes bleeding into borders**: increase `inner_bbox_shrink_x`/`y` or `inner_bbox_dense_shrink_x`/`y`.

#### 3d. Full Clean Reprocess (Last Resort for OCR Defects — Produces New `job_id`)
- Call `retainpdf_retry_stage` with `stage="ocr"`, `create_new_job=true`, `force_full_reprocess=true`:
  - `mode="from_stage"` replays the original snapshot with optional partial `overrides`.
  - `mode="current_settings"` requires complete `overrides.{ocr,translation,render}` objects (does not inherit stale provider/glossary metadata).
- Server forces `ocr.no_cache=true` and `translation.options.bypass_cache=true` while preserving `original_page_ranges`. Track the newly returned `job_id`.

### 4. Visual QA Loop & Mandatory Re-Download

1. Poll the active/new `job_id` to completion using segmented `retainpdf_wait_for_job` calls.
2. Call `retainpdf_render_page_preview` for each affected 1-based `page`:
   - `kind="source"` and `kind="translated"` (e.g., `width=1200` or `dpi=150`–`200`).
3. Inspect both saved JPEG previews side by side for overflow, overlap, residual source text, broken formulas, or over-masking.
4. Repeat Step 3c if layout defects remain; once clean, **re-download** the updated deliverable via `retainpdf_download_artifact` (using the new `job_id` for translation/OCR retries, or the same `job_id` for in-place re-renders).
- **Completion criterion**: affected pages pass visual inspection and the newly downloaded PDF path + SHA-256 are delivered.

## Guardrails

- **Never claim a fixed PDF after single-block replay alone**: `retainpdf_replay_translation_item` is diagnostic-only; always run `retainpdf_retry_stage`, wait for completion, and re-download via `retainpdf_download_artifact` to deliver an updated PDF.
- Always pass `bypass_cache=true` when re-translating after editing glossaries, rules, or models; otherwise cached translations return unchanged.
- Always use `create_new_job=false` for layout-only `stage="render"` retries so translations are reused in place with `.previous.pdf` backup.
- Check `retainpdf_get_stage_actions` before calling `retainpdf_retry_stage`; never retry a `queued` or `running` job.
- Bound `retainpdf_read_markdown` (`offset_chars`/`max_chars`) and `retainpdf_get_reader_regions` (`page_start`/`page_end`) on multi-page documents.
- Treat `render_diagnostics` cover-fallback records as layout clues, not job failures.
