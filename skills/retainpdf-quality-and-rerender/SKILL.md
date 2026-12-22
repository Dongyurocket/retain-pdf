---
name: retainpdf-quality-and-rerender
description: Diagnose RetainPDF job failures or translation/layout defects, replay individual blocks, re-translate with bypassed cache, run zero-cost in-place re-renders, and visually verify pages via JPEG previews. Use for 翻译失败诊断, 修复漏译/乱码/术语漂移, 单块重放, 原地重渲染, 调整字号/行距/遮盖/目录排版, and 译后视觉验收.
---

# RetainPDF Quality Diagnosis & Re-Render Playbook

Fix translation and layout issues at the lowest possible cost by diagnosing the exact failing layer first, applying surgical fixes or zero-cost in-place re-renders, and verifying visually before delivering.

## Workflow

### 1. Triage by Layer (Diagnose Before Acting)

Call `retainpdf_get_job` (`compact=true`), `retainpdf_get_job_diagnostics`, and `retainpdf_get_stage_actions`.

Classify the problem into one layer before taking action:

| Symptom | Root Layer | Lowest-Cost Fix |
| :--- | :--- | :--- |
| Missing pages, broken reading order, garbled OCR formulas/tables | **OCR** | Retry from `stage="ocr"` (Step 3d). |
| `translation_unresolved_items`, untranslated blocks, wrong terminology, broken math placeholders, hallucinations | **Translation** | Inspect items (Step 2) -> single-block replay (Step 3a) or `stage="translation"` retry with `bypass_cache=true` (Step 3b). |
| Text overflow, tight leading, residual source text, over-masking, broken TOC dot leaders, `render_diagnostics` cover fallbacks | **Render** | Zero-cost in-place `stage="render"` retry (Step 3c). |

- **Completion criterion**: root layer identified and `can_retry` confirmed from `retainpdf_get_stage_actions`.

### 2. Inspect Failing or Suspect Translation Blocks

When the issue is in the translation layer:
1. Call `retainpdf_list_translation_items` with filters (`page`, `final_status`, `error_type`, `route`, `query`, `limit`, `offset`) to list unresolved, failed, or suspect blocks.
2. Call `retainpdf_get_translation_item` on representative `item_id`s to inspect original source text, translated text, repair trace, and surrounding context.
- **Completion criterion**: concrete `item_id`(s) and defect pattern (missing glossary term, placeholder mismatch, model truncation, or isolated transient error) are identified.

### 3. Apply the Lowest-Cost Repair

#### 3a. Surgical Single-Block Replay (Fast Debug Check)
- Call `retainpdf_replay_translation_item` on a specific `item_id` to verify a prompt/fix immediately without re-translating the document.
- Note: replay is synchronous debugging — it does not create a new job or rewrite the existing PDF. Once root cause is confirmed (e.g., missing glossary entry or repair profile), apply Step 3b to regenerate deliverables.

#### 3b. Re-Translate With Cache Bypass
Use when fixing terminology (`glossary_id` / `glossary_entries`), switching model/engine (`options.engine="agent"`), raising repair quality (`options.repair_profile="quality"`), or fixing `translation_unresolved_items`:
- Call `retainpdf_retry_stage` with:
  - `stage="translation"`
  - `mode="from_stage"`
  - `create_new_job=true` (required for translation retries)
  - `bypass_cache=true` (or `overrides.translation.options.bypass_cache=true`)
  - `overrides.translation` containing only the updated fields.
- **Partial-export fallback**: only when the user explicitly accepts untranslated fallbacks after `translation_unresolved_items`, set `overrides.translation.options.allow_partial_export=true` (adds `〔未翻译〕` markers and writes `artifacts/translation_partial_export.json`).

#### 3c. Zero-Cost In-Place Re-Render (Typography, Cleanup, TOC, Engine)
Use when translations are good and only PDF layout needs tuning:
- Confirm `stage="render"` has `can_retry=true` (job must not be `queued` or `running`).
- If switching to `engine="rpr_fit"`, verify `render_engines.rpr_fit.available=true` via `retainpdf_get_capabilities` first.
- Call `retainpdf_retry_stage` with:
  - `stage="render"`
  - `mode="from_stage"`
  - `create_new_job=false`
  - `overrides={"render": {...}}` (send only changed fields).
- This reuses existing source PDF and translations, preserves the same `job_id`, backs up the prior output as `*.previous.pdf`, and costs **zero** OCR/LLM tokens.

Targeted render levers:
- **Overflow / crowded paragraphs**: reduce `body_font_size_factor` (e.g., `0.95` -> `0.90`) and/or `body_leading_factor` (e.g., `1.08` -> `1.04`), or switch `engine="rpr_fit"`.
- **Residual English glyphs or partial text stripping**: switch `source_cleanup_strategy` between `"pikepdf_text_strip"` and `"typst_fill"` (inspect `render_diagnostics.typst_cover_fallback_pages` from diagnostics).
- **Broken TOC dot leaders / page alignment**: set `toc_mode="replace"` (default `"reflow"`).
- **Symbol table glitches**: toggle `symbol_replace` (`false` to disable).
- **`rpr_fit` body text too thin**: set `rpr_font_weight=400` (default `300`).
- **Tight boxes bleeding into borders**: increase `inner_bbox_shrink_x`/`y` or `inner_bbox_dense_shrink_x`/`y`.

#### 3d. Full Clean Reprocess (Last Resort for OCR Defects)
- Call `retainpdf_retry_stage` with `stage="ocr"`, `create_new_job=true`, `force_full_reprocess=true`:
  - `mode="from_stage"` replays the original snapshot with optional partial `overrides`.
  - `mode="current_settings"` requires complete `overrides.{ocr,translation,render}` objects (does not inherit stale provider/glossary metadata).
- Server forces `ocr.no_cache=true` and `translation.options.bypass_cache=true` while preserving `original_page_ranges`.

### 4. Visual QA Loop (Multimodal Page Comparison)

1. Poll the active/new `job_id` to completion using segmented `retainpdf_wait_for_job` calls.
2. Call `retainpdf_render_page_preview` for each affected 1-based `page`:
   - `kind="source"` and `kind="translated"` (e.g., `width=1200` or `dpi=150`–`200`).
3. Inspect both saved JPEG previews side by side for overflow, overlap, residual source text, broken formulas, or over-masking.
4. Repeat Step 3c if layout defects remain; once clean, export the updated PDF via `retainpdf_download_artifact`.
- **Completion criterion**: affected pages pass visual inspection and the updated artifact path is delivered.

## Guardrails

- Always pass `bypass_cache=true` when re-translating after editing glossaries, rules, or models; otherwise cached translations return unchanged.
- Always use `create_new_job=false` for layout-only `stage="render"` retries so translations are reused in place with `.previous.pdf` backup.
- Check `retainpdf_get_stage_actions` before calling `retainpdf_retry_stage`; never retry a `queued` or `running` job.
- Treat `render_diagnostics` cover-fallback records as layout clues, not job failures.
