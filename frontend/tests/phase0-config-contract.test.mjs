import test from "node:test";
import assert from "node:assert/strict";
import { JSDOM } from "jsdom";
import { createRequire } from "node:module";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const dom = new JSDOM("", { url: "http://localhost/" });
globalThis.window = dom.window;
globalThis.document = dom.window.document;
const require = createRequire(import.meta.url);
const { createDesktopConfigStore } = require("../../desktop/src/main/desktop-config.js");
const root = mkdtempSync(join(tmpdir(), "retainpdf-phase0-"));
const store = createDesktopConfigStore({ getPath: () => root });
let sent;
const bridge = {
  loadDesktopConfig: async () => store.buildDesktopConfigResponse(store.loadDesktopConfig()),
  saveDesktopConfig: async (payload) => {
    sent = structuredClone(payload);
    return store.buildDesktopConfigResponse(store.saveDesktopConfig(payload));
  },
};
window.retainPdfDesktop = bridge;
const persisted = await import("../src/js/config/persisted-config.js");
const desktop = await import("../src/js/config/desktop-persistence.js");
const storage = await import("../src/js/config/storage.js");
const { buildDeveloperConfigWithDefaults } = await import("../src/js/features/workflow/rules.js");
const { buildTranslationPayload, buildRenderPayload } = await import("../src/js/features/workflow/payload.js");
const { translateDocument } = await import("../src/js/api/documents.js");
const { submitJobRequest } = await import("../src/js/api/jobs-submit.js");
const { persistDesktopCredentialsFromDialog, persistBrowserCredentialsFromDialog } = await import("../src/js/features/credentials/persistence.js");
const { buildDeveloperConfigFromDialog } = await import("../src/js/features/workflow/developer-dialog.js");
const { resolveReaderAiConfig } = await import("../src/js/reader/ai/config.js");
const config = {
  model: "custom-model", baseUrl: "https://proxy.example/v1",
  url: "https://proxy.example/custom/chat", temperature: 0, topP: 0.8,
  maxRetries: 0, reasoningEffort: "high", translationMode: "fast",
  contextMode: "off", glossaryMode: "off", customRulesText: "保留公式",
  workers: 0, translationTimeoutSeconds: 180, processTimeoutSeconds: 2400,
  translationOptions: { engine: "agent" }, renderConfig: { source_cleanup_strategy: "typst_fill" },
};
const browserTaskOptions = {
  temperature: 0.5, topP: 0.9, timeoutSeconds: 180, maxRetries: 3,
  reasoningEffort: "medium", workers: 4,
};
const normalize = (saved) => buildDeveloperConfigWithDefaults({
  saved, normalizeWorkflow: (v) => v || "book", normalizeMathMode: (v) => v || "direct_typst",
  defaults: { workers: 0, batchSize: 8, classifyBatchSize: 12, compileWorkers: 8, timeoutSeconds: 1800 },
  defaultModelName: () => "default", defaultModelBaseUrl: () => "https://default.example",
});

test("Web and real Desktop IPC/store round trips retain model, all task fields and render extensions", async () => {
  const browser = { modelApiKey: "test-key", ocrProvider: "local_test", ...config, translationOptions: browserTaskOptions };
  delete window.retainPdfDesktop;
  storage.writeBrowserStoredConfig(browser);
  storage.writeDeveloperStoredConfig(config);
  assert.deepEqual(persisted.loadDeveloperStoredConfig(), config);
  assert.deepEqual(persisted.loadBrowserStoredConfig().renderConfig, config.renderConfig);
  window.retainPdfDesktop = bridge;
  await desktop.loadPersistedConfig();
  await persisted.savePersistedBrowserStoredConfig(browser);
  await persisted.savePersistedDeveloperStoredConfig(config);
  assert.equal(sent.model, config.model);
  assert.equal(sent.baseUrl, config.baseUrl);
  assert.equal(sent.url, config.url);
  assert.deepEqual(sent.translationOptions, browserTaskOptions, "browserConfig.translationOptions 保持 camelCase 任务参数，不被 developerConfig.translationOptions 覆写");
  assert.deepEqual(sent.developerConfig.translationOptions, config.translationOptions);
  assert.deepEqual(sent.renderConfig, config.renderConfig);
  await desktop.loadPersistedConfig();
  assert.deepEqual(persisted.loadDeveloperStoredConfig(), config);
  assert.equal(persisted.loadBrowserStoredConfig().ocrProvider, "local_test");
  assert.equal(persisted.loadBrowserStoredConfig().url, config.url);
  assert.deepEqual(persisted.loadBrowserStoredConfig().translationOptions, browserTaskOptions);
  assert.deepEqual(persisted.loadBrowserStoredConfig().renderConfig, config.renderConfig);
  const runtime = storage.buildRuntimeConfig(browser, {});
  assert.equal(runtime.model, config.model);
  assert.equal(runtime.baseUrl, config.baseUrl);
  assert.equal(runtime.url, config.url);
  assert.deepEqual(runtime.renderConfig, config.renderConfig);
  assert.equal(resolveReaderAiConfig({ browserConfig: browser, developerConfig: config }).url, config.url);
});

