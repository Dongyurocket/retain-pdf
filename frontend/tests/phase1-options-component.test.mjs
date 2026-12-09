import test from "node:test";
import assert from "node:assert/strict";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://localhost/index.html" });
for (const key of ["window", "document", "HTMLElement", "HTMLInputElement", "HTMLSelectElement", "CustomEvent",
  "Event", "KeyboardEvent", "MouseEvent", "Node", "MutationObserver", "NodeFilter"]) {
  Object.defineProperty(globalThis, key, { value: dom.window[key], writable: true, configurable: true });
}
globalThis.localStorage = dom.window.localStorage;
globalThis.requestAnimationFrame = (fn) => setTimeout(fn, 0);
globalThis.cancelAnimationFrame = clearTimeout;
globalThis.getComputedStyle = dom.window.getComputedStyle.bind(dom.window);
globalThis.IS_REACT_ACT_ENVIRONMENT = false;
const React = await import("react");
const { createRoot } = await import("react-dom/client");
const { HomeServicesProvider } = await import("../src/pages/home/home-services-context.js");
const { RenderOptionsPanel } = await import("../src/pages/home/features/settings/RenderOptionsPanel.jsx");
const { TranslationOptionsPanel } = await import("../src/pages/home/features/settings/TranslationOptionsPanel.jsx");
const { StageRetryTools } = await import("../src/pages/home/features/status/StageRetryTools.jsx");
const { PageRangeDialog } = await import("../src/pages/home/features/upload/PageRangeDialog.jsx");
const { HomeApp } = await import("../src/pages/home/HomeApp.jsx");
const { StatusCardMain } = await import("../src/pages/home/features/status/StatusCardMain.jsx");
const { EMPTY_STATUS_CARD_SNAPSHOT } = await import("../src/pages/home/features/status/status-card-store.js");
const { createHomeComposition } = await import("../src/pages/home/composition.js");
const { RENDER_DEFAULTS } = await import("../src/js/config/capability-options.js");
const { APP_EVENTS } = await import("../src/js/contracts/app-contract.js");

async function until(predicate) {
  const end = Date.now() + 4000;
  while (Date.now() < end) {
    if (predicate()) return;
    await new Promise((resolve) => setTimeout(resolve, 10));
  }
  assert.fail("组件状态未在限时内更新");
}
const field = (label) => document.querySelector(`[aria-label="${label}"]`);
function click(element) {
  assert.ok(element, "操作目标存在");
  element.dispatchEvent(new dom.window.MouseEvent("mousedown", { bubbles: true, button: 0 }));
  element.dispatchEvent(new dom.window.MouseEvent("click", { bubbles: true }));
}
function select(label, value) {
  const element = field(label);
  element.value = value;
  element.dispatchEvent(new dom.window.Event("change", { bubbles: true }));
}
function input(label, value) {
  const element = field(label);
  Object.getOwnPropertyDescriptor(dom.window.HTMLInputElement.prototype, "value").set.call(element, value);
  element.dispatchEvent(new dom.window.Event("input", { bubbles: true }));
}
function toggle(text) {
  const label = [...document.querySelectorAll("label")].find((element) => element.textContent.includes(text));
  click(label?.querySelector('input[type="checkbox"]'));
}
function submit(selector) {
  document.querySelector(selector).dispatchEvent(new dom.window.Event("submit", { bubbles: true, cancelable: true }));
}
function mount(Component, services, props = {}) {
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  root.render(React.createElement(HomeServicesProvider, { value: services }, React.createElement(Component, props)));
  return () => { root.unmount(); host.remove(); };
}
function composition(config = {}) {
  return createHomeComposition({ loadPersistedDeveloperConfig: () => config,
    loadPersistedBrowserConfig: () => ({ modelApiKey: "test-key" }), fetchGlossaries: async () => ({ items: [] }) });
}
function mockProbe(available, extra) {
  const before = globalThis.fetch;
  let count = 0;
  globalThis.fetch = async (url, options) => {
    if (String(url).endsWith("/capabilities")) {
      count++;
      return Response.json({ code: 0, data: { render_engines: { rpr_fit: {
        available, reason: available ? undefined : "缺少 Node ≥22.8 / rendering-engine", node_version: "24.0.0",
      } } } });
    }
    return extra ? extra(url, options) : Response.json({ code: 0, data: {} });
  };
  return { restore: () => { globalThis.fetch = before; }, count: () => count };
}

