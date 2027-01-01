import { getDesktopHost, isDesktopHostAvailable } from "../desktop/host.js";
import { isTrustedWindowMessage, runtimeConfig, setRuntimeConfig } from "./runtime.js";
import { normalizeDesktopRuntimeSettings } from "./runtime-settings.js";
import {
  buildRuntimeConfig,
  desktopRuntimeToBrowserConfig,
  isObject,
  normalizeBrowserStoredConfig,
  normalizeDeveloperStoredConfig,
  readBrowserStoredConfig,
  readDeveloperStoredConfig,
  scrubLegacyLocalStorageSecrets,
  stripSensitiveBrowserConfig,
  stripSensitiveDeveloperConfig,
  writeBrowserStoredConfig,
  writeDeveloperStoredConfig,
} from "./storage.js";

export const DESKTOP_API_BASE_MESSAGE = "retainpdf:desktop-api-base";
export const DESKTOP_API_BASE_CHANGED_EVENT = "retainpdf:api-base-changed";

const LOOPBACK_API_BASE_RE = /^http:\/\/(?:127\.0\.0\.1|localhost):(\d{1,5})$/i;

let desktopPersistedSnapshot: any = null;
let apiBaseBridgeUnsubscribe: (() => void) | null = null;
let apiBaseMessageListenerBound = false;

export function isDesktopMode() {
  return isDesktopHostAvailable();
}

export function persistedDesktopSnapshot() {
  return desktopPersistedSnapshot;
}

export function resetDesktopPersistedSnapshotForTests() {
  desktopPersistedSnapshot = null;
  apiBaseBridgeUnsubscribe?.();
  apiBaseBridgeUnsubscribe = null;
}

export function normalizeLoopbackApiBase(value: unknown): string {
  const trimmed = typeof value === "string" ? value.trim().replace(/\/+$/, "") : "";
  const match = LOOPBACK_API_BASE_RE.exec(trimmed);
  if (!match) {
    return "";
  }
  const port = Number(match[1]);
  if (!Number.isInteger(port) || port <= 0 || port >= 65536) {
    return "";
  }
  return trimmed;
}

function applyDynamicApiBase(nextApiBase: unknown) {
  const normalized = normalizeLoopbackApiBase(nextApiBase);
  if (!normalized) {
    return false;
  }
  setRuntimeConfig({ apiBase: normalized });
  if (desktopPersistedSnapshot?.runtimeConfig) {
    desktopPersistedSnapshot = {
      ...desktopPersistedSnapshot,
      runtimeConfig: {
        ...desktopPersistedSnapshot.runtimeConfig,
        apiBase: normalized,
      },
    };
  }
  if (typeof window !== "undefined" && typeof window.dispatchEvent === "function" && typeof CustomEvent === "function") {
    try {
      window.dispatchEvent(new CustomEvent(DESKTOP_API_BASE_CHANGED_EVENT, {
        detail: { apiBase: normalized },
      }));
    } catch {
      // Ignore synthetic environments without full EventTarget support.
    }
  }
  return true;
}

function isApiBaseQueryAllowed(): boolean {
  if (isDesktopMode()) {
    return true;
  }
  if (typeof window === "undefined") {
    return false;
  }
  if (window.location?.protocol === "file:") {
    return true;
  }
  if ((window as unknown as { __RETAINPDF_ALLOW_API_BASE_QUERY__?: boolean }).__RETAINPDF_ALLOW_API_BASE_QUERY__ === true) {
    return true;
  }
  return false;
}

function applyApiBaseFromLocationSearch() {
  if (typeof window === "undefined" || !window.location?.search) {
    return "";
  }
  // 限制 ?api_base= 仅在桌面嵌入/明确授权环境生效，防止普通 Web 页被重定向至任意 loopback 端口。
  if (!isApiBaseQueryAllowed()) {
    return "";
  }
  try {
    const param = new URLSearchParams(window.location.search).get("api_base");
    const normalized = normalizeLoopbackApiBase(param);
    if (normalized) {
      setRuntimeConfig({ apiBase: normalized });
      return normalized;
    }
  } catch {
    // Ignore malformed query string.
  }
  return "";
}