test("normalization validates bad values, migrates legacy enums and dialog save retains advanced options", () => {
  const valid = normalize(config);
  assert.equal(valid.workers, 0);
  assert.equal(valid.translationTimeoutSeconds, 180);
  assert.equal(valid.processTimeoutSeconds, 2400);
  const invalid = normalize({ url: "invalid", temperature: 3, topP: -1, maxRetries: -1, reasoningEffort: "bad", translationMode: "bad", contextMode: "full", glossaryMode: "none" });
  assert.equal(invalid.url, "");
  assert.equal(invalid.temperature, 0.2);
  assert.equal(invalid.topP, 1);
  assert.equal(invalid.maxRetries, 2);
  assert.equal(invalid.translationMode, "sci");
  assert.equal(invalid.reasoningEffort, "auto");
  assert.equal(invalid.contextMode, "all");
  assert.equal(invalid.glossaryMode, "off");
  const updated = buildDeveloperConfigFromDialog({ currentConfig: valid, values: { workflow: "book", timeoutSeconds: 60 }, normalizeWorkflow: (v) => v });
  assert.equal(updated.url, config.url);
  assert.deepEqual(updated.renderConfig, config.renderConfig);
  assert.equal(updated.translationTimeoutSeconds, 60);
  assert.equal(updated.processTimeoutSeconds, 2400);
  const render = buildRenderPayload({ developerConfig: { renderConfig: { sourceCleanupStrategy: "typst_fill", bodyLeadingFactor: 1.2 } }, constants: {} });
  assert.equal(render.source_cleanup_strategy, "typst_fill");
  assert.equal(render.body_leading_factor, 1.2);
  assert.equal(Object.hasOwn(render, "sourceCleanupStrategy"), false);
});

test("glossary column headers match inputs; TXT template starts a new data row", async () => {
  const React = await import("react");
  const { renderToStaticMarkup } = await import("react-dom/server");
  const { GlossaryEditor } = await import("../src/pages/home/features/glossaries/GlossaryEditor.jsx");
  const { TXT_TEMPLATE } = await import("../src/pages/home/features/glossaries/GlossaryImportPanel.jsx");
  const markup = renderToStaticMarkup(React.createElement(GlossaryEditor, {
    entries: [{ source: "source", target: "译文", note: "备注内容", context: "语境内容", level: "canonical", match_mode: "exact" }],
    onFieldChange() {}, onRemoveRow() {},
  }));
  const wrapper = document.createElement("div");
  wrapper.innerHTML = markup;
  const headers = [...wrapper.querySelectorAll("th")].map((node) => node.textContent);
  const cells = [...wrapper.querySelectorAll("tbody tr td")];
  assert.equal(cells[headers.indexOf("备注")].querySelector("input").value, "备注内容");
  assert.equal(cells[headers.indexOf("语境")].querySelector("input").value, "语境内容");
  const rows = TXT_TEMPLATE.trim().split("\n").map((row) => row.split("\t"));
  assert.equal(rows[0].length, 3);
  assert.equal(rows[1][0], "ab initio");
  assert.ok(rows.every((row) => row.length === 3));
});

