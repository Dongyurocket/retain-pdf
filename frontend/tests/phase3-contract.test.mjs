import test from "node:test";
import assert from "node:assert/strict";
import { JSDOM } from "jsdom";
import { createRequire } from "node:module";
import { mkdtempSync, rmSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
const dom = new JSDOM("", { url: "http://localhost/" });
globalThis.window = dom.window; globalThis.document = dom.window.document;
for (const key of ["HTMLElement", "HTMLInputElement", "CustomEvent", "Event", "Node", "MutationObserver"]) {
  Object.defineProperty(globalThis, key, { value: dom.window[key], configurable: true });
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
const require = createRequire(import.meta.url);
const { createDesktopConfigStore } = require("../../desktop/src/main/desktop-config.js");
const root = mkdtempSync(join(tmpdir(), "retainpdf-phase3-web-"));
const store = createDesktopConfigStore({ getPath: () => root });
const commands = [];
window.retainPdfDesktop = {
  invoke: async (command) => { commands.push(command); return { ok: true }; },
  loadDesktopConfig: async () => store.buildDesktopConfigResponse(store.loadDesktopConfig()),
  saveDesktopConfig: async (payload) => store.buildDesktopConfigResponse(store.saveDesktopConfig(payload)),
};
const storage = await import("../src/js/config/storage.js");
const persisted = await import("../src/js/config/persisted-config.js");
const desktop = await import("../src/js/config/desktop-persistence.js");
const { resolveReaderAiConfig } = await import("../src/js/reader/ai/config.js");
const { createReaderAskAnswerer } = await import("../src/js/reader/ai/ask-answerer.js");
const { askLibraryAi } = await import("../src/js/api/ai.js");
const { fetchRuntimeAssets, downloadRuntimeAssets } = await import("../src/js/api/runtime-assets.js");
const { patchFavorite, createFavorite, fetchFavorites, deleteFavorite } = await import("../src/js/api/favorites.js");
const { createReaderDataPort } = await import("../src/js/reader/data-port.js");
const { normalizeDesktopRuntimeSettings } = await import("../src/js/config/runtime-settings.js");
const { setRuntimeConfig } = await import("../src/js/config/runtime.js");
const ai = { useSeparateModel: true, model: "ask-model", apiKey: "separate-key",
  baseUrl: "https://ask.example/v1", url: "https://ask.example/full/chat" };

test("frontend desktop runtime defaults use 14-day derived retention and streaming", () => {
  assert.equal(normalizeDesktopRuntimeSettings().derivedCacheRetentionDays, 14);
  assert.equal(normalizeDesktopRuntimeSettings().deepseekStream, true);
  assert.equal(normalizeDesktopRuntimeSettings({ derivedCacheRetentionDays: 0, deepseekStream: false }).derivedCacheRetentionDays, 0);
  assert.equal(normalizeDesktopRuntimeSettings({ derivedCacheRetentionDays: 0, deepseekStream: false }).deepseekStream, false);
});

test("AI independent config survives Web/Desktop shadows, ordinary saves and disabled-model fallback", async () => {
  const browser = { modelApiKey: "translate-key", model: "translate-model", url: "https://translation.example/chat", aiAskConfig: ai };
  storage.writeBrowserStoredConfig(browser);
  assert.deepEqual(storage.normalizeBrowserStoredConfig(storage.readBrowserStoredConfig()).aiAskConfig, ai);
  assert.equal(storage.normalizeBrowserStoredConfig({ desktopRuntimeConfig: { allowPrivateProviderUrls: true } }).desktopRuntimeConfig, undefined);
  await desktop.loadPersistedConfig();
  await persisted.savePersistedBrowserStoredConfig(browser);
  await desktop.savePersistedDesktopConfig({ desktopRuntimeConfig: { maxRunningJobs: 7 } });
  await persisted.savePersistedDeveloperStoredConfig({ temperature: 0.1 });
  await desktop.restartDesktopBackend();
  assert.deepEqual(commands, ["restart_backend"]);
  assert.deepEqual(persisted.loadBrowserStoredConfig().aiAskConfig, ai);
  assert.deepEqual(storage.buildRuntimeConfig(browser).aiAskConfig, ai);
  assert.equal(desktop.persistedDesktopSnapshot().desktopRuntimeConfig.maxRunningJobs, 7);
  assert.equal(storage.readBrowserStoredConfig().desktopRuntimeConfig, undefined);
  assert.equal(resolveReaderAiConfig({ browserConfig: browser, developerConfig: { url: browser.url } }).url, ai.url);
  assert.equal(resolveReaderAiConfig({ browserConfig: { ...browser, aiAskConfig: { ...ai, url: "" } } }).url, undefined);
  const fallback = resolveReaderAiConfig({ browserConfig: { ...browser, aiAskConfig: { ...ai, useSeparateModel: false } }, developerConfig: {} });
  assert.equal(fallback.apiKey, "translate-key"); assert.equal(fallback.url, browser.url);
  assert.equal(resolveReaderAiConfig({ browserConfig: { ...browser, aiAskConfig: { ...ai, apiKey: "" } } }).apiKey, "");
});

test("AI HTTP and reader answerer send independent Full URL and explicit force_compress only on request", async () => {
  let sent;
  await askLibraryAi({ question: "压缩", conversationId: "conv", llmUrl: ai.url,
    llmApiKey: ai.apiKey, llmModel: ai.model, forceCompress: true,
    fetchImpl: async (_url, options) => { sent = JSON.parse(options.body); return Response.json({ code: 0, data: { answer: "done" } }); },
  });
  assert.equal(sent.force_compress, true);
  assert.equal(sent.llm_url, ai.url); assert.equal(sent.llm_model, ai.model);
  assert.equal(sent.llm_api_key, ai.apiKey); assert.equal(sent.conversation_id, "conv");
  const answerer = createReaderAskAnswerer({ jobId: "job", documentByJobId: async () => ({ document_id: "doc" }),
    llmConfig: () => resolveReaderAiConfig({ browserConfig: { aiAskConfig: ai } }),
    ask: async (options) => { sent = options; return { answer: "done" }; },
  });
  await answerer.answer({ question: "压缩", forceCompress: true });
  assert.equal(sent.forceCompress, true); assert.equal(sent.llmUrl, ai.url);
  await answerer.answer({ question: "普通问题" });
  assert.equal(sent.forceCompress, false);
});

test("Runtime Assets GET/POST preserve server envelope, auth, and errors without client URLs", async () => {
  const before = globalThis.fetch;
  const requests = [];
  setRuntimeConfig({ xApiKey: "phase3-auth" });
  try {
    globalThis.fetch = async (url, options) => {
      requests.push([url, options]);
      return Response.json({ code: 0, data: { downloads_enabled: true,
        assets: [{ id: "fonts", state: "failed", source: "server", version: "v", error: "offline" }] } });
    };
    assert.equal((await fetchRuntimeAssets()).assets[0].error, "offline");
    await downloadRuntimeAssets();
    assert.match(String(requests[0][0]), /\/runtime-assets$/);
    assert.match(String(requests[1][0]), /\/runtime-assets\/download$/);
    assert.equal(requests[1][1].method, "POST");
    assert.equal(requests[1][1].body, undefined);
    assert.equal(requests[0][1].headers["X-API-Key"], "phase3-auth");
    const controller = new AbortController();
    await downloadRuntimeAssets(controller.signal);
    await downloadRuntimeAssets({ assetIds: ["rpr_fit"] });
    assert.equal(requests[2][1].body, undefined, "AbortSignal 旧签名保持无请求体");
    assert.ok(requests[2][1].signal, "AbortSignal 旧签名继续传递取消信号");
    assert.deepEqual(JSON.parse(requests[3][1].body), { asset_ids: ["rpr_fit"] });
    assert.equal(requests[3][1].headers["Content-Type"], "application/json");
    globalThis.fetch = async () => Response.json({}, { status: 503 });
    await assert.rejects(downloadRuntimeAssets(), /503/);
  } finally { globalThis.fetch = before; }
});

test("favorite PATCH supports clearing note, encodes ID and surfaces errors; mock CRUD persists note", async () => {
  const before = globalThis.fetch;
  let request;
  try {
    globalThis.fetch = async (url, options) => {
      request = { url, ...options }; return Response.json({ code: 0, data: { updated: true } });
    };
    await patchFavorite("/api/v1", "fav/a", { note: "", job_id: "ignored" });
    assert.match(request.url, /fav%2Fa$/); assert.equal(request.method, "PATCH");
    assert.deepEqual(JSON.parse(request.body), { note: "" });
    globalThis.fetch = async () => Response.json({ message: "missing" }, { status: 404 });
    await assert.rejects(patchFavorite("/api/v1", "missing", { note: "x" }), /missing.*404/);
    dom.reconfigure({ url: "http://localhost/?mock=succeeded" });
    const item = await createFavorite("/api/v1", { job_id: "mock-job-20260415", page_idx: 0,
      block_id: "b", quote_text: "excerpt" });
    assert.deepEqual(await patchFavorite("/api/v1", item.favorite_id, { note: "edited" }), { updated: true });
    await assert.rejects(patchFavorite("/api/v1", item.favorite_id), /400/);
    assert.equal((await fetchFavorites("/api/v1")).favorites.find((f) => f.favorite_id === item.favorite_id).note, "edited");
    await patchFavorite("/api/v1", item.favorite_id, { note: "" });
    assert.equal((await fetchFavorites("/api/v1")).favorites.find((f) => f.favorite_id === item.favorite_id).note, "");
    await deleteFavorite("/api/v1", item.favorite_id);
    assert.ok(!(await fetchFavorites("/api/v1")).favorites.some((f) => f.favorite_id === item.favorite_id));
  } finally { dom.reconfigure({ url: "http://localhost/" }); globalThis.fetch = before; }
});

test("new reader skips unused metadata without changing legacy data-port defaults or chat compatibility", async () => {
  let metadata = 0;
  const port = createReaderDataPort({ loadJob: async () => ({}), loadManifest: async () => ({}),
    loadRegions: async () => ({ items: [] }), loadMetadata: async () => { metadata++; return { legacy: true }; } });
  assert.equal((await port.loadReaderPayload("job", { includeMetadata: false })).readerMetadata, null);
  assert.equal(metadata, 0);
  assert.equal((await port.loadReaderPayload("job")).readerMetadata.legacy, true);
  assert.equal(metadata, 1);
  const session = readFileSync(new URL("../src/pages/reader/hooks/use-reader-session.ts", import.meta.url), "utf8");
  assert.match(session, /includeMetadata: false/);
  const api = readFileSync(new URL("../src/js/api/reader.ts", import.meta.url), "utf8");
  assert.match(api, /@deprecated.*\r?\nexport async function fetchReaderAiChat/);
});
test("desktop runtime UI saves all six settings and invokes the real restart bridge, rejecting invalid concurrency", async () => {
  const React = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { DesktopRuntimeOptions } = await import("../src/pages/home/features/settings/RuntimeOptionsPanel.jsx");
  const host = document.createElement("div"); document.body.append(host);
  const reactRoot = createRoot(host);
  const click = async (element) => {
    assert.ok(element);
    await React.act(async () => element.click());
  };
  const button = (name) => [...host.querySelectorAll("button")].find((element) => element.textContent === name);
  const input = async (element, value) => React.act(async () => {
    Object.getOwnPropertyDescriptor(dom.window.HTMLInputElement.prototype, "value").set.call(element, value);
    element.dispatchEvent(new Event("input", { bubbles: true }));
  });
  const select = async (element, value) => React.act(async () => {
    element.value = value; element.dispatchEvent(new Event("change", { bubbles: true }));
  });
  try {
    await React.act(async () => reactRoot.render(React.createElement(DesktopRuntimeOptions)));
    assert.match(host.textContent, /翻译与 Agent 缓存保留/);
    assert.match(host.textContent, /跟随系统代理访问外部服务/);
    assert.match(host.textContent, /翻译流式传输边生成边返回，长段落翻译更稳定，推荐开启/);
    assert.match(host.textContent, /允许连接本地或局域网服务仅连接本机或局域网 Ollama、自建 OCR 服务时开启/);
    assert.doesNotMatch(host.textContent, /缓存 TTL|私网连接仅用于桌面单机/);
    assert.ok(host.querySelector(".runtime-actions"));
    const checks = host.querySelectorAll('input[type="checkbox"]');
    await click(checks[0]); await click(checks[1]); await click(checks[2]);
    const workers = host.querySelector('input[type="number"]');
    await input(workers, "8");
    const selects = host.querySelectorAll("select");
    await select(selects[0], "30"); await select(selects[1], "365");
    await click(button("保存运行设置"));
    assert.deepEqual(store.loadDesktopConfig().desktopRuntimeConfig, {
      trustEnvProxy: false, deepseekStream: false, allowPrivateProviderUrls: true,
      maxRunningJobs: 8, derivedCacheRetentionDays: 30, translationCacheTtlDays: 365,
    });
    assert.match(host.textContent, /重启本地服务生效/);
    await click(button("保存并重启本地后端服务"));
    await click(host.querySelector("[data-confirm-action-accept]"));
    assert.equal(commands.at(-1), "restart_backend");
    assert.match(host.textContent, /设置已生效/);
    await React.act(async () => desktop.savePersistedDesktopConfig({ desktopRuntimeConfig: { maxRunningJobs: 6 } }));
    assert.equal(store.loadDesktopConfig().desktopRuntimeConfig.translationCacheTtlDays, 365);
    assert.equal(store.loadDesktopConfig().desktopRuntimeConfig.trustEnvProxy, false);
    await input(workers, "9");
    await click(button("保存运行设置"));
    assert.match(host.textContent, /1–8 的整数/);
    assert.equal(store.loadDesktopConfig().desktopRuntimeConfig.maxRunningJobs, 6);
  } finally { await React.act(async () => reactRoot.unmount()); host.remove(); }
});
test.after(() => rmSync(root, { recursive: true, force: true }));