function bindApiBaseListeners() {
  const bridge = getDesktopHost();
  if (bridge && !apiBaseBridgeUnsubscribe) {
    apiBaseBridgeUnsubscribe = bridge.onApiBaseChanged((payload) => {
      if (payload?.apiBase) {
        applyDynamicApiBase(payload.apiBase);
      }
    });
  }
  if (
    !apiBaseMessageListenerBound
    && typeof window !== "undefined"
    && typeof window.addEventListener === "function"
    && window.self !== window.top
  ) {
    apiBaseMessageListenerBound = true;
    window.addEventListener("message", (event: MessageEvent) => {
      if (event?.data?.type !== DESKTOP_API_BASE_MESSAGE) {
        return;
      }
      if (!isTrustedWindowMessage(event, window.parent)) {
        return;
      }
      applyDynamicApiBase(event.data.apiBase);
    });
  }
}

function normalizeDesktopPersistedConfig(payload: any = {}, fallback: any = {}) {
  const source = isObject(payload) ? payload : {};
  const base = isObject(fallback) ? fallback : {};
  const runtimeSource = {
    ...(isObject(base.runtimeConfig) ? base.runtimeConfig : {}),
    ...(isObject(source.runtimeConfig) ? source.runtimeConfig : {}),
  };
  // A partial IPC response must not replace browser shadow values with
  // defaults manufactured for fields that were never sent.
  // Keep browserConfig.translationOptions (camelCase task params) isolated from
  // runtimeSource.translationOptions, which may mirror snake_case engine options.
  const presentBrowserFields = (value: any, { includeTranslationOptions = true } = {}) => Object.fromEntries(
    Object.entries(desktopRuntimeToBrowserConfig(value))
      .filter(([key]) => Object.hasOwn(value, key) && (includeTranslationOptions || key !== "translationOptions")),
  );
  const browserConfig = normalizeBrowserStoredConfig({
    ...presentBrowserFields(base),
    ...(isObject(base.browserConfig) ? base.browserConfig : {}),
    ...presentBrowserFields(runtimeSource, { includeTranslationOptions: false }),
    ...presentBrowserFields(source),
    ...(isObject(source.browserConfig) ? source.browserConfig : {}),
  });
  const developerConfig = normalizeDeveloperStoredConfig(
    source.developerConfig
      ?? runtimeSource.developerConfig
      ?? base.developerConfig
      ?? {},
  );
  return {
    desktopRuntimeConfig: normalizeDesktopRuntimeSettings({
      ...(isObject(base.desktopRuntimeConfig) ? base.desktopRuntimeConfig : {}),
      ...(isObject(source.desktopRuntimeConfig) ? source.desktopRuntimeConfig : {}),
    }),
    firstRunCompleted: source.firstRunCompleted ?? base.firstRunCompleted ?? false,
    closeToTrayHintShown: source.closeToTrayHintShown ?? base.closeToTrayHintShown ?? false,
    browserConfig,
    developerConfig,
    runtimeConfig: buildRuntimeConfig(browserConfig, developerConfig, runtimeSource),
    backendRestarted: Boolean(source.backendRestarted),
    backendRestartRequired: Boolean(source.backendRestartRequired),
    credentialStorageWarning: typeof source.credentialStorageWarning === "string"
      ? source.credentialStorageWarning
      : "",
    ...(Array.isArray(source.undecryptableCredentials)
      ? { undecryptableCredentials: [...source.undecryptableCredentials] }
      : {}),
    ...(typeof source.credentialStorageEncrypted === "boolean"
      ? { credentialStorageEncrypted: source.credentialStorageEncrypted }
      : {}),
  };
}

function persistShadowConfig(browserConfig: any, developerConfig: any) {
  // ADR-0008: 桌面模式写入 localStorage 影子副本前必须剥离全部敏感凭证（含嵌套敏感字段）。
  writeBrowserStoredConfig(browserConfig, { stripSecrets: true });
  writeDeveloperStoredConfig(stripSensitiveDeveloperConfig(developerConfig));
}

