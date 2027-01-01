import test from "node:test";
import assert from "node:assert/strict";
import { JSDOM } from "jsdom";

// Phase 1 Desktop & Web 核心修复回归测试：
// - P0-D1：生产首页首次请求前加载桌面动态端口（41000 被占退避至 41200）+ 动态广播 + 软打开 iframe 透传
// - P0-D2：桌面模式 localStorage 剥离明文凭证 + 启动一次性清理旧明文 + Web 模式保留原行为
// - P0-D3：生产入口 initialDesktopMode + firstRunCompleted 持久化 + 单次原子 IPC + backendRestartRequired 告警与快捷重启
// - P0-F1：跨书状态串台隔离 + 后台轮询保护 + BookDetailRightTabs 仅按 [open, resetKey] 重置 + retryStage 按目标 jobId 取元数据
// - P1-F0：阅读器 fileCache Worker detach 安全拷贝 + bypassCache 重试 + URL updated_at 防缓存

function setupDom(url = "http://localhost/index.html") {
  const dom = new JSDOM("<!doctype html><html><body></body></html>", { url });
  const isOpaqueOrigin = url.startsWith("file:");
  const memStore = new Map();
  const memStorage = {
    getItem(k) { return memStore.has(k) ? memStore.get(k) : null; },
    setItem(k, v) { memStore.set(k, String(v)); },
    removeItem(k) { memStore.delete(k); },
    clear() { memStore.clear(); },
  };
  if (isOpaqueOrigin) {
    Object.defineProperty(dom.window, "localStorage", { value: memStorage, configurable: true });
    Object.defineProperty(dom.window, "sessionStorage", { value: memStorage, configurable: true });
  }
  for (const key of [
    "window",
    "document",
    "HTMLElement",
    "HTMLInputElement",
    "HTMLSelectElement",
    "HTMLTextAreaElement",
    "CustomEvent",
    "Event",
    "KeyboardEvent",
    "MouseEvent",
    "Node",
    "MutationObserver",
    "NodeFilter",
    "localStorage",
    "sessionStorage",
  ]) {
    Object.defineProperty(globalThis, key, {
      value: dom.window[key] ?? dom.window,
      writable: true,
      configurable: true,
    });
  }
  globalThis.requestAnimationFrame = (fn) => setTimeout(() => fn(0), 0);
  globalThis.cancelAnimationFrame = (id) => clearTimeout(id);
  globalThis.getComputedStyle = dom.window.getComputedStyle.bind(dom.window);
  globalThis.IS_REACT_ACT_ENVIRONMENT = false;
  return dom;
}

function wait(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function waitFor(predicate, label, timeoutMs = 3000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const res = predicate();
    if (res) return res;
    await wait(15);
  }
  assert.fail(`等待超时：${label}`);
}

function typeInput(dom, element, value) {
  const setter = Object.getOwnPropertyDescriptor(dom.window.HTMLInputElement.prototype, "value").set;
  setter.call(element, value);
  element.dispatchEvent(new dom.window.Event("input", { bubbles: true }));
}

function click(dom, element) {
  element.dispatchEvent(new dom.window.MouseEvent("mousedown", { bubbles: true, cancelable: true, button: 0 }));
  element.dispatchEvent(new dom.window.MouseEvent("click", { bubbles: true, cancelable: true }));
}

