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
    assert.doesNotMatch(document.body.textContent, /rpr_fit|scan_ocr/);
    assert.match(field("排版引擎").querySelector('[value="typst"]').textContent, /默认，稳定推荐/);
    assert.match(field("排版引擎").querySelector('[value="rpr_fit"]').textContent, /精准排版引擎（实验性，不可用）/);
    const probeDetails = document.querySelector(".render-probe-details");
    assert.ok(probeDetails, "rpr_fit 未就绪提示合并为单层折叠区");
    assert.match(probeDetails.querySelector("summary").textContent, /精准排版引擎未就绪.*查看原因/);
    assert.match(probeDetails.textContent, /当前使用 Typst/);
    assert.match(probeDetails.textContent, /缺少 Node/);
    assert.match(field("正文字号系数").closest("label").textContent, /默认 0\.95/);
    assert.equal(document.querySelectorAll(".render-shrink-grid input[type='number']").length, 4);
    assert.equal(probe.count(), 1, "同一面板的探针请求合并");
    assert.equal(field("编译并发数"), null, "已移除无效的编译并发数控件");
    assert.deepEqual(
      [...field("渲染模式").options].map((option) => option.value),
      ["auto", "dual", "overlay"],
      "主渲染模式收敛为三档清晰选项",
    );
    assert.deepEqual(
      [...field("指定重排模式").options].map((option) => option.value),
      ["", "typst", "typst_visual"],
      "typst/typst_visual 收进高级参数",
    );
    select("渲染模式", "dual"); select("底本清理策略", "typst_fill");
    select("目录处理", "replace"); toggle("符号表原位替换");
    input("正文字号系数", "0.87"); input("正文行距系数", "1.2");
    input("正文中文字体", "Noto Serif CJK SC");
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
    await until(() => field("精准排版正文字重"));
    assert.equal(field("渲染模式").querySelector('[value="dual"]').disabled, true, "精准排版模式下禁用双语对照");
    assert.equal(field("底本清理策略").disabled, true, "精准排版模式下置灰底本清理策略");
    assert.equal(field("文本框水平收缩").disabled, true, "精准排版模式下置灰文本框收缩参数");
    assert.match(document.body.textContent, /仅支持思源宋体.*不支持双语对照/);
    select("精准排版正文字重", "400");
    submit("[data-render-options-panel]");
    await until(() => services.features.workflowFeature.developerConfigWithDefaults().renderConfig?.rprFontWeight === 400);
    stop(); stop = mount(TranslationOptionsPanel, services, { onOpenApiTab: () => {} });
    await until(() => field("翻译记忆"));
    assert.ok(document.querySelector(".translation-policy-grid"), "策略字段使用紧凑双列栅格");
    assert.ok(document.querySelector(".translation-advanced-grid"), "高级参数使用双列栅格");
    assert.match(document.body.textContent, /前往「API 设置」/);
    assert.equal(field("分类批大小"), null, "已移除死配置分类批大小");
    assert.deepEqual([...field("翻译模式").options].map((option) => option.value), ["sci", "fast"], "已移除 precise 死选项");
    assert.deepEqual([...field("翻译记忆").options].map((option) => option.value), ["matched", "off"], "翻译记忆精简为两档");
    assert.equal(field("翻译批大小").value, "1", "翻译批大小默认对齐 1");
    select("翻译模式", "fast"); select("公式模式", "placeholder");
    select("前文上下文策略", "all"); select("术语表注入策略", "all");
    select("翻译记忆", "off"); select("专业规则模板", "software_manual");
    select("译后修复", "quality"); toggle("保留原文章节/文档标题不译");
    input("翻译批大小", "5");
    select("翻译引擎", "agent");
    await until(() => field("Agent 组织方式"));
    assert.equal(field("前文上下文策略").disabled, true, "多轮 Agent 模式下置灰上下文策略");
    assert.equal(field("翻译记忆").disabled, true, "多轮 Agent 模式下置灰翻译记忆");
    assert.equal(field("译后修复").disabled, true, "多轮 Agent 模式下置灰译后修复");
    assert.equal(field("翻译批大小").disabled, true, "多轮 Agent 模式下置灰翻译批大小");
    assert.match(document.body.textContent, /先通读整章再逐段翻译/);
    assert.match(document.body.textContent, /对译文做二次审校/);
    select("Agent 组织方式", "page"); toggle("先通读后翻译"); toggle("启用翻译审校");
    toggle("启用表格专项精翻 Agent"); toggle("启用目录与符号表专项 Agent");
    await until(() => field("目录上下文辅助"));
    assert.deepEqual([...field("目录上下文辅助").options].map((option) => option.value), ["off", "model"], "已移除 toc_context=rules 死选项");
    select("目录上下文辅助", "model");
    assert.ok(
      [...document.querySelectorAll(".setting-alert-warning")].some((el) => /多模态模型辅助.*视觉输入/.test(el.textContent)),
      "选择多模态目录辅助时展示视觉模型警告",
    );
    submit("[data-translation-options-panel]");
    await until(() => document.body.textContent.includes("翻译与 Agent 设置已保存"));
    const latest = services.features.workflowFeature.buildTranslateJobConfig().translation;
    assert.equal(latest.mode, "fast");
    assert.equal(latest.math_mode, "placeholder");
    assert.equal(latest.context_mode, "all");
    assert.equal(latest.glossary_mode, "all");
    assert.equal(latest.memory_mode, "off");
    assert.equal(latest.rule_profile_name, "software_manual");
    assert.equal(latest.skip_title_translation, true);
    assert.equal(latest.batch_size, 5);
    assert.deepEqual(latest.options, { engine: "agent", agent_structure: "page", read_first: false,
      review: false, tables: "agent", toc: "agent", toc_context: "model", repair_profile: "quality" });
    assert.equal(services.features.workflowFeature.buildTranslateJobConfig().render.rpr_font_weight, 400);
    assert.match(document.querySelector("[data-translation-nondefault]").textContent, /自定义 \d+ 项/);
    click([...document.querySelectorAll("button")].find((element) => element.textContent === "恢复默认"));
    await until(() => document.querySelector("[data-translation-nondefault]").textContent === "默认参数");
    assert.match(document.body.textContent, /已恢复默认值，保存后生效/);
  } finally { stop(); services.dispose(); probe.restore(); }
});

