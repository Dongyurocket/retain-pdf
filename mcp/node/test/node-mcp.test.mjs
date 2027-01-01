import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import readline from "node:readline";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { buildMcpBundle } from "../build.mjs";
import { RetainPdfApiError, RetainPdfClient } from "../src/client.mjs";
import {
  ALLOWLISTED_OCR_CREDENTIAL_REFS,
  ALLOWLISTED_TRANSLATION_CREDENTIAL_REF,
  DEFAULT_API_BASE,
  DEFAULT_DESKTOP_API_KEY,
  candidateApiBases,
  createSettings,
  discoverApiBase,
  isLoopbackApiBase,
  loadSettings,
  redactSecrets,
  rejectSafeStorageValue,
  runtimePortsFiles,
  tryLaunchDesktopApp,
} from "../src/config.mjs";
import { listMatchingFiles } from "../src/helpers.mjs";
import { PermissionDeniedError } from "../src/permissions.mjs";
import { createServer } from "../src/server.mjs";

const RETIRED_KB_QA_TOOLS = new Set([
  "retainpdf_update_document",
  "retainpdf_delete_document_or_books",
  "retainpdf_list_library_books",
  "retainpdf_manage_collections",
  "retainpdf_search",
  "retainpdf_manage_favorites",
  "retainpdf_reader_chat",
  "retainpdf_manage_conversations",
]);

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const mcpNodeRoot = path.resolve(__dirname, "..");
const repoRoot = path.resolve(mcpNodeRoot, "..", "..");
const bundledServerPath = path.join(mcpNodeRoot, "dist", "server.cjs");
const electronExePath = path.join(repoRoot, "desktop", "node_modules", "electron", "dist", "electron.exe");

