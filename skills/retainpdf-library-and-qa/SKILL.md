---
name: retainpdf-library-and-qa
description: Search across translated PDFs via FTS5, read bilingual Markdown/bbox regions in bounded chunks, organize RetainPDF documents/tags/collections/favorites, and run grounded multi-turn AI Q&A with exact block citations. Use for 跨书全文检索, 查已译文献, 读取原文译文对照与坐标, 整理合集/标签/收藏摘录, and 文献多轮 AI 问答.
---

# RetainPDF Library, Reading & Grounded Q&A Playbook

Query, read, curate, and answer questions across the RetainPDF document library while keeping every claim anchored to exact source/translated blocks and protecting agent context from large-book overflow.

## Data Model & Citation Rule

- **`document_id`**: content SHA-256 of a PDF; stable across re-uploads and multiple translation runs.
- **`active_job_id`**: the document's current active translation job (default entry point for reading).
- **Mandatory citation anchor**: ground every factual statement or excerpt with `(document_id, job_id, page_idx, block_id)` where `page_idx` is **0-based** (e.g., `page_idx=3`, `block_id="p004-b0002"`).

## Workflows

### 1. Cross-Book Search & Document Discovery

1. **Full-text bilingual search**: call `retainpdf_search` with `query`, `limit` (default `20`, max `100`), and optional `document_id` to scope to one document. Queries >= 3 characters use FTS5; shorter queries automatically fall back to fuzzy matching. Returned `hits[]` contain `(document_id, job_id, page_idx, block_id)` plus highlighted `source_snippet` and `translated_snippet` (`[term]`).
2. **Filter or lookup documents**:
   - Call `retainpdf_list_documents` with `query`, `reading_status` (`unread` | `reading` | `done`), `tag`, `collection_id`, or direct reverse-lookup by any historical `job_id`.
   - Call `retainpdf_get_document` for full metadata (`title`, `active_job_id`, `tags`, `authors_json`, `year`, `doi`).
   - Call `retainpdf_list_library_books` when book-card projection (`query`, `status`, `provider`), single-book `job_id`, or exact `job_ids` whitelist lookup is needed.
3. **Fetch raw document media**: call `retainpdf_download_document_media` to save `source.pdf` (works even for untranslated source-only docs), `cover`, or `thumbnail`.
- **Completion criterion**: target `document_id`(s) and `active_job_id`(s) are resolved.

### 2. Context-Safe Chunked Reading & Bilingual Regions

Never dump an entire book into context at once:
- **Chunked Markdown**: call `retainpdf_read_markdown` with `offset_chars` and `max_chars` (default `50000`). Advance `offset_chars` sequentially when reading longer sections. Set `include_images_manifest=true` to list embedded figures.
- **Inspect embedded figures**: call `retainpdf_download_markdown_image` to download specific Markdown image paths for multimodal analysis.
- **Bilingual block alignment & bbox coordinates**: call `retainpdf_get_reader_regions` scoped with `page_start` and `page_end` (plus `limit`/`offset` and optional `include_metadata=true` for page dimensions). Coordinates are in PDF points with top-left origin and map each `item_id` across `source` and `translated` blocks.
- **Completion criterion**: requested passages are read within bounded chunks with exact `(document_id, job_id, page_idx, block_id)` anchors recorded.

### 3. Organize Documents, Collections & Favorites

- **Document metadata (`retainpdf_update_document`)**:
  - Update `title`, `reading_status` (`unread` | `reading` | `done`), or `tags`.
  - **Safe tag editing**: `tags` uses **full-replacement** semantics (`[]` clears all tags). Always call `retainpdf_get_document` first and pass the merged list when adding or removing a single tag.
- **Collections / folders (`retainpdf_manage_collections`)**:
  - Actions: `list`, `create`, `update`, `delete`, `add_documents` (idempotent), `remove_document`.
  - Deleting a collection removes only the folder, leaving documents intact; requires explicit `confirm=true`.
- **Favorites & excerpts (`retainpdf_manage_favorites`)**:
  - Actions: `list` (optional `document_id`), `create`, `update` (`favorite_id`, `note`; empty string `""` clears note), `delete` (`favorite_id`, requires `confirm=true`), `upload_asset` (`asset_file_path`, PNG/JPEG/WebP <= 20 MB, deduplicated by SHA-256), and `download_asset` (`asset_id`, optional `output_path`).
  - When creating a favorite, supply `document_id` or `job_id`, `page_idx` (0-based), `block_id` (empty string allowed if unmatched), `quote_text`, `kind` (`sentence` | `data` | `figure`), and `translated_quote_text` (plus optional `asset_id` / `asset_file_path` and `rect_json`) so the excerpt snapshot remains intact even if anchors change.
  - Note: saved favorites protect their anchored job from accidental deletion (HTTP 409).

### 4. Grounded Multi-Turn AI Q&A

1. **Manage sessions (`retainpdf_manage_conversations`)**: list existing sessions, create a named session (`title`, optional `document_id`), inspect message history (`get`), rename (`update`), or delete (`delete`, requires `confirm=true`).
2. **Ask grounded questions (`retainpdf_reader_chat`)**:
   - Pass `message` plus `document_id` or `job_id` (and optional 1-based `page`) to scope to one document, or omit both for whole-library agentic search.
   - Pass `conversation_id` on follow-up turns; the server automatically loads history and persists both user and assistant messages (do not manually append Q&A turns with `append_message`).
   - On long threads, pass `force_compress=true` alongside a non-empty `message` to summarize older turns before answering.
   - Leave `llm_api_key` unset to reuse server/desktop credentials automatically; pass `llm_model`/`llm_base_url`/`llm_url` only when explicitly overriding.
3. **Surface citations**: present returned `citations[]` (`[ref]` -> `document_id`, `job_id`, `page_idx`, `block_id`, `snippet`) verbatim in the final response.
- **Completion criterion**: answer is grounded in returned citations or inspected blocks, and `conversation_id` is returned for continuation.

## Guardrails

- Always read existing `tags` via `retainpdf_get_document` before calling `retainpdf_update_document` to avoid wiping existing tags.
- Always bound `retainpdf_read_markdown` (`offset_chars`/`max_chars`) and `retainpdf_get_reader_regions` (`page_start`/`page_end`) on multi-page documents.
- Require explicit user confirmation and `confirm=true` before any `delete` action on collections, favorites, or conversations.
- Never pass `safe:v1:` desktop ciphertext as `llm_api_key`.
