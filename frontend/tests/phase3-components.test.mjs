import test from "node:test";
import assert from "node:assert/strict";
import { JSDOM } from "jsdom";
const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://localhost/reader.html?job_id=phase3-job" });
for (const key of ["window", "document", "HTMLElement", "HTMLInputElement", "HTMLTextAreaElement", "CustomEvent",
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
const { RuntimeOptionsPanel } = await import("../src/pages/home/features/settings/RuntimeOptionsPanel.jsx");
const { AiAskOptionsPanel } = await import("../src/pages/home/features/settings/AiAskOptionsPanel.jsx");
const { CredentialsWorkbench } = await import("../src/pages/home/features/credentials/CredentialsWorkbench.jsx");
const { TaskOptionsPanel } = await import("../src/pages/home/features/credentials/TaskOptionsPanel.jsx");
const { createHomeComposition } = await import("../src/pages/home/composition.js");
const { NumberField, SettingAlert } = await import("../src/pages/home/features/settings/OptionFields.jsx");
const { ReaderSelectionToolbar } = await import("../src/pages/reader/components/react-pdf/ReaderSelectionToolbar.jsx");
const { ReaderFavoritesPanel } = await import("../src/pages/reader/components/react-pdf/ReaderFavoritesPanel.jsx");
const { FavoritesView } = await import("../src/pages/home/features/library/favorites/FavoritesView.jsx");
const { useHomeAskRuntime } = await import("../src/pages/home/features/home-ask/use-home-ask-runtime.js");
const { useReaderAskRuntime } = await import("../src/pages/reader/components/react-pdf/assistant/use-reader-ask-runtime.js");
const { HomeServicesProvider } = await import("../src/pages/home/home-services-context.js");
const { loadBrowserStoredConfig, saveBrowserStoredConfig } = await import("../src/js/config/persisted-config.js");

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
  const render = async (next) => act(async () => root.render(services
    ? React.createElement(HomeServicesProvider, { value: services }, React.createElement(Component, next))
    : React.createElement(Component, next)));
  await render(props);
  return { render, stop: async () => { await act(async () => root.unmount()); host.remove(); } };
}
async function click(element) {
  assert.ok(element);
  await act(async () => element.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true })));
}
const button = (name) => [...document.querySelectorAll("button")].find((element) => element.textContent === name);
async function input(element, value) {
  const prototype = element instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
  await act(async () => {
    Object.getOwnPropertyDescriptor(prototype, "value").set.call(element, value);
    element.dispatchEvent(new Event("input", { bubbles: true }));
  });
}
const favorite = { favorite_id: "fav-3", document_id: "doc-3", job_id: "phase3-job", page_idx: 0,
  block_id: "b3", quote_text: "source excerpt", note: "before" };

test("numeric drafts allow clearing without propagating NaN and follow external resets", async () => {
  const changes = [];
  const before = console.error;
  const errors = [];
  console.error = (...args) => { errors.push(args.join(" ")); };
  const props = { label: "数字草稿", value: 4, onChange: (value) => changes.push(value) };
  const panel = await mount(NumberField, props);
  try {
    const field = document.querySelector('input[aria-label="数字草稿"]');
    await input(field, "");
    assert.equal(field.value, "");
    assert.deepEqual(changes, []);
    await input(field, "6");
    assert.deepEqual(changes, [6]);
    await panel.render({ ...props, value: 6 });
    await input(field, "");
    await act(async () => field.dispatchEvent(new Event("focusout", { bubbles: true })));
    assert.equal(field.value, "6", "leaving an empty draft restores the last valid value");
    await input(field, "");
    await panel.render({ ...props, value: 2 });
    assert.equal(field.value, "2");
    assert.deepEqual(changes, [6]);
    assert.deepEqual(errors, [], "numeric editing must not emit controlled-input warnings");
  } finally { await panel.stop(); console.error = before; }
});

