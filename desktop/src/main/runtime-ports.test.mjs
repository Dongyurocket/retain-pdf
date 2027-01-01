import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const {
  readRuntimePorts,
  removeRuntimePorts,
  writeRuntimePorts,
} = require("./runtime-ports.js");

function tempFilePath(name = "runtime-ports.json") {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "retainpdf-runtime-ports-"));
  return path.join(dir, name);
}

test("write then read round-trips the resolved Lite ports without ai_port", () => {
  const filePath = tempFilePath();
  const written = writeRuntimePorts(filePath, {
    apiPort: 41200,
    simplePort: 42000,
  });
  assert.equal(written.api_base, "http://127.0.0.1:41200");
  assert.equal(written.edition, "lite");
  assert.equal(written.mcp_compatible, true);
  assert.match(written.runtime_id, /^[0-9a-f]{32}$/);
  assert.equal(Object.hasOwn(written, "ai_port"), false);

  const parsed = readRuntimePorts(filePath);
  assert.equal(parsed.apiPort, 41200);
  assert.equal(parsed.simplePort, 42000);
  assert.equal(parsed.apiBase, "http://127.0.0.1:41200");
  assert.equal(parsed.edition, "lite");
  assert.equal(parsed.mcpCompatible, true);
  assert.equal(parsed.runtimeId, written.runtime_id);
  assert.equal(typeof parsed.updatedAt, "string");

  // Two launches without explicit runtimeId produce distinct random runtime_id
  const written2 = writeRuntimePorts(filePath, { apiPort: 41200, simplePort: 42000 });
  assert.notEqual(written2.runtime_id, written.runtime_id);
});

test("write leaves no temp file behind (atomic rename)", () => {
  const filePath = tempFilePath();
  writeRuntimePorts(filePath, { apiPort: 41000 });
  const siblings = fs.readdirSync(path.dirname(filePath));
  assert.deepEqual(siblings, [path.basename(filePath)]);
});

test("write rejects a missing/invalid apiPort", () => {
  const filePath = tempFilePath();
  assert.throws(() => writeRuntimePorts(filePath, {}), /apiPort/);
  assert.throws(() => writeRuntimePorts(filePath, { apiPort: 70000 }), /apiPort/);
});

test("read returns null for missing or corrupt files", () => {
  const missing = tempFilePath();
  assert.equal(readRuntimePorts(missing), null);

  const corrupt = tempFilePath();
  fs.mkdirSync(path.dirname(corrupt), { recursive: true });
  fs.writeFileSync(corrupt, "{ not json", "utf8");
  assert.equal(readRuntimePorts(corrupt), null);

  const wrongShape = tempFilePath();
  fs.writeFileSync(wrongShape, JSON.stringify({ api_port: "abc" }), "utf8");
  assert.equal(readRuntimePorts(wrongShape), null);
});

test("explicit apiBase wins over the derived default", () => {
  const filePath = tempFilePath();
  writeRuntimePorts(filePath, { apiPort: 41000, apiBase: "http://127.0.0.1:41000" });
  assert.equal(readRuntimePorts(filePath).apiBase, "http://127.0.0.1:41000");
});

test("remove is idempotent", () => {
  const filePath = tempFilePath();
  writeRuntimePorts(filePath, { apiPort: 41000 });
  removeRuntimePorts(filePath);
  assert.equal(fs.existsSync(filePath), false);
  removeRuntimePorts(filePath);
});

test("write and read preserve Lite non-secret metadata and stay backward compatible with v1", () => {
  const filePath = tempFilePath();
  const written = writeRuntimePorts(filePath, {
    apiPort: 41200,
    simplePort: 42000,
    appVersion: "1.0.0",
    dataRoot: "C:/Users/tester/AppData/Roaming/retain-pdf-lite-desktop/data",
    edition: "lite",
    // Extra secret-like fields must never be written to runtime-ports.json.
    modelApiKey: "sk-must-not-appear",
    paddleToken: "paddle-must-not-appear",
  });
  assert.equal(written.app_version, "1.0.0");
  assert.equal(written.data_root, "C:/Users/tester/AppData/Roaming/retain-pdf-lite-desktop/data");
  assert.equal(written.mcp_compatible, true);
  assert.equal(written.edition, "lite");

  const rawText = fs.readFileSync(filePath, "utf8");
  assert.equal(rawText.includes("sk-must-not-appear"), false);
  assert.equal(rawText.includes("paddle-must-not-appear"), false);

  const parsed = readRuntimePorts(filePath);
  assert.equal(parsed.appVersion, "1.0.0");
  assert.equal(parsed.dataRoot, "C:/Users/tester/AppData/Roaming/retain-pdf-lite-desktop/data");
  assert.equal(parsed.mcpCompatible, true);
  assert.equal(parsed.edition, "lite");

  // Legacy v1 file without new metadata fields still parses cleanly.
  const legacyPath = tempFilePath("legacy-runtime-ports.json");
  fs.writeFileSync(
    legacyPath,
    JSON.stringify({
      version: 1,
      pid: 1234,
      updated_at: "2026-01-01T00:00:00.000Z",
      api_port: 41000,
      simple_port: 41001,
      ai_port: 41100,
      api_base: "http://127.0.0.1:41000",
    }),
    "utf8",
  );
  const legacyParsed = readRuntimePorts(legacyPath);
  assert.equal(legacyParsed.apiPort, 41000);
  assert.equal(legacyParsed.appVersion, "");
  assert.equal(legacyParsed.dataRoot, "");
  assert.equal(legacyParsed.mcpCompatible, false);
  assert.equal(legacyParsed.edition, "");
});
