const fs = require("fs");
const path = require("path");
const { normalizeDesktopRuntimeSettings, normalizeAiAskConfig } = require("./runtime-settings");

const DEFAULT_OCR_PROVIDER = "paddle";
const DEFAULT_MODEL = "deepseek-flash";
const DEFAULT_BASE_URL = "https://api.deepseek.com/v1";

function createDesktopConfigStore(app, options = {}) {
  const desktopApiKey = options.desktopApiKey || "";

  // 端口已动态化：实际端口由 main 进程在启动时解析，经此回调注入前端 apiBase。
  // 回调未就绪（尚未解析完成）时回退到默认口，与前端 runtime.ts 的兑底值保持一致。
  function resolveRuntimeApiBase() {
    if (typeof options.resolveApiBase === "function") {
      const value = options.resolveApiBase();
      if (typeof value === "string" && value.trim()) {
        return value.trim();
      }
    }
    return "http://127.0.0.1:41000";
  }

  function createDefaultDesktopConfig() {
    return {
      firstRunCompleted: false,
      ocrProvider: DEFAULT_OCR_PROVIDER,
      mineruToken: "",
      paddleToken: "",
      ocrOptions: {},
      modelApiKey: "",
      model: DEFAULT_MODEL,
      baseUrl: DEFAULT_BASE_URL,
      url: "",
      translationOptions: {},
      renderConfig: {},
      aiAskConfig: normalizeAiAskConfig(),
      desktopRuntimeConfig: normalizeDesktopRuntimeSettings(),
      developerConfig: {},
      closeToTrayHintShown: false,
    };
  }

  function resolveDesktopConfigPath() {
    return path.join(app.getPath("userData"), "desktop-config.json");
  }

  function loadDesktopConfig() {
    const configPath = resolveDesktopConfigPath();
    if (!fs.existsSync(configPath)) {
      return createDefaultDesktopConfig();
    }
    try {
      const raw = fs.readFileSync(configPath, "utf8");
      return normalizeDesktopConfig(JSON.parse(raw));
    } catch (error) {
      console.error(`[desktop] failed to load desktop config: ${error?.message || error}`);
      return createDefaultDesktopConfig();
    }
  }

  function saveDesktopConfig(payload = {}) {
    const nextConfig = mergeDesktopConfig(loadDesktopConfig(), payload);
    const configPath = resolveDesktopConfigPath();
    fs.mkdirSync(path.dirname(configPath), { recursive: true });
    fs.writeFileSync(configPath, `${JSON.stringify(nextConfig, null, 2)}\n`, "utf8");
    return nextConfig;
  }

  function buildDesktopRuntimeConfig(config) {
    return {
      apiBase: resolveRuntimeApiBase(),
      xApiKey: desktopApiKey,
      ...buildBrowserConfig(config),
      model: config.model || DEFAULT_MODEL,
      baseUrl: config.baseUrl || DEFAULT_BASE_URL,
      url: config.url || "",
      translationOptions: config.translationOptions || {},
      renderConfig: config.renderConfig || {},
      developerConfig: config.developerConfig || {},
    };
  }

  function buildDesktopConfigResponse(config) {
    return {
      firstRunCompleted: config.firstRunCompleted,
      desktopRuntimeConfig: normalizeDesktopRuntimeSettings(config.desktopRuntimeConfig),
      closeToTrayHintShown: config.closeToTrayHintShown,
      browserConfig: buildBrowserConfig(config),
      developerConfig: config.developerConfig || {},
      runtimeConfig: buildDesktopRuntimeConfig(config),
    };
  }

  return {
    buildBrowserConfig,
    buildDesktopConfigResponse,
    buildDesktopRuntimeConfig,
    createDefaultDesktopConfig,
    loadDesktopConfig,
    resolveDesktopConfigPath,
    saveDesktopConfig,
  };
}

function buildBrowserConfig(config) {
  return {
    aiAskConfig: normalizeAiAskConfig(config.aiAskConfig),
    ocrProvider: config.ocrProvider || DEFAULT_OCR_PROVIDER,
    mineruToken: config.mineruToken || "",
    paddleToken: config.paddleToken || "",
    ocrOptions: normalizeOcrOptions(config.ocrOptions),
    modelApiKey: config.modelApiKey || "",
    model: config.model || DEFAULT_MODEL,
    baseUrl: config.baseUrl || DEFAULT_BASE_URL,
    url: config.url || "",
    translationOptions: config.translationOptions || {},
    renderConfig: config.renderConfig || {},
  };
}

function hasOwn(target, key) {
  return Object.prototype.hasOwnProperty.call(target, key);
}