test("setting alerts retain status and alert semantics for all tones", async () => {
  const panel = await mount(SettingAlert, { children: "提示", tone: "status" });
  try {
    for (const tone of ["status", "success", "warning", "error"]) {
      await panel.render({ children: "提示", tone });
      const message = document.querySelector(".setting-alert");
      assert.equal(message.getAttribute("role"), ["warning", "error"].includes(tone) ? "alert" : "status");
      if (tone !== "status") assert.ok(message.classList.contains(`setting-alert-${tone}`));
    }
  } finally { await panel.stop(); }
});

test("token valid styling keeps the warm semantic success pair without the legacy black override", async () => {
  const { readFileSync } = await import("node:fs");
  const css = readFileSync(new URL("../src/styles/pages/home/credential-settings.css", import.meta.url), "utf8");
  assert.match(css, /&\.is-valid\s*\{[^}]*background: var\(--ok-weak\)/s);
  assert.doesNotMatch(css, /@utility is-valid\s*\{/);
});

test("runtime assets exposes progress/retry, polls to readiness, stops when hidden and hides desktop controls on Web", async () => {
  const before = globalThis.fetch;
  let reads = 0, posts = 0;
  globalThis.fetch = async (_url, options) => {
    if (options.method === "POST") posts++;
    else reads++;
    return Response.json({ code: 0, data: { downloads_enabled: true, assets: [
      { id: "fonts", title: "思源宋体", state: posts ? (reads > 2 ? "ready" : "downloading") : "failed",
        version: "2.003", source: "server.example", error: posts ? "" : "offline", bytes_total: 100, bytes_done: 50 },
    ] } });
  };
  const panel = await mount(RuntimeOptionsPanel);
  try {
    assert.match(document.body.textContent, /思源宋体.*下载失败/);
    assert.equal(document.querySelector("[data-desktop-runtime-options]"), null);
    await click(button("下载 / 重试缺失资产"));
    assert.equal(posts, 1);
    assert.equal(document.querySelector("progress").value, 50);
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 1550)); });
    await until(() => document.body.textContent.includes("已就绪"));
    await panel.render({ active: false });
    const last = reads;
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 1550)); });
    assert.equal(reads, last);
    assert.equal(button("下载 / 重试缺失资产"), undefined);
  } finally { await panel.stop(); globalThis.fetch = before; }
});

test("optional rpr_fit asset installs from its card when core downloads are disabled", async () => {
  const before = globalThis.fetch;
  let posts = 0;
  globalThis.fetch = async (_url, options = {}) => {
    if (options.method === "POST") {
      posts++;
      assert.deepEqual(JSON.parse(options.body), { asset_ids: ["rpr_fit"] });
      return Response.json({ code: 0, data: { downloads_enabled: false, assets: [{
        id: "rpr_fit", title: "rpr_fit", optional: true, downloadable: true, state: "downloading",
        version: "1", source: "", error: "", bytes_done: 45, bytes_total: 100,
      }] } });
    }
    return Response.json({ code: 0, data: { downloads_enabled: false, assets: [
      { id: "fonts", title: "思源宋体", optional: false, downloadable: false, state: "bundled",
        version: "2", source: "", error: "", bytes_done: 0, bytes_total: 0 },
      { id: "rpr_fit", title: "rpr_fit", optional: true, downloadable: true, state: posts ? "downloading" : "missing",
        version: "1", source: "", error: "", bytes_done: posts ? 45 : 0, bytes_total: 100 },
    ] } });
  };
  const panel = await mount(RuntimeOptionsPanel);
  try {
    await until(() => document.body.textContent.includes("可选引擎"));
    assert.equal(document.body.textContent.includes("当前服务未启用在线下载"), false);
    await click(button("安装"));
    await until(() => posts === 1 && document.querySelector('progress[aria-label="精准排版引擎下载进度"]'));
    assert.equal(document.querySelector('progress[aria-label="精准排版引擎下载进度"]').value, 45);
  } finally { await panel.stop(); globalThis.fetch = before; }
});