test("render panel disables unavailable rpr with a reason, saves all controls and resets defaults", async () => {
  const probe = mockProbe(false);
  const services = composition({ renderConfig: { bodyFontSizeFactor: 0.8 } });
  const stop = mount(RenderOptionsPanel, services);
  try {
    await until(() => document.body.textContent.includes("缺少 Node"));
    assert.equal(field("排版引擎").querySelector('[value="rpr_fit"]').disabled, true);
    assert.equal(probe.count(), 1, "同一面板的探针请求合并");
    select("渲染模式", "dual"); select("底本清理策略", "typst_fill");
    select("目录处理", "replace"); toggle("符号表原位替换");
    input("正文字号系数", "0.87"); input("正文行距系数", "1.2");
    input("中文字体族", "Noto Serif CJK SC"); input("编译并发（0 自动）", "0");
    input("文本框水平收缩", "1"); input("文本框垂直收缩", "2");
    input("密集文本框水平收缩", "3"); input("密集文本框垂直收缩", "4");
    select("PDF 压缩 DPI", "200"); select("字号统一策略", "off");
    await until(() => field("正文字号系数").value === "0.87");
    submit("[data-render-options-panel]");
    await until(() => document.body.textContent.includes("渲染设置已保存"));
    const saved = services.features.workflowFeature.developerConfigWithDefaults().renderConfig;
    assert.deepEqual(saved, { ...RENDER_DEFAULTS, renderMode: "dual", sourceCleanupStrategy: "typst_fill",
      tocMode: "replace", symbolReplace: false, bodyFontSizeFactor: 0.87, bodyLeadingFactor: 1.2,
      typstFontFamily: "Noto Serif CJK SC", fontUnifyMode: "off", pdfCompressDpi: 200,
      innerBboxShrinkX: 1, innerBboxShrinkY: 2, innerBboxDenseShrinkX: 3, innerBboxDenseShrinkY: 4 });
    click([...document.querySelectorAll("button")].find((element) => element.textContent === "恢复默认"));
    await until(() => field("正文字号系数").value === "0.95");
    submit("[data-render-options-panel]");
    await until(() => services.features.workflowFeature.developerConfigWithDefaults().renderConfig.bodyFontSizeFactor === 0.95);
    assert.deepEqual(services.features.workflowFeature.developerConfigWithDefaults().renderConfig, RENDER_DEFAULTS);
  } finally { stop(); services.dispose(); probe.restore(); }
});

test("ready rpr exposes font weight; translation panel saves all three Agents and title policy", async () => {
  const probe = mockProbe(true);
  const services = composition();
  let stop = mount(RenderOptionsPanel, services);
  try {
    await until(() => field("排版引擎")?.querySelector('[value="rpr_fit"]').disabled === false);
    select("排版引擎", "rpr_fit");
    await until(() => field("rpr_fit 正文字重"));
    select("rpr_fit 正文字重", "400");
    submit("[data-render-options-panel]");
    await until(() => services.features.workflowFeature.developerConfigWithDefaults().renderConfig?.rprFontWeight === 400);
    stop(); stop = mount(TranslationOptionsPanel, services);
    await until(() => field("翻译记忆"));
    select("翻译记忆", "broad"); select("专业规则模板", "software_manual");
    select("译后修复", "quality"); toggle("保留原文章节/文档标题不译");
    select("翻译引擎", "agent");
    await until(() => field("Agent 组织方式"));
    select("Agent 组织方式", "page"); toggle("先通读后翻译"); toggle("启用翻译审校");
    toggle("启用表格专项精翻 Agent"); toggle("启用目录与符号表专项 Agent");
    await until(() => field("目录上下文辅助"));
    select("目录上下文辅助", "model");
    input("翻译批大小", "5"); input("分类批大小", "9");
    submit("[data-translation-options-panel]");
    await until(() => document.body.textContent.includes("翻译与 Agent 设置已保存"));
    const latest = services.features.workflowFeature.buildTranslateJobConfig().translation;
    assert.equal(latest.memory_mode, "broad");
    assert.equal(latest.rule_profile_name, "software_manual");
    assert.equal(latest.skip_title_translation, true);
    assert.equal(latest.batch_size, 5); assert.equal(latest.classify_batch_size, 9);
    assert.deepEqual(latest.options, { engine: "agent", agent_structure: "page", read_first: false,
      review: false, tables: "agent", toc: "agent", toc_context: "model", repair_profile: "quality" });
    assert.equal(services.features.workflowFeature.buildTranslateJobConfig().render.rpr_font_weight, 400);
  } finally { stop(); services.dispose(); probe.restore(); }
});

test("settings keeps existing IDs and force-mounted hidden panels while adding two tabs", async () => {
  const probe = mockProbe(false);
  const services = composition();
  services.initialize();
  services.settingsHub.dialogStore.open({ tab: "api" });
  const stop = mount(HomeApp, services, { services });
  try {
    await until(() => document.querySelector("#app-settings-dialog"));
    for (const id of ["app-settings-close-btn", "browser-credentials-save-btn", "glossary-btn"]) assert.ok(document.getElementById(id), id);
    // The current v2 baseline already embeds CredentialsWorkbench and explicitly
    // tests that its old launcher #credentials-btn is absent.
    assert.equal(document.getElementById("credentials-btn"), null);
    for (const tab of ["api", "glossary", "appearance", "update", "translation", "rendering"]) {
      const trigger = document.querySelector(`[data-settings-tab="${tab}"]`);
      assert.ok(trigger, tab);
      click(trigger);
      await until(() => document.querySelector(`[data-settings-panel="${tab}"]`)?.hidden === false);
      for (const panel of document.querySelectorAll("[data-settings-panel]")) {
        assert.equal(panel.hidden, panel.dataset.settingsPanel !== tab);
      }
    }
  } finally { stop(); services.dispose(); probe.restore(); }
});