test("P0-D1 + P0-D2 + P0-D3: production boot loads dynamic 41200 port before first fetch, scrubs legacy secrets, persists firstRunCompleted in 1 atomic IPC, and surfaces backendRestartRequired", async () => {
  const dom = setupDom("file:///C:/Program%20Files/RetainPDF%20Lite/app/index.html");
  const { setRuntimeConfig, apiBase } = await import("../src/js/config/runtime.js");
  const { BROWSER_CONFIG_STORAGE_KEY } = await import("../src/js/config/storage-keys.js");
  const {
    resetDesktopPersistedSnapshotForTests,
    loadPersistedConfig,
  } = await import("../src/js/config/desktop-persistence.js");
  const { loadBrowserStoredConfig } = await import("../src/js/config/persisted-config.js");

  resetDesktopPersistedSnapshotForTests();
  // Simulate static runtime-config.js default 41000
  setRuntimeConfig({ apiBase: "http://127.0.0.1:41000", xApiKey: "retain-pdf-desktop" });

  // Simulate legacy localStorage containing plaintext secrets
  dom.window.localStorage.setItem(
    BROWSER_CONFIG_STORAGE_KEY,
    JSON.stringify({
      ocrProvider: "paddle",
      paddleToken: "legacy-plaintext-paddle",
      mineruToken: "legacy-plaintext-mineru",
      modelApiKey: "legacy-plaintext-deepseek",
      model: "deepseek-chat",
      aiAskConfig: { useSeparateModel: true, model: "ask", apiKey: "legacy-ai-key" },
    }),
  );

  const fetchedUrls = [];
  const saveCalls = [];
  const invokeCalls = [];
  let apiBaseListener = null;
  let desktopState = {
    firstRunCompleted: false,
    closeToTrayHintShown: false,
    ocrProvider: "paddle",
    paddleToken: "",
    mineruToken: "",
    modelApiKey: "",
    model: "deepseek-flash",
    baseUrl: "https://api.deepseek.com/v1",
    developerConfig: {},
    apiPort: 41200,
    backendRestartRequiredOnNextSave: false,
  };

  dom.window.retainPdfDesktop = {
    platform: "win32",
    async invoke(command, args = {}) {
      invokeCalls.push({ command, args });
      if (command === "restart_backend") {
        desktopState.apiPort = 41201;
        apiBaseListener?.({ apiPort: 41201, apiBase: "http://127.0.0.1:41201" });
        return { ok: true, apiPort: 41201, apiBase: "http://127.0.0.1:41201" };
      }
      if (command === "load_desktop_config") {
        return this.loadDesktopConfig();
      }
      if (command === "save_desktop_config") {
        return this.saveDesktopConfig(args?.payload || {});
      }
      throw new Error(`unexpected command ${command}`);
    },
    async loadDesktopConfig() {
      return {
        firstRunCompleted: desktopState.firstRunCompleted,
        closeToTrayHintShown: desktopState.closeToTrayHintShown,
        browserConfig: {
          ocrProvider: desktopState.ocrProvider,
          paddleToken: desktopState.paddleToken,
          mineruToken: desktopState.mineruToken,
          modelApiKey: desktopState.modelApiKey,
          model: desktopState.model,
          baseUrl: desktopState.baseUrl,
        },
        developerConfig: desktopState.developerConfig,
        runtimeConfig: {
          apiBase: `http://127.0.0.1:${desktopState.apiPort}`,
          xApiKey: "retain-pdf-desktop",
        },
        credentialStorageWarning: "",
        credentialStorageEncrypted: true,
      };
    },
    async saveDesktopConfig(payload = {}) {
      saveCalls.push(structuredClone(payload));
      desktopState = {
        ...desktopState,
        firstRunCompleted: Boolean(payload.firstRunCompleted ?? desktopState.firstRunCompleted),
        ocrProvider: payload.ocrProvider || desktopState.ocrProvider,
        paddleToken: payload.paddleToken ?? desktopState.paddleToken,
        mineruToken: payload.mineruToken ?? desktopState.mineruToken,
        modelApiKey: payload.modelApiKey ?? desktopState.modelApiKey,
        developerConfig: payload.developerConfig || desktopState.developerConfig,
      };
      const restartRequired = desktopState.backendRestartRequiredOnNextSave;
      return {
        firstRunCompleted: desktopState.firstRunCompleted,
        closeToTrayHintShown: desktopState.closeToTrayHintShown,
        browserConfig: {
          ocrProvider: desktopState.ocrProvider,
          paddleToken: desktopState.paddleToken,
          mineruToken: desktopState.mineruToken,
          modelApiKey: desktopState.modelApiKey,
          model: desktopState.model,
          baseUrl: desktopState.baseUrl,
        },
        developerConfig: desktopState.developerConfig,
        runtimeConfig: {
          apiBase: `http://127.0.0.1:${desktopState.apiPort}`,
          xApiKey: "retain-pdf-desktop",
        },
        backendRestarted: !restartRequired,
        backendRestartRequired: restartRequired,
        credentialStorageWarning: "",
        credentialStorageEncrypted: true,
      };
    },
    onApiBaseChanged(cb) {
      apiBaseListener = cb;
      return () => { apiBaseListener = null; };
    },
    onStartupProgress() {
      return () => {};
    },
  };

  const prevFetch = globalThis.fetch;
  globalThis.fetch = async (url) => {
    fetchedUrls.push(String(url));
    return Response.json({
      code: 0,
      data: { documents: [], items: [], total: 0 },
    });
  };

  const { bootstrapHomeEntry } = await import("../src/pages/home/boot.js");
  const booted = await bootstrapHomeEntry({
    compositionOptions: { appUpdateAutoCheckEnabled: false },
  });

  try {
    // 1. P0-D1: Dynamic port 41200 loaded BEFORE any fetch; NO request hits hardcoded 41000
    assert.equal(apiBase(), "http://127.0.0.1:41200");
    await wait(30);
    assert.ok(
      fetchedUrls.every((u) => !u.includes(":41000")),
      `No cold-start request may hit 41000, got: ${JSON.stringify(fetchedUrls)}`,
    );
    if (fetchedUrls.length > 0) {
      assert.ok(fetchedUrls[0].startsWith("http://127.0.0.1:41200/"));
    }

    // 2. P0-D2: Legacy plaintext secrets in localStorage were scrubbed immediately on load
    const scrubbedRaw = dom.window.localStorage.getItem(BROWSER_CONFIG_STORAGE_KEY) || "";
    assert.equal(scrubbedRaw.includes("legacy-plaintext-paddle"), false);
    assert.equal(scrubbedRaw.includes("legacy-plaintext-mineru"), false);
    assert.equal(scrubbedRaw.includes("legacy-plaintext-deepseek"), false);
    assert.equal(scrubbedRaw.includes("legacy-ai-key"), false);
    const scrubbedParsed = JSON.parse(scrubbedRaw);
    assert.equal(scrubbedParsed.ocrProvider, "paddle");

    // 3. P0-D3: First-run setup dialog opened automatically and saves in ONE atomic IPC call
    const dialog = await waitFor(
      () => dom.window.document.getElementById("browser-credentials-dialog"),
      "首次配置门弹窗自动打开",
    );
    assert.equal(dialog.dataset.setupMode, "1");
    typeInput(dom, dom.window.document.getElementById("browser-paddle-token"), "desktop-paddle-secret");
    typeInput(dom, dom.window.document.getElementById("browser-api-key"), "desktop-deepseek-secret");
    click(dom, dom.window.document.getElementById("browser-credentials-save-btn"));

    await waitFor(() => saveCalls.length === 1, "单次原子 save_desktop_config IPC");
    await wait(30);
    assert.equal(saveCalls.length, 1, "必须合并为单次原子 IPC，不得多次串行覆盖");
    assert.equal(saveCalls[0].firstRunCompleted, true);
    assert.equal(saveCalls[0].paddleToken, "desktop-paddle-secret");
    assert.equal(saveCalls[0].modelApiKey, "desktop-deepseek-secret");
    assert.equal(desktopState.firstRunCompleted, true);

    // P0-D2: After saving new credentials, localStorage STILL has zero plaintext secrets
    const afterSaveRaw = dom.window.localStorage.getItem(BROWSER_CONFIG_STORAGE_KEY) || "";
    assert.equal(afterSaveRaw.includes("desktop-paddle-secret"), false);
    assert.equal(afterSaveRaw.includes("desktop-deepseek-secret"), false);
    // In-memory snapshot still holds the live secrets for the running session
    assert.equal(loadBrowserStoredConfig().paddleToken, "desktop-paddle-secret");
    assert.equal(loadBrowserStoredConfig().modelApiKey, "desktop-deepseek-secret");

    // 4. P0-D3: When backendRestartRequired === true, settings workbench displays warning + quick restart button
    desktopState.backendRestartRequiredOnNextSave = true;
    booted.services.settingsHub.dialogStore.open({ tab: "api" });
    await waitFor(() => dom.window.document.getElementById("browser-api-key"), "设置中心 API 工作台挂载");
    typeInput(dom, dom.window.document.getElementById("browser-api-key"), "desktop-deepseek-rotated");
    click(dom, dom.window.document.getElementById("browser-credentials-save-btn"));

    const restartBtn = await waitFor(
      () => dom.window.document.getElementById("browser-credentials-restart-backend-btn"),
      "backendRestartRequired 出现快捷重启按钮",
    );
    const statusEl = dom.window.document.getElementById("browser-credentials-status");
    assert.equal(statusEl.classList.contains("is-warning"), true);
    assert.equal(statusEl.dataset.tone, "warning");
    assert.match(statusEl.textContent, /重启本地后端/);

    // Clicking quick restart invokes restart_backend and updates apiBase to 41201
    click(dom, restartBtn);
    await waitFor(() => invokeCalls.some((c) => c.command === "restart_backend"), "快捷重启触发 restart_backend");
    await waitFor(() => apiBase() === "http://127.0.0.1:41201", "重启后动态刷新新端口 41201");
    await waitFor(() => !dom.window.document.getElementById("browser-credentials-restart-backend-btn"), "重启成功后收起告警按钮");

    // 5. P0-D2: Web mode keeps original localStorage behavior
    delete dom.window.retainPdfDesktop;
    resetDesktopPersistedSnapshotForTests();
    const { saveBrowserStoredConfig } = await import("../src/js/config/persisted-config.js");
    saveBrowserStoredConfig({ ocrProvider: "paddle", paddleToken: "web-token", modelApiKey: "web-key" });
    const webRaw = dom.window.localStorage.getItem(BROWSER_CONFIG_STORAGE_KEY) || "";
    assert.equal(webRaw.includes("web-token"), true);
    assert.equal(webRaw.includes("web-key"), true);
    await loadPersistedConfig();
  } finally {
    booted.root?.unmount();
    booted.services.dispose();
    globalThis.fetch = prevFetch;
    resetDesktopPersistedSnapshotForTests();
    dom.window.close();
  }
});

