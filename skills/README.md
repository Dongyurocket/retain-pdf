# RetainPDF Lite External Agent Skills

This directory contains the **3 active external Agent Skills** for driving a local **RetainPDF Lite** instance (Desktop app or self-hosted Docker) over the RetainPDF Lite MCP Server.

> **Scope distinction**:
> - `skills/retainpdf-*` (this directory) — portable Agent Skills for external clients (**Antigravity**, **Claude Code**, **Codex**, **Proma**, **Cursor**).
> - `.claude/skills/` — internal repository helpers for RetainPDF's own frontend UI/animation development. Do not install those as user-facing translation skills.
> - **Retired skill (`retainpdf-library-and-qa`)**: Built-in knowledge-base search, collections, favorites, and AI Q&A were retired in RetainPDF Lite and handed off to **PaperQuay** (`v0.14.x`). Job-scoped Markdown and aligned-region inspection (`retainpdf_read_markdown`, `retainpdf_download_markdown_image`, `retainpdf_get_reader_regions`) moved into `retainpdf-quality-and-rerender`, and source-document lookup/media retrieval moved into `retainpdf-ops-and-glossary`.

## Included Skills (3 Active Lite Skills)

| Skill | Purpose | Key MCP Tools |
| :--- | :--- | :--- |
| [`retainpdf-translate`](retainpdf-translate/SKILL.md) | End-to-end PDF/book/batch translation with capability checks, glossaries, segmented polling, artifact delivery (`pdf`, `side-by-side`, `markdown`), and PaperQuay `v0.14.2` preview-gated attach-back. Includes [`references/parameters.md`](retainpdf-translate/references/parameters.md) and [`references/integrations.md`](retainpdf-translate/references/integrations.md). | `retainpdf_get_capabilities`, `retainpdf_translate_pdf`, `retainpdf_translate_document`, `retainpdf_batch_translate_pdfs`, `retainpdf_wait_for_job`, `retainpdf_download_artifact` |
| [`retainpdf-quality-and-rerender`](retainpdf-quality-and-rerender/SKILL.md) | Diagnose failures/untranslated blocks, inspect job-scoped Markdown/images/bbox regions, run diagnostic single-block replay, re-translate with `bypass_cache=true`, run zero-cost in-place re-renders, visually verify pages via JPEG previews, and re-download updated PDFs. | `retainpdf_get_job_diagnostics`, `retainpdf_list_translation_items`, `retainpdf_read_markdown`, `retainpdf_get_reader_regions`, `retainpdf_replay_translation_item`, `retainpdf_retry_stage`, `retainpdf_render_page_preview` |
| [`retainpdf-ops-and-glossary`](retainpdf-ops-and-glossary/SKILL.md) | Glossary CSV/XLSX engineering & merge precedence, OCR-only `document.v1.json` extraction, provider token/balance checks, on-demand runtime asset downloads (`rpr_fit`, `scan_ocr`), source-document lookup/media retrieval, and confirmation-gated glossary deletion. | `retainpdf_upsert_glossary`, `retainpdf_create_ocr_job`, `retainpdf_validate_provider`, `retainpdf_download_runtime_assets`, `retainpdf_get_document`, `retainpdf_delete_glossary` |

## Prerequisites

1. Run the local **RetainPDF Lite** Desktop app (or self-hosted Rust API server).
2. Register the RetainPDF Lite MCP Server in your agent client (see [`mcp/README.md`](../mcp/README.md) for zero-config stdio setup).

## Installation

Use the stdlib-only installer `mcp/install_skills.py` to copy or symlink the 3 active RetainPDF Lite skills into your client's skills directory. Preview any action first with `--dry-run`.

The installer maintains a strict **RetainPDF-only allowlist** (`retainpdf-translate`, `retainpdf-quality-and-rerender`, `retainpdf-ops-and-glossary`) and retired list (`retainpdf-library-and-qa`). It **never** touches PaperQuay skills or other third-party skills, and `--prune-retired` only removes an unmodified official copy of `retainpdf-library-and-qa` (never symlinks or user-modified directories).

### Antigravity / Standard `~/.agents/skills`

```bash
python mcp/install_skills.py --target antigravity --mode copy
```

If you maintain a custom canonical skills folder (for example `~/.agent-skills-canonical` or `~/.gemini/antigravity/skills`), pass `--target path --dest`:

```bash
python mcp/install_skills.py --target path --dest "$HOME/.agent-skills-canonical" --mode copy
```

### Claude Code

```bash
python mcp/install_skills.py --target claude --mode copy
```

### Codex

```bash
python mcp/install_skills.py --target codex --mode copy
```

### Proma / Cursor (Custom Directory)

```bash
python mcp/install_skills.py --target path --dest "/path/to/your/skills-dir" --mode copy
```

> **Windows symlink note**: `--mode copy` is the default and works without elevated privileges. Use `--mode symlink` on macOS/Linux or Windows with Developer Mode enabled to keep installed skills live-linked to this repo. Pass `--force` to update an existing installation, and `--prune-retired` to safely remove an unmodified official copy of the retired `retainpdf-library-and-qa` skill.

## Verification

Validate the exact 3 active Lite skills, YAML frontmatter, internal reference links, and 100% bidirectional alignment between every `retainpdf_*` tool referenced in `skills/retainpdf-*/**/*.md` and the live RetainPDF Lite MCP tool registry:

```bash
python mcp/install_skills.py --verify
```