test("bookshelf assembles full payload and awaits preflight before sending", async () => {
  const { createLibraryController } = await import("../src/pages/home/features/library/domain/controller.js");
  const savedFetch = globalThis.fetch;
  let sentBody;
  let preflight = false;
  const base = { ocr: { provider: "paddle" }, translation: { url: config.url }, render: { source_cleanup_strategy: "typst_fill" }, runtime: { timeout_seconds: 2400 } };
  const controller = createLibraryController({
    buildTranslateConfig: () => base,
    beforeTranslate: async (payload) => {
      assert.deepEqual(payload.render, base.render);
      assert.deepEqual(payload.runtime, base.runtime);
      assert.equal(payload.translation.glossary_id, "selected-glossary");
      preflight = true;
    },
  });
  globalThis.fetch = async (_url, options) => {
    assert.equal(preflight, true);
    sentBody = JSON.parse(options.body);
    return new Response(JSON.stringify({ data: { job_id: "library-job" } }), { headers: { "Content-Type": "application/json" } });
  };
  try {
    await controller.translateDocument("library-document", { translation: { glossary_id: "selected-glossary" } });
    assert.deepEqual(sentBody.render, base.render);
    assert.deepEqual(sentBody.runtime, base.runtime);
    assert.equal(sentBody.translation.url, config.url);
    const blocked = createLibraryController({ beforeTranslate: async () => { throw new Error("余额不足"); } });
    await assert.rejects(blocked.translateDocument("blocked"), /余额不足/);
  } finally {
    globalThis.fetch = savedFetch;
  }
});

test("bookshelf glossary selector renders global, off and saved glossary choices", async () => {
  const React = await import("react");
  const { renderToStaticMarkup } = await import("react-dom/server");
  const { BookTranslateLaunchForm } = await import("../src/pages/home/features/library/detail/panels/BookTranslateLaunchForm.jsx");
  const wrapper = document.createElement("div");
  wrapper.innerHTML = renderToStaticMarkup(React.createElement(BookTranslateLaunchForm, {
    canTranslate: true, rangeOn: false, startPage: "1", endPage: "5",
    glossaryId: "selected", glossaries: [{ glossary_id: "selected", name: "术语库" }],
    onRangeOnChange() {}, onStartPageChange() {}, onEndPageChange() {}, onTranslate() {},
  }));
  const select = wrapper.querySelector('select[aria-label="翻译术语表"]');
  assert.equal(select.value, "selected");
  assert.deepEqual([...select.options].map((option) => option.value), ["", "__off__", "selected"]);
  assert.equal(select.selectedOptions[0].textContent, "术语库");
});

test("homepage submission 409 follows active derived job through normal success handling", async () => {
  const { runSubmitFlow } = await import("../src/js/features/app-actions/submit-flow.js");
  let polled;
  const result = await runSubmitFlow({
    workflow: "book", uploadId: "upload-test", desktopMode: false,
    configPort: { isMock: () => false }, workflowNeedsUpload: () => true,
    workflowNeedsCredentials: () => true, hasBrowserCredentials: () => true,
    validateBeforeSubmit: () => true, ensureOcrCredentialsReady: async () => true,
    currentBudgetState: () => ({ visible: false }), setText() {},
    collectRunPayload: () => ({}),
    submitJobRequest: async () => { throw Object.assign(new Error("conflict"), { status: 409, code: "derived_job_active", details: { active_job_id: "active-job" } }); },
    startJobPolling: (id) => { polled = id; },
  });
  assert.equal(result.status, "submitted");
  assert.equal(polled, "active-job");
});

test("jobs and bookshelf POST send all options and Idempotency-Key; 409 selects active derived job", async () => {
  const savedFetch = globalThis.fetch;
  const calls = [];
  globalThis.fetch = async (url, options) => {
    calls.push({ url, options, payload: JSON.parse(options.body) });
    return new Response(JSON.stringify({ data: { job_id: "job-test" } }), { headers: { "Content-Type": "application/json" } });
  };
  try {
    const normalized = normalize(config);
    const payload = {
      workflow: "book", source: { upload_id: "upload-test" },
      ocr: { provider: "paddle", paddle_token: "test" },
      translation: buildTranslationPayload({ developerConfig: normalized, modelApiKey: "test-key", constants: {} }),
      render: buildRenderPayload({ developerConfig: normalized, constants: {} }),
      runtime: { timeout_seconds: normalized.processTimeoutSeconds },
    };
    await submitJobRequest("/api/v1", payload);
    await translateDocument("/api/v1", "document-test", payload);
    for (const call of calls) {
      assert.ok(new Headers(call.options.headers).get("Idempotency-Key"));
      assert.deepEqual(call.payload, JSON.parse(JSON.stringify(payload)));
      assert.equal(call.payload.translation.url, config.url);
      assert.equal(call.payload.translation.context_mode, "off");
      assert.equal(call.payload.translation.workers, 0);
      assert.equal(call.payload.runtime.timeout_seconds, 2400);
    }
    globalThis.fetch = async () => new Response(JSON.stringify({
      error: { code: "derived_job_active", details: { active_job_id: "existing-job" } },
    }), { status: 409, headers: { "Content-Type": "application/json" } });
    assert.equal((await translateDocument("/api/v1", "document-test", payload)).job_id, "existing-job");
    globalThis.fetch = async () => new Response(JSON.stringify({ error: { code: "unrelated" } }), { status: 409, headers: { "Content-Type": "application/json" } });
    await assert.rejects(translateDocument("/api/v1", "document-test", payload));
  } finally {
    globalThis.fetch = savedFetch;
  }
});

