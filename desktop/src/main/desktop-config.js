const fs = require("fs");
const path = require("path");
const { normalizeDesktopRuntimeSettings, normalizeAiAskConfig } = require("./runtime-settings");

const DEFAULT_OCR_PROVIDER = "paddle";
const DEFAULT_MODEL = "deepseek-flash";
const DEFAULT_BASE_URL = "https://api.deepseek.com/v1";
const DEFAULT_RENDER_ENGINE = "typst";

const ENCRYPTED_CREDENTIAL_PREFIX = "safe:v1:";
const CREDENTIAL_FIELDS = [
  {
    key: "paddleToken",
    label: "Paddle Token",
    envName: "RETAIN_PADDLE_API_TOKEN",
  },
  {
    key: "mineruToken",
    label: "MinerU Token",
    envName: "RETAIN_MINERU_API_TOKEN",
  },
  {
    key: "modelApiKey",
    label: "模型 API Key",
    envName: "RETAIN_TRANSLATION_API_KEY",
  },
  {
    key: "aiAskConfig.apiKey",
    label: "AI 问答 API Key",
    envName: "RETAIN_AI_LLM_API_KEY",
  },
];
// The Rust API re-resolves redacted `request_json` credentials from these
// environment variables, so the desktop config remains the single source of
// truth for retries after a restart.

function resolveSafeStorage(options = {}) {
  if (Object.prototype.hasOwnProperty.call(options, "safeStorage")) {
    return { storage: options.safeStorage || null, electronRuntime: true };
  }
  try {
    const electron = require("electron");
    if (electron && typeof electron === "object") {
      return { storage: electron.safeStorage || null, electronRuntime: true };
    }
  } catch {
    // Running under plain Node (unit tests): safeStorage is unavailable.
  }
  return { storage: null, electronRuntime: false };
}

function credentialValue(config, field) {
  if (field.key === "aiAskConfig.apiKey") {
    return typeof config.aiAskConfig?.apiKey === "string" ? config.aiAskConfig.apiKey : "";
  }
  return typeof config[field.key] === "string" ? config[field.key] : "";
}

function setCredentialValue(config, field, value) {
  if (field.key === "aiAskConfig.apiKey") {
    config.aiAskConfig = { ...(config.aiAskConfig || {}), apiKey: value };
    return;
  }
  config[field.key] = value;
}