test("P0-D1: bootstrapDesktopRuntime restricts ?api_base= to desktop/authorized contexts and blocks ordinary Web page redirection", async () => {
  const { setRuntimeConfig, apiBase } = await import("../src/js/config/runtime.js");
  const { bootstrapDesktopRuntime, normalizeLoopbackApiBase, resetDesktopPersistedSnapshotForTests } = await import("../src/js/config/desktop-persistence.js");

  // 1) Authorized desktop file:// context honors loopback api_base
  const fileDom = setupDom("file:///app/reader.html?job_id=j1&api_base=http%3A%2F%2F127.0.0.1%3A41205");
  resetDesktopPersistedSnapshotForTests();
  setRuntimeConfig({ apiBase: "http://127.0.0.1:41000" });
  await bootstrapDesktopRuntime();
  assert.equal(apiBase(), "http://127.0.0.1:41205");
  fileDom.window.close();

  // 2) Ordinary HTTP Web page MUST NOT be redirected to arbitrary loopback port via ?api_base=
  const webDom = setupDom("http://app.example/index.html?api_base=http%3A%2F%2F127.0.0.1%3A41999");
  resetDesktopPersistedSnapshotForTests();
  setRuntimeConfig({ apiBase: "http://127.0.0.1:41000" });
  await bootstrapDesktopRuntime();
  assert.equal(apiBase(), "http://127.0.0.1:41000", "普通 Web 页不得被 ?api_base= 重定向至任意 loopback 端口");
  webDom.window.close();

  // Remote origins must be rejected
  assert.equal(normalizeLoopbackApiBase("https://evil.example:41200"), "");
  assert.equal(normalizeLoopbackApiBase("http://127.0.0.1:99999"), "");
  assert.equal(normalizeLoopbackApiBase("http://localhost:41200/"), "http://localhost:41200");
});

test("P0-D1 counterexample: desktop loadDesktopConfig IPC failure halts home boot with 0 fetches to 41000 and renders retryable error UI", async () => {
  const dom = setupDom("file:///C:/Program%20Files/RetainPDF%20Lite/app/index.html");
  const { setRuntimeConfig, apiBase } = await import("../src/js/config/runtime.js");
  const { resetDesktopPersistedSnapshotForTests } = await import("../src/js/config/desktop-persistence.js");
  const { bootstrapHomeEntry } = await import("../src/pages/home/boot.js");

  resetDesktopPersistedSnapshotForTests();
  setRuntimeConfig({ apiBase: "http://127.0.0.1:41000", xApiKey: "retain-pdf-desktop" });

  let failLoad = true;
  const fetchedUrls = [];
  dom.window.retainPdfDesktop = {
    platform: "win32",
    async invoke(command) {
      if (command === "load_desktop_config") return this.loadDesktopConfig();
      throw new Error(`unexpected ${command}`);
    },
    async loadDesktopConfig() {
      if (failLoad) {
        throw new Error("IPC load_desktop_config failed");
      }
      return {
        firstRunCompleted: true,
        browserConfig: { ocrProvider: "paddle", paddleToken: "ok-p", modelApiKey: "ok-k" },
        developerConfig: {},
        runtimeConfig: { apiBase: "http://127.0.0.1:41209", xApiKey: "retain-pdf-desktop" },
      };
    },
    async saveDesktopConfig(payload) { return payload; },
    onApiBaseChanged() { return () => {}; },
    onStartupProgress() { return () => {}; },
  };
  const prevFetch = globalThis.fetch;
  globalThis.fetch = async (url) => {
    fetchedUrls.push(String(url));
    return Response.json({ code: 0, data: { documents: [], items: [], total: 0 } });
  };

  let booted = null;
  try {
    booted = await bootstrapHomeEntry({
      compositionOptions: { appUpdateAutoCheckEnabled: false },
    });
    await wait(30);
    assert.equal(booted.services, null, "IPC 抛错时必须停止初始化 services");
    assert.ok(booted.bootstrapError, "必须返回 bootstrapError");
    assert.equal(fetchedUrls.length, 0, `加载配置失败后绝不可发往 41000，实际发出: ${JSON.stringify(fetchedUrls)}`);
    const errView = await waitFor(
      () => dom.window.document.getElementById("desktop-bootstrap-error"),
      "渲染可重试启动错误态",
    );
    assert.match(errView.textContent, /IPC load_desktop_config failed/);

    // Recover IPC and click retry -> boots cleanly on 41209, still 0 requests to 41000
    failLoad = false;
    click(dom, dom.window.document.getElementById("desktop-bootstrap-retry-btn"));
    await waitFor(() => dom.window.document.getElementById("app-shell"), "点击重试后成功进入主页");
    assert.equal(apiBase(), "http://127.0.0.1:41209");
    assert.ok(fetchedUrls.every((u) => !u.includes(":41000")), `重试后仍不得向 41000 发请求: ${JSON.stringify(fetchedUrls)}`);
  } finally {
    booted?.root?.unmount();
    booted?.services?.dispose?.();
    globalThis.fetch = prevFetch;
    resetDesktopPersistedSnapshotForTests();
    dom.window.close();
  }
});

