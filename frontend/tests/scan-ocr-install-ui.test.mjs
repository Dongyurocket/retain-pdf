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
const { RuntimeOptionsPanel } = await import("../src/pages/home/features/settings/RuntimeOptionsPanel.jsx");

async function until(predicate) {
  for (let i = 0; i < 200; i++) {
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
async function click(element) {
  assert.ok(element);
  await act(async () => element.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true })));
}
const button = (name) => [...document.querySelectorAll("button")].find((element) => element.textContent === name);

function scanOcrAsset(patch = {}) {
  return {
    id: "scan_ocr", title: "扫描件公式编号识别（RapidOCR）", version: "3.10.0-cp311",
    state: "missing", bytes_done: 0, bytes_total: 100, source: "", error: "",
    optional: true, downloadable: true, ...patch,
  };
}
function capabilities({ installed = false, reason, asset = scanOcrAsset() } = {}) {
  return Response.json({ code: 0, data: {
    render_engines: { rpr_fit: { available: true } },
    ocr: { scan_ocr_installed: installed, ...(reason ? { scan_ocr_reason: reason } : {}), providers: {} },
    runtime_assets: { downloads_enabled: true, assets: [asset] },
  } });
}
function runtimeAssets(assets) {
  return Response.json({ code: 0, data: { downloads_enabled: true, assets } });
}
function createServices() {
  return createHomeComposition({
    loadPersistedBrowserConfig: () => ({ ocrProvider: "paddle", modelApiKey: "key" }),
    loadPersistedDeveloperConfig: () => ({}),
  });
}
async function mountOcr(fetchImpl) {
  const before = globalThis.fetch;
  globalThis.fetch = fetchImpl;
  const services = createServices();
  const stop = await mount(OcrProviderPanels, {}, services);
  return {
    stop: async () => { await stop(); services.dispose(); globalThis.fetch = before; },
    services,
  };
}

test("scan_ocr missing and downloadable shows install button and requests only scan_ocr", async () => {
  let state = "missing";
  const posts = [];
  let runtimeReads = 0;
  const panel = await mountOcr(async (url, options = {}) => {
    const path = String(url);
    if (path.endsWith("/providers/ocr")) return Response.json({ code: 0, data: [] });
    if (path.endsWith("/capabilities")) return capabilities({ installed: false, asset: scanOcrAsset({ state }) });
    if (path.endsWith("/runtime-assets/download")) {
      posts.push(JSON.parse(options.body));
      state = "downloading";
      return runtimeAssets([scanOcrAsset({ state, bytes_done: 45, bytes_total: 100 })]);
    }
    if (path.endsWith("/runtime-assets")) {
      runtimeReads++;
      return runtimeAssets([scanOcrAsset({ state, bytes_done: state === "downloading" ? 45 : 0 })]);
    }
    throw new Error(`unexpected request: ${path}`);
  });
  try {
    await until(() => button("快速安装"));
    assert.match(document.body.textContent, /扫描件公式编号增强.*未启用（可选）/);
    assert.ok(runtimeReads >= 1, "未就绪时读取运行时资产状态");
    await click(button("快速安装"));
    await until(() => posts.length === 1 && document.querySelector('progress[aria-label="扫描件公式编号识别安装进度"]'));
    assert.deepEqual(posts[0], { asset_ids: ["scan_ocr"] }, "只请求 scan_ocr，不影响其他资产");
    const progress = document.querySelector('progress[aria-label="扫描件公式编号识别安装进度"]');
    assert.equal(progress.value, 45);
    assert.equal(progress.max, 100);
    assert.match(document.body.textContent, /正在安装扫描件公式编号识别 · 45%/);
  } finally { await panel.stop(); }
});

test("scan_ocr completed install refreshes capabilities and reports readiness", async () => {
  let installed = false;
  let capsReads = 0;
  let posts = 0;
  const panel = await mountOcr(async (url, options = {}) => {
    const path = String(url);
    if (path.endsWith("/providers/ocr")) return Response.json({ code: 0, data: [] });
    if (path.endsWith("/capabilities")) {
      capsReads++;
      return capabilities({ installed, asset: scanOcrAsset({ state: installed ? "ready" : "missing" }) });
    }
    if (path.endsWith("/runtime-assets/download")) {
      posts++;
      installed = true;
      return runtimeAssets([scanOcrAsset({ state: "ready" })]);
    }
    if (path.endsWith("/runtime-assets")) {
      return runtimeAssets([scanOcrAsset({ state: installed ? "ready" : "missing" })]);
    }
    throw new Error(`unexpected request: ${path}`);
  });
  try {
    await until(() => button("快速安装"));
    const beforeCaps = capsReads;
    await click(button("快速安装"));
    await until(() => posts === 1 && capsReads > beforeCaps
      && document.body.textContent.includes("扫描件公式编号识别已就绪，可开启使用"));
    assert.match(document.body.textContent, /扫描件公式编号增强.*已就绪/);
    assert.equal(button("快速安装"), undefined);
  } finally { await panel.stop(); }
});