test("independent AI form saves all fields and notifies both question runtimes without overwriting translation config", async () => {
  saveBrowserStoredConfig({ modelApiKey: "translation-key", model: "translation-model" });
  let events = 0;
  const onChange = () => { events++; };
  document.addEventListener("retainpdf:credentials-changed", onChange);
  const panel = await mount(AiAskOptionsPanel);
  try {
    const disclosure = document.querySelector("[data-ai-ask-options]");
    assert.match(disclosure.querySelector("summary").textContent, /复用翻译模型/);
    assert.equal(document.querySelector('input[aria-label="模型名称"]'), null, "关闭时不渲染独立凭据");
    await click(document.querySelector('[data-ai-ask-options] input[type="checkbox"]'));
    assert.match(disclosure.querySelector("summary").textContent, /已启用独立模型/);
    assert.ok(disclosure.querySelector(".setting-disclosure-badge.is-enabled"));
    for (const [label, value] of [["模型名称", "independent"], ["API 密钥", "independent-key"],
      ["基础 API 地址", "https://ai.example/v1"], ["完整请求地址（可选）", "https://ai.example/full"]]) {
      await input(document.querySelector(`input[aria-label="${label}"]`), value);
    }
    await click(button("保存 AI 问答设置"));
    assert.deepEqual(loadBrowserStoredConfig().aiAskConfig, { useSeparateModel: true, model: "independent",
      baseUrl: "https://ai.example/v1", url: "https://ai.example/full", apiKey: "independent-key" });
    assert.equal(loadBrowserStoredConfig().modelApiKey, "translation-key");
    assert.equal(events, 1);
    assert.match(document.querySelector("[data-ai-ask-options] [role='status']").textContent, /已保存/);
  } finally { await panel.stop(); document.removeEventListener("retainpdf:credentials-changed", onChange); }
});

test("main credential save flushes the AI ask draft and keeps both configurations", async () => {
  localStorage.clear();
  saveBrowserStoredConfig({ modelApiKey: "translation-key", model: "translation-model" });
  let events = 0;
  const onChange = () => { events++; };
  document.addEventListener("retainpdf:credentials-changed", onChange);
  const services = createHomeComposition({
    loadPersistedDeveloperConfig: () => ({}),
    loadPersistedBrowserConfig: () => loadBrowserStoredConfig(),
    fetchGlossaries: async () => ({ items: [] }),
  });
  const panel = await mount(CredentialsWorkbench, {}, services);
  try {
    await input(document.getElementById("browser-paddle-token"), "paddle-key");
    await input(document.getElementById("browser-api-key"), "translation-key");
    await click(document.querySelector('[data-ai-ask-options] input[type="checkbox"]'));
    for (const [label, value] of [["模型名称", "ask-main-save"], ["API 密钥", "ask-main-key"],
      ["基础 API 地址", "https://ask.example/v1"], ["完整请求地址（可选）", "https://ask.example/full"]]) {
      await input(document.querySelector(`input[aria-label="${label}"]`), value);
    }
    await click(document.getElementById("browser-credentials-save-btn"));
    await until(() => loadBrowserStoredConfig().aiAskConfig.model === "ask-main-save");
    const saved = loadBrowserStoredConfig();
    assert.equal(saved.modelApiKey, "translation-key", "主保存的翻译配置不被 AI 同步覆盖");
    assert.deepEqual(saved.aiAskConfig, { useSeparateModel: true, model: "ask-main-save",
      baseUrl: "https://ask.example/v1", url: "https://ask.example/full", apiKey: "ask-main-key" });
    assert.ok(events >= 2, "主保存与 AI 同步都应通知凭据变化");
    assert.match(document.querySelector("[data-ai-ask-options] [role='status']").textContent, /随主保存同步/);
  } finally {
    await panel.stop();
    services.dispose();
    document.removeEventListener("retainpdf:credentials-changed", onChange);
    localStorage.clear();
  }
});