test("rpr one-click install polls progress, refreshes capabilities and unlocks save", async () => {
  const before = globalThis.fetch;
  let probeCount = 0;
  let assetPollCount = 0;
  const asset = (state, bytes_done = 0) => ({
    id: "rpr_fit", title: "rpr_fit", version: "1.0", state, bytes_done,
    bytes_total: 100, source: "", error: "", optional: true, downloadable: true,
  });
  globalThis.fetch = async (url, options = {}) => {
    const path = String(url);
    if (path.endsWith("/capabilities")) {
      probeCount++;
      const ready = probeCount > 1;
      return Response.json({ code: 0, data: { render_engines: { rpr_fit: {
        available: ready, reason: ready ? "就绪" : "尚未安装", code: ready ? undefined : "engine_not_installed",
        node_ok: true,
      } }, runtime_assets: { downloads_enabled: false, assets: [asset(ready ? "ready" : "missing")] } } });
    }
    if (path.endsWith("/runtime-assets/download")) {
      assert.deepEqual(JSON.parse(options.body), { asset_ids: ["rpr_fit"] });
      assert.equal(options.headers["Content-Type"], "application/json");
      return Response.json({ code: 0, data: { downloads_enabled: false, assets: [asset("downloading", 10)] } });
    }
    if (path.endsWith("/runtime-assets")) {
      assetPollCount++;
      return Response.json({ code: 0, data: { downloads_enabled: false,
        assets: [asset(assetPollCount > 2 ? "ready" : assetPollCount > 1 ? "downloading" : "missing",
          assetPollCount > 2 ? 100 : assetPollCount > 1 ? 55 : 0)] } });
    }
    return Response.json({ code: 0, data: {} });
  };
  const probe = { count: () => probeCount };
  const services = composition();
  const stop = mount(RenderOptionsPanel, services);
  try {
    await until(() => document.body.textContent.includes("快速安装精准排版引擎"));
    assert.equal(probe.count(), 1, "渲染面板父子共用一次能力探测");
    click([...document.querySelectorAll("button")].find((element) => element.textContent === "快速安装精准排版引擎"));
    await until(() => document.body.textContent.includes("精准排版引擎已就绪，可切换使用"));
    await until(() => field("排版引擎").querySelector('[value="rpr_fit"]').disabled === false);
    assert.ok(assetPollCount >= 2, "轮询展示下载进度并观察到 ready");
    assert.equal(field("排版引擎").querySelector('[value="rpr_fit"]').disabled, false);
    select("排版引擎", "rpr_fit");
    submit("[data-render-options-panel]");
    await until(() => services.features.workflowFeature.developerConfigWithDefaults().renderConfig.engine === "rpr_fit");
  } finally { stop(); services.dispose(); globalThis.fetch = before; }
});