test("P0-D2 counterexample: save IPC failure rolls back runtime credentials, explicit clear removes secrets, and nested secrets are stripped from localStorage", async () => {
  const dom = setupDom("file:///C:/Program%20Files/RetainPDF%20Lite/app/index.html");
  const { setRuntimeConfig } = await import("../src/js/config/runtime.js");
  const { BROWSER_CONFIG_STORAGE_KEY, DEVELOPER_CONFIG_STORAGE_KEY } = await import("../src/js/config/storage-keys.js");
  const { resetDesktopPersistedSnapshotForTests } = await import("../src/js/config/desktop-persistence.js");
  const { stripSensitiveBrowserConfig, scrubLegacyLocalStorageSecrets } = await import("../src/js/config/storage.js");
  const { bootstrapHomeEntry } = await import("../src/pages/home/boot.js");

  // 1) Recursive nested secret sanitization in storage.ts
  const stripped = stripSensitiveBrowserConfig({
    ocrProvider: "paddle",
    paddleToken: "top-p",
    modelApiKey: "top-k",
    ocrOptions: {
      paddle: {
        paddleModel: "PaddleOCR-VL-1.6",
        credential: "nested-paddle-cred",
        api_key: "nested-ocr-key",
        token: "nested-ocr-token",
      },
    },
    translationOptions: {
      max_tokens: 4096,
      extra_headers: {
        Authorization: "Bearer sk-nested-bearer",
        "X-API-Key": "nested-x-api-key",
        "X-Custom-Header": "keep-me",
      },
    },
    renderConfig: {
      engine: "typst",
      secret: "nested-render-secret",
      extra_headers: {
        Authorization: "Bearer sk-nested-render-bearer",
        "X-Render-Header": "keep-render-me",
      },
    },
  });
  const strippedJson = JSON.stringify(stripped);
  assert.equal(strippedJson.includes("nested-paddle-cred"), false);
  assert.equal(strippedJson.includes("nested-ocr-key"), false);
  assert.equal(strippedJson.includes("nested-ocr-token"), false);
  assert.equal(strippedJson.includes("sk-nested-bearer"), false);
  assert.equal(strippedJson.includes("nested-x-api-key"), false);
  assert.equal(strippedJson.includes("nested-render-secret"), false);
  assert.equal(strippedJson.includes("sk-nested-render-bearer"), false);
  assert.equal(stripped.ocrOptions.paddle.paddleModel, "PaddleOCR-VL-1.6");
  assert.equal(stripped.translationOptions.max_tokens, 4096);
  assert.equal(stripped.translationOptions.extra_headers["X-Custom-Header"], "keep-me");
  assert.equal(stripped.renderConfig.engine, "typst");
  assert.equal(stripped.renderConfig.extra_headers["X-Render-Header"], "keep-render-me");

  // scrubLegacyLocalStorageSecrets detects & strips nested secrets in both browser & developer localStorage (including renderConfig)
  dom.window.localStorage.setItem(
    BROWSER_CONFIG_STORAGE_KEY,
    JSON.stringify({
      ocrProvider: "paddle",
      ocrOptions: { paddle: { paddleModel: "PaddleOCR-VL-1.6", credential: "legacy-nested-cred" } },
      translationOptions: { extra_headers: { Authorization: "Bearer legacy-nested-auth" } },
      renderConfig: { engine: "typst", extra_headers: { Authorization: "Bearer legacy-nested-render-auth" } },
    }),
  );
  dom.window.localStorage.setItem(
    DEVELOPER_CONFIG_STORAGE_KEY,
    JSON.stringify({
      model: "deepseek-chat",
      translationOptions: { extra_headers: { Authorization: "Bearer legacy-dev-auth" } },
      renderConfig: { extra_headers: { Authorization: "Bearer legacy-dev-render-auth" } },
    }),
  );
  assert.equal(scrubLegacyLocalStorageSecrets(), true);
  assert.equal((dom.window.localStorage.getItem(BROWSER_CONFIG_STORAGE_KEY) || "").includes("legacy-nested"), false);
  assert.equal((dom.window.localStorage.getItem(DEVELOPER_CONFIG_STORAGE_KEY) || "").includes("legacy-dev-"), false);

  // Also test renderConfig-only legacy secret detection in browser localStorage
  dom.window.localStorage.setItem(
    BROWSER_CONFIG_STORAGE_KEY,
    JSON.stringify({
      ocrProvider: "paddle",
      renderConfig: { engine: "typst", extra_headers: { Authorization: "Bearer legacy-render-only-auth" } },
    }),
  );
  assert.equal(scrubLegacyLocalStorageSecrets(), true);
  assert.equal((dom.window.localStorage.getItem(BROWSER_CONFIG_STORAGE_KEY) || "").includes("legacy-render-only-auth"), false);

  // 2) Save IPC failure rolls back runtime state (never leaves dirty new keys in runtime) + explicit clear button
  resetDesktopPersistedSnapshotForTests();
  setRuntimeConfig({ apiBase: "http://127.0.0.1:41200", xApiKey: "retain-pdf-desktop" });

  let failNextSave = true;
  const recordedPayloads = [];
  let savedTokens = { paddleToken: "old-paddle-token", modelApiKey: "old-model-key" };

  dom.window.retainPdfDesktop = {
    platform: "win32",
    async invoke(command, args = {}) {
      if (command === "load_desktop_config") return this.loadDesktopConfig();
      if (command === "save_desktop_config") return this.saveDesktopConfig(args?.payload || {});
      throw new Error(`unexpected ${command}`);
    },
    async loadDesktopConfig() {
      return {
        firstRunCompleted: true,
        browserConfig: {
          ocrProvider: "paddle",
          paddleToken: savedTokens.paddleToken,
          mineruToken: "",
          modelApiKey: savedTokens.modelApiKey,
          model: "deepseek-flash",
          baseUrl: "https://api.deepseek.com/v1",
        },
        developerConfig: {},
        runtimeConfig: {
          apiBase: "http://127.0.0.1:41200",
          xApiKey: "retain-pdf-desktop",
          paddleToken: savedTokens.paddleToken,
          modelApiKey: savedTokens.modelApiKey,
        },
      };
    },
    async saveDesktopConfig(payload = {}) {
      recordedPayloads.push(structuredClone(payload));
      if (failNextSave) {
        throw new Error("safeStorage write failed");
      }
      const cleared = Array.isArray(payload.clearUndecryptableCredentials) ? payload.clearUndecryptableCredentials : [];
      savedTokens = {
        paddleToken: cleared.includes("paddleToken") ? "" : (payload.paddleToken ?? savedTokens.paddleToken),
        modelApiKey: cleared.includes("modelApiKey") ? "" : (payload.modelApiKey ?? savedTokens.modelApiKey),
      };
      return {
        firstRunCompleted: true,
        browserConfig: {
          ocrProvider: "paddle",
          paddleToken: savedTokens.paddleToken,
          mineruToken: "",
          modelApiKey: savedTokens.modelApiKey,
        },
        developerConfig: payload.developerConfig || {},
        runtimeConfig: {
          apiBase: "http://127.0.0.1:41200",
          xApiKey: "retain-pdf-desktop",
          paddleToken: savedTokens.paddleToken,
          modelApiKey: savedTokens.modelApiKey,
        },
        backendRestarted: false,
        backendRestartRequired: false,
      };
    },
    onApiBaseChanged() { return () => {}; },
    onStartupProgress() { return () => {}; },
  };

  const prevFetch = globalThis.fetch;
  globalThis.fetch = async () => Response.json({ code: 0, data: { documents: [], items: [], total: 0 } });

  const booted = await bootstrapHomeEntry({
    compositionOptions: { appUpdateAutoCheckEnabled: false },
  });
  try {
    booted.services.settingsHub.dialogStore.open({ tab: "api" });
    await waitFor(() => {
      const el = dom.window.document.getElementById("browser-paddle-token");
      return el && el.value === "old-paddle-token";
    }, "打开并回填 API 设置工作台");
    // Flush SettingsHubDialog's rAF prepareCredentialsPanels() before typing/saving
    await wait(30);

    // Enter NEW unsaved credentials and fail IPC -> runtime MUST stay on old credentials
    typeInput(dom, dom.window.document.getElementById("browser-paddle-token"), "dirty-new-paddle");
    typeInput(dom, dom.window.document.getElementById("browser-api-key"), "dirty-new-key");
    click(dom, dom.window.document.getElementById("browser-credentials-save-btn"));

    await waitFor(
      () => (dom.window.document.getElementById("browser-credentials-status")?.textContent || "").includes("safeStorage write failed"),
      "保存失败提示展示",
    );
    const runtimeCredsAfterFail = booted.services.ports.credentialsStatePort.getCredentials();
    assert.equal(runtimeCredsAfterFail.paddleToken, "old-paddle-token", "保存失败不得污染运行态 paddleToken");
    assert.equal(runtimeCredsAfterFail.modelApiKey, "old-model-key", "保存失败不得污染运行态 modelApiKey");

    // Explicit clear button -> sends clearUndecryptableCredentials and clears runtime only after IPC succeeds
    failNextSave = false;
    const clearPaddleBtn = dom.window.document.getElementById("browser-paddle-token-clear-btn");
    assert.ok(clearPaddleBtn, "设置 UI 提供显式清空按钮");
    click(dom, clearPaddleBtn);
    await waitFor(
      () => booted.services.ports.credentialsStatePort.getCredentials().paddleToken === "",
      "显式清空成功后运行态 paddleToken 归空",
    );
    const lastPayload = recordedPayloads.at(-1);
    assert.deepEqual(lastPayload.clearUndecryptableCredentials, ["paddleToken"]);
    assert.equal(lastPayload.paddleToken, "");
  } finally {
    booted.root?.unmount();
    booted.services?.dispose();
    globalThis.fetch = prevFetch;
    resetDesktopPersistedSnapshotForTests();
    dom.window.close();
  }
});