function createDesktopConfigStore(app, options = {}) {
  const desktopApiKey = options.desktopApiKey || "";
  const { storage: safeStorage, electronRuntime } = resolveSafeStorage(options);
  let credentialStorageWarning = "";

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

  function encryptionAvailable() {
    if (
      !safeStorage ||
      typeof safeStorage.encryptString !== "function" ||
      typeof safeStorage.decryptString !== "function"
    ) {
      return false;
    }
    try {
      if (typeof safeStorage.isEncryptionAvailable === "function") {
        return safeStorage.isEncryptionAvailable() === true;
      }
    } catch {
      return false;
    }
    return true;
  }

  function decryptCredential(value, field) {
    if (!value) return "";
    if (!value.startsWith(ENCRYPTED_CREDENTIAL_PREFIX)) return value;
    if (!encryptionAvailable()) {
      credentialStorageWarning =
        "系统安全存储不可用，无法解密已保存的凭证；请重新输入 Token。";
      return "";
    }
    try {
      const encoded = Buffer.from(value.slice(ENCRYPTED_CREDENTIAL_PREFIX.length), "base64");
      const plain = safeStorage.decryptString(encoded);
      return typeof plain === "string" ? plain : "";
    } catch (error) {
      credentialStorageWarning =
        `已保存的 ${field.label} 无法解密；请重新输入 Token。`;
      console.error(`[desktop] failed to decrypt stored ${field.key}: ${error?.message || error}`);
      return "";
    }
  }

  function decryptCredentials(config) {
    const decoded = { ...config };
    let needsMigration = false;
    let undecryptable = false;
    for (const field of CREDENTIAL_FIELDS) {
      const stored = credentialValue(config, field);
      if (stored && !stored.startsWith(ENCRYPTED_CREDENTIAL_PREFIX)) {
        needsMigration = true;
      }
      const plain = decryptCredential(stored, field);
      setCredentialValue(decoded, field, plain);
      if (stored && !plain) {
        undecryptable = true;
      }
    }
    return { config: decoded, needsMigration, undecryptable };
  }

  function encryptCredential(value, field) {
    if (!value) return "";
    if (value.startsWith(ENCRYPTED_CREDENTIAL_PREFIX)) return value;
    if (!encryptionAvailable()) {
      if (electronRuntime) {
        throw new Error(
          `系统安全存储（safeStorage）不可用，无法安全保存 ${field.label}；`
          + "请重新输入 Token 或配置操作系统钥匙串后重试。",
        );
      }
      // Plain Node (tests/tools) has no Electron safeStorage. Keep the value
      // usable in-process but surface the degraded storage explicitly.
      credentialStorageWarning =
        `当前运行环境没有 Electron 安全存储，${field.label} 仍以明文保存；请重新输入 Token。`;
      return value;
    }
    const encrypted = safeStorage.encryptString(value);
    return `${ENCRYPTED_CREDENTIAL_PREFIX}${Buffer.from(encrypted).toString("base64")}`;
  }

  function encryptCredentials(config) {
    const encoded = { ...config };
    for (const field of CREDENTIAL_FIELDS) {
      setCredentialValue(encoded, field, encryptCredential(credentialValue(encoded, field), field));
    }
    return encoded;
  }

  function resolveEffectiveAiConfig(config) {
    const separate = normalizeAiAskConfig(config.aiAskConfig);
    const fallbackKey = typeof config.modelApiKey === "string" ? config.modelApiKey.trim() : "";
    const fallbackModel = normalizeTrimmedString(config.model, DEFAULT_MODEL) || DEFAULT_MODEL;
    const fallbackBaseUrl = normalizeTrimmedString(config.baseUrl, DEFAULT_BASE_URL) || DEFAULT_BASE_URL;
    const fallbackUrl = normalizeTrimmedString(config.url, "");
    if (separate.useSeparateModel) {
      return {
        apiKey: separate.apiKey || fallbackKey,
        model: separate.model || fallbackModel,
        baseUrl: separate.baseUrl || fallbackBaseUrl,
        url: separate.url || "",
      };
    }
    return {
      apiKey: fallbackKey,
      model: fallbackModel,
      baseUrl: fallbackBaseUrl,
      url: fallbackUrl,
    };
  }

  function resolveDefaultRenderEngine(config) {
    const engine = typeof config.renderConfig?.engine === "string"
      ? config.renderConfig.engine.trim().toLowerCase()
      : "";
    return engine || DEFAULT_RENDER_ENGINE;
  }

  function publishDefaultEnv(config) {
    const ai = resolveEffectiveAiConfig(config);
    process.env.RETAIN_DEFAULT_OCR_PROVIDER = normalizeOcrProvider(config.ocrProvider);
    process.env.RETAIN_DEFAULT_TRANSLATION_MODEL =
      normalizeTrimmedString(config.model, DEFAULT_MODEL) || DEFAULT_MODEL;
    process.env.RETAIN_DEFAULT_TRANSLATION_BASE_URL =
      normalizeTrimmedString(config.baseUrl, DEFAULT_BASE_URL) || DEFAULT_BASE_URL;
    process.env.RETAIN_DEFAULT_RENDER_ENGINE = resolveDefaultRenderEngine(config);
    process.env.RETAIN_AI_LLM_MODEL = ai.model;
    process.env.RETAIN_AI_LLM_BASE_URL = ai.baseUrl;
    if (ai.url) {
      process.env.RETAIN_AI_LLM_URL = ai.url;
    } else {
      delete process.env.RETAIN_AI_LLM_URL;
    }
  }

  function publishCredentialEnv(config, clearedFields = []) {
    const ai = resolveEffectiveAiConfig(config);
    for (const field of CREDENTIAL_FIELDS) {
      if (!field.envName) continue;
      if (field.key === "aiAskConfig.apiKey") {
        const value = ai.apiKey;
        if (value) {
          process.env[field.envName] = value;
        } else if (clearedFields.includes(field.key) || clearedFields.includes("modelApiKey")) {
          delete process.env[field.envName];
        }
        continue;
      }
      const value = credentialValue(config, field).trim();
      if (value) {
        process.env[field.envName] = value;
      } else if (clearedFields.includes(field.key)) {
        delete process.env[field.envName];
      }
    }
    publishDefaultEnv(config);
  }

  function writeConfigFile(config) {
    const configPath = resolveDesktopConfigPath();
    fs.mkdirSync(path.dirname(configPath), { recursive: true });
    fs.writeFileSync(
      configPath,
      `${JSON.stringify(encryptCredentials(config), null, 2)}\n`,
      "utf8",
    );
  }

  function loadDesktopConfig() {
    credentialStorageWarning = "";
    const configPath = resolveDesktopConfigPath();
    if (!fs.existsSync(configPath)) {
      return createDefaultDesktopConfig();
    }
    try {
      const raw = fs.readFileSync(configPath, "utf8");
      const parsed = normalizeDesktopConfig(JSON.parse(raw));
      const { config, needsMigration, undecryptable } = decryptCredentials(parsed);
      publishCredentialEnv(config);
      if (needsMigration && !undecryptable) {
        if (!encryptionAvailable()) {
          credentialStorageWarning =
            "系统安全存储不可用，配置中的 Token 仍以明文保存在本机；请重新输入 Token 或配置操作系统钥匙串。";
          console.error("[desktop] safeStorage unavailable; refusing to rewrite plaintext credentials");
        } else {
          try {
            writeConfigFile(config);
          } catch (error) {
            credentialStorageWarning =
              `凭证迁移失败：${error?.message || error}；请重新输入 Token。`;
            console.error(`[desktop] credential migration failed: ${error?.message || error}`);
          }
        }
      }
      return config;
    } catch (error) {
      console.error(`[desktop] failed to load desktop config: ${error?.message || error}`);
      return createDefaultDesktopConfig();
    }
  }

  function saveDesktopConfig(payload = {}) {
    credentialStorageWarning = "";
    const nextConfig = mergeDesktopConfig(loadDesktopConfig(), payload);
    // Throws when a plaintext credential would have to be written without
    // safeStorage; callers surface the message instead of silently degrading.
    writeConfigFile(nextConfig);
    const runtime = payload.runtimeConfig && typeof payload.runtimeConfig === "object" ? payload.runtimeConfig : {};
    const clearedFields = CREDENTIAL_FIELDS.filter((field) => field.envName &&
      (Object.prototype.hasOwnProperty.call(payload, field.key)
        || Object.prototype.hasOwnProperty.call(runtime, field.key)
        || (field.key === "aiAskConfig.apiKey"
          && (Object.prototype.hasOwnProperty.call(payload, "aiAskConfig")
            || Object.prototype.hasOwnProperty.call(runtime, "aiAskConfig")))))
      .map((field) => field.key);
    publishCredentialEnv(nextConfig, clearedFields);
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
      credentialStorageWarning,
      credentialStorageEncrypted: encryptionAvailable(),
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
    // Keep renderConfig mirror compatibility, but never overwrite top-level
    // camelCase task translationOptions with developerConfig's snake_case engine options.
    if (!hasOwn(payload, "renderConfig") && hasOwn(payload.developerConfig, "renderConfig")) {
      merged.renderConfig = { ...payload.developerConfig.renderConfig };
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

const credentialEnvNames = CREDENTIAL_FIELDS.map((field) => field.envName).filter(Boolean);
function snapshotCredentialEnv(env = process.env) {
  return credentialEnvNames.map((name) => env[name] || "");
}

async function syncCredentialBackend({ before, after, external, running, health, restart }) {
  const deferred = { backendRestarted: false, backendRestartRequired: true };
  if (before.every((value, index) => value === after[index])) {
    return { backendRestarted: false, backendRestartRequired: false };
  }
  if (external || !running) return deferred;
  try {
    const state = await health();
    if (state?.data?.running_jobs !== 0 || state?.data?.queue_depth !== 0) return deferred;
    await restart();
    return { backendRestarted: true, backendRestartRequired: false };
  } catch {
    return deferred;
  }
}

module.exports = { createDesktopConfigStore, snapshotCredentialEnv, syncCredentialBackend };