test("node runtime errors hide the rpr installer and explain Node 22.8 requirement", async () => {
  const before = globalThis.fetch;
  globalThis.fetch = async (url) => String(url).endsWith("/capabilities")
    ? Response.json({ code: 0, data: { render_engines: { rpr_fit: {
      available: false, code: "node_too_old", node_ok: false, node_version: "20.0.0",
      reason: "Node runtime too old",
    } }, runtime_assets: { downloads_enabled: true, assets: [{
      id: "rpr_fit", title: "rpr_fit", version: "1", state: "missing", bytes_done: 0, bytes_total: 1,
      source: "", error: "", optional: true, downloadable: true,
    }] } } })
    : Response.json({ code: 0, data: { downloads_enabled: true, assets: [] } });
  const services = composition();
  const stop = mount(RenderOptionsPanel, services);
  try {
    await until(() => document.body.textContent.includes("Node 22.8"));
    assert.equal([...document.querySelectorAll("button")].some((element) => /安装精准排版引擎/.test(element.textContent)), false);
  } finally { stop(); services.dispose(); globalThis.fetch = before; }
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
  const retryCalls = [];
  services.features.jobRuntimeFeature.retryStage = async (stage, options) => {
    retryCalls.push({ stage, ...options });
    return { ok: true };
  };
  let stop = mount(StageRetryTools, services, { stage: "render", jobId: "original" });
  try {
    await until(() => document.querySelector(".status-stage-retry-btn"));
    click(document.querySelector(".status-stage-retry-btn"));
    await until(() => field("正文字号系数")?.value === "0.82");
    assert.ok(document.querySelector(".render-retry-submit"), "原地重渲染主按钮使用收紧样式类");
    assert.equal(field("目录处理").value, "replace");
    input("正文行距系数", "1.3"); toggle("符号表原位替换");
    submit('[aria-describedby="render-retry-description"] form');
    await until(() => retryCalls.length === 1);
    assert.deepEqual(retryCalls[0], { stage: "render", jobId: "original", createNewJob: false,
      overrides: { render: { body_leading_factor: 1.3, symbol_replace: false } } });
    stop(); stop = mount(StageRetryTools, services, { stage: "translation", jobId: "original" });
    await until(() => document.querySelector(".status-stage-retry-btn"));
    click(document.querySelector(".status-stage-retry-btn"));
    await until(() => document.querySelector("[data-confirm-action-accept]"));
    click(document.querySelector("[data-confirm-action-accept]"));
    await until(() => retryCalls.length === 2);
    assert.equal(retryCalls[1].overrides.translation.url, "");
    assert.equal(retryCalls[1].overrides.translation.reasoning_effort, null);
    assert.equal(retryCalls[1].overrides.translation.options.engine, "agent");
    assert.equal(retryCalls[1].overrides.translation.options.bypass_cache, true, "使用最新设置重翻必须传 bypass_cache: true");
    assert.equal(retryCalls[1].jobId, "original");
  } finally { stop(); services.dispose(); probe.restore(); }
});