async function startMockServer(handler) {
  const server = http.createServer(async (req, res) => {
    const chunks = [];
    for await (const chunk of req) {
      chunks.push(chunk);
    }
    const rawBody = Buffer.concat(chunks);
    const url = new URL(req.url || "/", "http://127.0.0.1");
    await handler({ req, res, url, rawBody });
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address();
  return {
    server,
    port,
    baseUrl: `http://127.0.0.1:${port}`,
    close: () => new Promise((resolve) => server.close(resolve)),
  };
}

function sendJson(res, statusCode, payload) {
  res.writeHead(statusCode, { "Content-Type": "application/json; charset=utf-8" });
  res.end(JSON.stringify(payload));
}

function spawnMcpClient(command, args, { env = {} } = {}) {
  const child = spawn(command, args, {
    cwd: repoRoot,
    env: { ...process.env, ...env },
    stdio: ["pipe", "pipe", "pipe"],
    windowsHide: true,
  });

  const pending = new Map();
  const notifications = [];
  const stderrLines = [];

  const rl = readline.createInterface({ input: child.stdout, crlfDelay: Infinity });
  rl.on("line", (line) => {
    const trimmed = line.trim();
    if (!trimmed) {
      return;
    }
    const msg = JSON.parse(trimmed);
    if (msg.id !== undefined && msg.id !== null && pending.has(msg.id)) {
      const { resolve } = pending.get(msg.id);
      pending.delete(msg.id);
      resolve(msg);
    } else {
      notifications.push(msg);
    }
  });

  child.stderr.on("data", (chunk) => {
    stderrLines.push(chunk.toString("utf8"));
  });

  let nextId = 1;
  const request = (method, params = {}) =>
    new Promise((resolve, reject) => {
      const id = nextId++;
      const timer = setTimeout(() => {
        pending.delete(id);
        reject(new Error(`Timeout waiting for response to ${method} (id=${id}). stderr=${stderrLines.join("")}`));
      }, 15_000);
      pending.set(id, {
        resolve: (msg) => {
          clearTimeout(timer);
          resolve(msg);
        },
      });
      child.stdin.write(`${JSON.stringify({ jsonrpc: "2.0", id, method, params })}\n`);
    });

  const notify = (method, params = {}) => {
    child.stdin.write(`${JSON.stringify({ jsonrpc: "2.0", method, params })}\n`);
  };

  const close = async () => {
    rl.close();
    child.stdin.end();
    await new Promise((resolve) => {
      const timer = setTimeout(() => {
        child.kill();
        resolve();
      }, 5000);
      child.once("exit", () => {
        clearTimeout(timer);
        resolve();
      });
    });
  };

  return { child, request, notify, notifications, stderrLines, close };
}

test("0. Build single-file server.cjs (< 500 KB, zero runtime dependencies)", async () => {
  const { outfile, bytes } = await buildMcpBundle({ outfile: bundledServerPath });
  assert.equal(outfile, bundledServerPath);
  assert.ok(fs.existsSync(bundledServerPath));
  assert.ok(bytes > 10_000, `Expected non-trivial bundle, got ${bytes} bytes`);
  assert.ok(bytes < 500 * 1024, `Expected server.cjs < 500 KB, got ${bytes} bytes`);
});

test("1. Exact 42/42 Lite tool names, parameter schemas, annotations, resources & prompts parity with Python MCP", () => {
  const pyProbe = spawnSync(
    "python",
    [
      "-c",
      `
import asyncio, json, sys
sys.path.insert(0, "mcp")
from retainpdf_mcp.config import Settings
from retainpdf_mcp.server import create_server

async def dump():
    out = {}
    for key, profile, raw in [
        ("full", "full", False),
        ("full_raw", "full", True),
        ("standard", "standard", True),
        ("readonly", "readonly", True),
    ]:
        s, _, _ = create_server(Settings(api_base="http://127.0.0.1:41000", api_key="k", permission_profile=profile, allow_raw_api=raw))
        tools = await s.list_tools()
        out[key] = [
            {
                "name": t.name,
                "props": sorted((getattr(t, "inputSchema", None) or getattr(t, "input_schema", {})).get("properties", {}).keys()),
                "required": sorted((getattr(t, "inputSchema", None) or getattr(t, "input_schema", {})).get("required", []) or []),
                "annotations": t.annotations.model_dump(by_alias=True, exclude_none=True) if t.annotations else {},
            }
            for t in tools
        ]
        if key == "full_raw":
            out["resources"] = sorted(str(r.uri) for r in await s.list_resources())
            out["resource_templates"] = sorted(
                str(getattr(t, "uri_template", None) or getattr(t, "uriTemplate", ""))
                for t in await s.list_resource_templates()
            )
            out["prompts"] = sorted(
                (p.name, sorted((a.name, bool(a.required)) for a in (p.arguments or [])))
                for p in await s.list_prompts()
            )
    print(json.dumps(out))

asyncio.run(dump())
`,
    ],
    { cwd: repoRoot, encoding: "utf8" },
  );
  assert.equal(pyProbe.status, 0, `Python parity probe failed: ${pyProbe.stderr}`);
  const pyData = JSON.parse(pyProbe.stdout);

  for (const [key, profile, allowRawApi, expectedCount] of [
    ["full", "full", false, 41],
    ["full_raw", "full", true, 42],
    ["standard", "standard", true, 40],
    ["readonly", "readonly", true, 28],
  ]) {
    const { server } = createServer(
      createSettings({ apiBase: "http://127.0.0.1:41000", apiKey: "k", permissionProfile: profile, allowRawApi }),
    );
    const nodeTools = server.listTools();
    assert.equal(nodeTools.length, expectedCount, `Node tool count mismatch for ${key}`);
    assert.equal(pyData[key].length, expectedCount, `Python tool count mismatch for ${key}`);

    const pyByName = new Map(pyData[key].map((t) => [t.name, t]));
    const nodeByName = new Map(nodeTools.map((t) => [t.name, t]));
    assert.deepEqual([...nodeByName.keys()].sort(), [...pyByName.keys()].sort(), `Tool name set mismatch for ${key}`);
    for (const retired of RETIRED_KB_QA_TOOLS) {
      assert.equal(nodeByName.has(retired), false, `Retired tool ${retired} must not exist in Node (${key})`);
      assert.equal(pyByName.has(retired), false, `Retired tool ${retired} must not exist in Python (${key})`);
    }

    if (key === "full_raw") {
      for (const [name, pyTool] of pyByName.entries()) {
        const nodeTool = nodeByName.get(name);
        const nodeProps = Object.keys(nodeTool.inputSchema?.properties || {}).sort();
        const nodeReq = [...(nodeTool.inputSchema?.required || [])].sort();
        assert.deepEqual(nodeProps, pyTool.props, `Property schema mismatch for ${name}`);
        assert.deepEqual(nodeReq, pyTool.required, `Required params mismatch for ${name}`);
        assert.deepEqual(nodeTool.annotations, pyTool.annotations, `Annotations mismatch for ${name}`);
      }

      assert.deepEqual(
        server.listResources().map((r) => r.uri).sort(),
        pyData.resources,
      );
      assert.deepEqual(
        server.listResourceTemplates().map((t) => t.uriTemplate).sort(),
        pyData.resource_templates,
      );
      assert.deepEqual(
        server
          .listPrompts()
          .map((p) => [p.name, p.arguments.map((a) => [a.name, Boolean(a.required)]).sort()])
          .sort(),
        pyData.prompts,
      );
    }
  }
});

test("2. Real stdio JSON-RPC 2.0 handshake on bundled server.cjs across all 4 profiles, resources, prompts, and clean errors", async () => {
  // Negotiate all 3 protocol versions + check 4 Lite modes
  const cases = [
    { name: "full", args: [], env: { RETAINPDF_API_BASE: "http://127.0.0.1:1" }, proto: "2024-11-05", count: 41 },
    { name: "full+raw", args: ["--allow-raw-api"], env: { RETAINPDF_API_BASE: "http://127.0.0.1:1" }, proto: "2025-03-26", count: 42 },
    { name: "standard", args: ["--permission-profile", "standard", "--allow-raw-api"], env: { RETAINPDF_API_BASE: "http://127.0.0.1:1" }, proto: "2025-06-18", count: 40 },
    { name: "readonly", args: ["--permission-profile", "readonly", "--allow-raw-api"], env: { RETAINPDF_API_BASE: "http://127.0.0.1:1" }, proto: "2025-06-18", count: 28 },
  ];

  for (const tc of cases) {
    const client = spawnMcpClient(process.execPath, [bundledServerPath, ...tc.args], { env: tc.env });
    try {
      const initRes = await client.request("initialize", {
        protocolVersion: tc.proto,
        capabilities: {},
        clientInfo: { name: "test-client", version: "1.0.0" },
      });
      assert.equal(initRes.result.protocolVersion, tc.proto);
      assert.equal(initRes.result.serverInfo.name, "retain-pdf");

      client.notify("notifications/initialized", {});
      const pingRes = await client.request("ping", {});
      assert.deepEqual(pingRes.result, {});

      const toolsRes = await client.request("tools/list", {});
      assert.equal(toolsRes.result.tools.length, tc.count, `Profile ${tc.name} tool count mismatch`);

      if (tc.name === "full") {
        const resList = await client.request("resources/list", {});
        assert.equal(resList.result.resources.length, 2);

        const tmplList = await client.request("resources/templates/list", {});
        assert.equal(tmplList.result.resourceTemplates.length, 2);

        const promptsList = await client.request("prompts/list", {});
        assert.equal(promptsList.result.prompts.length, 3);

        const p1 = await client.request("prompts/get", {
          name: "translate-academic-pdf",
          arguments: { file_path: "paper.pdf" },
        });
        assert.ok(p1.result.messages[0].content.text.includes("paper.pdf"));

        const p2 = await client.request("prompts/get", {
          name: "diagnose-and-repair-job",
          arguments: { job_id: "job-7" },
        });
        assert.ok(p2.result.messages[0].content.text.includes("job-7"));
        assert.ok(p2.result.messages[0].content.text.includes("diagnostic-only"));
        assert.ok(p2.result.messages[0].content.text.includes("retainpdf_download_artifact"));

        const p3 = await client.request("prompts/get", {
          name: "rerender-layout-tuning",
          arguments: { job_id: "job-7", sample_pages: "2,5" },
        });
        assert.ok(p3.result.messages[0].content.text.includes("create_new_job=false"));
        assert.ok(p3.result.messages[0].content.text.includes("retainpdf_download_artifact"));

        // Calling tool against unreachable port returns isError: true with actionable text and NO stack trace!
        const errCall = await client.request("tools/call", {
          name: "retainpdf_health",
          arguments: {},
        });
        assert.equal(errCall.result.isError, true);
        const errText = errCall.result.content[0].text;
        assert.ok(errText.includes("[desktop_unreachable]"), `Expected desktop_unreachable in: ${errText}`);
        assert.ok(!errText.includes("\n    at "), `Must NEVER dump raw stack traces: ${errText}`);
      }

      if (tc.name === "readonly") {
        // Mixed tool write action denied cleanly without stack trace
        const permCall = await client.request("tools/call", {
          name: "retainpdf_manage_ocr_job",
          arguments: { job_id: "ocr-1", action: "cancel" },
        });
        assert.equal(permCall.result.isError, true);
        const text = permCall.result.content[0].text;
        assert.ok(text.includes("permission_denied"));
        assert.ok(!text.includes("\n    at "));
      }
    } finally {
      await client.close();
    }
  }
});

test("3. Zero-config discovery prefers RetainPDF Lite runtime-ports.json with Classic fallback and reconnect", async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "retainpdf-mcp-disc-"));
  const appDataDir = path.join(tmpDir, "AppData");
  const liteDir = path.join(appDataDir, "retain-pdf-lite-desktop");
  const classicDir = path.join(appDataDir, "retain-pdf-desktop");
  fs.mkdirSync(liteDir, { recursive: true });
  fs.mkdirSync(classicDir, { recursive: true });
  const litePortsFile = path.join(liteDir, "runtime-ports.json");
  const classicPortsFile = path.join(classicDir, "runtime-ports.json");

  // Verify candidate ordering prefers retain-pdf-lite-desktop first on win32
  const winCandidates = runtimePortsFiles({ APPDATA: appDataDir }, "win32");
  assert.deepEqual(
    winCandidates.map((p) => path.basename(path.dirname(p))),
    ["retain-pdf-lite-desktop", "RetainPDF Lite", "retain-pdf-desktop", "RetainPDF"],
  );

  const srv1HealthAuthHeaders = [];
  const srv1 = await startMockServer(({ req, res, url }) => {
    if (url.pathname === "/health") {
      srv1HealthAuthHeaders.push(req.headers["x-api-key"] || "");
      return sendJson(res, 200, { code: 0, data: { status: "up", edition: "lite", server: "srv1-lite" } });
    }
    return sendJson(res, 404, { code: 40400, message: "not found" });
  });

  const srv2 = await startMockServer(({ res, url }) => {
    if (url.pathname === "/health") {
      return sendJson(res, 200, { code: 0, data: { status: "up", edition: "classic", server: "srv2-classic" } });
    }
    return sendJson(res, 404, { code: 40400, message: "not found" });
  });

  try {
    fs.writeFileSync(
      litePortsFile,
      JSON.stringify({ version: 1, api_port: srv1.port, api_base: srv1.baseUrl }),
      "utf8",
    );
    fs.writeFileSync(
      classicPortsFile,
      JSON.stringify({ version: 1, api_port: srv2.port, api_base: srv2.baseUrl, ai_port: 41998 }),
      "utf8",
    );

    const dualEnv = process.platform === "win32"
      ? { APPDATA: appDataDir }
      : { RETAINPDF_RUNTIME_PORTS_FILE: litePortsFile };

    const settings = await loadSettings([], { discoverNow: true, env: dualEnv });
    assert.equal(settings.apiBase, srv1.baseUrl);
    // Keyless discovery probe must NOT send X-API-Key to /health before verifying identity.
    assert.deepEqual(srv1HealthAuthHeaders, [""]);
    assert.equal(settings.apiKey, DEFAULT_DESKTOP_API_KEY);
    assert.equal(settings.apiBaseAuto, true);
    assert.equal(settings.permissionProfile, "full");
    assert.equal(settings.allowRawApi, false);

    const client = new RetainPdfClient(settings, { env: dualEnv });
    const { registry } = createServer(settings, { client });

    const h1 = await registry.retainpdf_health({ include_ai_probe: true });
    assert.equal(h1.server, "srv1-lite");
    assert.equal(h1.active_api_base, srv1.baseUrl);
    assert.equal(h1.status, "up");
    assert.equal(h1.ai_service.status, "retired");
    assert.equal(h1.ai_service.retired, true);
    assert.equal(h1.ai_service.translation_affected, false);

    // Shut down Lite srv1 -> auto-rediscovery falls back to Classic srv2!
    await srv1.close();
    if (process.platform !== "win32") {
      fs.writeFileSync(
        litePortsFile,
        JSON.stringify({ version: 1, api_port: srv2.port, api_base: srv2.baseUrl }),
        "utf8",
      );
    }

    const h2 = await registry.retainpdf_health();
    assert.equal(h2.server, "srv2-classic");
    assert.equal(h2.active_api_base, srv2.baseUrl);
  } finally {
    await srv1.close().catch(() => {});
    await srv2.close().catch(() => {});
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("4. ADR-0008: safe:v1: rejection, secret redaction, credential_ref auto-fill, defaults inheritance & no cross-leak", async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "retainpdf-mcp-adr8-"));
  try {
    assert.throws(() => rejectSafeStorageValue("safe:v1:abc123==", "paddle_token"), /encrypted_credential_rejected/);
    assert.throws(
      () => rejectSafeStorageValue({ nested: [{ k: "safe:v1:deadbeef" }] }, "body"),
      /encrypted_credential_rejected/,
    );

    const badCfg = path.join(tmpDir, "bad.json");
    fs.writeFileSync(badCfg, JSON.stringify({ paddle_token: "safe:v1:xyz" }), "utf8");
    await assert.rejects(
      () => loadSettings(["--config", badCfg], { discoverNow: false, env: {} }),
      /encrypted_credential_rejected/,
    );

    const redacted = redactSecrets(
      {
        api_key: "sk-1234567890abcdef",
        credential_ref: "env:RETAIN_TRANSLATION_API_KEY",
        has_paddle_token: true,
        note: "Authorization: Bearer my-secret-token-xyz and sk-abcdefghijklmnop and custom-secret-val",
      },
      ["custom-secret-val"],
    );
    assert.equal(redacted.api_key, "[REDACTED]");
    assert.equal(redacted.credential_ref, "env:RETAIN_TRANSLATION_API_KEY");
    assert.equal(redacted.has_paddle_token, true);
    assert.ok(!redacted.note.includes("sk-abcdefghijklmnop"));
    assert.ok(!redacted.note.includes("my-secret-token-xyz"));
    assert.ok(!redacted.note.includes("custom-secret-val"));

    // Capabilities credential_ref auto-fill & defaults inheritance
    const zeroClient = new RetainPdfClient(
      createSettings({
        apiBase: DEFAULT_API_BASE,
        paddleToken: "",
        mineruToken: "",
        deepseekApiKey: "",
        deepseekModel: "",
        deepseekBaseUrl: "",
      }),
    );
    const caps = {
      supports_desktop_credential_ref: true,
      desktop_credentials: {
        has_paddle_token: true,
        has_mineru_token: true,
        has_translation_api_key: true,
        ocr_env_refs: { ...ALLOWLISTED_OCR_CREDENTIAL_REFS },
        translation_env_ref: ALLOWLISTED_TRANSLATION_CREDENTIAL_REF,
      },
      defaults: {
        ocr_provider: "paddle",
        translation_model: "deepseek-chat",
        translation_base_url: "https://api.deepseek.com/v1",
        render_engine: "rpr_fit",
      },
    };
    const payload = zeroClient.buildJobPayload({
      upload_id: "up-1",
      provider: "",
      capabilities: caps,
      translation_engine: "agent",
      glossary_entries: [{ source: "band gap", target: "带隙", level: "canonical" }],
      rule_profile_name: "physics",
      custom_rules_text: "Keep SI units.",
      skip_title_translation: true,
      reasoning_effort: "medium",
      temperature: 0.2,
      top_p: 0.9,
      max_retries: 3,
      start_page: 1,
      end_page: 10,
      ocr_options: { no_cache: true, paddle_api_url: "", restructure_pages: false },
      translation_options: { tables: true, allow_partial_export: true },
      render_options: { source_cleanup_strategy: "typst_fill", body_font_size_factor: 0.92 },
    });

    assert.equal(payload.ocr.provider, "paddle");
    assert.equal(payload.ocr.credential_ref, "env:RETAIN_PADDLE_API_TOKEN");
    assert.ok(!("paddle_token" in payload.ocr));
    assert.ok(!("paddle_api_url" in payload.ocr));
    assert.equal(payload.ocr.no_cache, true);
    assert.equal(payload.ocr.options.restructure_pages, false);

    assert.equal(payload.translation.credential_ref, "env:RETAIN_TRANSLATION_API_KEY");
    assert.ok(!("api_key" in payload.translation));
    assert.equal(payload.translation.model, "deepseek-chat");
    assert.equal(payload.translation.base_url, "https://api.deepseek.com/v1");
    assert.equal(payload.translation.workers, 0);
    assert.equal(payload.translation.options.engine, "agent");
    assert.equal(payload.translation.options.tables, true);

    assert.equal(payload.render.engine, "rpr_fit");
    assert.ok(!("compile_workers" in payload.render));
    assert.equal(payload.render.source_cleanup_strategy, "typst_fill");

    // MinerU does not fallback to paddle token
    const paddleOnlyClient = new RetainPdfClient(
      createSettings({ paddleToken: "paddle-only", mineruToken: "" }),
    );
    const mineruPayload = paddleOnlyClient.buildJobPayload({
      upload_id: "u1",
      provider: "mineru",
      paddle_token: "explicit-paddle",
    });
    assert.equal(mineruPayload.ocr.mineru_token, "");
    assert.ok(!("paddle_token" in mineruPayload.ocr));

    // Unknown render_options field rejected
    assert.throws(
      () => zeroClient.buildJobPayload({ upload_id: "u1", render_options: { bogus_field: 1 } }),
      RetainPdfApiError,
    );
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("5. Full end-to-end mock HTTP tests: upload, jobs, streaming download + sha256, confirm guards, client-side query, source documents, raw API & resources", async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "retainpdf-mcp-e2e-"));
  const pdfFile = path.join(tmpDir, "sample.pdf");
  fs.writeFileSync(pdfFile, Buffer.from("%PDF-1.4\n%%EOF\n"));
  const csvFile = path.join(tmpDir, "terms.csv");
  fs.writeFileSync(csvFile, "source,target\nattention,注意力\n", "utf8");

  let pollCount = 0;
  const deleteCalls = [];
  const sbsBytes = Buffer.from("%PDF-1.4-side-by-side-content-1234567890");
  const previewBytes = Buffer.from([0xff, 0xd8, 0xff, 0xe0, 0x00, 0x10]);

  const mock = await startMockServer(({ req, res, url, rawBody }) => {
    const p = url.pathname;
    const m = req.method;

    if (p === "/api/v1/capabilities") {
      return sendJson(res, 200, {
        code: 0,
        data: {
          supports_desktop_credential_ref: true,
          desktop_credentials: {
            has_paddle_token: true,
            has_translation_api_key: true,
            ocr_env_refs: { paddle: "env:RETAIN_PADDLE_API_TOKEN" },
            translation_env_ref: "env:RETAIN_TRANSLATION_API_KEY",
          },
        },
      });
    }
    if (p === "/api/v1/uploads" && m === "POST") {
      assert.ok(String(req.headers["content-type"] || "").includes("multipart/form-data"));
      assert.ok(rawBody.toString("latin1").includes("%PDF-1.4"));
      return sendJson(res, 200, { code: 0, data: { upload_id: "up-1", page_count: 3, bytes: rawBody.length } });
    }
    if (p === "/api/v1/jobs" && m === "POST") {
      assert.equal(req.headers["idempotency-key"], "idem-1");
      const body = JSON.parse(rawBody.toString("utf8"));
      assert.equal(body.ocr.credential_ref, "env:RETAIN_PADDLE_API_TOKEN");
      assert.equal(body.translation.credential_ref, "env:RETAIN_TRANSLATION_API_KEY");
      return sendJson(res, 200, { code: 0, data: { job_id: "j-1", status: "queued" } });
    }
    if (p === "/api/v1/jobs/j-1" && m === "GET") {
      pollCount += 1;
      const status = pollCount === 1 ? "running" : "succeeded";
      return sendJson(res, 200, {
        code: 0,
        data: {
          job_id: "j-1",
          workflow: "book",
          status,
          stage_snapshot: {
            display_stage: status === "running" ? "translating" : "completed",
            progress: { percent: status === "running" ? 45 : 100 },
          },
          log_tail: Array(50).fill("verbose line"),
        },
      });
    }
    if (p === "/api/v1/jobs/j-1/retry-stage" && m === "POST") {
      const body = JSON.parse(rawBody.toString("utf8"));
      assert.equal(body.stage, "translation");
      assert.equal(body.bypass_cache, true);
      return sendJson(res, 200, { code: 0, data: { job_id: "j-2", status: "queued" } });
    }
    if (p === "/api/v1/jobs/j-1/pdf/side-by-side" && m === "GET") {
      res.writeHead(200, { "Content-Type": "application/pdf" });
      return res.end(sbsBytes);
    }
    if (p === "/api/v1/jobs/j-1/preview/pages/2" && m === "GET") {
      assert.equal(url.searchParams.get("kind"), "source");
      assert.equal(url.searchParams.get("dpi"), "150");
      res.writeHead(200, { "Content-Type": "image/jpeg" });
      return res.end(previewBytes);
    }
    if (p === "/api/v1/jobs/j-1/markdown/document" && m === "GET") {
      return sendJson(res, 200, {
        code: 0,
        data: { job_id: "j-1", content: "0123456789ABCDEF", images: [{ path: "fig1.png" }] },
      });
    }
    if (p === "/api/v1/ocr/jobs" && m === "POST") {
      assert.ok(String(req.headers["content-type"] || "").includes("multipart/form-data"));
      return sendJson(res, 200, { code: 0, data: { job_id: "ocr-1", workflow: "ocr" } });
    }
    if (p === "/api/v1/glossaries/parse-csv" && m === "POST") {
      return sendJson(res, 200, { code: 0, data: { entries: [{ source: "attention", target: "注意力" }] } });
    }
    if (p === "/api/v1/glossaries" && m === "POST") {
      return sendJson(res, 200, { code: 0, data: { glossary_id: "g1", name: "ML" } });
    }
    if (p === "/api/v1/glossaries" && m === "GET") {
      return sendJson(res, 200, { code: 0, data: { items: [{ glossary_id: "g1" }] } });
    }
    if (p === "/api/v1/glossaries/g1" && m === "GET") {
      return sendJson(res, 200, { code: 0, data: { glossary_id: "g1", name: "ML", entry_count: 1 } });
    }
    if (p === "/api/v1/glossaries/g1" && m === "DELETE") {
      deleteCalls.push("g1");
      return sendJson(res, 200, { code: 0, data: { deleted: true } });
    }
    if (p === "/api/v1/documents" && m === "GET") {
      assert.equal(url.searchParams.has("q"), false, "Must not send dead ?q= to /api/v1/documents");
      return sendJson(res, 200, {
        code: 0,
        data: {
          documents: [
            { document_id: "d1", title: "Quantum Hall Effect", source_filename: "qhe.pdf", doi: "10.1/q", tags: ["physics"] },
            { document_id: "d2", title: "Classical Mechanics", source_filename: "cm.pdf", doi: "10.1/c", tags: ["textbook"] },
          ],
          total: 2,
        },
      });
    }
    if (p === "/api/v1/documents/d1" && m === "GET") {
      return sendJson(res, 200, { code: 0, data: { document_id: "d1", title: "Quantum Hall Effect" } });
    }
    if (p === "/api/v1/documents/d1/translate" && m === "POST") {
      return sendJson(res, 200, { code: 0, data: { job_id: "j-doc1", status: "queued" } });
    }
    if (p === "/api/v1/favorites") {
      throw new Error("RetainPDF Lite must NEVER call retired /api/v1/favorites");
    }
    if (p === "/api/v1/custom/probe" && m === "GET") {
      return sendJson(res, 200, { code: 0, data: { ok: true, api_key: "sk-secret1234567890" } });
    }
    if (p === "/api/v1/custom/item" && m === "DELETE") {
      deleteCalls.push("raw-item");
      return sendJson(res, 200, { code: 0, data: { deleted: true } });
    }
    return sendJson(res, 404, { code: 40400, message: "not found" });
  });

  try {
    const settings = createSettings({
      apiBase: mock.baseUrl,
      apiKey: DEFAULT_DESKTOP_API_KEY,
      apiBaseAuto: false,
      downloadDir: path.join(tmpDir, "downloads"),
      permissionProfile: "full",
      allowRawApi: true,
    });
    const { server, registry } = createServer(settings);

    // Multipart upload + translate + credential_ref
    const tr = await registry.retainpdf_translate_pdf({ file_path: pdfFile, idempotency_key: "idem-1" });
    assert.equal(tr.job.job_id, "j-1");

    // Wait with progress reporting + compact view
    const progressEvents = [];
    const waited = await registry.retainpdf_wait_for_job(
      { job_id: "j-1", timeout_seconds: 10, poll_interval_seconds: 0.5 },
      { reportProgress: async (ev) => progressEvents.push(ev) },
    );
    assert.equal(waited.status, "succeeded");
    assert.equal(waited.compact, true);
    assert.ok(!("log_tail" in waited));
    assert.equal(progressEvents.length, 2);
    assert.equal(progressEvents[0].progress, 45);
    assert.equal(progressEvents[1].progress, 100);

    // Retry stage "translate" -> "translation"
    const retried = await registry.retainpdf_retry_stage({
      job_id: "j-1",
      stage: "translate",
      bypass_cache: true,
    });
    assert.equal(retried.job_id, "j-2");

    // Streaming download + SHA-256 verification
    const sbsOut = path.join(tmpDir, "out-sbs.pdf");
    const dl = await registry.retainpdf_download_artifact({
      job_id: "j-1",
      artifact: "side_by_side_pdf",
      output_path: sbsOut,
    });
    assert.equal(dl.artifact, "side-by-side");
    assert.equal(dl.bytes, sbsBytes.length);
    assert.equal(dl.sha256, crypto.createHash("sha256").update(sbsBytes).digest("hex"));
    assert.deepEqual(fs.readFileSync(sbsOut), sbsBytes);

    // Page preview streaming download
    const prev = await registry.retainpdf_render_page_preview({
      job_id: "j-1",
      page: 2,
      kind: "source",
      dpi: 150,
    });
    assert.equal(prev.bytes, previewBytes.length);
    assert.equal(prev.sha256, crypto.createHash("sha256").update(previewBytes).digest("hex"));

    // Markdown chunking
    const md = await registry.retainpdf_read_markdown({
      job_id: "j-1",
      offset_chars: 4,
      max_chars: 6,
      include_images_manifest: true,
    });
    assert.equal(md.content, "456789");
    assert.equal(md.next_offset_chars, 10);
    assert.equal(md.has_more, true);
    assert.equal(md.image_count, 1);

    // OCR multipart upload (file and source_url-only)
    const ocr1 = await registry.retainpdf_create_ocr_job({ file_path: pdfFile });
    assert.equal(ocr1.job_id, "ocr-1");
    const ocr2 = await registry.retainpdf_create_ocr_job({ source_url: "https://example.com/a.pdf" });
    assert.equal(ocr2.job_id, "ocr-1");

    // Glossary CSV import + confirm=false dry-run + confirm=true delete
    const gl = await registry.retainpdf_upsert_glossary({ name: "ML", csv_file_path: csvFile });
    assert.equal(gl.glossary_id, "g1");
    const dryGl = await registry.retainpdf_delete_glossary({ glossary_id: "g1", confirm: false });
    assert.equal(dryGl.confirmation_required, true);
    assert.equal(dryGl.dry_run, true);
    assert.deepEqual(deleteCalls, []);
    await registry.retainpdf_delete_glossary({ glossary_id: "g1", confirm: true });
    assert.deepEqual(deleteCalls, ["g1"]);

    // retainpdf_list_documents client-side substring query filter + translate_document
    const filtered = await registry.retainpdf_list_documents({ query: "quantum" });
    assert.equal(filtered.total, 1);
    assert.deepEqual(filtered.documents.map((d) => d.document_id), ["d1"]);
    const byTag = await registry.retainpdf_list_documents({ query: "TEXTBOOK" });
    assert.deepEqual(byTag.documents.map((d) => d.document_id), ["d2"]);
    const docTr = await registry.retainpdf_translate_document({ document_id: "d1" });
    assert.equal(docTr.job_id, "j-doc1");

    // Raw API escape hatch: traversal blocked, safe:v1: blocked, redaction works, DELETE gated by confirm
    await assert.rejects(
      () => registry.retainpdf_api_request({ method: "GET", path: "/health" }),
      /invalid_raw_api_path/,
    );
    await assert.rejects(
      () => registry.retainpdf_api_request({ method: "GET", path: "/api/v1/%2e%2e/secret" }),
      /path_traversal_rejected/,
    );
    await assert.rejects(
      () => registry.retainpdf_api_request({ method: "POST", path: "/api/v1/custom/probe", body: { token: "safe:v1:abc" } }),
      /encrypted_credential_rejected/,
    );
    const probe = await registry.retainpdf_api_request({ method: "GET", path: "/api/v1/custom/probe" });
    assert.equal(probe.api_key, "[REDACTED]");
    const dryRaw = await registry.retainpdf_api_request({ method: "DELETE", path: "/api/v1/custom/item", confirm: false });
    assert.equal(dryRaw.confirmation_required, true);
    await registry.retainpdf_api_request({ method: "DELETE", path: "/api/v1/custom/item", confirm: true });
    assert.deepEqual(deleteCalls, ["g1", "raw-item"]);

    // Raw API disabled by default
    const { registry: disabledReg } = createServer(
      createSettings({ apiBase: mock.baseUrl, permissionProfile: "full", allowRawApi: false }),
    );
    await assert.rejects(
      () => disabledReg.retainpdf_api_request({ method: "GET", path: "/api/v1/custom/probe" }),
      PermissionDeniedError,
    );

    // MCP Resources read (documents overview does NOT call /api/v1/favorites or fabricate favorites_count)
    const capRes = await server.readResource("retainpdf://capabilities");
    assert.equal(JSON.parse(capRes.contents[0].text).supports_desktop_credential_ref, true);
    const glRes = await server.readResource("retainpdf://glossaries");
    assert.equal(JSON.parse(glRes.contents[0].text).items[0].glossary_id, "g1");
    const jobRes = await server.readResource("retainpdf://jobs/j-1/summary");
    assert.equal(JSON.parse(jobRes.contents[0].text).compact, true);
    const docRes = await server.readResource("retainpdf://documents/d1/overview");
    const docParsed = JSON.parse(docRes.contents[0].text);
    assert.deepEqual(docParsed, { document: { document_id: "d1", title: "Quantum Hall Effect" } });
    assert.equal("favorites_count" in docParsed, false);
  } finally {
    await mock.close();
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("6. Electron-as-Node (ELECTRON_RUN_AS_NODE=1) compatibility with bundled server.cjs", {
  skip: !fs.existsSync(electronExePath) ? "desktop electron.exe not installed locally" : false,
}, async () => {
  const mock = await startMockServer(({ res, url }) => {
    if (url.pathname === "/health") {
      return sendJson(res, 200, { code: 0, data: { status: "up", runtime: "electron-smoke" } });
    }
    return sendJson(res, 404, { code: 40400, message: "not found" });
  });

  const client = spawnMcpClient(electronExePath, [bundledServerPath], {
    env: {
      ELECTRON_RUN_AS_NODE: "1",
      RETAINPDF_API_BASE: mock.baseUrl,
    },
  });

  try {
    const init = await client.request("initialize", {
      protocolVersion: "2025-03-26",
      capabilities: {},
      clientInfo: { name: "electron-test", version: "1.0.0" },
    });
    assert.equal(init.result.protocolVersion, "2025-03-26");
    assert.equal(init.result.serverInfo.name, "retain-pdf");

    client.notify("notifications/initialized", {});

    const tools = await client.request("tools/list", {});
    assert.equal(tools.result.tools.length, 41);

    const resources = await client.request("resources/list", {});
    assert.equal(resources.result.resources.length, 2);

    const templates = await client.request("resources/templates/list", {});
    assert.equal(templates.result.resourceTemplates.length, 2);

    const prompts = await client.request("prompts/list", {});
    assert.equal(prompts.result.prompts.length, 3);

    const health = await client.request("tools/call", {
      name: "retainpdf_health",
      arguments: {},
    });
    assert.ok(!health.result.isError);
    const parsed = JSON.parse(health.result.content[0].text);
    assert.equal(parsed.status, "up");
    assert.equal(parsed.runtime, "electron-smoke");
  } finally {
    await client.close();
    await mock.close();
  }
});

test("7. Additional domains (batch glob, diagnostics, events lane, reader regions, provider validation) and desktop packaging contract", async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "retainpdf-mcp-extra-"));
  const pdfA = path.join(tmpDir, "a.pdf");
  const pdfB = path.join(tmpDir, "b.pdf");
  fs.writeFileSync(pdfA, Buffer.from("%PDF-1.4\n%%EOF\n"));
  fs.writeFileSync(pdfB, Buffer.from("%PDF-1.4\n%%EOF\n"));
  const seenIdemKeys = [];

  const mock = await startMockServer(({ req, res, url, rawBody }) => {
    const p = url.pathname;
    if (p === "/api/v1/capabilities") {
      return sendJson(res, 200, {
        code: 0,
        data: { desktop_credentials: { has_paddle_token: true, has_translation_api_key: true } },
      });
    }
    if (p === "/api/v1/uploads") {
      return sendJson(res, 200, { code: 0, data: { upload_id: "up-batch" } });
    }
    if (p === "/api/v1/jobs" && req.method === "POST") {
      seenIdemKeys.push(req.headers["idempotency-key"]);
      return sendJson(res, 200, { code: 0, data: { job_id: `job-${seenIdemKeys.length}`, status: "queued" } });
    }
    if (p === "/api/v1/jobs/j1/events") {
      return sendJson(res, 200, {
        code: 0,
        data: {
          items: [
            { seq: 1, lane: "main", event: "start" },
            { seq: 2, lane: "background", event: "prewarm" },
          ],
        },
      });
    }
    if (p === "/api/v1/jobs/j1/diagnostics") {
      return sendJson(res, 200, { code: 0, data: { summary: "ok" } });
    }
    if (p === "/api/v1/jobs/j1/translation/diagnostics") {
      return sendJson(res, 404, { code: 40400, message: "not ready" });
    }
    if (p === "/api/v1/jobs/j1/reader/regions") {
      return sendJson(res, 200, {
        code: 0,
        data: {
          items: [
            { item_id: "i1", source: { page: 1 }, translated: { page: 1 } },
            { item_id: "i2", source: { page: 2 }, translated: { page: 2 } },
            { item_id: "i3", source: { page: 2 }, translated: { page: 2 } },
            { item_id: "i4", source: { page: 3 }, translated: { page: 3 } },
          ],
        },
      });
    }
    if (p === "/api/v1/jobs/j1/reader/metadata") {
      return sendJson(res, 200, { code: 0, data: { source: { page_count: 3 } } });
    }
    if (p === "/api/v1/providers/deepseek/balance") {
      const body = JSON.parse(rawBody.toString("utf8"));
      return sendJson(res, 200, {
        code: 0,
        data: { ok: true, summary: `echo ${body.api_key}` },
      });
    }
    return sendJson(res, 404, { code: 40400, message: "not found" });
  });

  try {
    const { registry } = createServer(
      createSettings({ apiBase: mock.baseUrl, apiBaseAuto: false, permissionProfile: "full" }),
    );

    // Batch glob submission with idempotency_key_prefix
    const batch = await registry.retainpdf_batch_translate_pdfs({
      directory: tmpDir,
      glob_pattern: "*.pdf",
      idempotency_key_prefix: "batch-run",
    });
    assert.equal(batch.total, 2);
    assert.equal(batch.submitted, 2);
    assert.equal(batch.failed, 0);
    assert.deepEqual(seenIdemKeys, ["batch-run-1", "batch-run-2"]);

    // Lane filtering on events
    const ev = await registry.retainpdf_get_job_events({ job_id: "j1", lane: "main" });
    assert.equal(ev.items.length, 1);
    assert.equal(ev.items[0].lane, "main");

    // Diagnostics handles 404 translation diagnostics gracefully
    const diag = await registry.retainpdf_get_job_diagnostics({ job_id: "j1" });
    assert.equal(diag.job_diagnostics.summary, "ok");
    assert.equal(diag.translation_diagnostics, null);
    assert.equal(diag.translation_diagnostics_status, "not_available_yet");

    // Reader regions page range & pagination
    const regions = await registry.retainpdf_get_reader_regions({
      job_id: "j1",
      page_start: 2,
      page_end: 2,
      limit: 1,
      offset: 1,
      include_metadata: true,
    });
    assert.equal(regions.total, 4);
    assert.equal(regions.filtered_total, 2);
    assert.equal(regions.items.length, 1);
    assert.equal(regions.items[0].item_id, "i3");
    assert.equal(regions.has_more, false);
    assert.equal(regions.metadata.source.page_count, 3);

    // Markdown image traversal rejected
    await assert.rejects(
      () => registry.retainpdf_download_markdown_image({ job_id: "j1", image_path: "../secret.png" }),
      /invalid_path/,
    );

    // Provider validation redacts echoed secret & handles missing credential via capabilities hint
    const bal = await registry.retainpdf_validate_provider({
      provider: "deepseek",
      action: "balance",
      api_key: "sk-live-secret-123456",
    });
    assert.equal(bal.ok, true);
    assert.ok(!bal.summary.includes("sk-live-secret-123456"));

    const noCred = await registry.retainpdf_validate_provider({ provider: "paddle" });
    assert.equal(noCred.ok, false);
    assert.equal(noCred.status, "credential_required_for_probe");
    assert.equal(noCred.desktop_credential_configured, true);

    // Desktop packaging contract checks
    const desktopPkg = JSON.parse(fs.readFileSync(path.join(repoRoot, "desktop", "package.json"), "utf8"));
    assert.equal(desktopPkg.scripts["build:mcp"], "node ../mcp/node/build.mjs");
    const extraRes = desktopPkg.build.extraResources;
    assert.ok(extraRes.some((e) => e.from === "app/retainpdf-mcp" && e.to === "retainpdf-mcp"));
    assert.ok(extraRes.some((e) => e.from === "app/skills" && e.to === "skills"));
  } finally {
    await mock.close();
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("8. Cross-checked Node vs Python batch-translate glob semantics (B1: no empty selected/*.pdf, no sibling leakage)", async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "retainpdf-mcp-glob-"));
  const writePdf = (relPath) => {
    const full = path.join(tmpDir, relPath);
    fs.mkdirSync(path.dirname(full), { recursive: true });
    fs.writeFileSync(full, Buffer.from("%PDF-1.4\n%%EOF\n"));
  };

  writePdf("root.pdf");
  writePdf("selected/one.pdf");
  writePdf("selected/alpha.pdf");
  writePdf("selected/sub/two.pdf");
  writePdf("selected/sub/deep/four.pdf");
  writePdf("neighbor/three.pdf");
  fs.mkdirSync(path.join(tmpDir, "empty_dir"), { recursive: true });

  const uploadedNames = [];
  const mock = await startMockServer(({ req, res, url }) => {
    if (url.pathname === "/api/v1/capabilities") {
      return sendJson(res, 200, {
        code: 0,
        data: { desktop_credentials: { has_paddle_token: true, has_translation_api_key: true } },
      });
    }
    if (url.pathname === "/api/v1/uploads") {
      return sendJson(res, 200, { code: 0, data: { upload_id: "up-glob" } });
    }
    if (url.pathname === "/api/v1/jobs" && req.method === "POST") {
      return sendJson(res, 200, { code: 0, data: { job_id: "job-glob", status: "queued" } });
    }
    return sendJson(res, 404, { code: 40400, message: "not found" });
  });

  try {
    const patterns = [
      "*.pdf",
      "selected/*.pdf",
      "selected\\*.pdf",
      "./selected/*.pdf",
      "selected/**/*.pdf",
      "selected/*/*.pdf",
      "**/*.pdf",
    ];

    // Query Python list_matching_files on the exact same temp directory for cross-check!
    const pyCheck = spawnSync(
      "python",
      [
        "-c",
        `
import json, sys
from pathlib import Path
sys.path.insert(0, "mcp")
from retainpdf_mcp.tools.jobs import list_matching_files

root = Path(sys.argv[1]).resolve()
patterns = json.loads(sys.argv[2])
out = {}
for pat in patterns:
    out[pat] = [p.relative_to(root).as_posix() for p in list_matching_files(root, pat)]
print(json.dumps(out))
`,
        tmpDir,
        JSON.stringify(patterns),
      ],
      { cwd: repoRoot, encoding: "utf8" },
    );
    assert.equal(pyCheck.status, 0, `Python glob probe failed: ${pyCheck.stderr}`);
    const pyMatches = JSON.parse(pyCheck.stdout);

    const expected = {
      "*.pdf": ["root.pdf"],
      "selected/*.pdf": ["selected/alpha.pdf", "selected/one.pdf"],
      "selected\\*.pdf": ["selected/alpha.pdf", "selected/one.pdf"],
      "./selected/*.pdf": ["selected/alpha.pdf", "selected/one.pdf"],
      "selected/**/*.pdf": [
        "selected/alpha.pdf",
        "selected/one.pdf",
        "selected/sub/deep/four.pdf",
        "selected/sub/two.pdf",
      ],
      "selected/*/*.pdf": ["selected/sub/two.pdf"],
      "**/*.pdf": [
        "neighbor/three.pdf",
        "root.pdf",
        "selected/alpha.pdf",
        "selected/one.pdf",
        "selected/sub/deep/four.pdf",
        "selected/sub/two.pdf",
      ],
    };

    const { registry } = createServer(
      createSettings({ apiBase: mock.baseUrl, apiBaseAuto: false, permissionProfile: "full" }),
    );
    const resolvedRoot = path.resolve(tmpDir);

    for (const pat of patterns) {
      const nodeRel = listMatchingFiles(tmpDir, pat).map((p) =>
        path.relative(resolvedRoot, p).split(path.sep).join("/"),
      );
      assert.deepEqual(nodeRel, expected[pat], `Node listMatchingFiles mismatch for '${pat}'`);
      assert.deepEqual(pyMatches[pat], expected[pat], `Python list_matching_files mismatch for '${pat}'`);
      assert.deepEqual(nodeRel, pyMatches[pat], `Node vs Python mismatch for '${pat}'`);

      const batch = await registry.retainpdf_batch_translate_pdfs({
        directory: tmpDir,
        glob_pattern: pat,
      });
      const submittedRel = batch.items.map((item) =>
        path.relative(resolvedRoot, item.file_path).split(path.sep).join("/"),
      );
      assert.equal(batch.failed, 0);
      assert.deepEqual(submittedRel, expected[pat], `Batch upload mismatch for '${pat}'`);
      uploadedNames.push(pat);
    }

    assert.equal(uploadedNames.length, patterns.length);

    // Edge cases: empty dir & invalid traversal pattern
    assert.deepEqual(listMatchingFiles(path.join(tmpDir, "empty_dir"), "*.pdf"), []);
    await assert.rejects(
      () =>
        registry.retainpdf_batch_translate_pdfs({
          directory: path.join(tmpDir, "empty_dir"),
          glob_pattern: "*.pdf",
        }),
      /no_files_matched/,
    );
    await assert.rejects(
      () =>
        registry.retainpdf_batch_translate_pdfs({
          directory: tmpDir,
          glob_pattern: "../outside/*.pdf",
        }),
      /invalid_glob_pattern/,
    );
  } finally {
    await mock.close();
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("11. Keyless discovery rejects non-loopback, dead PID, and wrong /health identity; action='rerun' docs accurate", async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "retainpdf-mcp-sec-"));
  const portsFile = path.join(tmpDir, "runtime-ports.json");
  try {
    // 1. Loopback filter
    assert.equal(isLoopbackApiBase("http://127.0.0.1:41000"), true);
    assert.equal(isLoopbackApiBase("http://localhost:41000"), true);
    assert.equal(isLoopbackApiBase("http://[::1]:41000"), true);
    assert.equal(isLoopbackApiBase("http://evil.example.com:41000"), false);

    // 2. Non-loopback candidate in runtime-ports.json is ignored
    fs.writeFileSync(
      portsFile,
      JSON.stringify({ version: 1, api_base: "http://evil.example.com:41000" }),
      "utf8",
    );
    assert.equal(
      candidateApiBases({ RETAINPDF_RUNTIME_PORTS_FILE: portsFile }).includes(
        "http://evil.example.com:41000",
      ),
      false,
    );

    // 3. Dead PID candidate in runtime-ports.json is ignored
    fs.writeFileSync(
      portsFile,
      JSON.stringify({ version: 1, api_base: "http://127.0.0.1:41995", pid: 99999999 }),
      "utf8",
    );
    assert.equal(
      candidateApiBases({ RETAINPDF_RUNTIME_PORTS_FILE: portsFile }).includes(
        "http://127.0.0.1:41995",
      ),
      false,
    );

    // 4. Keyless /health rejects non-RetainPDF 200 OK JSON (including generic {"status":"ok"}) and never transmits X-API-Key
    const fakeSrv = await startMockServer(({ req, res, url }) => {
      assert.equal(req.headers["x-api-key"], undefined);
      if (url.pathname === "/health") {
        return sendJson(res, 200, { status: "ok" });
      }
      return sendJson(res, 404, {});
    });
    try {
      fs.writeFileSync(
        portsFile,
        JSON.stringify({ version: 1, api_base: fakeSrv.baseUrl, pid: process.pid }),
        "utf8",
      );
      const discovered = await discoverApiBase("super-secret-api-key", {
        env: { RETAINPDF_RUNTIME_PORTS_FILE: portsFile },
        fetchFn: async (url, init) => {
          assert.equal(init?.headers?.["X-API-Key"], undefined);
          if (String(url).startsWith(fakeSrv.baseUrl)) {
            return globalThis.fetch(url, init);
          }
          throw new Error("refused");
        },
      });
      assert.equal(discovered, null);
    } finally {
      await fakeSrv.close();
    }

    // 4b. P0-09 counterexample: when ALL auto-discovery candidates fail (including 41000
    // returning non-RetainPDF {"status":"ok"}), client stays unverified and sends ZERO
    // requests carrying X-API-Key to 41000 (or anywhere else).
    {
      const seenRequests = [];
      const mockFetch = async (url, init = {}) => {
        const headers = init?.headers || {};
        seenRequests.push({ url: String(url), apiKey: headers["X-API-Key"] || headers["x-api-key"] || null });
        if (String(url).endsWith("/health")) {
          return new Response(JSON.stringify({ status: "ok" }), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        return new Response(JSON.stringify({ code: 0, data: {} }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      };
      const autoSettings = await loadSettings([], {
        discoverNow: true,
        env: { RETAINPDF_API_KEY: "top-secret-key-41000" },
        fetchFn: mockFetch,
      });
      assert.equal(autoSettings.apiBaseAuto, true);
      assert.equal(autoSettings.apiBase, "");

      const autoClient = new RetainPdfClient(autoSettings, {
        fetchFn: mockFetch,
        env: { RETAINPDF_API_KEY: "top-secret-key-41000" },
      });
      await assert.rejects(
        () => autoClient.getCapabilities(),
        (err) => err instanceof RetainPdfApiError && err.errorCode === "desktop_unreachable",
      );
      const authHits = seenRequests.filter((r) => Boolean(r.apiKey));
      assert.deepEqual(
        authHits,
        [],
        `Unverified auto-discovery must NEVER send X-API-Key to 41000: ${JSON.stringify(seenRequests)}`,
      );

      // Explicit RETAINPDF_API_BASE continues to connect directly without discovery blocking.
      const explicitHits = [];
      const explicitSettings = await loadSettings([], {
        discoverNow: true,
        env: {
          RETAINPDF_API_BASE: "http://127.0.0.1:41999",
          RETAINPDF_API_KEY: "explicit-key",
        },
        fetchFn: mockFetch,
      });
      assert.equal(explicitSettings.apiBaseAuto, false);
      assert.equal(explicitSettings.apiBase, "http://127.0.0.1:41999");
      const explicitClient = new RetainPdfClient(explicitSettings, {
        fetchFn: async (url, init = {}) => {
          explicitHits.push({ url: String(url), apiKey: init?.headers?.["X-API-Key"] || null });
          return new Response(JSON.stringify({ code: 0, data: { ok: true } }), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        },
      });
      const caps = await explicitClient.getCapabilities();
      assert.deepEqual(caps, { ok: true });
      assert.equal(explicitHits.length, 1);
      assert.equal(explicitHits[0].url, "http://127.0.0.1:41999/api/v1/capabilities");
      assert.equal(explicitHits[0].apiKey, "explicit-key");
    }

    // 5. tryLaunchDesktopApp default wait is >= 45s (source check) and action='rerun' docs explain checkpoint semantics
    assert.match(tryLaunchDesktopApp.toString(), /waitSeconds\s*=\s*45/);
    const { server } = createServer(createSettings({ apiBase: DEFAULT_API_BASE, apiKey: "k" }));
    const rerunTool = server._tools.get("retainpdf_resume_or_rerun_job");
    assert.ok(rerunTool, "retainpdf_resume_or_rerun_job tool must exist");
    assert.ok(
      rerunTool.description.includes("checkpoint") && rerunTool.description.includes("retainpdf_retry_stage"),
      `unexpected rerun description: ${rerunTool.description}`,
    );

    // 6. P0-09 Codex counterexamples:
    //    (a) Reject generic /health payloads such as {"status":"ok","db":"ok"} and {"status":"up","queue_depth":0}.
    for (const fakePayload of [
      { status: "ok", db: "ok" },
      { status: "up", db: "ok" },
      { status: "up", queue_depth: 0 },
      { status: "up", db: "ok", queue_depth: 0 },
      { status: "ok", edition: "lite" },
    ]) {
      const discovered = await discoverApiBase("secret-k", {
        env: {},
        fetchFn: async () =>
          new Response(JSON.stringify(fakePayload), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          }),
      });
      assert.equal(
        discovered,
        null,
        `Over-broad /health payload must be rejected: ${JSON.stringify(fakePayload)}`,
      );
    }

    //    (b) Initial discovery succeeds -> transport failure -> rediscovery fails ->
    //        next business call sends ZERO requests carrying X-API-Key!
    {
      let backendAlive = true;
      const recordedCalls = [];
      const lifecycleFetch = async (url, init = {}) => {
        const u = String(url);
        const headers = init?.headers || {};
        const apiKey = headers["X-API-Key"] || headers["x-api-key"] || null;
        recordedCalls.push({ url: u, apiKey });
        if (u.endsWith("/health")) {
          if (backendAlive) {
            return new Response(
              JSON.stringify({ code: 0, data: { status: "up", edition: "lite", db: "ok", queue_depth: 0, running_jobs: 0 } }),
              { status: 200, headers: { "Content-Type": "application/json" } },
            );
          }
          return new Response(JSON.stringify({ status: "ok", db: "ok" }), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        if (!backendAlive) {
          const err = new TypeError("fetch failed");
          err.code = "ECONNREFUSED";
          throw err;
        }
        return new Response(JSON.stringify({ code: 0, data: { ok: true } }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      };

      const settings = await loadSettings([], {
        discoverNow: true,
        env: { RETAINPDF_API_KEY: "lifecycle-secret-key" },
        fetchFn: lifecycleFetch,
      });
      assert.equal(settings.apiBaseAuto, true);
      assert.equal(settings.apiBase, DEFAULT_API_BASE);

      const client = new RetainPdfClient(settings, {
        fetchFn: lifecycleFetch,
        env: { RETAINPDF_API_KEY: "lifecycle-secret-key" },
      });
      const firstCaps = await client.getCapabilities();
      assert.deepEqual(firstCaps, { ok: true });

      // Simulate backend dying and another service taking over port 41000 with generic /health.
      backendAlive = false;
      await assert.rejects(
        () => client.getCapabilities({ refresh: true }),
        (err) => err instanceof RetainPdfApiError && err.errorCode === "desktop_unreachable",
      );
      assert.equal(client.activeApiBase, "", "failed rediscovery must leave activeApiBase empty");

      // Next business call MUST NOT fall back to old 41000 or transmit X-API-Key!
      const callsBeforeNext = recordedCalls.length;
      await assert.rejects(
        () => client.getCapabilities(),
        (err) => err instanceof RetainPdfApiError && err.errorCode === "desktop_unreachable",
      );
      const nextCalls = recordedCalls.slice(callsBeforeNext);
      const nextAuthCalls = nextCalls.filter((c) => Boolean(c.apiKey));
      assert.deepEqual(
        nextAuthCalls,
        [],
        `After failed rediscovery, next call must send 0 authenticated requests: ${JSON.stringify(nextCalls)}`,
      );
    }
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});
