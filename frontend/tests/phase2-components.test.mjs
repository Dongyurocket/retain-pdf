import test from "node:test";
import assert from "node:assert/strict";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://localhost/" });
for (const key of ["window", "document", "HTMLElement", "HTMLInputElement", "HTMLSelectElement", "CustomEvent",
  "Event", "Node", "MutationObserver", "NodeFilter", "MouseEvent"]) {
  Object.defineProperty(globalThis, key, { value: dom.window[key], configurable: true });
}
globalThis.localStorage = dom.window.localStorage;
globalThis.requestAnimationFrame = (fn) => setTimeout(fn, 0);
globalThis.cancelAnimationFrame = clearTimeout;
globalThis.getComputedStyle = dom.window.getComputedStyle.bind(dom.window);
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
const React = await import("react");
const { act } = React;
const { createRoot } = await import("react-dom/client");
const { HomeServicesProvider } = await import("../src/pages/home/home-services-context.js");
const { createHomeComposition } = await import("../src/pages/home/composition.js");
const { OcrProviderPanels } = await import("../src/pages/home/features/credentials/OcrProviderPanels.jsx");
const { ArtifactExportPanel } = await import("../src/shared/react/ArtifactExportPanel.jsx");
const { RenderDiagnosticsPanel } = await import("../src/shared/react/RenderDiagnosticsPanel.jsx");
const { DetailTranslationDebug, DetailStageRetry } = await import("../src/pages/detail/components/JobTools.jsx");
const { readCredentialDialogValues } = await import("../src/js/features/credentials/dialog-values.js");
const { downloadJobArtifact } = await import("../src/js/features/artifact-downloads/job-export.js");
async function until(predicate) {
  for (let i = 0; i < 160; i++) {
    if (predicate()) return;
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 10)); });
  }
  assert.fail("组件未在限时内更新");
}
async function mount(Component, props = {}, services) {
  const host = document.createElement("div"); document.body.append(host);
  const root = createRoot(host);
  const element = React.createElement(Component, props);
  await act(async () => root.render(services
    ? React.createElement(HomeServicesProvider, { value: services }, element) : element));
  return async () => { await act(async () => root.unmount()); host.remove(); };
}
async function select(element, value) {
  await act(async () => { element.value = value; element.dispatchEvent(new Event("change", { bubbles: true })); });
}
async function click(element) {
  assert.ok(element);
  await act(async () => element.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true })));
}
const byId = (id) => document.getElementById(id);

