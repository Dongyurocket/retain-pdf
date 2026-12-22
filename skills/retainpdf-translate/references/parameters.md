# RetainPDF Parameter Quick-Reference

Authoritative defaults and allowed values for `ocr`, `translation`, `render`, and `runtime` payloads.

- **MCP job tools** (`retainpdf_translate_pdf`, `retainpdf_create_job`, `retainpdf_translate_document`, `retainpdf_batch_translate_pdfs`) expose common fields as flat parameters (`provider`, `language`, `page_ranges`, `mode`, `math_mode`, `model`, `base_url`, `workers`, `batch_size`, `render_engine`, `render_mode`, `translation_engine`, `glossary_id`, `glossary_entries`, `rule_profile_name`, `custom_rules_text`, `skip_title_translation`, `reasoning_effort`, `context_mode`, `glossary_mode`, `memory_mode`, `temperature`, `top_p`, `max_retries`, `start_page`, `end_page`, `timeout_seconds`) and accept remaining settings in `ocr_options`, `translation_options`, and `render_options` dicts.
- **Stage retries** (`retainpdf_retry_stage`) take nested `overrides={"ocr": {...}, "translation": {...}, "render": {...}, "runtime": {...}}`.

## 1. `ocr` Parameters

| Field | Default / Allowed | Notes |
| :--- | :--- | :--- |
| `provider` | `"paddle"` (default), `"mineru"`, `"local"`, or configured command providers | Check live list via `retainpdf_list_ocr_providers`. |
| `credential_ref` | `"env:RETAIN_PADDLE_API_TOKEN"` / `"env:RETAIN_MINERU_API_TOKEN"` | Preferred over plaintext `paddle_token` / `mineru_token` when `desktop_credentials` reports ready. |
| `language` | `"ch"` | OCR language hint. |
| `page_ranges` | `""` | Optional page selection (e.g. `"1-10"`). Setting it disables Paddle auto-chunking. |
| `no_cache` | `false` | Set `true` (via `ocr_options={"no_cache": true}` or `overrides.ocr.no_cache`) to bypass OCR cache (forced automatically by `force_full_reprocess=true`). |
| `paddle_model` | `"PaddleOCR-VL-1.6"` (default), `"PaddleOCR-VL-1.8"`, `"PaddleOCR-VL-1.5"` | Top-level `ocr` field in Rust `OcrInput` (pass via `ocr_options={"paddle_model": ...}`, `overrides.ocr.paddle_model`, or top-level `paddle_model` on `retainpdf_create_ocr_job`). On **VL-1.8**, cross-page post-processing (`restructure_pages`, `merge_tables`, `relevel_titles`) defaults to `false`, and VL-1.8 options (`use_layout_deform`, `layout_split_formula`) are supported. On **VL-1.6 / 1.5**, those three cross-page flags default to `true`. Explicit values always win. |
| `options.transport` | provider default | Setting `"official_cli"` disables Paddle auto-chunking. |

### Provider Limits & Auto-Chunking

| Provider | Default `max_bytes` | Default `max_pages` | Auto-Chunking |
| :--- | :---: | :---: | :--- |
| `paddle` | 100 MiB | 999 | **Yes** — exempts single-file byte limit (page limit still applies) for `book`/`translate` local uploads when `page_ranges` is empty, `paddle_api_url` is empty, and `options.transport != "official_cli"`. |
| `mineru` | 200 MiB | 600 | No |

> **Never fill the official default `paddle_api_url`**: providing any custom `paddle_api_url` disables Paddle auto-chunking.

## 2. `translation` Parameters

### Core Fields

| Field | Default / Allowed | Notes |
| :--- | :--- | :--- |
| `mode` | `"sci"` (default), `"fast"` | `"sci"` enables domain inference for papers/technical books. `"fast"` disables domain inference. (`"precise"` is deprecated in UI and kept only for legacy API compatibility; use `"sci"`.) |
| `math_mode` | `"direct_typst"` (default) | Formula rendering pipeline mode. |
| `model` | server default (e.g. `"deepseek-flash"`) | Inherited from `capabilities.defaults` when omitted. |
| `base_url` / `url` | OpenAI-compatible base or full URL | Provide at least one (or rely on server defaults). `base_url` auto-appends `/chat/completions`; `url` is used verbatim. |
| `credential_ref` | `"env:RETAIN_TRANSLATION_API_KEY"` | Preferred over plaintext `api_key`. Never pass `safe:v1:` desktop ciphertext. |
| `workers` | `0` (auto) | Backend resolves: `64` for official `api.deepseek.com`, `16` for public third-party/relay endpoints, `4` for local/private addresses. |
| `batch_size` | `1` (default) | `1` maximizes prefix-cache hit rate and protocol stability. Values `> 1` split safely at a 2000-character total cap. |
| `context_mode` | `"needed"` (default), `"all"`, `"off"` | Prompt neighbor-context injection scope. |
| `glossary_mode` | `"matched"` (default), `"all"`, `"off"` | Prompt glossary injection scope. |
| `memory_mode` | `"matched"` (default), `"broad"`, `"off"` | Document-memory injection scope. |
| `glossary_id` | optional string | Named glossary ID from `retainpdf_list_glossaries`. |
| `glossary_entries` | optional array | Inline term objects `{source, target, level, match_mode, context, note}`. |
| `rule_profile_name` | `"general_sci"` (default) | Built-in domain translation rule profile. |
| `custom_rules_text` | `""` | Additional user translation instructions appended to prompts. |
| `skip_title_translation` | `false` | Preserve original document/section titles verbatim when `true`. |
| `start_page` / `end_page` | `0` / `-1` | Translation page bounds (`-1` = end of document). |
| `reasoning_effort` | `"auto"`, `"disabled"`, `"none"`, `"low"`, `"medium"`, `"high"` | Whitelist-validated by Rust. `"disabled"` maps per model family (OpenAI `gpt-5` -> `"none"`, Qwen -> `enable_thinking=False`, GLM -> `thinking={"type":"disabled"}`, others omitted). |
| `temperature` / `top_p` / `timeout_seconds` / `max_retries` | optional | Passed to LLM client (`max_retries` => `max_retries + 1` attempts; `temperature` stays `0.0` on formula-placeholder/JSON items and is omitted for OpenAI `o1`/`o3`/`o4`/`gpt-5`). |

