# RetainPDF Node MCP Server (Zero-Dependency Single-File Bundle)

Modular Node.js 20+ implementation of the RetainPDF MCP Server v2 with **zero external runtime dependencies**. Bundles cleanly into a single self-contained CommonJS file (`dist/server.cjs`) for packaging inside the RetainPDF Windows desktop installer (`resources/retainpdf-mcp/server.cjs`), runnable via `ELECTRON_RUN_AS_NODE=1` without requiring Python or Node.js on the user's machine.

## Parity with Python MCP v2 (`mcp/retainpdf_mcp/`)

- **49 core tools + 1 gated escape hatch (`retainpdf_api_request`) = 50 max** across domains A–H
- **Permission profiles**: `full` (49), `full --allow-raw-api` (50), `standard` (47), `readonly` (34) + runtime per-action guards
- **4 MCP Resources** (`retainpdf://capabilities`, `retainpdf://glossaries`, `retainpdf://jobs/{job_id}/summary`, `retainpdf://documents/{document_id}/overview`)
- **3 MCP Prompts** (`translate-academic-pdf`, `diagnose-and-repair-job`, `rerender-layout-tuning`)
- **ADR-0008 compliance**: zero-config `runtime-ports.json` discovery & reconnect, `capabilities` `credential_ref` auto-fill, `safe:v1:` ciphertext rejection, secret redaction, `confirm=false` dry-run guards

## Build & Test

```bash
# Bundle dist/server.cjs (uses frontend/node_modules/esbuild)
node mcp/node/build.mjs

# Run full parity, stdio JSON-RPC, and mock HTTP test suite
node --test mcp/node/test/node-mcp.test.mjs
```

## Running

With Node.js 20+:

```bash
node mcp/node/dist/server.cjs
```

With packaged RetainPDF Desktop (`ELECTRON_RUN_AS_NODE=1`):

```json
{
  "mcpServers": {
    "retainpdf": {
      "command": "C:/Program Files/RetainPDF/RetainPDF.exe",
      "args": ["C:/Program Files/RetainPDF/resources/retainpdf-mcp/server.cjs"],
      "env": {
        "ELECTRON_RUN_AS_NODE": "1"
      }
    }
  }
}
```