async function saveDesktopPersistedConfig(partial: any = {}) {
  const bridge = getDesktopHost();
  if (!bridge) {
    throw new Error("桌面接口不可用");
  }
  const baseline = desktopPersistedSnapshot || normalizeDesktopPersistedConfig({}, {
    browserConfig: stripSensitiveBrowserConfig(readBrowserStoredConfig()),
    developerConfig: readDeveloperStoredConfig(),
    runtimeConfig,
  });
  const merged = normalizeDesktopPersistedConfig({
    ...baseline,
    ...partial,
    browserConfig: partial.browserConfig
      ? { ...baseline.browserConfig, ...partial.browserConfig }
      : baseline.browserConfig,
    developerConfig: partial.developerConfig
      ? { ...baseline.developerConfig, ...partial.developerConfig }
      : baseline.developerConfig,
    desktopRuntimeConfig: {
      ...baseline.desktopRuntimeConfig,
      ...(isObject(partial.desktopRuntimeConfig) ? partial.desktopRuntimeConfig : {}),
    },
    runtimeConfig: {
      ...baseline.runtimeConfig,
      ...(isObject(partial.runtimeConfig) ? partial.runtimeConfig : {}),
    },
  });
  // Advanced render settings live in developerConfig. Mirror renderConfig into
  // the browser/runtime shadow for reload/web parity, but never overwrite
  // browserConfig.translationOptions (camelCase task params) with
  // developerConfig.translationOptions (snake_case engine/Agent options).
  if (partial.developerConfig && Object.hasOwn(partial.developerConfig, "renderConfig")) {
    merged.browserConfig.renderConfig = { ...partial.developerConfig.renderConfig };
  }
  const explicitClearList = [
    ...(Array.isArray(partial.clearUndecryptableCredentials) ? partial.clearUndecryptableCredentials : []),
    ...(Array.isArray(partial.clearCredentials) ? partial.clearCredentials : []),
  ];
  const savePayload: Record<string, unknown> = {
    aiAskConfig: merged.browserConfig.aiAskConfig,
    desktopRuntimeConfig: merged.desktopRuntimeConfig,
    firstRunCompleted: merged.firstRunCompleted,
    closeToTrayHintShown: merged.closeToTrayHintShown,
    ocrProvider: merged.browserConfig.ocrProvider,
    paddleToken: explicitClearList.includes("paddleToken") ? "" : merged.browserConfig.paddleToken,
    mineruToken: explicitClearList.includes("mineruToken") ? "" : merged.browserConfig.mineruToken,
    ocrOptions: merged.browserConfig.ocrOptions,
    modelApiKey: explicitClearList.includes("modelApiKey") ? "" : merged.browserConfig.modelApiKey,
    model: merged.browserConfig.model,
    baseUrl: merged.browserConfig.baseUrl,
    url: merged.browserConfig.url,
    translationOptions: merged.browserConfig.translationOptions,
    renderConfig: merged.browserConfig.renderConfig,
    developerConfig: merged.developerConfig,
    runtimeConfig: {
      ...merged.runtimeConfig,
      ...(explicitClearList.includes("paddleToken") ? { paddleToken: "" } : {}),
      ...(explicitClearList.includes("mineruToken") ? { mineruToken: "" } : {}),
      ...(explicitClearList.includes("modelApiKey") ? { modelApiKey: "" } : {}),
    },
    ...(explicitClearList.length > 0 ? { clearUndecryptableCredentials: [...new Set(explicitClearList)] } : {}),
  };
  const response = await bridge.saveDesktopConfig(savePayload);
  desktopPersistedSnapshot = normalizeDesktopPersistedConfig(response, savePayload);
  setRuntimeConfig(desktopPersistedSnapshot.runtimeConfig);
  persistShadowConfig(desktopPersistedSnapshot.browserConfig, desktopPersistedSnapshot.developerConfig);
  return desktopPersistedSnapshot;
}

export async function savePersistedDesktopConfig(partial: any = {}) {
  if (!isDesktopMode()) {
    return {
      browserConfig: normalizeBrowserStoredConfig(partial.browserConfig),
      developerConfig: normalizeDeveloperStoredConfig(partial.developerConfig),
      runtimeConfig: buildRuntimeConfig(
        partial.browserConfig,
        partial.developerConfig,
        partial.runtimeConfig,
      ),
      firstRunCompleted: !!partial.firstRunCompleted,
      closeToTrayHintShown: !!partial.closeToTrayHintShown,
      backendRestarted: false,
      backendRestartRequired: false,
      credentialStorageWarning: "",
    };
  }
  return saveDesktopPersistedConfig(partial);
}