test("main credential save validation does not flush the AI ask draft", async () => {
  localStorage.clear();
  saveBrowserStoredConfig({});
  const services = createHomeComposition({
    loadPersistedDeveloperConfig: () => ({}),
    loadPersistedBrowserConfig: () => loadBrowserStoredConfig(),
    fetchGlossaries: async () => ({ items: [] }),
  });
  const panel = await mount(CredentialsWorkbench, {}, services);
  try {
    services.ports.credentialsStatePort.setCredentials({
      ocrProvider: "paddle", paddleToken: "", mineruToken: "", modelApiKey: "", ocrOptions: {},
    });
    await click(document.querySelector('[data-ai-ask-options] input[type="checkbox"]'));
    await input(document.querySelector('input[aria-label="模型名称"]'), "must-not-save");
    await click(document.getElementById("browser-credentials-save-btn"));
    await until(() => document.getElementById("browser-credentials-status").textContent.includes("请填写"));
    const saved = loadBrowserStoredConfig().aiAskConfig;
    assert.equal(saved.useSeparateModel, false);
    assert.equal(saved.model, "");
    assert.equal(document.body.textContent.includes("已随主保存同步"), false);
  } finally {
    await panel.stop();
    services.dispose();
    localStorage.clear();
  }
});

test("task options synced badge reacts to credential backfill and clears reset notice when hidden", async () => {
  const services = createHomeComposition({
    loadPersistedDeveloperConfig: () => ({}),
    loadPersistedBrowserConfig: () => ({ modelApiKey: "key" }),
    fetchGlossaries: async () => ({ items: [] }),
  });
  services.ports.credentialsStatePort.setCredentials({
    ocrProvider: "paddle", modelApiKey: "key",
    translationOptions: { temperature: 0.7, topP: 0.8, timeoutSeconds: 180, maxRetries: 3 },
  });
  const panel = await mount(TaskOptionsPanel, { hidden: true }, services);
  try {
    await act(async () => { services.credentials.feature.prepareCredentialsPanels(); });
    await panel.render({ hidden: false });
    const badge = () => document.querySelector('[data-credential-panel="task"] .setting-disclosure-badge');
    await until(() => badge()?.textContent === "已自定义");
    assert.equal(document.getElementById("browser-translation-custom-rules"), null, "请求控制子页不再渲染重复的自定义翻译规则");
    await click(button("重置请求参数为默认值"));
    await until(() => document.querySelector('[data-credential-panel="task"] [role="status"]')?.textContent.includes("已恢复推荐默认值"));
    await panel.render({ hidden: true });
    assert.equal(document.querySelector('[data-credential-panel="task"] [role="status"]'), null);
  } finally {
    await panel.stop();
    services.dispose();
  }
});

test("selection toolbar persists normalized block/page anchors and preserves local annotation action", async () => {
  const before = globalThis.fetch;
  const requests = []; let notes = 0;
  globalThis.fetch = async (url, options = {}) => {
    if (String(url).endsWith("/reader/regions")) return Response.json({ code: 0, data: { items: [
      { item_id: "actual-block", source: { page: 2, text: "selected excerpt" } },
    ] } });
    requests.push(JSON.parse(options.body)); return Response.json({ code: 0, data: favorite });
  };
  const selection = { page: 2, pane: "source", quote: "selected excerpt",
    rect: { left: 100, top: 200, width: 100, height: 10 } };
  const panel = await mount(ReaderSelectionToolbar, { selection, onAddNote: () => { notes++; }, onDismiss() {} });
  try {
    await click(button("加入收藏 / 摘录"));
    assert.equal(requests[0].block_id, "actual-block");
    assert.equal(requests[0].page_idx, 1); assert.equal(requests[0].job_id, "phase3-job");
    assert.equal(requests[0].quote_text, selection.quote);
    await click(button("添加批注")); assert.equal(notes, 1);
    assert.match(document.body.textContent, /已加入服务端收藏/);
  } finally { await panel.stop(); globalThis.fetch = before; }
});