test("P0-F1: BookDetailDialog & BookTranslateProgressPanel isolate cross-book statusCard, keep background polling alive, preserve tab on defaultTab changes, and retryStage uses target job metadata", async () => {
  const dom = setupDom("http://localhost/index.html");
  const React = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { createHomeComposition } = await import("../src/pages/home/composition.js");
  const { HomeApp } = await import("../src/pages/home/HomeApp.jsx");
  const { BookDetailRightTabs } = await import("../src/pages/home/features/library/detail/tabs/BookDetailRightTabs.jsx");
  const { mountJobRuntimeFeature } = await import("../src/js/features/job-runtime/controller.js");
  const { createInitialState } = await import("../src/js/state/slices.js");
  const { readActiveJobId, writeActiveJobId } = await import("../src/js/features/job-runtime/active-job-storage.js");

  // 1. BookDetailRightTabs resets ONLY on [open, resetKey], not when defaultTab changes
  const tabHost = dom.window.document.createElement("div");
  dom.window.document.body.appendChild(tabHost);
  const tabRoot = createRoot(tabHost);
  tabRoot.render(
    React.createElement(BookDetailRightTabs, {
      open: true,
      resetKey: "doc-1",
      defaultTab: "translate",
      overviewTab: React.createElement("div", null, "overview"),
      translateTab: React.createElement("div", null, "translate"),
      moreTab: React.createElement("div", null, "more"),
    }),
  );
  await waitFor(() => dom.window.document.getElementById("book-detail-tab-overview"), "BookDetailRightTabs 挂载");
  click(dom, dom.window.document.getElementById("book-detail-tab-overview"));
  await waitFor(
    () => dom.window.document.getElementById("book-detail-tab-overview").dataset.active === "true",
    "手动切到简介 Tab",
  );
  // Changing defaultTab while [open, resetKey] stay unchanged must NOT yank user back
  tabRoot.render(
    React.createElement(BookDetailRightTabs, {
      open: true,
      resetKey: "doc-1",
      defaultTab: "overview",
      overviewTab: React.createElement("div", null, "overview"),
      translateTab: React.createElement("div", null, "translate"),
      moreTab: React.createElement("div", null, "more"),
    }),
  );
  await wait(20);
  tabRoot.render(
    React.createElement(BookDetailRightTabs, {
      open: true,
      resetKey: "doc-1",
      defaultTab: "translate",
      overviewTab: React.createElement("div", null, "overview"),
      translateTab: React.createElement("div", null, "translate"),
      moreTab: React.createElement("div", null, "more"),
    }),
  );
  await wait(20);
  assert.equal(
    dom.window.document.getElementById("book-detail-tab-overview").dataset.active,
    "true",
    "defaultTab 变化不得强行重置用户手动切换的 Tab",
  );
  // Changing resetKey DOES reset to defaultTab
  tabRoot.render(
    React.createElement(BookDetailRightTabs, {
      open: true,
      resetKey: "doc-2",
      defaultTab: "translate",
      overviewTab: React.createElement("div", null, "overview"),
      translateTab: React.createElement("div", null, "translate"),
      moreTab: React.createElement("div", null, "more"),
    }),
  );
  await waitFor(
    () => dom.window.document.getElementById("book-detail-tab-translate").dataset.active === "true",
    "resetKey 变化时按 defaultTab 重置",
  );
  tabRoot.unmount();
  tabHost.remove();

  // 2. BookDetailDialog cross-book isolation + background polling preservation
  const prevFetch = globalThis.fetch;
  const polledJobIds = [];
  globalThis.fetch = async (url) => {
    const raw = String(url);
    const jobMatch = raw.match(/\/jobs\/([^/?]+)/);
    if (jobMatch) {
      polledJobIds.push(jobMatch[1]);
      if (jobMatch[1] === "job-A") {
        return Response.json({
          code: 0,
          data: { job_id: "job-A", document_id: "doc-A", title: "Book A", status: "running", stage: "translate" },
        });
      }
      return Response.json({
        code: 0,
        data: { job_id: jobMatch[1], document_id: "doc-B", title: "Book B", status: "succeeded", stage: "finished" },
      });
    }
    if (raw.includes("/documents/doc-B")) {
      return Response.json({
        code: 0,
        data: { document_id: "doc-B", title: "Book B", active_job_id: "job-B", status: "succeeded", page_count: 12 },
      });
    }
    if (raw.includes("/documents/doc-C")) {
      return Response.json({
        code: 0,
        data: { document_id: "doc-C", title: "Book C", page_count: 6 },
      });
    }
    return Response.json({ code: 0, data: { documents: [], items: [], total: 0 } });
  };

  const services = createHomeComposition({
    initialDesktopMode: false,
    fetchGlossaries: async () => ({ items: [] }),
    loadPersistedDeveloperConfig: () => ({}),
    loadPersistedBrowserConfig: () => ({}),
  });
  services.initialize();
  const host = dom.window.document.createElement("div");
  host.id = "home-root";
  dom.window.document.body.appendChild(host);
  const root = createRoot(host);
  root.render(React.createElement(HomeApp, { services }));

  try {
    await waitFor(() => dom.window.document.getElementById("app-shell"), "HomeApp 挂载");

    // Start background running job A
    services.features.jobRuntimeFeature.startPolling("job-A", { silent: true });
    await waitFor(() => services.statusCard.store.getSnapshot().snapshot.jobId === "job-A", "Book A 开始后台轮询");
    assert.equal(readActiveJobId(), "job-A");
    assert.equal(services.features.jobRuntimeFeature.isActivePolling(), true);

    // Open completed Book B while Book A is running
    services.library.actions.openBookDetail({
      document_id: "doc-B",
      job_id: "job-B",
      active_job_id: "job-B",
      title: "Book B",
      status: "succeeded",
      library_only: false,
      output_pdf_ready: true,
    });
    await waitFor(() => dom.window.document.getElementById("book-detail-dialog"), "Book B 详情弹窗打开");

    // Book B must show Compare button (not blocked by Book A running!) and its own job-B progress card
    assert.ok(dom.window.document.getElementById("book-detail-compare-btn"), "已完成书 B 必须可对照阅读，不受书 A 运行态串台影响");
    const progressHost = dom.window.document.getElementById("book-detail-translate-progress");
    assert.equal(progressHost.dataset.jobId, "job-B");
    const statusCard = dom.window.document.getElementById("book-detail-job-status-card");
    assert.equal(statusCard.dataset.status, "succeeded", "书 B 状态卡必须显示 succeeded，绝不泄露书 A 的 running");

    // Background polling for Book A must remain alive and activeJobId must stay job-A!
    assert.equal(services.features.jobRuntimeFeature.currentJobId(), "job-A");
    assert.equal(readActiveJobId(), "job-A");
    assert.equal(services.features.jobRuntimeFeature.isActivePolling(), true);

    // 2b. Codex P0-01 counterexample:
    // While Book A (job-A) is actively running/polling, open completed Book B (job-B),
    // keep B's embedded status card open (verifying 0 React Maximum update depth exceeded errors),
    // then click B's "详情" button -> MUST open job-B, ALL detail requests MUST query job-B,
    // Markdown ZIP link MUST target job-B, and global running Book A stays untouched!
    const reactDepthErrors = [];
    const origConsoleError = console.error;
    console.error = (...args) => {
      const text = args.map((a) => String(a)).join(" ");
      if (text.includes("Maximum update depth exceeded")) {
        reactDepthErrors.push(text);
      }
      origConsoleError(...args);
    };

    const detailFetchedUrls = [];
    const detailFetchWrapper = globalThis.fetch;
    globalThis.fetch = async (url, init) => {
      const raw = String(url);
      if (raw.includes("/jobs/")) {
        detailFetchedUrls.push(raw);
      }
      if (raw.includes("/jobs/job-B/events")) {
        return Response.json({ code: 0, data: { items: [{ seq: 1, event: "done", message: "Book B finished" }] } });
      }
      if (raw.includes("/jobs/job-B/diagnostics")) {
        return Response.json({ code: 0, data: { summary: { ok: true } } });
      }
      if (raw.includes("/jobs/job-B/resume-plan")) {
        return Response.json({ code: 0, data: { can_resume: false, reason: "已完成" } });
      }
      if (raw.includes("/jobs/job-B/artifacts")) {
        return Response.json({ code: 0, data: { items: [{ artifact_key: "output_pdf", ready: true }] } });
      }
      if (raw.includes("/jobs/job-B/translation/diagnostics")) {
        return Response.json({ code: 0, data: { summary: { counts: { total: 3 } } } });
      }
      if (raw.includes("/jobs/job-B/translation/items")) {
        return Response.json({ code: 0, data: { items: [], total: 0 } });
      }
      if (raw.endsWith("/jobs/job-B")) {
        return Response.json({
          code: 0,
          data: {
            job_id: "job-B",
            document_id: "doc-B",
            title: "Book B",
            status: "succeeded",
            stage: "finished",
            markdown_bundle_ready: true,
            markdown_bundle_url: "/api/v1/jobs/job-B/artifacts/markdown_bundle_zip",
          },
        });
      }
      return detailFetchWrapper(url, init);
    };

    try {
      // Simulate Book A's global status card having its own markdown bundle URL
      services.statusCard.store.actions.setSnapshot({
        ...services.statusCard.store.getSnapshot().snapshot,
        jobId: "job-A",
        status: "running",
        markdownBundleReady: true,
        markdownBundleUrl: "/api/v1/jobs/job-A/artifacts/markdown_bundle_zip",
      });

      // Keep Book B open for 200ms while Book A stays active -> 0 React update depth errors
      await wait(200);
      assert.equal(
        reactDepthErrors.length,
        0,
        `打开已完成书 B 详情不得触发 React Maximum update depth exceeded，实际触发 ${reactDepthErrors.length} 次`,
      );

      // Clear recorded detail fetches before clicking B's "详情" button
      detailFetchedUrls.length = 0;
      const detailBtn = dom.window.document.getElementById("book-detail-status-detail-btn");
      assert.ok(detailBtn, "嵌入状态卡存在详情按钮");
      click(dom, detailBtn);

      await waitFor(
        () => dom.window.document.getElementById("status-detail-dialog") !== null,
        "点击书 B 详情打开二级详情弹窗",
      );
      await waitFor(
        () => dom.window.document.getElementById("status-detail-job-id")?.textContent === "job-B",
        "二级详情标题 Job ID 必须为 job-B（绝不串台 job-A）",
      );
      await wait(40);

      // Also switch to 高级诊断 tab -> translation diagnostics/items MUST query job-B
      click(dom, dom.window.document.getElementById("detail-tab-translation"));
      await waitFor(
        () => detailFetchedUrls.some((u) => u.includes("/jobs/job-B/translation/")),
        "高级诊断页请求 job-B 翻译诊断",
      );

      const nonPollingDetailFetches = detailFetchedUrls.filter((u) => !u.endsWith("/jobs/job-A"));
      assert.ok(nonPollingDetailFetches.length >= 4, `应发出针对 job-B 的详情请求，实际: ${JSON.stringify(detailFetchedUrls)}`);
      assert.ok(
        nonPollingDetailFetches.every((u) => u.includes("/jobs/job-B")),
        `二级详情所有请求必须绑定 job-B，绝不查 job-A，实际: ${JSON.stringify(nonPollingDetailFetches)}`,
      );
      const mdLink = dom.window.document.getElementById("markdown-bundle-btn");
      assert.ok(
        (mdLink?.getAttribute("data-url") || "").includes("job-B"),
        `Markdown ZIP 下载链接必须绑定 job-B，实际: ${mdLink?.getAttribute("data-url")}`,
      );
      // Global running Book A must remain intact and NOT overwritten by Book B
      assert.equal(services.statusCard.store.getSnapshot().snapshot.jobId, "job-A");
      assert.equal(services.features.jobRuntimeFeature.currentJobId(), "job-A");
      assert.equal(services.features.jobRuntimeFeature.isActivePolling(), true);
      assert.equal(reactDepthErrors.length, 0, "全过程 0 次 React 更新深度错误");

      services.statusDetail.dialogStore.close();
      await waitFor(() => dom.window.document.getElementById("status-detail-dialog") === null, "关闭二级详情弹窗");
    } finally {
      console.error = origConsoleError;
      globalThis.fetch = detailFetchWrapper;
    }

    // Open untranslated Book C while Book A is running -> must NOT adopt job-A
    services.library.actions.openBookDetail({
      document_id: "doc-C",
      title: "Book C",
      library_only: true,
    });
    await waitFor(() => dom.window.document.getElementById("book-detail-translate-btn"), "未翻译书 C 展示翻译按钮");
    assert.equal(dom.window.document.getElementById("book-detail-compare-btn"), null, "未翻译书 C 不得串台书 A 的对照阅读按钮");
    assert.equal(services.features.jobRuntimeFeature.currentJobId(), "job-A");

    // Opening Book B in reader must NOT interrupt Book A polling or overwrite activeJobId
    services.library.actions.openJobReader("job-B");
    assert.equal(services.features.jobRuntimeFeature.currentJobId(), "job-A");
    assert.equal(readActiveJobId(), "job-A");
    assert.equal(services.features.jobRuntimeFeature.isActivePolling(), true);

    // 3. retryStage with explicit jobId="job-B" uses Book B metadata, NOT current running Book A
    const retryPayloads = [];
    const runtimeState = createInitialState();
    writeActiveJobId("job-A");
    const controller = mountJobRuntimeFeature({
      state: runtimeState,
      apiPrefix: "/api/v1",
      buildJobDetailEndpoint: (id) => `/api/v1/jobs/${id}`,
      fetchJobPayload: async (id) => ({
        job_id: id,
        document_id: id === "job-A" ? "doc-A" : "doc-B",
        title: id === "job-A" ? "Book A" : "Book B",
        status: "running",
      }),
      fetchJobEvents: async () => ({ items: [] }),
      fetchJobArtifactsManifest: async () => ({ artifacts: [] }),
      fetchJobStageActions: async () => ({ actions: [] }),
      retryJobStage: async (jobId, _prefix, stage, body) => {
        retryPayloads.push({ jobId, stage, body });
        return { job_id: jobId, status: "running" };
      },
      submitJson: async () => ({}),
      renderJob: () => {},
      renderJobSecondaryPatch: () => {},
      setText: () => {},
      setWorkflowSections: () => {},
      resetUploadProgress: () => {},
      resetUploadedFile: () => {},
      applyWorkflowMode: () => {},
      clearPageRanges: () => {},
      updateJobWarning: () => {},
      activateDetailTab: () => {},
      findJobMetadata: (targetId) => (
        targetId === "job-B"
          ? { job_id: "job-B", document_id: "doc-B", title: "Book B Title", display_name: "Book B Title", page_count: 18, cover_url: "/cover-b" }
          : null
      ),
    });

    controller.startPolling("job-A", { silent: true });
    await wait(20);
    await controller.retryStage("render", { jobId: "job-B", createNewJob: false });
    assert.equal(retryPayloads.length, 1);
    assert.equal(retryPayloads[0].jobId, "job-B");
    assert.equal(retryPayloads[0].body.document_id, "doc-B");
    assert.equal(retryPayloads[0].body.title, "Book B Title");
    assert.equal(retryPayloads[0].body.cover_url, "/cover-b");
    controller.stopPolling();
  } finally {
    root.unmount();
    services.dispose();
    host.remove();
    globalThis.fetch = prevFetch;
    dom.window.close();
  }
});