test("OCR panel discovers local safely, disables cloud cross-page defaults for VL1.8 and persists explicit overrides", async () => {
  const before = globalThis.fetch;
  globalThis.fetch = async (url) => Response.json({ code: 0, data: String(url).endsWith("/providers/ocr")
    ? [{ key: "local", display_name: "服务器 OCR", provider_kind: "local_command",
      options: { command: { type: "text" }, raw_provider: { type: "text" } } }]
    : { render_engines: { rpr_fit: { available: false } }, ocr: { scan_ocr_installed: true } } });
  const services = createHomeComposition({
    loadPersistedBrowserConfig: () => ({ ocrProvider: "paddle", modelApiKey: "key" }),
    loadPersistedDeveloperConfig: () => ({}),
  });
  const stop = await mount(OcrProviderPanels, {}, services);
  try {
    await until(() => [...byId("browser-ocr-provider-select").options].some((item) => item.value === "local"));
    assert.equal(document.querySelector('input[name="command"], input[name="raw_provider"], [id*="option-command"], [id*="option-raw_provider"]'), null);
    assert.equal(byId("browser-paddle-option-merge_tables").checked, true, "旧模型默认保持后处理");
    let values = readCredentialDialogValues({ elementsPort: services.credentials.view.elementsPort });
    assert.equal(values.ocrOptions.paddle.merge_tables, undefined, "未改的缺省不落盘");
    await select(byId("browser-paddle-option-paddleModel"), "PaddleOCR-VL-1.8");
    assert.equal(byId("browser-paddle-option-merge_tables").checked, false, "VL-1.8 defaults off");
    for (const key of ["restructure_pages", "merge_tables", "relevel_titles"]) {
      assert.equal(byId(`browser-paddle-option-${key}`).checked, false, key);
      assert.equal(byId(`browser-paddle-option-${key}`).dataset.optionPresent, "false", key);
    }
    assert.match(document.querySelector(".setting-option-group-divided .credential-dialog-note").textContent, /VL-1.8 默认关闭跨页处理/);
    assert.ok(byId("browser-paddle-option-layout_split_formula"));
    assert.equal(byId("browser-paddle-option-layout_split_formula").checked, true, "VL-1.8 默认勾选独立公式拆分");
    assert.equal(byId("browser-paddle-option-layout_split_formula").dataset.optionPresent, "false");
    assert.equal(byId("browser-paddle-option-layout_deform_conf_thresh"), null, "关闭变形检测时不展示阈值");
    await click(byId("browser-paddle-option-use_layout_deform"));
    assert.ok(byId("browser-paddle-option-layout_deform_conf_thresh"));
    for (const key of ["restructure_pages", "merge_tables", "relevel_titles"]) {
      await click(byId(`browser-paddle-option-${key}`));
    }
    assert.equal(document.querySelector('[role="alert"]'), null, "云端 API 跨页处理不显示 CPU 耗时警告");
    for (const key of ["restructure_pages", "merge_tables", "relevel_titles"]) {
      assert.equal(byId(`browser-paddle-option-${key}`).checked, true, key);
      assert.equal(byId(`browser-paddle-option-${key}`).dataset.optionPresent, "true", key);
    }
    const threshold = byId("browser-paddle-option-layout_deform_conf_thresh");
    await act(async () => {
      Object.getOwnPropertyDescriptor(dom.window.HTMLInputElement.prototype, "value").set.call(threshold, "0.65");
      threshold.dispatchEvent(new Event("input", { bubbles: true }));
    });
    values = readCredentialDialogValues({ elementsPort: services.credentials.view.elementsPort });
    assert.equal(values.ocrOptions.paddle.layout_deform_conf_thresh, 0.65);
    assert.equal(values.ocrOptions.paddle.merge_tables, true);
    assert.equal(values.ocrOptions.paddle.restructure_pages, true);
    assert.match(document.body.textContent, /扫描件公式编号增强.*已就绪/);
    assert.doesNotMatch(document.querySelector('[data-ocr-provider-panel="paddle"]').textContent, /use_layout_deform|layout_split_formula|ocr_crop|rpr_fit|scan_ocr/);
    await select(byId("browser-paddle-option-paddleModel"), "PP-StructureV3");
    assert.equal(byId("browser-paddle-option-use_seal_recognition"), null, "固定参数模型不展示无效的 V4 控件");
    assert.match(document.body.textContent, /PP-StructureV3 使用固定识别参数/);
    await select(byId("browser-ocr-provider-select"), "local");
    assert.equal(document.querySelector('[data-ocr-provider-panel="local"]').hidden, false);
    assert.match(document.querySelector('[data-ocr-provider-panel="local"]').textContent, /由服务端环境变量配置/);
    assert.equal(services.features.browserCredentialsFeature.hasBrowserCredentials(), true);
    await act(async () => services.credentials.view.handlersRef.current.save());
    assert.equal(services.ports.credentialsStatePort.getCredentials().ocrProvider, "local");
    assert.equal(services.credentials.view.store.getSnapshot().dialogStatus.tone, "valid");
  } finally { await stop(); services.dispose(); globalThis.fetch = before; }
});

test("export panel lists readiness and downloads side-by-side with authentication-aware helper", async () => {
  const before = globalThis.fetch;
  const beforeUrl = URL.createObjectURL;
  const beforeClick = dom.window.HTMLAnchorElement.prototype.click;
  const requests = []; const downloaded = [];
  URL.createObjectURL = () => "blob:phase2";
  dom.window.HTMLAnchorElement.prototype.click = function () { downloaded.push(this.download); };
  globalThis.fetch = async (url) => { requests.push(String(url)); return new Response("pdf", {
    headers: { "content-disposition": 'attachment; filename="compare.pdf"' },
  }); };
  const stop = await mount(ArtifactExportPanel, { jobId: "test", manifest: { items: [
    { artifact_key: "translated_pdf", ready: true }, { artifact_key: "normalized_document_json", ready: false },
  ] } });
  try {
    assert.equal(document.querySelector('[data-export-kind="normalized-document"]').disabled, true);
    await click(document.querySelector('[data-export-kind="side-by-side"]'));
    await until(() => downloaded.length === 1);
    assert.equal(new URL(requests[0], "http://localhost").pathname, "/api/v1/jobs/test/pdf/side-by-side");
    assert.equal(downloaded[0], "compare.pdf");
    assert.match(document.body.textContent, /产物清单（2 项）/);
  } finally { await stop(); globalThis.fetch = before; URL.createObjectURL = beforeUrl; dom.window.HTMLAnchorElement.prototype.click = beforeClick; }
});

test("shared rendering diagnostics renders safe text in detail and home hosts", async () => {
  const stop = await mount(RenderDiagnosticsPanel, { diagnostics: { render_diagnostics: {
    render_engine: { requested: "rpr_fit", effective: "typst", fallback_reason: "<script>unsafe</script>" },
    typst_cover_fallback_pages: [2, 8], toc_replace: { replaced_pages: 2 }, symbol_replace: { replaced_items: 3 },
  } } });
  try {
    assert.match(document.body.textContent, /实际排版引擎typst/);
    assert.match(document.body.textContent, /2 项：2、8/);
    assert.match(document.body.textContent, /replaced_pages：2/);
    assert.equal(document.querySelector("script"), null);
  } finally { await stop(); }
});

