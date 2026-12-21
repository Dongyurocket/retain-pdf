import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://localhost/index.html" });
for (const key of ["window", "document", "HTMLElement", "HTMLInputElement", "HTMLSelectElement", "HTMLTextAreaElement",
  "CustomEvent", "Event", "KeyboardEvent", "MouseEvent", "Node", "MutationObserver", "NodeFilter"]) {
  Object.defineProperty(globalThis, key, { value: dom.window[key], writable: true, configurable: true });
}
globalThis.localStorage = dom.window.localStorage;
globalThis.requestAnimationFrame = (fn) => setTimeout(fn, 0);
globalThis.cancelAnimationFrame = clearTimeout;
globalThis.getComputedStyle = dom.window.getComputedStyle.bind(dom.window);
globalThis.IS_REACT_ACT_ENVIRONMENT = false;

const React = await import("react");
const { createRoot } = await import("react-dom/client");
const { buildOcrPayload } = await import("../src/js/features/workflow/payload.js");
const { syncCredentialDialogFields } = await import("../src/js/features/credentials/dialog-sync.js");
const { readCredentialDialogValues, buildTaskOptionsFromDialogValues } = await import("../src/js/features/credentials/dialog-values.js");
const { DEFAULT_BATCH_SIZE } = await import("../src/js/config/workflow-defaults.js");
const { normalizeRenderConfig, normalizeTranslationOptions } = await import("../src/js/config/capability-options.js");
const { normalizeOcrOptions } = await import("../src/js/config/providers.js");
const { buildDeveloperConfigWithDefaults } = await import("../src/js/features/workflow/rules.js");
const { HomeServicesProvider } = await import("../src/pages/home/home-services-context.js");
const { HomeApp } = await import("../src/pages/home/HomeApp.jsx");
const { createHomeComposition } = await import("../src/pages/home/composition.js");

async function until(predicate) {
  const end = Date.now() + 4000;
  while (Date.now() < end) {
    if (predicate()) return;
    await new Promise((resolve) => setTimeout(resolve, 10));
  }
  assert.fail("条件未在限时内满足");
}

test("Batch A: paddle_api_url stays empty when omitted so backend auto-chunking and >100MB exemption trigger", () => {
  const payload = buildOcrPayload({
    pageRanges: "1-5",
    ocrProvider: "paddle",
    ocrToken: "tok",
    ocrOptions: { paddle: { paddleApiUrl: "" } },
    defaultPaddleApiUrl: () => "",
    constants: {},
  });
  assert.equal(payload.paddle_api_url, "");
  assert.doesNotMatch(String(payload.paddle_api_url), /paddleocr\.aistudio-app\.com/);
});

test("Batch A: clearing customRulesText to empty string does not resurrect legacy translationOptions rules", () => {
  const customRulesInput = { value: "initial" };
  syncCredentialDialogFields({
    credentials: {
      ocrProvider: "paddle",
      ocrOptions: { paddle: { paddleModel: "PaddleOCR-VL-1.8" } },
      translationOptions: { customRulesText: "旧规则不应复活" },
    },
    taskOptions: { customRulesText: "" },
    elementsPort: {
      elements: () => ({ customRulesInput, optionInputs: {} }),
      syncOcrProviderControls: () => {},
    },
  });
  assert.equal(customRulesInput.value, "", "taskOptions.customRulesText === '' 必须覆盖旧规则，不回退");

  // When taskOptions.customRulesText is undefined, fall back to credentials.translationOptions.
  syncCredentialDialogFields({
    credentials: {
      ocrProvider: "paddle",
      ocrOptions: {},
      translationOptions: { customRulesText: "来自旧凭据的规则" },
    },
    taskOptions: {},
    elementsPort: {
      elements: () => ({ customRulesInput, optionInputs: {} }),
      syncOcrProviderControls: () => {},
    },
  });
  assert.equal(customRulesInput.value, "来自旧凭据的规则");
});

test("Batch A: saving API settings without moved translation policy inputs preserves developerConfig fields", () => {
  const values = readCredentialDialogValues({
    elementsPort: {
      elements: () => ({
        workersSelect: { value: "4" },
        timeoutSelect: { value: "180" },
        maxRetriesSelect: { value: "3" },
        reasoningEffortSelect: { value: "medium" },
        temperatureSelect: { value: "0.2" },
        topPSelect: { value: "1.0" },
      }),
    },
  });
  assert.equal(values.customRulesText, undefined);
  assert.equal(values.translationMode, undefined);
  assert.equal(values.mathMode, undefined);
  assert.equal(values.contextMode, undefined);
  assert.equal(values.glossaryMode, undefined);
  const taskPatch = buildTaskOptionsFromDialogValues({ values, defaultModelBaseUrl: () => "https://api.deepseek.com/v1" });
  assert.equal("customRulesText" in taskPatch, false, "保存 API 设置不得覆盖翻译与 Agent 的自定义规则");
  assert.equal("translationMode" in taskPatch, false);
  assert.equal("mathMode" in taskPatch, false);
  assert.equal("contextMode" in taskPatch, false);
  assert.equal("glossaryMode" in taskPatch, false);
  assert.equal(taskPatch.workers, 4);
  assert.equal(taskPatch.timeoutSeconds, 180);
  assert.equal(taskPatch.maxRetries, 3);
});

