import test from "node:test";
import assert from "node:assert/strict";
import { JSDOM } from "jsdom";

const dom = new JSDOM("", { url: "http://localhost/" });
globalThis.window = dom.window;
globalThis.document = dom.window.document;
globalThis.CustomEvent = dom.window.CustomEvent;
const { RENDER_DEFAULTS, RENDER_FIELD_ALIASES, normalizeRenderConfig } = await import("../src/js/config/capability-options.js");
const { buildRenderPayload, buildTranslationPayload } = await import("../src/js/features/workflow/payload.js");
const { buildDeveloperConfigWithDefaults } = await import("../src/js/features/workflow/rules.js");
const storage = await import("../src/js/config/storage.js");
const { submitJobRequest } = await import("../src/js/api/jobs-submit.js");
const { retryJobStage } = await import("../src/js/api/jobs-actions.js");
const { translateDocument } = await import("../src/js/api/documents.js");
const { createHomeComposition } = await import("../src/pages/home/composition.js");
const { APP_EVENTS } = await import("../src/js/contracts/app-contract.js");

const renderConfig = {
  ...RENDER_DEFAULTS, engine: "rpr_fit", renderMode: "dual", sourceCleanupStrategy: "typst_fill",
  typstFontFamily: "Noto Serif CJK SC", fontUnifyMode: "off", bodyFontSizeFactor: 0.88,
  bodyLeadingFactor: 1.25, pdfCompressDpi: 200,
  tocMode: "replace", symbolReplace: false, rprFontWeight: 400,
  innerBboxShrinkX: 1, innerBboxShrinkY: 2, innerBboxDenseShrinkX: 3, innerBboxDenseShrinkY: 4,
};
const translationOptions = {
  engine: "agent", agent_structure: "page", read_first: false, review: "split",
  tables: "agent", toc: "agent", toc_context: "model", repair_profile: "quality",
};
const config = { model: "vision-model", url: "https://model.example/chat", baseUrl: "https://model.example",
  memoryMode: "broad", ruleProfileName: "software_manual", translateTitles: false, customRulesText: "keep code",
  batchSize: 5, classifyBatchSize: 9, renderConfig, translationOptions };
function normalize(saved) {
  return buildDeveloperConfigWithDefaults({ saved, normalizeWorkflow: (v) => v || "book",
    normalizeMathMode: (v) => v || "direct_typst", defaults: { workers: 0, batchSize: 8, classifyBatchSize: 12 },
    defaultModelName: () => "default", defaultModelBaseUrl: () => "https://example.com" });
}

test("all rendering fields and Agent settings survive Web storage and reach grouped payloads", () => {
  storage.writeDeveloperStoredConfig(config);
  storage.writeBrowserStoredConfig(config);
  const restored = normalize(storage.readDeveloperStoredConfig());
  const runtime = storage.buildRuntimeConfig(storage.readBrowserStoredConfig(), storage.readDeveloperStoredConfig());
  assert.deepEqual(runtime.renderConfig, renderConfig);
  assert.deepEqual(runtime.translationOptions, translationOptions);
  const render = buildRenderPayload({ developerConfig: restored, constants: {} });
  for (const [key, apiKey] of Object.entries(RENDER_FIELD_ALIASES)) assert.equal(render[apiKey], renderConfig[key], apiKey);
  const translation = buildTranslationPayload({ developerConfig: restored, constants: {} });
  assert.deepEqual(translation.options, translationOptions);
  assert.equal(translation.memory_mode, "broad");
  assert.equal(translation.rule_profile_name, "software_manual");
  assert.equal(translation.skip_title_translation, true);
  assert.equal(translation.batch_size, 5);
  assert.equal(translation.classify_batch_size, 9);
  const aliased = Object.fromEntries(Object.entries(RENDER_FIELD_ALIASES).map(([key, alias]) => [alias, renderConfig[key]]));
  assert.deepEqual(normalizeRenderConfig(aliased), renderConfig);
  assert.equal(buildRenderPayload({ developerConfig: { renderConfig: { symbolReplace: false } }, constants: {} }).symbol_replace, false);
  // Dead render options and legacy cleanup aliases are safely ignored on load.
  for (const deadAlias of ["bbox_text_strip", "legacy", "redact_restore_formulas"]) {
    assert.equal(normalizeRenderConfig({ sourceCleanupStrategy: deadAlias, compileWorkers: 4 }, true).sourceCleanupStrategy, "pikepdf_text_strip");
    assert.equal("compileWorkers" in normalizeRenderConfig({ compileWorkers: 4 }, true), false);
  }
});

test("upload overrides are scoped to one upload and latest translation uses global settings", async () => {
  const services = createHomeComposition({
    fetchGlossaries: async () => ({ items: [] }), loadPersistedDeveloperConfig: () => config,
    loadPersistedBrowserConfig: () => ({ modelApiKey: "test-key" }),
  });
  const feature = services.features.workflowFeature;
  feature.setTaskOverrides({ translationMode: "fast", glossaryId: "", renderConfig: { engine: "typst" }, workflow: "translate" });
  assert.equal(feature.collectRunPayload().workflow, "translate");
  assert.equal(feature.collectRunPayload().translation.mode, "fast");
  assert.equal(feature.collectRunPayload().render, undefined);
  assert.equal(feature.buildTranslateJobConfig().render.engine, "rpr_fit");
  assert.deepEqual(feature.buildTranslateJobConfig().translation.options, translationOptions);
  feature.setTaskOverrides({ workflow: "book", translationMode: undefined });
  assert.equal(feature.collectRunPayload().translation.mode, "sci");
  assert.equal(feature.collectRunPayload().render.engine, "typst");
  // New upload invalidates all one-shot fields, without touching global config.
  services.ports.uploadStatePort.setUpload({ uploadId: "another-upload" });
  assert.deepEqual(feature.getTaskOverrides(), {});
  assert.equal(feature.collectRunPayload().render.engine, "rpr_fit");
  await feature.saveConfiguration({ memoryMode: "off", renderConfig: { ...renderConfig, engine: "typst" } });
  assert.equal(feature.developerConfigWithDefaults().memoryMode, "off");
  assert.deepEqual(feature.developerConfigWithDefaults().translationOptions, translationOptions);
  services.dispose();
});