test("upload dialog applies one-shot mode/engine/glossary/workflow and clears them for the next upload", async () => {
  const probe = mockProbe(false);
  const services = composition({ glossaryId: "global-glossary" });
  services.workflowViewActions.setDeveloperGlossaryOptions?.([]);
  services.uploadViewActions.patch({ pageRangeDialogOpen: true });
  const stop = mount(PageRangeDialog, services);
  try {
    await until(() => field("本次翻译模式"));
    assert.equal(field("本次翻译模式").querySelector('[value="precise"]'), null, "单次任务选项不包含已移除的 precise 模式");
    select("本次翻译模式", "fast"); select("本次排版引擎", "typst");
    const glossary = document.querySelector("#job-glossary-id");
    glossary.value = ""; glossary.dispatchEvent(new Event("change", { bubbles: true }));
    toggle("仅翻译暂不渲染");
    await until(() => services.features.workflowFeature.getTaskOverrides().workflow === "translate");
    const payload = services.features.workflowFeature.collectRunPayload();
    assert.equal(payload.workflow, "translate"); assert.equal(payload.translation.mode, "fast");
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
  const calls = [];
  const before = globalThis.confirm;
  globalThis.confirm = () => true;
  const probe = mockProbe(false, () => Response.json({ code: 0, data: { request_payload: {
    ocr: { provider: "paddle", page_ranges: "5-7" }, translation: {}, render: {},
  } } }));
  services.features.jobRuntimeFeature.retryStage = async (stage, options) => {
    calls.push({ stage, ...options });
    return { ok: true };
  };
  try {
    await until(() => document.querySelector("[data-force-full-reprocess]"));
    const button = document.querySelector("[data-force-full-reprocess]");
    click(button);
    await until(() => document.querySelector("[data-confirm-action-accept]"));
    click(document.querySelector("[data-confirm-action-accept]"));
    await until(() => calls.length === 1 && !button.disabled && !document.querySelector("[data-confirm-action-accept]"));
    assert.equal(calls[0].overrides.ocr.page_ranges, "5-7");
    assert.equal(calls[0].forceFullReprocess, true);
    assert.ok(calls[0].overrides.render && calls[0].overrides.translation);
    click(button.nextElementSibling);
    await until(() => document.querySelector("[data-confirm-action-accept]"));
    click(document.querySelector("[data-confirm-action-accept]"));
    await until(() => calls.length === 2);
    assert.deepEqual(calls[1], { stage: "ocr", jobId: "rerun-source", forceFullReprocess: true });
  } finally { stop(); services.dispose(); probe.restore(); globalThis.confirm = before; }
});


test("Paddle OCR disclosure identifies the selected model", async () => {
  const probe = mockProbe(false);
  const services = composition();
  services.initialize();
  services.settingsHub.dialogStore.open({ tab: "api" });
  const stop = mount(HomeApp, services, { services });
  try {
    await until(() => document.querySelector("#browser-paddle-option-paddleModel"));
    const model = document.querySelector("#browser-paddle-option-paddleModel");
    const panel = document.querySelector('[data-ocr-provider-panel="paddle"]');
    assert.match(panel.textContent, /API 令牌/);
    assert.ok(panel.querySelector("#browser-paddle-option-paddleApiUrl"), "API 地址保持直接可见");
    for (const [value, badge] of [["PaddleOCR-VL-1.6", "识别与后处理"], ["PaddleOCR-VL-1.8", "新版版面增强"]]) {
      model.value = value; model.dispatchEvent(new Event("change", { bubbles: true }));
      await until(() => panel.querySelector(":scope > details > summary")?.textContent.includes(badge));
      const summary = panel.querySelector(":scope > details > summary");
      assert.match(summary.textContent, /高级参数/);
      for (const key of ["merge_tables", "relevel_titles", "restructure_pages"]) {
        assert.equal(panel.querySelector("#browser-paddle-option-" + key).checked, value !== "PaddleOCR-VL-1.8");
      }
      if (value === "PaddleOCR-VL-1.8") {
        assert.equal(panel.querySelector("#browser-paddle-option-layout_split_formula").checked, true, "VL-1.8 默认勾选独立公式拆分");
      }
      assert.doesNotMatch(panel.textContent, /use_layout_deform|layout_split_formula|ocr_crop/);
    }
    model.value = "PP-StructureV3"; model.dispatchEvent(new Event("change", { bubbles: true }));
    await until(() => panel.textContent.includes("PP-StructureV3 使用固定识别参数；版面与后处理参数适用于 PaddleOCR-VL 模型。"));
    assert.equal(panel.querySelector(":scope > details"), null);
  } finally { stop(); services.dispose(); probe.restore(); }
});