test("in-place render form reads original settings and emits only edits; latest translation clears old optional values", async () => {
  const probe = mockProbe(true, async () => Response.json({ code: 0, data: {
    request_payload: { render: { engine: "typst", body_font_size_factor: 0.82,
      body_leading_factor: 1.17, toc_mode: "replace", symbol_replace: true } },
  } }));
  const services = composition({ url: "", translationOptions: { engine: "agent", tables: "agent", toc: "agent" } });
  const events = [];
  const listener = (event) => events.push(event.detail);
  document.addEventListener(APP_EVENTS.retryStage, listener);
  let stop = mount(StageRetryTools, services, { stage: "render", jobId: "original" });
  try {
    await until(() => document.querySelector(".status-stage-retry-btn"));
    click(document.querySelector(".status-stage-retry-btn"));
    await until(() => field("正文字号系数")?.value === "0.82");
    assert.equal(field("目录处理").value, "replace");
    input("正文行距系数", "1.3"); toggle("符号表原位替换");
    submit('[aria-describedby="render-retry-description"] form');
    await until(() => events.length === 1);
    assert.deepEqual(events[0], { stage: "render", jobId: "original", createNewJob: false,
      overrides: { render: { body_leading_factor: 1.3, symbol_replace: false } } });
    stop(); stop = mount(StageRetryTools, services, { stage: "translation", jobId: "original" });
    await until(() => document.querySelector(".status-stage-retry-btn"));
    click(document.querySelector(".status-stage-retry-btn"));
    assert.equal(events[1].overrides.translation.url, "");
    assert.equal(events[1].overrides.translation.reasoning_effort, null);
    assert.equal(events[1].overrides.translation.options.engine, "agent");
    assert.equal(events[1].jobId, "original");
  } finally { stop(); services.dispose(); probe.restore(); document.removeEventListener(APP_EVENTS.retryStage, listener); }
});

test("upload dialog applies one-shot mode/engine/glossary/workflow and clears them for the next upload", async () => {
  const probe = mockProbe(false);
  const services = composition({ glossaryId: "global-glossary" });
  services.workflowViewActions.setDeveloperGlossaryOptions?.([]);
  services.uploadViewActions.patch({ pageRangeDialogOpen: true });
  const stop = mount(PageRangeDialog, services);
  try {
    await until(() => field("本次翻译模式"));
    select("本次翻译模式", "precise"); select("本次排版引擎", "typst");
    const glossary = document.querySelector("#job-glossary-id");
    glossary.value = ""; glossary.dispatchEvent(new Event("change", { bubbles: true }));
    toggle("仅翻译暂不渲染");
    await until(() => services.features.workflowFeature.getTaskOverrides().workflow === "translate");
    const payload = services.features.workflowFeature.collectRunPayload();
    assert.equal(payload.workflow, "translate"); assert.equal(payload.translation.mode, "precise");
    assert.equal(payload.translation.glossary_id, ""); assert.equal(payload.render, undefined);
    assert.equal(services.features.workflowFeature.buildTranslateJobConfig().translation.glossary_id, "global-glossary");
    services.ports.uploadStatePort.setUpload({ uploadId: "next" });
    assert.deepEqual(services.features.workflowFeature.getTaskOverrides(), {});
  } finally { stop(); services.dispose(); probe.restore(); }
});

test("main status exposes thorough rerun and emits OCR plus forceFullReprocess", async () => {
  const services = composition();
  services.statusCard.store.actions.setSnapshot({ ...EMPTY_STATUS_CARD_SNAPSHOT,
    jobId: "rerun-source", status: "succeeded", stageKey: "done",
    stageRetryActions: { ocr: { stage: "ocr", canRetry: true } } });
  const stop = mount(StatusCardMain, services);
  const events = [];
  const listener = (event) => events.push(event.detail);
  document.addEventListener(APP_EVENTS.retryStage, listener);
  try {
    await until(() => document.querySelector("[data-force-full-reprocess]"));
    click(document.querySelector("[data-force-full-reprocess]"));
    assert.deepEqual(events, [{ stage: "ocr", jobId: "rerun-source", forceFullReprocess: true }]);
  } finally { stop(); services.dispose(); document.removeEventListener(APP_EVENTS.retryStage, listener); }
});