test("home and reader favorites edit and clear notes in place and delete through server APIs", async () => {
  const before = globalThis.fetch;
  const mutations = [];
  globalThis.fetch = async (_url, options = {}) => {
    if (["PATCH", "DELETE"].includes(options.method)) {
      mutations.push({ method: options.method, body: options.body && JSON.parse(options.body) });
      return Response.json({ code: 0, data: { updated: true } });
    }
    return Response.json({ code: 0, data: { favorites: [favorite] } });
  };
  try {
    for (const [Component, props, services] of [[FavoritesView, {}, {}],
      [ReaderFavoritesPanel, { open: true, jobId: "", documentId: "doc-3", onClose() {}, onJumpPage() {} }, undefined]]) {
      const panel = await mount(Component, props, services);
      try {
        await until(() => button("编辑备注"));
        assert.equal(document.querySelector("button button"), null, "action buttons must not nest inside open-reader button");
        await click(button("编辑备注"));
        await input(document.querySelector("textarea"), "");
        await click(button("保存备注"));
        assert.deepEqual(mutations.at(-1), { method: "PATCH", body: { note: "" } });
        assert.ok(!document.querySelector(".favorites-card-note, .reader-notes-note"));
        await click(button("删除收藏"));
        assert.equal(mutations.at(-1).method, "DELETE");
        assert.ok(!document.querySelector(".favorites-card, .reader-notes-item"));
      } finally { await panel.stop(); }
    }
  } finally { globalThis.fetch = before; }
});

test("home and new reader compress current server conversation using independent AI configuration", async () => {
  const before = globalThis.fetch;
  const asks = [];
  const detail = { conversation_id: "conv3", head_id: "a", messages: [
    { message_id: "u", parent_id: null, role: "user", content: "old question", seq: 1 },
    { message_id: "a", parent_id: "u", role: "assistant", content: "old answer", seq: 2 },
  ] };
  saveBrowserStoredConfig({ aiAskConfig: { useSeparateModel: true, apiKey: "ask-key", model: "ask-model", url: "https://ask.example/full" } });
  globalThis.fetch = async (url, options = {}) => {
    const path = String(url);
    if (path.endsWith("/ai/ask")) {
      asks.push(JSON.parse(options.body));
      return Response.json({ code: 0, data: { answer: "compressed answer", conversation_id: "conv3" } });
    }
    if (path.includes("/documents?")) return Response.json({ code: 0, data: { documents: [{ document_id: "doc-3" }] } });
    if (path.includes("/conversations?")) return Response.json({ code: 0, data: { conversations: [detail] } });
    if (path.endsWith("/conversations/conv3")) return Response.json({ code: 0, data: detail });
    return Response.json({ code: 0, data: {} });
  };
  try {
    localStorage.setItem("retainpdf.home.ai.conversation-id.v1", "conv3");
    let home;
    function HomeHarness() { home = useHomeAskRuntime(); return null; }
    const homePanel = await mount(HomeHarness);
    try {
      // The hook's storage key is private; switch through its public session API.
      await act(async () => home.switchSession("conv3"));
      await until(() => home.messages.length > 0);
      await act(async () => home.compressHistory());
      assert.equal(asks.at(-1).force_compress, true);
      assert.equal(asks.at(-1).llm_url, "https://ask.example/full");
      assert.equal(asks.at(-1).llm_api_key, "ask-key");
      assert.equal(asks.at(-1).conversation_id, "conv3");
    } finally { await homePanel.stop(); }
    let reader;
    function ReaderHarness() { reader = useReaderAskRuntime({ jobId: "phase3-job", enabled: true }); return null; }
    const readerPanel = await mount(ReaderHarness);
    try {
      await until(() => reader.messages.length === 2);
      await act(async () => reader.compressHistory());
      assert.equal(asks.at(-1).force_compress, true);
      assert.equal(asks.at(-1).job_id, "phase3-job");
      assert.equal(asks.at(-1).conversation_id, "conv3");
      assert.equal(asks.at(-1).llm_model, "ask-model");
    } finally { await readerPanel.stop(); }
  } finally { localStorage.clear(); globalThis.fetch = before; }
});
