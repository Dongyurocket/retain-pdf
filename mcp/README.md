# RetainPDF MCP bridge

`retainpdf_mcp.py` exposes the local RetainPDF desktop HTTP API over stdio MCP.
The server reads its connection and provider credentials from the ignored
`secrets/retainpdf-mcp.json` file.

The MCP targets the locally installed desktop application's Rust API:

- Rust API: `api_base = "auto"` (recommended) discovers the real port from the
  desktop's `runtime-ports.json` port file and verifies it with `/health`,
  falling back to the historical default http://127.0.0.1:41000; an explicit
  `api_base` in the config still wins.
- Desktop ports are dynamic since v4.3.8 (bind-probed with fallbacks), so do
  not hardcode 41000 in new consumers.
- Authentication: the desktop app's local `X-API-Key`

The desktop application must be running before using this MCP. The bridge uses
the same task, document-library, glossary, artifact, and reader endpoints as
the desktop UI, so both clients operate on the same local data.

- Provider credentials remain in `secrets/retainpdf-mcp.json`; they are used only when MCP creates a job or sends a reader AI request.
- Do not copy desktop credentials into source-controlled files, and never pass `safe:v1:` encrypted values from desktop `desktop-config.json` as API tokens (Rust API rejects them with HTTP 400 `encrypted_credential_rejected`). Local clients can discover server-injected credential readiness via `GET /api/v1/capabilities` (`desktop_credentials`) and use allowlisted `credential_ref` (`env:RETAIN_*`) when calling the HTTP API directly (see [ADR-0008](../doc/adr/0008-credential-redaction-and-allowlisted-credential-ref.md)).
- The MCP command used by Proma is configured in each workspace's `mcp.json`.
