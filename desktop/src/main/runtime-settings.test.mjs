import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { EventEmitter } from "node:events";

const require = createRequire(import.meta.url);
const __dirname = dirname(fileURLToPath(import.meta.url));
const desktopPackagePath = join(__dirname, "..", "..", "package.json");
const { normalizeDesktopRuntimeSettings } = require("./runtime-settings.js");
const { createDesktopConfigStore } = require("./desktop-config.js");
const { buildBackendEnv } = require("./backend-env.js");
const { createBackendRestarter, stopOwnedChild } = require("./backend-restart.js");
const defaults = { trustEnvProxy: true, deepseekStream: true, allowPrivateProviderUrls: false,
  maxRunningJobs: 4, derivedCacheRetentionDays: 14, translationCacheTtlDays: 90 };
const settings = { trustEnvProxy: false, deepseekStream: true, allowPrivateProviderUrls: true,
  maxRunningJobs: 8, derivedCacheRetentionDays: 14, translationCacheTtlDays: 365 };
const envOptions = { backendRoot: "C:/backend", pythonRuntime: { command: "python" },
  scriptsDir: "C:/scripts", typstBin: "C:/missing/typst.exe", typstPackagePath: "C:/missing/packages" };

test("desktop package identity is isolated as RetainPDF Lite", () => {
  const pkg = JSON.parse(readFileSync(desktopPackagePath, "utf8"));
  assert.equal(pkg.name, "retain-pdf-lite-desktop");
  assert.equal(pkg.build.appId, "com.dongyurocket.retainpdf.lite");
  assert.equal(pkg.build.productName, "RetainPDF Lite");
  assert.equal(pkg.build.win.artifactName, "RetainPDF-Lite-Windows-${version}.${ext}");
  assert.equal(pkg.build.nsis.artifactName, "RetainPDF-Lite-Windows-${version}-Setup.${ext}");
});

test("desktop runtime defaults, invalid fallback, whitelist and disk round trip", () => {
  assert.deepEqual(normalizeDesktopRuntimeSettings(), defaults);
  assert.deepEqual(normalizeDesktopRuntimeSettings({ maxRunningJobs: 0, translationCacheTtlDays: 0,
    derivedCacheRetentionDays: -1, trustEnvProxy: "false" }), defaults);
  const root = mkdtempSync(join(tmpdir(), "retainpdf-phase3-"));
  try {
    const store = createDesktopConfigStore({ getPath: () => root });
    store.saveDesktopConfig({ desktopRuntimeConfig: { ...settings, RUST_API_KEYS: "unsafe" } });
    const response = store.buildDesktopConfigResponse(store.loadDesktopConfig());
    assert.deepEqual(response.desktopRuntimeConfig, settings);
    assert.equal(response.browserConfig.desktopRuntimeConfig, undefined);
    assert.equal(response.runtimeConfig.desktopRuntimeConfig, undefined);
    assert.equal(response.browserConfig.aiAskConfig, undefined);
    assert.equal(response.runtimeConfig.aiAskConfig, undefined);
    store.saveDesktopConfig({ desktopRuntimeConfig: { maxRunningJobs: 2 } });
    assert.deepEqual(store.loadDesktopConfig().desktopRuntimeConfig, { ...settings, maxRunningJobs: 2 });
  } finally { rmSync(root, { recursive: true, force: true }); }
});

test("backend env injects all runtime switches, ignores arbitrary env and resets inherited values", () => {
  const env = buildBackendEnv({ ...envOptions, desktopApiKey: "owned-key", desktopRuntimeConfig: {
    ...settings, RUST_API_KEYS: "unsafe", RUST_API_BIND_HOST: "0.0.0.0",
  } });
  assert.equal(env.PDF_TRANSLATOR_TRUST_ENV_PROXY, "0");
  assert.equal(env.PDF_TRANSLATOR_DEEPSEEK_STREAM, "1");
  assert.equal(env.RUST_API_ALLOW_PRIVATE_PROVIDER_URLS, "1");
  assert.equal(env.RUST_API_MAX_RUNNING_JOBS, "8");
  assert.equal(env.RUST_API_DERIVED_CACHE_RETENTION_DAYS, "14");
  for (const key of ["RETAIN_TRANSLATION_UNIT_CACHE_TTL_DAYS", "RETAIN_DOMAIN_CONTEXT_CACHE_TTL_DAYS",
    "RETAIN_AGENT_REQUEST_CACHE_TTL_DAYS"]) assert.equal(env[key], "365");
  assert.equal(env.RUST_API_KEYS, "owned-key");
  assert.equal(env.RUST_API_BIND_HOST, "127.0.0.1");
  const fallback = buildBackendEnv(envOptions);
  assert.equal(fallback.PDF_TRANSLATOR_TRUST_ENV_PROXY, "1");
  assert.equal(fallback.PDF_TRANSLATOR_DEEPSEEK_STREAM, "1");
  assert.equal(fallback.RUST_API_ALLOW_PRIVATE_PROVIDER_URLS, "0");
  assert.equal(fallback.RUST_API_MAX_RUNNING_JOBS, "4");
  assert.equal(fallback.RUST_API_DERIVED_CACHE_RETENTION_DAYS, "14");
  assert.equal(fallback.RETAIN_TRANSLATION_UNIT_CACHE_TTL_DAYS, "90");
});

test("backend restart is serialized, waits for owned children, and rejects reused external backend", async () => {
  const events = [];
  let release;
  const stopped = new Promise((resolve) => { release = resolve; });
  const restart = createBackendRestarter({ isExternal: () => false,
    getChildren: () => [{ pid: 1 }, null, { pid: 2 }],
    setStopping: (value) => events.push(value),
    stop: async (child) => { events.push(child.pid); await stopped; },
    start: async () => events.push("start"),
  });
  const first = restart();
  assert.equal(first, restart());
  assert.deepEqual(events, [true, 1, 2]);
  release();
  assert.deepEqual(await first, { ok: true });
  assert.deepEqual(events, [true, 1, 2, false, "start"]);
  const external = createBackendRestarter({ isExternal: () => true,
    getChildren: () => assert.fail(), start: () => assert.fail() });
  await assert.rejects(external(), /外部后端/);
});

test("owned-child stop observes process exit, propagates timeout, and removes listeners", async () => {
  const child = Object.assign(new EventEmitter(), { pid: 9, exitCode: null, signalCode: null });
  await stopOwnedChild(child, (pid) => { assert.equal(pid, 9); queueMicrotask(() => child.emit("exit")); });
  assert.equal(child.listenerCount("exit"), 0);
  await assert.rejects(stopOwnedChild(child, () => {}, 5), /停止超时/);
  assert.equal(child.listenerCount("exit"), 0);
});