export async function loadPersistedConfig() {
  const bridge = getDesktopHost();
  if (!bridge) {
    const shadowBrowserConfig = readBrowserStoredConfig();
    const shadowDeveloperConfig = readDeveloperStoredConfig();
    return {
      browserConfig: normalizeBrowserStoredConfig(shadowBrowserConfig),
      developerConfig: normalizeDeveloperStoredConfig(shadowDeveloperConfig),
      runtimeConfig,
      firstRunCompleted: false,
      closeToTrayHintShown: false,
      backendRestarted: false,
      backendRestartRequired: false,
      credentialStorageWarning: "",
    };
  }
  // 一次性清理旧版桌面 localStorage 残留的明文密钥。
  scrubLegacyLocalStorageSecrets();
  const nonSecretShadow = stripSensitiveBrowserConfig(readBrowserStoredConfig());
  if (desktopPersistedSnapshot?.browserConfig?.aiAskConfig) {
    nonSecretShadow.aiAskConfig = desktopPersistedSnapshot.browserConfig.aiAskConfig;
  }
  const shadowDeveloperConfig = readDeveloperStoredConfig();
  const payload = await bridge.loadDesktopConfig();
  desktopPersistedSnapshot = normalizeDesktopPersistedConfig(payload, {
    browserConfig: nonSecretShadow,
    developerConfig: shadowDeveloperConfig,
    runtimeConfig,
  });
  setRuntimeConfig(desktopPersistedSnapshot.runtimeConfig);
  persistShadowConfig(desktopPersistedSnapshot.browserConfig, desktopPersistedSnapshot.developerConfig);
  return desktopPersistedSnapshot;
}

/**
 * 生产页面（home / detail / reader）在触发首次 API 请求前调用：
 * 1) 解析软打开 iframe 透传的 loopback api_base；
 * 2) 订阅主进程 / 父窗口 apiBase 动态更新事件；
 * 3) 桌面模式下异步拉取桌面持久化配置（含动态端口 41200+ 与旧明文清理）。
 */
export async function bootstrapDesktopRuntime() {
  applyApiBaseFromLocationSearch();
  bindApiBaseListeners();
  if (!isDesktopMode()) {
    return null;
  }
  try {
    return await loadPersistedConfig();
  } catch (error) {
    console.error("[desktop] failed to load persisted config during bootstrap:", error);
    // P0-D1：桌面端加载配置 IPC 失败必须向上抛出，由页面入口停止初始化并渲染可重试启动错误态，
    // 绝不静默继续向硬编码默认端口（41000）发请求。
    throw error;
  }
}

export async function savePersistedBrowserConfig(nextBrowserConfig: any) {
  if (!isDesktopMode()) {
    return {
      browserConfig: nextBrowserConfig,
      developerConfig: normalizeDeveloperStoredConfig(readDeveloperStoredConfig()),
      runtimeConfig,
      firstRunCompleted: false,
      closeToTrayHintShown: false,
      backendRestarted: false,
      backendRestartRequired: false,
      credentialStorageWarning: "",
    };
  }
  return saveDesktopPersistedConfig({ browserConfig: nextBrowserConfig });
}

export async function savePersistedDeveloperConfig(nextDeveloperConfig: any) {
  if (!isDesktopMode()) {
    return {
      browserConfig: normalizeBrowserStoredConfig(readBrowserStoredConfig()),
      developerConfig: nextDeveloperConfig,
      runtimeConfig,
      firstRunCompleted: false,
      closeToTrayHintShown: false,
      backendRestarted: false,
      backendRestartRequired: false,
      credentialStorageWarning: "",
    };
  }
  return saveDesktopPersistedConfig({ developerConfig: nextDeveloperConfig });
}

export async function desktopInvoke(command: string, args = {}) {
  const bridge = getDesktopHost();
  if (!bridge) {
    throw new Error("桌面接口不可用");
  }
  return bridge.invoke(command, args);
}

export async function openDesktopOutputDirectory() {
  const bridge = getDesktopHost();
  if (!bridge) {
    throw new Error("桌面接口不可用");
  }
  return bridge.openOutputDirectory();
}

export async function restartDesktopBackend() {
  const restartResult = await desktopInvoke("restart_backend");
  if (restartResult?.apiBase) {
    applyDynamicApiBase(restartResult.apiBase);
  }
  return loadPersistedConfig();
}