test("scan_ocr failed state offers retry and waits for other downloads", async () => {
  const panel = await mountOcr(async (url) => {
    const path = String(url);
    if (path.endsWith("/providers/ocr")) return Response.json({ code: 0, data: [] });
    if (path.endsWith("/capabilities")) return capabilities({
      installed: false, asset: scanOcrAsset({ state: "failed" }),
    });
    if (path.endsWith("/runtime-assets")) return runtimeAssets([
      scanOcrAsset({ state: "failed" }),
      { id: "rpr_fit", title: "rpr_fit 排版引擎", version: "0.1.0", state: "downloading",
        bytes_done: 20, bytes_total: 100, source: "", error: "", optional: true, downloadable: true },
    ]);
    throw new Error(`unexpected request: ${path}`);
  });
  try {
    await until(() => button("重试安装"));
    assert.equal(button("快速安装"), undefined);
    assert.equal(button("重试安装").disabled, true, "其他资产下载时禁用安装");
    assert.match(document.body.textContent, /其他运行时资产正在下载，完成后可安装扫描公式识别组件/);
  } finally { await panel.stop(); }
});

test("scan_ocr without a downloadable source never offers install", async () => {
  const panel = await mountOcr(async (url) => {
    const path = String(url);
    if (path.endsWith("/providers/ocr")) return Response.json({ code: 0, data: [] });
    if (path.endsWith("/capabilities")) return capabilities({
      installed: false, asset: scanOcrAsset({ downloadable: false }),
    });
    if (path.endsWith("/runtime-assets")) {
      return runtimeAssets([scanOcrAsset({ downloadable: false })]);
    }
    throw new Error(`unexpected request: ${path}`);
  });
  try {
    await until(() => document.body.textContent.includes("当前服务未启用该可选资产的在线下载"));
    assert.equal(button("快速安装"), undefined);
    assert.equal(button("重试安装"), undefined);
    assert.match(document.body.textContent, /未启用（可选）/);
  } finally { await panel.stop(); }
});

test("scan_ocr Python ABI mismatch skips asset probing and hides install actions", async () => {
  let runtimeReads = 0;
  const panel = await mountOcr(async (url) => {
    const path = String(url);
    if (path.endsWith("/providers/ocr")) return Response.json({ code: 0, data: [] });
    if (path.endsWith("/capabilities")) return capabilities({
      installed: false, reason: "python_abi_mismatch", asset: scanOcrAsset({ downloadable: true }),
    });
    if (path.endsWith("/runtime-assets")) {
      runtimeReads++;
      return runtimeAssets([scanOcrAsset({ downloadable: true })]);
    }
    throw new Error(`unexpected request: ${path}`);
  });
  try {
    await until(() => document.body.textContent.includes("当前 Python 运行环境版本与扫描公式识别离线包不匹配，暂不可用"));
    assert.equal(button("快速安装"), undefined);
    assert.equal(button("重试安装"), undefined);
    assert.equal(runtimeReads, 0, "ABI 不匹配时无需探测可下载性");
  } finally { await panel.stop(); }
});

test("RuntimeOptionsPanel renders all four runtime asset cards with status, progress and actions", async () => {
  const before = globalThis.fetch;
  globalThis.fetch = async (url) => {
    if (String(url).endsWith("/runtime-assets")) return runtimeAssets([
      { id: "fonts", title: "思源宋体", version: "2.003R", state: "bundled", bytes_done: 0, bytes_total: 0,
        source: "随应用内置", error: "", optional: false, downloadable: false },
      { id: "typst", title: "Typst", version: "0.15.1", state: "downloading", bytes_done: 40, bytes_total: 100,
        source: "server.example", error: "", optional: false, downloadable: true },
      { id: "rpr_fit", title: "rpr_fit 排版引擎", version: "0.1.0", state: "missing", bytes_done: 0, bytes_total: 0,
        source: "", error: "", optional: true, downloadable: true },
      { id: "scan_ocr", title: "扫描件公式编号识别（RapidOCR）", version: "3.10.0-cp311", state: "failed",
        bytes_done: 0, bytes_total: 0, source: "", error: "", optional: true, downloadable: true },
    ]);
    throw new Error(`unexpected request: ${url}`);
  };
  const stop = await mount(RuntimeOptionsPanel);
  try {
    await until(() => document.querySelectorAll(".runtime-asset-item").length === 4);
    const cards = [...document.querySelectorAll(".runtime-asset-item")];
    assert.equal(cards.length, 4);
    for (const title of ["思源宋体", "Typst", "精准排版引擎", "扫描件公式编号识别（RapidOCR）"]) {
      assert.match(document.body.textContent, new RegExp(title.replace(/[()（）]/g, "\\$&")));
    }
    assert.equal(document.querySelectorAll(".runtime-asset-optional").length, 2, "只给 rpr_fit 与 scan_ocr 标可选");
    for (const label of ["应用内置", "下载中", "未安装", "下载失败"]) {
      assert.ok(document.body.textContent.includes(label), label);
    }
    const progress = document.querySelector('progress[aria-label="Typst下载进度"]');
    assert.ok(progress);
    assert.equal(progress.value, 40);
    assert.equal(progress.max, 100);
    assert.ok(document.querySelector('button[aria-label="安装 精准排版引擎"]'));
    assert.ok(document.querySelector('button[aria-label="重试安装 扫描件公式编号识别（RapidOCR）"]'));
    assert.doesNotMatch(document.body.textContent, /rpr_fit|scan_ocr/);
  } finally { await stop(); globalThis.fetch = before; }
});
