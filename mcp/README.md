# RetainPDF Lite MCP Server

Focused stdio MCP server for the local **RetainPDF Lite** Rust HTTP API, available in two 100%-parity runtimes:

1. **Packaged Desktop Zero-Dependency Mode (`server.cjs`)**: Bundled inside the RetainPDF Lite desktop app at `<INSTALL_DIR>/resources/retainpdf-mcp/server.cjs` (built from `mcp/node/`). Runs directly via `ELECTRON_RUN_AS_NODE=1` using `RetainPDF Lite.exe` — **no Python or Node.js installation required**.
2. **Source / Python Mode (`mcp/retainpdf_mcp.py` + `mcp/retainpdf_mcp/`)**: Modular Python `FastMCP` server for repository developers and Python/Linux/Docker environments.

## Highlights

- **Zero-config desktop connection**: `--config` / `RETAINPDF_MCP_CONFIG` is optional. By default the server discovers `%APPDATA%\retain-pdf-lite-desktop\runtime-ports.json` first (falling back to Classic `retain-pdf-desktop` / `RetainPDF` for backward compatibility, verified with `/health`, fallback `http://127.0.0.1:41000`) and uses the local desktop `X-API-Key` (`retain-pdf-desktop` unless overridden by `RETAINPDF_API_KEY` or `--config`).
- **Zero-plaintext credentials (ADR-0008)**: Before creating OCR/translation jobs, the server queries cached `GET /api/v1/capabilities`. When `desktop_credentials` are ready, it automatically sends allowlisted `credential_ref` (`env:RETAIN_PADDLE_API_TOKEN`, `env:RETAIN_MINERU_API_TOKEN`, `env:RETAIN_TRANSLATION_API_KEY`) and inherits non-secret `capabilities.defaults`. Electron `safe:v1:` ciphertext is strictly rejected and secrets are redacted from logs/errors.
- **41 core Lite tools (+1 gated raw API escape hatch = 42 max)** across 7 domains (A–G), **4 MCP Resources**, and **3 MCP Prompts**, with standard MCP `ToolAnnotations` (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`). Knowledge-base search, collections, favorites, and AI Q&A tools were retired in RetainPDF Lite in favor of **PaperQuay**.
- **Permission profiles & confirmation gates**: `--permission-profile full|standard|readonly`, plus `confirm=true` dry-run guards on irreversible deletions.

---

## Option 1: Packaged Desktop Zero-Dependency Mode (`ELECTRON_RUN_AS_NODE=1`)

If you installed the RetainPDF Lite Windows desktop app, both the zero-dependency Node MCP bundle (`resources/retainpdf-mcp/server.cjs`) and the 3 external Agent Skills (`resources/skills/`) are already included in your install directory. You can also copy ready-made snippets directly from the desktop app's **Settings -> MCP 与 Skills** tab.

Replace `<INSTALL_DIR>` with your RetainPDF Lite installation path (e.g. `C:/Program Files/RetainPDF Lite` or `C:/Users/<you>/AppData/Local/Programs/RetainPDF Lite`).

### Antigravity / Cursor / Proma (`mcp.json`)

```json
{
  "mcpServers": {
    "retainpdf": {
      "command": "<INSTALL_DIR>/RetainPDF Lite.exe",
      "args": ["<INSTALL_DIR>/resources/retainpdf-mcp/server.cjs"],
      "env": {
        "ELECTRON_RUN_AS_NODE": "1"
      }
    }
  }
}
```

### Claude Code

```bash
claude mcp add retainpdf -e ELECTRON_RUN_AS_NODE=1 -- "<INSTALL_DIR>/RetainPDF Lite.exe" "<INSTALL_DIR>/resources/retainpdf-mcp/server.cjs"
```

### OpenAI Codex (`~/.codex/config.toml`)

```toml
[mcp_servers.retainpdf]
command = "<INSTALL_DIR>/RetainPDF Lite.exe"
args = ["<INSTALL_DIR>/resources/retainpdf-mcp/server.cjs"]

[mcp_servers.retainpdf.env]
ELECTRON_RUN_AS_NODE = "1"
```

### Building & Running the Node Bundle from Source

```bash
# Bundle single-file CJS (uses frontend/node_modules/esbuild)
node mcp/node/build.mjs

# Run with Node 20+
node mcp/node/dist/server.cjs
```

---

## Option 2: Python Mode (Source / Developer Setup)

Install dependencies (Python 3.10+):

```bash
pip install -r mcp/requirements.txt
```

Make sure the RetainPDF Lite desktop app (or local Rust API) is running, then test launching the server:

```bash
python mcp/retainpdf_mcp.py
```

### CLI Flags & Environment Variables

| CLI Flag | Environment Variable | Default | Description |
| :--- | :--- | :--- | :--- |
| `--config PATH` | `RETAINPDF_MCP_CONFIG` | *(optional)* | Optional JSON overrides (`api_base`, `api_key`, `download_dir`, provider tokens, etc.). |
| `--permission-profile` | `RETAINPDF_MCP_PROFILE` | `full` | `full` (41 tools), `standard` (40 tools, no deletions), `readonly` (28 tools, read-only). |
| `--allow-raw-api` | `RETAINPDF_MCP_ALLOW_RAW_API` | `false` | Enables the 42nd tool `retainpdf_api_request` (requires `full` profile; strictly `/api/v1/*`). |
| `--auto-launch-desktop` | `RETAINPDF_MCP_AUTO_LAUNCH_DESKTOP` | `false` | On Windows, attempts to launch installed `RetainPDF Lite.exe` (fallback `RetainPDF.exe`) if local API is unreachable. |
| — | `RETAINPDF_API_BASE` | `auto` | Explicit Rust API base URL; omit or set `auto` for `runtime-ports.json` discovery. |
| — | `RETAINPDF_API_KEY` | `retain-pdf-desktop` | Local `X-API-Key` header. |
| — | `RETAINPDF_MCP_DOWNLOAD_DIR` | `./output/mcp-downloads` | Default directory for downloaded PDFs/Markdown/previews. |

---

## Client Configuration Examples (Zero-Config)

Replace `<REPO>` with your local RetainPDF path (e.g. `C:/Users/you/retain-pdf`).

### Antigravity / Cursor / Proma (`mcp.json`)

```json
{
  "mcpServers": {
    "retainpdf": {
      "command": "python",
      "args": ["<REPO>/mcp/retainpdf_mcp.py"]
    }
  }
}
```

### Claude Code

```bash
claude mcp add retainpdf -- python <REPO>/mcp/retainpdf_mcp.py
```

### OpenAI Codex (`~/.codex/config.toml`)

```toml
[mcp_servers.retainpdf]
command = "python"
args = ["<REPO>/mcp/retainpdf_mcp.py"]
```

### Restricted Profile Example (`standard` or `readonly`)

```json
{
  "mcpServers": {
    "retainpdf": {
      "command": "python",
      "args": [
        "<REPO>/mcp/retainpdf_mcp.py",
        "--permission-profile",
        "standard"
      ]
    }
  }
}
```

---

## Permission Profiles

| Profile | Registered Tools | Capabilities |
| :--- | :---: | :--- |
| **`full`** *(default)* | 41 *(42 with `--allow-raw-api`)* | Full read/write/delete access across RetainPDF Lite. Irreversible deletes (`retainpdf_delete_glossary`, raw `DELETE`) require explicit `confirm=True` (otherwise returning a dry-run preview). |
| **`standard`** | 40 | Upload, translate, batch translate, OCR, stage retry/re-render, single-block replay, glossary create/update/import, runtime asset download, and all read/download tools. Disables `retainpdf_delete_glossary` and raw API. |
| **`readonly`** | 28 | Health, capabilities, job/diagnostic/item/event inspection, artifacts/Markdown/previews/regions, glossary read/export, source-document read/media download, and OCR read actions. Blocks all writes, cancels, and deletes. |

---

## Tool Overview (41 Core + 1 Optional)

- **Domain A — System & Runtime (6)**: `retainpdf_health`, `retainpdf_get_capabilities`, `retainpdf_list_ocr_providers`, `retainpdf_validate_provider`, `retainpdf_list_runtime_assets`, `retainpdf_download_runtime_assets`
- **Domain B — Jobs & Stage Control (12)**: `retainpdf_upload_pdf`, `retainpdf_translate_pdf`, `retainpdf_create_job`, `retainpdf_batch_translate_pdfs`, `retainpdf_list_jobs`, `retainpdf_get_job`, `retainpdf_wait_for_job`, `retainpdf_get_job_events`, `retainpdf_cancel_job`, `retainpdf_get_stage_actions`, `retainpdf_retry_stage`, `retainpdf_resume_or_rerun_job`
- **Domain C — Diagnostics & Item Replay (4)**: `retainpdf_get_job_diagnostics`, `retainpdf_list_translation_items`, `retainpdf_get_translation_item`, `retainpdf_replay_translation_item`
- **Domain D — Standalone OCR Pipeline (4)**: `retainpdf_create_ocr_job`, `retainpdf_list_ocr_jobs`, `retainpdf_get_ocr_job`, `retainpdf_manage_ocr_job`
- **Domain E — Artifacts, Previews & Reader Regions (6)**: `retainpdf_get_artifacts_manifest`, `retainpdf_download_artifact`, `retainpdf_read_markdown`, `retainpdf_download_markdown_image`, `retainpdf_render_page_preview`, `retainpdf_get_reader_regions`
- **Domain F — Glossaries (5)**: `retainpdf_list_glossaries`, `retainpdf_get_glossary`, `retainpdf_upsert_glossary`, `retainpdf_export_glossary`, `retainpdf_delete_glossary`
- **Domain G — Source Documents (4)**: `retainpdf_list_documents`, `retainpdf_get_document`, `retainpdf_translate_document`, `retainpdf_download_document_media`
- **Escape Hatch (+1, gated)**: `retainpdf_api_request`

### MCP Resources (4)

- `retainpdf://capabilities`
- `retainpdf://glossaries`
- `retainpdf://jobs/{job_id}/summary`
- `retainpdf://documents/{document_id}/overview`

### MCP Prompts (3)

- `translate-academic-pdf`
- `diagnose-and-repair-job`
- `rerender-layout-tuning`

---

## Testing

```bash
# Python MCP Lite suite
pytest mcp/test_retainpdf_mcp.py -v

# Zero-dependency Node MCP Lite suite (parity, glob semantics, stdio JSON-RPC, mock HTTP, Electron-as-Node)
node mcp/node/build.mjs
node --test mcp/node/test/node-mcp.test.mjs

# Active Lite Skills & live MCP registry alignment verification
python mcp/install_skills.py --verify
```