test("P1-F0: useProtectedPdfFile isolates cached buffer from pdf.js Worker transfer detach, supports bypassCache, and appends updated_at cache version", async () => {
  const {
    getCachedProtectedPdf,
    invalidateProtectedPdfCache,
    loadProtectedPdfFile,
    setCachedProtectedPdf,
  } = await import("../src/pages/reader/pdf/useProtectedPdfFile.js");
  const { appendCacheVersionToUrl } = await import("../src/pages/reader/hooks/use-reader-session.js");

  invalidateProtectedPdfCache();
  let fetchCount = 0;
  const fetchMock = async () => {
    fetchCount += 1;
    const bytes = new Uint8Array([0x25, 0x50, 0x44, 0x46, fetchCount]);
    return {
      ok: true,
      arrayBuffer: async () => bytes.buffer.slice(0),
    };
  };

  // 1. Load file and simulate pdf.js transferring file.data.buffer to Web Worker (detaches buffer -> byteLength 0)
  const first = await loadProtectedPdfFile("http://127.0.0.1:41200/api/v1/jobs/j1/pdf", fetchMock);
  assert.equal(fetchCount, 1);
  assert.equal(first.data.byteLength, 5);
  structuredClone(first.data.buffer, { transfer: [first.data.buffer] });
  assert.equal(first.data.byteLength, 0, "returned copy was detached by Worker transfer");

  // 2. Reading again from cache must still return a LIVE 5-byte copy without throwing
  const second = await loadProtectedPdfFile("http://127.0.0.1:41200/api/v1/jobs/j1/pdf", fetchMock);
  assert.equal(fetchCount, 1, "cache master stayed intact");
  assert.equal(second.data.byteLength, 5);
  assert.equal(second.data[0], 0x25);

  // 3. Explicit bypassCache (retryPane) must re-fetch fresh bytes
  const retried = await loadProtectedPdfFile(
    "http://127.0.0.1:41200/api/v1/jobs/j1/pdf",
    fetchMock,
    { bypassCache: true },
  );
  assert.equal(fetchCount, 2);
  assert.equal(retried.data[4], 2);

  // 4. Attempting to cache an already-detached buffer never throws and returns null on read
  const detached = new Uint8Array([1, 2, 3]);
  structuredClone(detached.buffer, { transfer: [detached.buffer] });
  setCachedProtectedPdf("http://127.0.0.1:41200/api/v1/jobs/detached/pdf", { data: detached });
  assert.equal(getCachedProtectedPdf("http://127.0.0.1:41200/api/v1/jobs/detached/pdf"), null);

  // 5. appendCacheVersionToUrl appends updated_at version query param cleanly
  assert.equal(
    appendCacheVersionToUrl("http://127.0.0.1:41200/api/v1/jobs/j1/pdf", "2027-01-01T10:00:00Z"),
    "http://127.0.0.1:41200/api/v1/jobs/j1/pdf?v=2027-01-01T10%3A00%3A00Z",
  );
  assert.equal(
    appendCacheVersionToUrl("/api/v1/jobs/j1/pdf?download=1", "2027-01-01T10:00:00Z"),
    "/api/v1/jobs/j1/pdf?download=1&v=2027-01-01T10%3A00%3A00Z",
  );
  assert.equal(
    appendCacheVersionToUrl("mock://demo.pdf", "2027-01-01T10:00:00Z"),
    "mock://demo.pdf",
  );
});