test("Markdown export builds a bilingual ZIP and explicitly reports the legacy server fallback", async () => {
  const before = globalThis.fetch;
  const beforeUrl = URL.createObjectURL;
  const beforeClick = dom.window.HTMLAnchorElement.prototype.click;
  let capturedBlob; let legacy = false; const requests = [];
  URL.createObjectURL = (blob) => { capturedBlob = blob; return "blob:phase2"; };
  dom.window.HTMLAnchorElement.prototype.click = function () {};
  globalThis.fetch = async (url) => {
    requests.push(String(url));
    if (String(url).endsWith("/reader/regions")) return Response.json({ code: 0, data: { items: legacy ? [] : [
      { item_id: "a", source_text: "Phase two source", translated_text: "第二阶段译文" },
    ] } });
    return new Response("legacy markdown");
  };
  try {
    assert.equal(await downloadJobArtifact("test", "markdown-zip"), "");
    const zipText = new TextDecoder().decode(await capturedBlob.arrayBuffer());
    for (const part of [".en.md", ".zh.md", ".bilingual.md", "Phase two source", "第二阶段译文"])
      assert.ok(zipText.includes(part), part);
    assert.equal(requests.length, 1, "双语条目就绪时直接生成 ZIP");
    legacy = true;
    assert.match(await downloadJobArtifact("test", "markdown-zip"), /暂无完整双语条目/);
    assert.ok(requests.at(-1).endsWith("/artifacts/markdown_bundle_zip"));
  } finally { globalThis.fetch = before; URL.createObjectURL = beforeUrl; dom.window.HTMLAnchorElement.prototype.click = beforeClick; }
});

test("standalone detail reuses translation debug summary, filters, item selection and replay", async () => {
  const before = globalThis.fetch; const requests = [];
  globalThis.fetch = async (url, options) => {
    requests.push({ url: String(url), method: options?.method || "GET" });
    let data;
    if (String(url).endsWith("/replay")) data = { payload: { replay_result: { translated_text: "重放成功" } } };
    else if (String(url).includes("/translation/items?")) data = { items: [{ item_id: "item-a", source_text: "Source A" }, { item_id: "item-b" }], total: 2 };
    else if (String(url).includes("/translation/items/")) data = { item_id: String(url).split("/").at(-1), item: { source_text: "source", translated_text: "译文" } };
    else data = { summary: { counts: { total: 2 } } };
    return Response.json({ code: 0, data });
  };
  const stop = await mount(DetailTranslationDebug, { jobId: "test" });
  try {
    assert.equal(requests.length, 0, "默认折叠不读取调试数据");
    const details = document.querySelector("details");
    await act(async () => { details.open = true; details.dispatchEvent(new Event("toggle")); });
    await until(() => byId("translation-item-replay")?.disabled === false);
    await click(document.querySelector('[data-translation-item-id="item-b"]'));
    await until(() => byId("translation-item-detail").textContent.includes("item-b"));
    await click(byId("translation-item-replay"));
    await until(() => byId("translation-replay-result").textContent.includes("重放成功"));
    assert.ok(requests.some((request) => request.url.endsWith("/items/item-b/replay") && request.method === "POST"));
    await click(byId("translation-filter-apply"));
    assert.ok(requests.filter((request) => request.url.includes("/translation/diagnostics")).length >= 2);
  } finally { await stop(); globalThis.fetch = before; }
});

test("standalone detail stage retry honors disabled actions and sends in-place render request", async () => {
  const before = globalThis.fetch; let sent;
  globalThis.fetch = async (url, options) => {
    if (String(url).endsWith("/stage-actions")) return Response.json({ code: 0, data: { stages: [
      { stage: "ocr", can_retry: false, disabled_reason: "正在运行" }, { stage: "render", can_retry: true, label: "重新渲染" },
    ] } });
    if (String(url).endsWith("/retry-stage")) {
      sent = JSON.parse(options.body);
      return Response.json({ error: { message: "任务忙，请稍后重试" } }, { status: 409 });
    }
    return Response.json({ code: 0, data: { request_payload: { render: { engine: "typst" } } } });
  };
  const stop = await mount(DetailStageRetry, { jobId: "test" });
  try {
    await until(() => document.querySelector('[data-detail-retry-stage="render"]'));
    assert.equal(document.querySelector('[data-detail-retry-stage="ocr"]').disabled, true);
    await click(document.querySelector('[data-detail-retry-stage="render"]'));
    await until(() => sent);
    assert.equal(sent.stage, "render"); assert.equal(sent.create_new_job, false);
    await until(() => document.querySelector('[role="status"]'));
  } finally { await stop(); globalThis.fetch = before; }
});