function normalizeOcrProvider(value) {
  const provider = typeof value === "string" ? value.trim().toLowerCase() : "";
  return /^[a-z][a-z0-9_-]*$/.test(provider) ? provider : DEFAULT_OCR_PROVIDER;
}

function normalizeOcrOptions(value) {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    return {};
  }
  const normalized = {};
  for (const [providerId, options] of Object.entries(value)) {
    if (typeof options === "object" && options !== null && !Array.isArray(options)) {
      if (!/^[a-z][a-z0-9_-]*$/.test(providerId)) continue;
      normalized[providerId] = Object.fromEntries(Object.entries(options).filter(([key, entry]) =>
        !["command", "raw_provider", "__proto__", "constructor", "prototype"].includes(key)
        && (typeof entry === "string" || typeof entry === "boolean"
          || (typeof entry === "number" && Number.isFinite(entry)))));
    }
  }
  return normalized;
}

function normalizeTrimmedString(value, fallback = "") {
  return typeof value === "string" ? value.trim() : fallback;
}

function normalizeDesktopConfig(raw = {}) {
  const defaults = {
    mineruToken: "",
    paddleToken: "",
    ocrOptions: {},
    modelApiKey: "",
    model: DEFAULT_MODEL,
    baseUrl: DEFAULT_BASE_URL,
    url: "",
    translationOptions: {},
  };
  return {
    firstRunCompleted: !!raw.firstRunCompleted,
    aiAskConfig: normalizeAiAskConfig(raw.aiAskConfig),
    desktopRuntimeConfig: normalizeDesktopRuntimeSettings(raw.desktopRuntimeConfig),
    ocrProvider: normalizeOcrProvider(raw.ocrProvider),
    mineruToken: normalizeTrimmedString(raw.mineruToken, defaults.mineruToken),
    paddleToken: normalizeTrimmedString(raw.paddleToken, defaults.paddleToken),
    ocrOptions: normalizeOcrOptions(raw.ocrOptions),
    modelApiKey: normalizeTrimmedString(raw.modelApiKey, defaults.modelApiKey),
    model: normalizeTrimmedString(raw.model, defaults.model),
    baseUrl: normalizeTrimmedString(raw.baseUrl, defaults.baseUrl),
    url: normalizeTrimmedString(raw.url, defaults.url),
    translationOptions: typeof raw.translationOptions === "object" && raw.translationOptions !== null && !Array.isArray(raw.translationOptions)
      ? { ...raw.translationOptions }
      : {},
    developerConfig: typeof raw.developerConfig === "object" && raw.developerConfig !== null
      ? { ...raw.developerConfig }
      : {},
    renderConfig: typeof raw.renderConfig === "object" && raw.renderConfig !== null && !Array.isArray(raw.renderConfig)
      ? { ...raw.renderConfig } : {},
    closeToTrayHintShown: !!raw.closeToTrayHintShown,
  };
}

function mergeDesktopConfig(currentConfig, payload = {}) {
  const merged = { ...currentConfig };
  const runtimeConfig = typeof payload.runtimeConfig === "object" && payload.runtimeConfig !== null
    ? payload.runtimeConfig
    : {};
  const keys = [
    "ocrProvider",
    "aiAskConfig",
    "mineruToken",
    "paddleToken",
    "ocrOptions",
    "modelApiKey",
    "model",
    "baseUrl",
    "url",
    "translationOptions",
    "renderConfig",
    "closeToTrayHintShown",
  ];
  for (const key of keys) {
    if (hasOwn(payload, key)) {
      merged[key] = payload[key];
      continue;
    }
    if (hasOwn(runtimeConfig, key)) {
      merged[key] = runtimeConfig[key];
    }
  }
  if (typeof payload.developerConfig === "object" && payload.developerConfig !== null) {
    merged.developerConfig = { ...payload.developerConfig };
    for (const key of ["renderConfig", "translationOptions"]) {
      if (!hasOwn(payload, key) && hasOwn(payload.developerConfig, key)) {
        merged[key] = { ...payload.developerConfig[key] };
      }
    }
  }
  if (hasOwn(payload, "firstRunCompleted")) {
    merged.firstRunCompleted = !!payload.firstRunCompleted;
  }
  if (hasOwn(payload, "desktopRuntimeConfig")) {
    merged.desktopRuntimeConfig = { ...currentConfig.desktopRuntimeConfig, ...payload.desktopRuntimeConfig };
  }
  return normalizeDesktopConfig(merged);
}

module.exports = {
  createDesktopConfigStore,
};
