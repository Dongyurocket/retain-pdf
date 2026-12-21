import { getDesktopHost, isDesktopHostAvailable } from "../desktop/host.js";
import { runtimeConfig, setRuntimeConfig } from "./runtime.js";
import { normalizeDesktopRuntimeSettings } from "./runtime-settings.js";
import {
  buildRuntimeConfig,
  desktopRuntimeToBrowserConfig,
  isObject,
  normalizeBrowserStoredConfig,
  normalizeDeveloperStoredConfig,
  readBrowserStoredConfig,
  readDeveloperStoredConfig,
  writeBrowserStoredConfig,
  writeDeveloperStoredConfig,
} from "./storage.js";

let desktopPersistedSnapshot = null;

const desktopBridge = getDesktopHost();

export function isDesktopMode() {
  return isDesktopHostAvailable();
}

export function persistedDesktopSnapshot() {
  return desktopPersistedSnapshot;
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
  const presentBrowserFields = (value, { includeTranslationOptions = true } = {}) => Object.fromEntries(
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
  };
}

function persistShadowConfig(browserConfig, developerConfig) {
  writeBrowserStoredConfig(browserConfig);
  writeDeveloperStoredConfig(developerConfig);
}

async function saveDesktopPersistedConfig(partial: any = {}) {
  const baseline = desktopPersistedSnapshot || normalizeDesktopPersistedConfig({}, {
    browserConfig: readBrowserStoredConfig(),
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
  const savePayload = {
    aiAskConfig: merged.browserConfig.aiAskConfig,
    desktopRuntimeConfig: merged.desktopRuntimeConfig,
    firstRunCompleted: merged.firstRunCompleted,
    closeToTrayHintShown: merged.closeToTrayHintShown,
    ocrProvider: merged.browserConfig.ocrProvider,
    paddleToken: merged.browserConfig.paddleToken,
    mineruToken: merged.browserConfig.mineruToken,
    ocrOptions: merged.browserConfig.ocrOptions,
    modelApiKey: merged.browserConfig.modelApiKey,
    model: merged.browserConfig.model,
    baseUrl: merged.browserConfig.baseUrl,
    url: merged.browserConfig.url,
    translationOptions: merged.browserConfig.translationOptions,
    renderConfig: merged.browserConfig.renderConfig,
    developerConfig: merged.developerConfig,
    runtimeConfig: merged.runtimeConfig,
  };
  const response = await desktopBridge.saveDesktopConfig(savePayload);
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
    };
  }
  return saveDesktopPersistedConfig(partial);
}

export async function loadPersistedConfig() {
  const shadowBrowserConfig = readBrowserStoredConfig();
  const shadowDeveloperConfig = readDeveloperStoredConfig();
  if (!isDesktopMode()) {
    return {
      browserConfig: normalizeBrowserStoredConfig(shadowBrowserConfig),
      developerConfig: normalizeDeveloperStoredConfig(shadowDeveloperConfig),
      runtimeConfig,
      firstRunCompleted: false,
      closeToTrayHintShown: false,
    };
  }
  const payload = await desktopBridge.loadDesktopConfig();
  desktopPersistedSnapshot = normalizeDesktopPersistedConfig(payload, {
    browserConfig: shadowBrowserConfig,
    developerConfig: shadowDeveloperConfig,
    runtimeConfig,
  });
  setRuntimeConfig(desktopPersistedSnapshot.runtimeConfig);
  persistShadowConfig(desktopPersistedSnapshot.browserConfig, desktopPersistedSnapshot.developerConfig);
  return desktopPersistedSnapshot;
}

export async function savePersistedBrowserConfig(nextBrowserConfig) {
  if (!isDesktopMode()) {
    return {
      browserConfig: nextBrowserConfig,
      developerConfig: normalizeDeveloperStoredConfig(readDeveloperStoredConfig()),
      runtimeConfig,
      firstRunCompleted: false,
      closeToTrayHintShown: false,
    };
  }
  return saveDesktopPersistedConfig({ browserConfig: nextBrowserConfig });
}

export async function savePersistedDeveloperConfig(nextDeveloperConfig) {
  if (!isDesktopMode()) {
    return {
      browserConfig: normalizeBrowserStoredConfig(readBrowserStoredConfig()),
      developerConfig: nextDeveloperConfig,
      runtimeConfig,
      firstRunCompleted: false,
      closeToTrayHintShown: false,
    };
  }
  return saveDesktopPersistedConfig({ developerConfig: nextDeveloperConfig });
}

export async function desktopInvoke(command, args = {}) {
  if (!desktopBridge) {
    throw new Error("桌面接口不可用");
  }
  return desktopBridge.invoke(command, args);
}

export async function openDesktopOutputDirectory() {
  if (!desktopBridge) {
    throw new Error("桌面接口不可用");
  }
  return desktopBridge.openOutputDirectory();
}

export async function restartDesktopBackend() {
  await desktopInvoke("restart_backend");
  return loadPersistedConfig();
}
