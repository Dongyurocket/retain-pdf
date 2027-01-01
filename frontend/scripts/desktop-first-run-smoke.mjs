import { JSDOM } from "jsdom";

// 桌面首次配置与动态端口冒烟测试：
// 1) 覆盖历史 js/desktop/index.ts saveDesktopConfig 单次原子保存路径；
// 2) 覆盖真实生产入口 pages/home/boot.ts（41000 被占退避至 41200 冷启动、
//    initialDesktopMode 自动识别、localStorage 零明文、firstRunCompleted 持久化与
//    backendRestartRequired 告警提示链）。

const dom = new JSDOM("<!doctype html><html><body></body></html>", {
  url: "file:///tmp/index.html",
});
const memLocal = new Map();
const memSession = new Map();
const makeStorage = (map) => ({
  getItem(k) { return map.has(k) ? map.get(k) : null; },
  setItem(k, v) { map.set(k, String(v)); },
  removeItem(k) { map.delete(k); },
  clear() { map.clear(); },
});
Object.defineProperty(dom.window, "localStorage", { value: makeStorage(memLocal), configurable: true });
Object.defineProperty(dom.window, "sessionStorage", { value: makeStorage(memSession), configurable: true });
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

const desktopStore = {
  firstRunCompleted: false,
  closeToTrayHintShown: false,
  ocrProvider: "paddle",
  mineruToken: "",
  paddleToken: "",
  modelApiKey: "",
  developerConfig: {},
  runtimeConfig: {},
  apiPort: 41200,
};

let saveIpcCount = 0;
let restartRequiredNext = false;

function buildBrowserConfig(config) {
  return {
    ocrProvider: config.ocrProvider || "paddle",
    mineruToken: config.mineruToken || "",
    paddleToken: config.paddleToken || "",
    modelApiKey: config.modelApiKey || "",
  };
}

function buildRuntimeConfig(config) {
  return {
    apiBase: `http://127.0.0.1:${config.apiPort}`,
    xApiKey: "retain-pdf-desktop",
    ...buildBrowserConfig(config),
    model: "deepseek-flash",
    baseUrl: "https://api.deepseek.com/v1",
    developerConfig: config.developerConfig || {},
  };
}

dom.window.retainPdfDesktop = {
  platform: "win32",
  async invoke(command, args = {}) {
    if (command === "load_desktop_config") {
      return {
        firstRunCompleted: desktopStore.firstRunCompleted,
        closeToTrayHintShown: desktopStore.closeToTrayHintShown,
        browserConfig: buildBrowserConfig(desktopStore),
        developerConfig: desktopStore.developerConfig,
        runtimeConfig: buildRuntimeConfig(desktopStore),
        credentialStorageWarning: "",
        credentialStorageEncrypted: true,
      };
    }
    if (command === "save_desktop_config") {
      saveIpcCount += 1;
      const payload = args?.payload || {};
      Object.assign(desktopStore, {
        firstRunCompleted: !!payload.firstRunCompleted,
        closeToTrayHintShown: !!payload.closeToTrayHintShown,
        ocrProvider: payload.ocrProvider || desktopStore.ocrProvider,
        mineruToken: payload.mineruToken || "",
        paddleToken: payload.paddleToken || "",
        modelApiKey: payload.modelApiKey || "",
        developerConfig: payload.developerConfig || {},
        runtimeConfig: payload.runtimeConfig || {},
      });
      return {
        firstRunCompleted: desktopStore.firstRunCompleted,
        closeToTrayHintShown: desktopStore.closeToTrayHintShown,
        browserConfig: buildBrowserConfig(desktopStore),
        developerConfig: desktopStore.developerConfig,
        runtimeConfig: buildRuntimeConfig(desktopStore),
        backendRestarted: !restartRequiredNext,
        backendRestartRequired: restartRequiredNext,
        credentialStorageWarning: "",
        credentialStorageEncrypted: true,
      };
    }
    if (command === "restart_backend") {
      desktopStore.apiPort = 41201;
      return { ok: true, apiPort: 41201, apiBase: "http://127.0.0.1:41201" };
    }
    throw new Error(`unsupported command: ${command}`);
  },
  async loadDesktopConfig() {
    return this.invoke("load_desktop_config");
  },
  async saveDesktopConfig(payload = {}) {
    return this.invoke("save_desktop_config", { payload });
  },
  onStartupProgress() {
    return () => {};
  },
  onApiBaseChanged() {
    return () => {};
  },
};

// 注入历史遗留的明文密钥，验证启动时被清理
dom.window.localStorage.setItem(
  "retainpdf.browser.config.v1",
  JSON.stringify({ paddleToken: "stale-plaintext-token", modelApiKey: "stale-plaintext-key" }),
);

const fetchedUrls = [];
globalThis.fetch = async (url) => {
  fetchedUrls.push(String(url));
  return Response.json({ code: 0, data: { documents: [], items: [], total: 0 } });
};

// ── 1. 真实生产入口（pages/home/boot.ts）冒烟 ──────────────────────
const [{ bootstrapHomeEntry }, { apiBase, setRuntimeConfig }] = await Promise.all([
  import("../src/pages/home/boot.ts"),
  import("../src/js/config/runtime.ts"),
]);

