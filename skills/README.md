# RetainPDF External Agent Skills

This directory contains the **external Agent Skills** suite for driving a local RetainPDF instance (Desktop app or self-hosted Docker) over the RetainPDF MCP Server.

> **Scope distinction**:
> - `skills/retainpdf-*` (this directory) — portable Agent Skills for external clients (**Antigravity**, **Claude Code**, **Codex**, **Proma**, **Cursor**).
> - `.claude/skills/` — internal repository helpers for RetainPDF's own frontend UI/animation development. Do not install those as user-facing translation skills.
> - `doc/core/ai-runtime/SKILLS.md` — internal design notes for the embedded `retainpdf-ai` service.

## Included Skills

| Skill | Purpose | Key MCP Tools |
| :--- | :--- | :--- |
| [`retainpdf-translate`](retainpdf-translate/SKILL.md) | End-to-end PDF/book/batch translation with capability checks, glossaries, segmented polling, and artifact delivery (`pdf`, `side-by-side`, `markdown`). Includes [`references/parameters.md`](retainpdf-translate/references/parameters.md) and [`references/integrations.md`](retainpdf-translate/references/integrations.md). | `retainpdf_get_capabilities`, `retainpdf_translate_pdf`, `retainpdf_translate_document`, `retainpdf_batch_translate_pdfs`, `retainpdf_wait_for_job`, `retainpdf_download_artifact` |
| [`retainpdf-quality-and-rerender`](retainpdf-quality-and-rerender/SKILL.md) | Diagnose failures/untranslated blocks, replay individual items, re-translate with `bypass_cache=true`, run zero-cost in-place re-renders, and visually verify pages via JPEG previews. | `retainpdf_get_job_diagnostics`, `retainpdf_list_translation_items`, `retainpdf_replay_translation_item`, `retainpdf_retry_stage`, `retainpdf_render_page_preview` |
| [`retainpdf-library-and-qa`](retainpdf-library-and-qa/SKILL.md) | Cross-book FTS5 search, chunked Markdown/bbox reading, collections/tags/favorites management, and grounded multi-turn AI Q&A with `(document_id, job_id, page_idx, block_id)` citations. | `retainpdf_search`, `retainpdf_read_markdown`, `retainpdf_get_reader_regions`, `retainpdf_manage_collections`, `retainpdf_manage_favorites`, `retainpdf_reader_chat` |
| [`retainpdf-ops-and-glossary`](retainpdf-ops-and-glossary/SKILL.md) | Glossary CSV/XLSX engineering, OCR-only `document.v1.json` extraction, provider token/balance checks, on-demand runtime asset downloads (`rpr_fit`, `scan_ocr`), and confirmation-gated deletion. | `retainpdf_upsert_glossary`, `retainpdf_create_ocr_job`, `retainpdf_validate_provider`, `retainpdf_download_runtime_assets`, `retainpdf_delete_document_or_books` |

## Prerequisites

1. Run the local RetainPDF Desktop app (or self-hosted Rust API server).
2. Register the RetainPDF MCP Server in your agent client (see [`mcp/README.md`](../mcp/README.md) for zero-config stdio setup).

## Installation

Use the stdlib-only installer `mcp/install_skills.py` to copy or symlink `skills/retainpdf-*` into your client's skills directory. Preview any action first with `--dry-run`.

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

> **Windows symlink note**: `--mode copy` is the default and works without elevated privileges. Use `--mode symlink` on macOS/Linux or Windows with Developer Mode enabled to keep installed skills live-linked to this repo. Pass `--force` to update an existing installation.

## Verification

Validate YAML frontmatter, internal reference links, and cross-check every `retainpdf_*` tool referenced in `skills/retainpdf-*/**/*.md` against the RetainPDF MCP server registry:

```bash
python mcp/install_skills.py --verify
```