test("Batch A: DEFAULT_BATCH_SIZE aligns to 1 and Paddle VL-1.8 layout_split_formula defaults checked in dialog-sync", () => {
  assert.equal(DEFAULT_BATCH_SIZE, 1);
  const layoutSplitCheckbox = { type: "checkbox", checked: false, dataset: { optionPresent: "false" } };
  const mergeTablesCheckbox = { type: "checkbox", checked: true, dataset: { optionPresent: "false" } };
  syncCredentialDialogFields({
    credentials: {
      ocrProvider: "paddle",
      ocrOptions: { paddle: { paddleModel: "PaddleOCR-VL-1.8" } },
    },
    taskOptions: {},
    elementsPort: {
      elements: () => ({
        optionInputs: {
          paddle: {
            layout_split_formula: layoutSplitCheckbox,
            merge_tables: mergeTablesCheckbox,
          },
        },
      }),
      syncOcrProviderControls: () => {},
    },
  });
  assert.equal(layoutSplitCheckbox.checked, true, "VL-1.8 未保存时 layout_split_formula 默认勾选");
  assert.equal(layoutSplitCheckbox.dataset.optionPresent, "false");
  assert.equal(mergeTablesCheckbox.checked, false, "VL-1.8 未保存时跨页合表默认关闭");

  // Explicit false overrides default checked state.
  syncCredentialDialogFields({
    credentials: {
      ocrProvider: "paddle",
      ocrOptions: { paddle: { paddleModel: "PaddleOCR-VL-1.8", layout_split_formula: false } },
    },
    taskOptions: {},
    elementsPort: {
      elements: () => ({ optionInputs: { paddle: { layout_split_formula: layoutSplitCheckbox } } }),
      syncOcrProviderControls: () => {},
    },
  });
  assert.equal(layoutSplitCheckbox.checked, false);
  assert.equal(layoutSplitCheckbox.dataset.optionPresent, "true");
});

test("Batch E: 5 removed dead configs and 3 dead cleanup aliases are safely ignored on load", () => {
  const dev = buildDeveloperConfigWithDefaults({
    saved: { translationMode: "precise", classifyBatchSize: 12, compileWorkers: 4 },
    normalizeWorkflow: (v) => v || "book",
    normalizeMathMode: (v) => v || "direct_typst",
    defaults: { workers: 0, batchSize: DEFAULT_BATCH_SIZE, classifyBatchSize: 12, compileWorkers: 0, timeoutSeconds: 1800 },
    defaultModelName: () => "deepseek-flash",
    defaultModelBaseUrl: () => "https://api.deepseek.com/v1",
  });
  assert.equal(dev.translationMode, "sci");
  assert.equal(dev.batchSize, 1);

  const trOpts = normalizeTranslationOptions({ toc_context: "rules", engine: "classic" });
  assert.equal("toc_context" in trOpts, false, "toc_context='rules' 被安全忽略");

  const mineruOpts = normalizeOcrOptions("mineru", { extra_formats: "docx,html", poll_interval: 5 });
  assert.equal("extra_formats" in mineruOpts, false, "MinerU extra_formats 被安全忽略");
  assert.equal(mineruOpts.poll_interval, 5);

  for (const alias of ["bbox_text_strip", "legacy", "redact_restore_formulas"]) {
    const render = normalizeRenderConfig({ sourceCleanupStrategy: alias, compileWorkers: 8 }, true);
    assert.equal(render.sourceCleanupStrategy, "pikepdf_text_strip");
    assert.equal("compileWorkers" in render, false);
  }
});

test("Batch E: SettingsHub exposes exactly one custom rules textarea and zero dead/underscore UI fields", async () => {
  const beforeFetch = globalThis.fetch;
  globalThis.fetch = async (url) => {
    if (String(url).endsWith("/capabilities")) {
      return Response.json({ code: 0, data: { render_engines: { rpr_fit: { available: false, reason: "未安装" } } } });
    }
    return Response.json({ code: 0, data: {} });
  };
  const services = createHomeComposition({
    loadPersistedDeveloperConfig: () => ({}),
    loadPersistedBrowserConfig: () => ({ modelApiKey: "k" }),
    fetchGlossaries: async () => ({ items: [] }),
  });
  services.initialize();
  services.settingsHub.dialogStore.open({ tab: "api" });
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  root.render(React.createElement(HomeServicesProvider, { value: services }, React.createElement(HomeApp, { services })));
  try {
    await until(() => document.querySelector("#app-settings-dialog"));
    const customRulesInputs = document.querySelectorAll('textarea[aria-label="自定义翻译规则"]');
    assert.equal(customRulesInputs.length, 1, "全设置中心仅保留唯一一份自定义翻译规则输入框");
    assert.ok(customRulesInputs[0].closest('[data-settings-panel="translation"]'), "自定义翻译规则归属「翻译与 Agent」Tab");
    const settingsText = document.querySelector("#app-settings-dialog").textContent;
    assert.doesNotMatch(
      settingsText,
      /classify_batch_size|compile_workers|extra_formats|toc_context|bbox_text_strip|redact_restore_formulas|typst_visual|rpr_fit|layout_split_formula/,
      "设置中心界面不直出带下划线内部字段名",
    );
  } finally {
    root.unmount();
    services.dispose();
    host.remove();
    globalThis.fetch = beforeFetch;
  }
});

test("Batch E: build-css.mjs --watch uses non-blocking async spawn rather than spawnSync", () => {
  const src = readFileSync(new URL("../scripts/build-css.mjs", import.meta.url), "utf8");
  const watchBlockMatch = src.match(/if\s*\(watch\)\s*\{([\s\S]*?)\}\s*else\s*\{/);
  assert.ok(watchBlockMatch, "build-css.mjs 包含 watch 分支");
  assert.match(watchBlockMatch[1], /\bspawn\s*\(/, "watch 分支使用异步 spawn");
  assert.doesNotMatch(watchBlockMatch[1], /\bspawnSync\s*\(/, "watch 分支不得使用阻塞的 spawnSync");
});