test("rpr readiness gates job and library submission; in-place retry retains overrides and idempotency", async () => {
  const previousFetch = globalThis.fetch;
  let available = false;
  const calls = [];
  globalThis.fetch = async (url, options = {}) => {
    calls.push({ url: String(url), options });
    if (String(url).endsWith("/capabilities")) return Response.json({ code: 0, data: {
      render_engines: { rpr_fit: { available, reason: "需要 Node ≥22.8" } },
    } });
    return Response.json({ code: 0, data: { job_id: "same-job", status: "queued" } });
  };
  try {
    const payload = { workflow: "book", source: { upload_id: "u" }, render: { engine: "rpr_fit" } };
    await assert.rejects(submitJobRequest("/api/v1", payload), /Node/);
    await assert.rejects(translateDocument("/api/v1", "d", payload), /Node/);
    assert.equal(calls.filter((c) => c.options.method === "POST").length, 0);
    available = true;
    await submitJobRequest("/api/v1", payload);
    const overrides = { render: { engine: "rpr_fit", toc_mode: "replace", symbol_replace: false, rpr_font_weight: 400 } };
    await retryJobStage("same-job", "/api/v1", "render", { create_new_job: false, overrides });
    const request = calls.find((c) => c.url.endsWith("/retry-stage"));
    assert.deepEqual(JSON.parse(request.options.body), { stage: "render", create_new_job: false, overrides });
    assert.ok(request.options.headers["Idempotency-Key"] || request.options.headers["idempotency-key"]);
  } finally { globalThis.fetch = previousFetch; }
});

test("retry event bridge passes explicit in-place and latest-setting overrides", () => {
  const requests = [];
  const services = createHomeComposition({ fetchGlossaries: async () => ({ items: [] }),
    loadPersistedDeveloperConfig: () => ({}), loadPersistedBrowserConfig: () => ({}) });
  services.features.jobRuntimeFeature.retryStage = (...args) => requests.push(args);
  services.initialize();
  const overrides = { render: { symbol_replace: false } };
  dom.window.document.dispatchEvent(new dom.window.CustomEvent(APP_EVENTS.retryStage, {
    detail: { stage: "render", jobId: "j", createNewJob: false, overrides },
  }));
  assert.deepEqual(requests[0], ["render", { jobId: "j", forceFullReprocess: false, createNewJob: false, overrides }]);
  services.dispose();
});

test("original-parameter render retries also check the original rpr engine and do not silently fall back", async () => {
  const originalFetch = globalThis.fetch;
  let posts = 0;
  globalThis.fetch = async (url, options = {}) => {
    if (options.method === "POST") posts++;
    if (String(url).endsWith("/capabilities")) return Response.json({ code: 0, data: {
      render_engines: { rpr_fit: { available: false, reason: "引擎依赖尚未安装" } },
    } });
    return Response.json({ code: 0, data: { request_payload: { render: { engine: "rpr_fit" } } } });
  };
  try {
    await assert.rejects(retryJobStage("original-rpr", "/api/v1", "render", { create_new_job: false }), /尚未安装/);
    await assert.rejects(retryJobStage("original-rpr", "/api/v1", "render",
      { create_new_job: false, overrides: { render: { body_font_size_factor: 0.9 } } }), /尚未安装/);
    assert.equal(posts, 0);
  } finally { globalThis.fetch = originalFetch; }
});

test("full retry sends complete sections and reuses keys only for interrupted submissions", async () => {
  const { createServer } = await import("node:http");
  const previousFetch = globalThis.fetch;
  const requests = [];
  const server = createServer(async (request, response) => {
    let body = "";
    for await (const chunk of request) body += chunk;
    requests.push({ body: JSON.parse(body), key: request.headers["idempotency-key"] });
    if (requests.length === 1) return response.destroy();
    response.setHeader("content-type", "application/json");
    response.end(JSON.stringify({ code: 0, data: { job_id: "derived" } }));
  });
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  try {
    const prefix = "/api/v1";
    globalThis.fetch = (url, init) => previousFetch(
      "http://127.0.0.1:" + server.address().port + new URL(url, "http://localhost").pathname, init,
    );
    const overrides = { ocr: { page_ranges: "5-7", options: { merge_tables: false } },
      translation: { glossary_id: "", options: {} }, render: { engine: "typst" } };
    const run = () => retryJobStage("original", prefix, "ocr", {
      mode: "current_settings", force_full_reprocess: true, overrides,
    });
    await assert.rejects(run());
    await run();
    await run();
    assert.deepEqual(requests[1].body.overrides, overrides);
    assert.ok(requests[0].key);
    assert.equal(requests[0].key, requests[1].key);
    assert.notEqual(requests[1].key, requests[2].key);
  } finally {
    globalThis.fetch = previousFetch;
    server.close();
  }
});