test("credential save waits for task options disk write before resolving in browser and desktop", async () => {
  const values = { paddleToken: "ocr", mineruToken: "", ocrOptions: {}, modelApiKey: "key", modelName: "model", modelBaseUrl: "https://proxy.example", modelUrl: config.url };
  for (const save of [persistBrowserCredentialsFromDialog, persistDesktopCredentialsFromDialog]) {
    let release;
    let entered;
    const started = new Promise((resolve) => { entered = resolve; });
    const disk = new Promise((resolve) => { release = resolve; });
    let finished = false;
    const saving = save({
      values, currentOcrProvider: () => "paddle", applyCredentialInputs: () => {},
      saveBrowserStoredConfig: () => {}, saveDesktopConfig: async () => {},
      saveTaskOptions: async () => { entered(); await disk; },
    }).then(() => { finished = true; });
    await started;
    assert.equal(finished, false);
    release();
    await saving;
    assert.equal(finished, true);
  }
});

test("partial Desktop IPC responses retain browser fields from the submitted snapshot", async () => {
  const originalSave = bridge.saveDesktopConfig;
  bridge.saveDesktopConfig = async () => ({ firstRunCompleted: true });
  try {
    const browserConfig = { ...config, modelApiKey: "partial-key", ocrProvider: "local_test", translationOptions: browserTaskOptions };
    const result = await desktop.savePersistedDesktopConfig({ browserConfig, developerConfig: config });
    assert.equal(result.browserConfig.modelApiKey, "partial-key");
    assert.equal(result.browserConfig.url, config.url);
    assert.deepEqual(result.browserConfig.renderConfig, config.renderConfig);
    assert.deepEqual(result.browserConfig.translationOptions, browserTaskOptions);
    assert.deepEqual(result.developerConfig.translationOptions, config.translationOptions);
  } finally {
    bridge.saveDesktopConfig = originalSave;
  }
});

test.after(() => { dom.window.close(); rmSync(root, { recursive: true, force: true }); });

test("Phase 1 panel sections survive real Desktop IPC without overwriting camelCase browserConfig.translationOptions", async () => {
  const { RENDER_DEFAULTS, RENDER_FIELD_ALIASES } = await import("../src/js/config/capability-options.js");
  const renderConfig = { ...RENDER_DEFAULTS, engine: "rpr_fit", rprFontWeight: 400,
    tocMode: "replace", symbolReplace: false, bodyLeadingFactor: 1.25 };
  const translationOptions = { engine: "agent", agent_structure: "page", read_first: false, review: false,
    tables: "agent", toc: "agent", toc_context: "model", repair_profile: "quality" };
  await persisted.savePersistedBrowserStoredConfig({ modelApiKey: "test-key", translationOptions: browserTaskOptions });
  await persisted.savePersistedDeveloperStoredConfig({ ...config, renderConfig, translationOptions });
  const reloaded = await desktop.loadPersistedConfig();
  for (const section of [reloaded.browserConfig, reloaded.developerConfig, reloaded.runtimeConfig]) {
    assert.deepEqual(section.renderConfig, renderConfig);
  }
  assert.deepEqual(reloaded.developerConfig.translationOptions, translationOptions);
  assert.deepEqual(reloaded.browserConfig.translationOptions, browserTaskOptions);
  const payload = buildRenderPayload({ developerConfig: normalize(reloaded.developerConfig), constants: {} });
  for (const [key, alias] of Object.entries(RENDER_FIELD_ALIASES)) assert.equal(payload[alias], renderConfig[key], alias);
});