### `translation.options` (Orchestration & Gates)

| Option | Default / Allowed | Notes |
| :--- | :--- | :--- |
| `engine` | `"classic"` (default), `"agent"` | Multi-pass translation-agent vs classic pipeline. Independent of `mode` and `render.engine`. |
| `tables` | `"off"` (default), `"agent"` | Dedicated table-agent for complex tables. |
| `toc` | `"off"` (default), `"agent"` | Dedicated toc-agent to lock table-of-contents titles and terms. |
| `toc_context` | `"off"` (default), `"model"` | Active only when `toc="agent"`. (`"rules"` is retired from UI.) |
| `agent_structure` | `"section"` (default), `"page"` | Unit of work for `engine="agent"` (inherits `RETAIN_AGENT_STRUCTURE` if omitted). |
| `read_first` | `true` | Whether translation-agent reads ahead before translating. |
| `review` | `true` (default), `false`, `"off"`, `"split"`, `"rewrite"`, `"tickets"` | Translation-agent review policy. |
| `repair_profile` | `"fast"` (default), `"quality"` | Post-translation repair tier (invalid values return HTTP 400). |
| `allow_partial_export` | `false` (default) | Strict gate by default: retries blocking untranslated items once, then fails with `translation_unresolved_items`. Set `true` only with user consent to keep source text marked `〔未翻译〕` and emit `artifacts/translation_partial_export.json`. |
| `bypass_cache` | `false` (default) | Skips and clears matching translation-unit and domain-context cache; new outputs do not write back. Required when re-translating after glossary/model/rule edits. |

## 3. `render` Parameters

| Field | Default / Allowed | Notes |
| :--- | :--- | :--- |
| `engine` | `"typst"` (default), `"rpr_fit"` | Legacy `"rpr"` normalizes to `"rpr_fit"`. Check `capabilities.render_engines.rpr_fit.available` (needs Node >= 22.8 + npm deps) before selecting `"rpr_fit"`. |
| `render_mode` | `"auto"` (recommended), `"overlay"`, `"typst"`, `"typst_visual"`, `"dual"` | Configured independently of `render.engine`. |
| `source_cleanup_strategy` | `"pikepdf_text_strip"` (default), `"typst_fill"` | `pikepdf_text_strip` strips content-stream text ops while protecting formula regions, then overlays Typst blocks; `typst_fill` skips physical stripping and masks via Typst backgrounds. Aliases `bbox_text_strip`, `legacy`, `redact_restore_formulas` map to `pikepdf_text_strip`. |
| `toc_mode` | `"reflow"` (default), `"replace"` | `reflow` re-typesets TOC; `replace` replaces entries in place to preserve dot leaders and page numbers. |
| `symbol_replace` | `true` (default), `false` | In-place symbol-table replacement; explicit `false` disables it. |
| `rpr_font_weight` | `300` (default), `400` | Body PDF font weight for `rpr_fit` (`300` light, `400` regular). |
| `typst_font_family` | `"Source Han Serif SC"` | Typst font family name. |
| `body_font_size_factor` | `0.95` (positive float) | Body font scale factor. Lower to `0.88`–`0.92` to fix overflow. |
| `body_leading_factor` | `1.08` (positive float) | Body line-height multiplier. |
| `font_unify_mode` | `"role_min"` (default), `"off"` | Unify font sizes by semantic role or disable unification. |
| `pdf_compress_dpi` | `0` (non-negative int) | `0` disables extra image downsampling. |
| `translated_pdf_name` | `""` | Custom output filename; empty uses backend naming. |
| `inner_bbox_shrink_x` / `y` | `0` | Horizontal/vertical inset for standard text boxes. |
| `inner_bbox_dense_shrink_x` / `y` | `0` | Horizontal/vertical inset for dense text boxes. |
| `compile_workers` | omit (or `0`) | Retired from UI; omit unless explicitly tuning Typst worker concurrency. |

## 4. `runtime` Parameters

| Field | Default | Notes |
| :--- | :---: | :--- |
| `timeout_seconds` | `1800` | Process timeout. For `book`/`translate` jobs > 40 pages left at default, backend automatically scales to `min(page_count * 45, 14400)` seconds. |

## 5. Retired / Avoid Sending

Do not inject these legacy defaults into new requests: `classify_batch_size`, `translation.mode="precise"`, `toc_context="rules"`, MinerU `extra_formats`, hardcoded `compile_workers=8`, or default official `paddle_api_url`.
