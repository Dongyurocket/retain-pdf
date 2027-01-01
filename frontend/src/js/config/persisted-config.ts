import {
  isDesktopMode,
  persistedDesktopSnapshot,
  savePersistedBrowserConfig,
  savePersistedDeveloperConfig,
} from "./desktop-persistence.js";
import {
  normalizeBrowserStoredConfig,
  normalizeDeveloperStoredConfig,
  readBrowserStoredConfig,
  readDeveloperStoredConfig,
  stripSensitiveBrowserConfig,
  writeBrowserStoredConfig,
  writeDeveloperStoredConfig,
} from "./storage.js";

function preferNonEmpty(primary = "", fallback = "") {
  const a = `${primary ?? ""}`.trim();
  if (a) {
    return a;
  }
  return `${fallback ?? ""}`.trim();
}

/**
 * 读取用户凭据：
 * - 浏览器：localStorage（保留原有行为）
 * - 桌面：以 desktop snapshot 内存态为敏感凭据唯一真相，仅用非敏感 shadow 兜底非敏感字段，
 *   严禁从 localStorage 复活已清空或旧版残留的明文密钥。
 */
export function loadBrowserStoredConfig() {
  if (!isDesktopMode()) {
    return normalizeBrowserStoredConfig(readBrowserStoredConfig());
  }
  const fromStorage = stripSensitiveBrowserConfig(readBrowserStoredConfig());
  const snapshot = persistedDesktopSnapshot();
  if (!snapshot?.browserConfig) {
    return fromStorage;
  }
  const fromSnap = normalizeBrowserStoredConfig(snapshot.browserConfig);
  return normalizeBrowserStoredConfig({
    aiAskConfig: fromSnap.aiAskConfig ?? fromStorage.aiAskConfig,
    ocrProvider: fromSnap.ocrProvider || fromStorage.ocrProvider,
    paddleToken: fromSnap.paddleToken,
    mineruToken: fromSnap.mineruToken,
    ocrOptions: {
      paddle: { ...fromStorage.ocrOptions?.paddle, ...fromSnap.ocrOptions?.paddle },
      mineru: { ...fromStorage.ocrOptions?.mineru, ...fromSnap.ocrOptions?.mineru },
    },
    modelApiKey: fromSnap.modelApiKey,
    model: preferNonEmpty(fromSnap.model, fromStorage.model),
    baseUrl: preferNonEmpty(fromSnap.baseUrl, fromStorage.baseUrl),
    url: preferNonEmpty(fromSnap.url, fromStorage.url),
    translationOptions: { ...fromStorage.translationOptions, ...fromSnap.translationOptions },
    renderConfig: { ...(fromStorage.renderConfig as object), ...(fromSnap.renderConfig as object) },
  });
}

export function saveBrowserStoredConfig(payload = {}) {
  writeBrowserStoredConfig(payload, { stripSecrets: isDesktopMode() });
}

export async function savePersistedBrowserStoredConfig(payload = {}) {
  const nextBrowserConfig = normalizeBrowserStoredConfig(payload);
  if (!isDesktopMode()) {
    saveBrowserStoredConfig(nextBrowserConfig);
    return savePersistedBrowserConfig(nextBrowserConfig);
  }
  // 桌面模式先经主进程安全落盘，再由 desktop-persistence 更新内存快照与无密钥影子副本；
  // 若 IPC 失败（如 safeStorage 不可用），不污染内存与 localStorage。
  return savePersistedBrowserConfig(nextBrowserConfig);
}

export function loadDeveloperStoredConfig() {
  const snapshot = persistedDesktopSnapshot();
  return isDesktopMode() && snapshot
    ? snapshot.developerConfig
    : normalizeDeveloperStoredConfig(readDeveloperStoredConfig());
}

export function saveDeveloperStoredConfig(payload = {}) {
  writeDeveloperStoredConfig(payload);
}

export async function savePersistedDeveloperStoredConfig(payload = {}) {
  const nextDeveloperConfig = normalizeDeveloperStoredConfig(payload);
  if (!isDesktopMode()) {
    saveDeveloperStoredConfig(nextDeveloperConfig);
    return savePersistedDeveloperConfig(nextDeveloperConfig);
  }
  return savePersistedDeveloperConfig(nextDeveloperConfig);
}