setRuntimeConfig({ apiBase: "http://127.0.0.1:41000", xApiKey: "retain-pdf-desktop" });
const booted = await bootstrapHomeEntry({
  compositionOptions: { appUpdateAutoCheckEnabled: false },
});

if (apiBase() !== "http://127.0.0.1:41200") {
  throw new Error(`expected dynamic port 41200 before first fetch, got: ${apiBase()}`);
}
if (fetchedUrls.some((u) => u.includes(":41000"))) {
  throw new Error(`cold start hit hardcoded 41000: ${JSON.stringify(fetchedUrls)}`);
}
const shadowAfterBoot = dom.window.localStorage.getItem("retainpdf.browser.config.v1") || "";
if (shadowAfterBoot.includes("stale-plaintext-token") || shadowAfterBoot.includes("stale-plaintext-key")) {
  throw new Error("legacy plaintext secrets were not scrubbed from localStorage on desktop boot");
}

// 等待 setupMode 首次配置弹窗渲染
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
let setupDialog = null;
for (let i = 0; i < 60; i += 1) {
  setupDialog = dom.window.document.getElementById("browser-credentials-dialog");
  if (setupDialog) break;
  await wait(15);
}
if (!setupDialog || setupDialog.dataset.setupMode !== "1") {
  throw new Error("expected production entry to open first-run setup dialog automatically");
}

const setter = Object.getOwnPropertyDescriptor(dom.window.HTMLInputElement.prototype, "value").set;
const paddleInput = dom.window.document.getElementById("browser-paddle-token");
const keyInput = dom.window.document.getElementById("browser-api-key");
setter.call(paddleInput, "smoke-paddle-secret");
paddleInput.dispatchEvent(new dom.window.Event("input", { bubbles: true }));
setter.call(keyInput, "smoke-deepseek-secret");
keyInput.dispatchEvent(new dom.window.Event("input", { bubbles: true }));
dom.window.document.getElementById("browser-credentials-save-btn").click();

for (let i = 0; i < 60 && saveIpcCount === 0; i += 1) {
  await wait(15);
}
await wait(30);

if (saveIpcCount !== 1) {
  throw new Error(`expected 1 atomic save_desktop_config IPC call, got: ${saveIpcCount}`);
}
if (desktopStore.firstRunCompleted !== true) {
  throw new Error("expected desktopStore.firstRunCompleted to be true after production setup save");
}
const shadowAfterSave = dom.window.localStorage.getItem("retainpdf.browser.config.v1") || "";
if (shadowAfterSave.includes("smoke-paddle-secret") || shadowAfterSave.includes("smoke-deepseek-secret")) {
  throw new Error("desktop credential save leaked plaintext secrets into localStorage");
}

// 验证 backendRestartRequired 告警提示与快捷重启按钮
restartRequiredNext = true;
booted.services.settingsHub.dialogStore.open({ tab: "api" });
for (let i = 0; i < 60 && !dom.window.document.getElementById("browser-api-key"); i += 1) {
  await wait(15);
}
setter.call(dom.window.document.getElementById("browser-api-key"), "smoke-deepseek-rotated");
dom.window.document.getElementById("browser-api-key").dispatchEvent(new dom.window.Event("input", { bubbles: true }));
dom.window.document.getElementById("browser-credentials-save-btn").click();
let restartBtn = null;
for (let i = 0; i < 60; i += 1) {
  restartBtn = dom.window.document.getElementById("browser-credentials-restart-backend-btn");
  if (restartBtn) break;
  await wait(15);
}
if (!restartBtn) {
  throw new Error("expected quick restart button when backendRestartRequired === true");
}
const statusEl = dom.window.document.getElementById("browser-credentials-status");
if (!statusEl?.classList.contains("is-warning")) {
  throw new Error(`expected warning status class for backendRestartRequired, got: ${statusEl?.className}`);
}

booted.root?.unmount();
booted.services.dispose();

// ── 2. 兼容层 js/desktop/index.ts saveDesktopConfig 单次原子保存验证 ──
desktopStore.firstRunCompleted = false;
saveIpcCount = 0;
restartRequiredNext = false;
const [{ saveDesktopConfig }, { state }] = await Promise.all([
  import("../src/js/desktop/index.ts"),
  import("../src/js/state/store.ts"),
]);

let caughtMessage = "";
try {
  await saveDesktopConfig(
    {
      ocrProvider: "paddle",
      paddleToken: "paddle-token",
      modelApiKey: "deepseek-key",
      markConfigured: true,
    },
    async () => {
      throw new Error("health 503");
    },
  );
} catch (error) {
  caughtMessage = error?.message || String(error);
}

if (saveIpcCount !== 1) {
  throw new Error(`expected js/desktop/index.ts saveDesktopConfig to issue 1 atomic IPC, got: ${saveIpcCount}`);
}
if (desktopStore.firstRunCompleted !== true) {
  throw new Error("expected desktopStore.firstRunCompleted to be true after legacy saveDesktopConfig");
}
if (state.desktopConfigured !== true) {
  throw new Error("expected state.desktopConfigured to be true after first-run save");
}
if (!caughtMessage.includes("首次配置已保存")) {
  throw new Error(`expected saved-first-run connectivity error, got: ${caughtMessage || "<empty>"}`);
}

dom.window.close();
console.log("desktop-first-run-smoke: ok");
