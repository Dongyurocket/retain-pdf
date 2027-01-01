const fs = require("fs");
const path = require("path");
const { normalizeDesktopRuntimeSettings } = require("./runtime-settings");
const { checkBackendIdle } = require("./backend-http");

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
];
const DEFAULT_ENV_NAMES = [
  "RETAIN_DEFAULT_OCR_PROVIDER",
  "RETAIN_DEFAULT_TRANSLATION_MODEL",
  "RETAIN_DEFAULT_TRANSLATION_BASE_URL",
  "RETAIN_DEFAULT_RENDER_ENGINE",
];
const NON_SECRET_TOKEN_COUNT_KEYS = new Set([
  "max_tokens",
  "maxtokens",
  "max_completion_tokens",
  "maxcompletiontokens",
  "token_budget",
  "tokenbudget",
  "prompt_tokens",
  "completion_tokens",
  "total_tokens",
  "tokenizer",
]);

const FORBIDDEN_OBJECT_KEYS = new Set(["__proto__", "constructor", "prototype"]);

function isSensitiveNestedKey(key) {
  const normalized = `${key || ""}`.trim().toLowerCase();
  if (!normalized || NON_SECRET_TOKEN_COUNT_KEYS.has(normalized)) {
    return false;
  }
  if (
    normalized === "authorization"
    || normalized === "proxy-authorization"
    || normalized === "proxy_authorization"
    || normalized === "credential"
    || normalized === "credentials"
    || normalized === "x-api-key"
    || normalized === "x_api_key"
    || normalized === "api-key"
    || normalized === "api_key"
    || normalized === "apikey"
    || normalized === "token"
    || normalized === "secret"
    || normalized === "password"
    || normalized === "passwd"
    || normalized === "cookie"
    || normalized === "set-cookie"
  ) {
    return true;
  }
  return /(?:^|[_-])(api[_-]?key|token|secret|password|passwd|credential|credentials|authorization|auth[_-]?header|bearer)$/.test(normalized)
    || /(?:apikey|token|secret|password|credential)$/i.test(normalized);
}

function looksLikeSecretHeaderValue(value) {
  return typeof value === "string" && /^\s*(?:Bearer|Basic|Token)\s+\S+/i.test(value);
}

function sanitizeNestedConfigValue(value, insideHeaders = false) {
  if (Array.isArray(value)) {
    let stripped = false;
    const next = value.map((item) => {
      const res = sanitizeNestedConfigValue(item, insideHeaders);
      if (res.stripped) stripped = true;
      return res.value;
    });
    return { value: next, stripped };
  }
  if (typeof value !== "object" || value === null) {
    return { value, stripped: false };
  }
  let stripped = false;
  const result = {};
  for (const [key, entry] of Object.entries(value)) {
    if (FORBIDDEN_OBJECT_KEYS.has(key)) {
      stripped = true;
      continue;
    }
    const lowerKey = key.trim().toLowerCase();
    const isHeadersBag = insideHeaders
      || lowerKey === "extra_headers"
      || lowerKey === "extraheaders"
      || lowerKey === "headers";
    if (isSensitiveNestedKey(key) || (insideHeaders && looksLikeSecretHeaderValue(entry))) {
      if (entry !== "" && entry !== null && entry !== undefined) {
        stripped = true;
      }
      continue;
    }
    const nested = sanitizeNestedConfigValue(entry, isHeadersBag);
    if (nested.stripped) stripped = true;
    result[key] = nested.value;
  }
  return { value: result, stripped };
}

function sanitizeNestedConfigObject(value) {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    return {};
  }
  return sanitizeNestedConfigValue(value).value;
}

function hasSensitiveNestedFields(raw = {}) {
  if (typeof raw !== "object" || raw === null) {
    return false;
  }
  return (
    sanitizeNestedConfigValue(raw.ocrOptions).stripped
    || sanitizeNestedConfigValue(raw.translationOptions).stripped
    || sanitizeNestedConfigValue(raw.developerConfig).stripped
    || sanitizeNestedConfigValue(raw.renderConfig).stripped
  );
}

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
  return typeof config[field.key] === "string" ? config[field.key] : "";
}

function setCredentialValue(config, field, value) {
  config[field.key] = value;
}

function createDesktopConfigStore(app, options = {}) {
  const desktopApiKey = options.desktopApiKey || "";
  const { storage: safeStorage, electronRuntime } = resolveSafeStorage(options);
  let credentialStorageWarning = "";
  let undecryptableCiphertexts = {};
  // 后端实际生效的配置快照：仅在托管后端成功启动/重启后更新。
  // 复用外部后端（无 runningConfigSnapshot）时由独立持久的 pendingRestartRequired
  // 保持待重启标记，避免第二次原样保存时被误清零。
  let runningConfigSnapshot = null;
  let pendingRestartRequired = false;

  function markBackendRunningConfig(configOrSnapshot, env = process.env) {
    pendingRestartRequired = false;
    if (Array.isArray(configOrSnapshot)) {
      runningConfigSnapshot = [...configOrSnapshot];
      return runningConfigSnapshot;
    }
    runningConfigSnapshot = snapshotCredentialEnv(env, configOrSnapshot);
    return runningConfigSnapshot;
  }

  function clearBackendRunningConfig({ resetPendingRestart = true } = {}) {
    runningConfigSnapshot = null;
    if (resetPendingRestart) {
      pendingRestartRequired = false;
    }
  }

  function getRunningConfigSnapshot() {
    return Array.isArray(runningConfigSnapshot) ? [...runningConfigSnapshot] : null;
  }

  function isPendingRestartRequired() {
    return pendingRestartRequired;
  }

  function setPendingRestartRequired(value) {
    pendingRestartRequired = Boolean(value);
    return pendingRestartRequired;
  }

  function clearPendingRestartRequired() {
    pendingRestartRequired = false;
  }

  function isBackendRestartRequired(config, env = process.env) {
    if (Array.isArray(runningConfigSnapshot)) {
      const currentSnapshot = snapshotCredentialEnv(env, config);
      return !snapshotsEqual(runningConfigSnapshot, currentSnapshot);
    }
    return pendingRestartRequired;
  }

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
    const failedCiphertexts = {};
    for (const field of CREDENTIAL_FIELDS) {
      const stored = credentialValue(config, field);
      if (stored && !stored.startsWith(ENCRYPTED_CREDENTIAL_PREFIX)) {
        needsMigration = true;
      }
      const plain = decryptCredential(stored, field);
      setCredentialValue(decoded, field, plain);
      if (stored && !plain) {
        undecryptable = true;
        if (stored.startsWith(ENCRYPTED_CREDENTIAL_PREFIX)) {
          failedCiphertexts[field.key] = stored;
        }
      }
    }
    return { config: decoded, needsMigration, undecryptable, failedCiphertexts };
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

  function encryptCredentials(config, preservedCiphertexts = {}) {
    // 持久化边界统一递归清理全部 4 类配置对象中的嵌套敏感字段，
    // 严禁任何 credential / token / api_key / Authorization / secret / password 明文落盘。
    const encoded = {
      ...config,
      ocrOptions: normalizeOcrOptions(config.ocrOptions),
      translationOptions: sanitizeNestedConfigObject(config.translationOptions),
      developerConfig: sanitizeNestedConfigObject(config.developerConfig),
      renderConfig: sanitizeNestedConfigObject(config.renderConfig),
    };
    for (const field of CREDENTIAL_FIELDS) {
      const value = credentialValue(encoded, field);
      if (!value && preservedCiphertexts[field.key]) {
        setCredentialValue(encoded, field, preservedCiphertexts[field.key]);
        continue;
      }
      setCredentialValue(encoded, field, encryptCredential(value, field));
    }
    return encoded;
  }

  function resolveDefaultRenderEngine(config) {
    const engine = typeof config.renderConfig?.engine === "string"
      ? config.renderConfig.engine.trim().toLowerCase()
      : "";
    return engine || DEFAULT_RENDER_ENGINE;
  }

  function publishDefaultEnv(config) {
    process.env.RETAIN_DEFAULT_OCR_PROVIDER = normalizeOcrProvider(config.ocrProvider);
    process.env.RETAIN_DEFAULT_TRANSLATION_MODEL =
      normalizeTrimmedString(config.model, DEFAULT_MODEL) || DEFAULT_MODEL;
    process.env.RETAIN_DEFAULT_TRANSLATION_BASE_URL =
      normalizeTrimmedString(config.baseUrl, DEFAULT_BASE_URL) || DEFAULT_BASE_URL;
    process.env.RETAIN_DEFAULT_RENDER_ENGINE = resolveDefaultRenderEngine(config);
  }

  function publishCredentialEnv(config, clearedFields = []) {
    for (const field of CREDENTIAL_FIELDS) {
      if (!field.envName) continue;
      const value = credentialValue(config, field).trim();
      if (value) {
        process.env[field.envName] = value;
      } else if (clearedFields.includes(field.key)) {
        delete process.env[field.envName];
      }
    }
    publishDefaultEnv(config);
  }

  function writeConfigFile(config, preservedCiphertexts = {}) {
    const configPath = resolveDesktopConfigPath();
    fs.mkdirSync(path.dirname(configPath), { recursive: true });
    const serialized = `${JSON.stringify(encryptCredentials(config, preservedCiphertexts), null, 2)}\n`;
    const tmpPath = `${configPath}.${process.pid}.${Date.now()}.tmp`;
    try {
      fs.writeFileSync(tmpPath, serialized, "utf8");
      fs.renameSync(tmpPath, configPath);
    } catch (error) {
      try {
        if (fs.existsSync(tmpPath)) {
          fs.unlinkSync(tmpPath);
        }
      } catch {
        // Ignore temp file cleanup error.
      }
      throw error;
    }
  }

  function loadDesktopConfig() {
    credentialStorageWarning = "";
    undecryptableCiphertexts = {};
    const configPath = resolveDesktopConfigPath();
    if (!fs.existsSync(configPath)) {
      return createDefaultDesktopConfig();
    }
    try {
      const raw = fs.readFileSync(configPath, "utf8");
      const rawParsed = JSON.parse(raw);
      const nestedSecretsDirty = hasSensitiveNestedFields(rawParsed);
      const parsed = normalizeDesktopConfig(rawParsed);
      const { config, needsMigration, undecryptable, failedCiphertexts } = decryptCredentials(parsed);
      undecryptableCiphertexts = failedCiphertexts;
      publishCredentialEnv(config);
      if ((needsMigration || nestedSecretsDirty) && !undecryptable) {
        if (needsMigration && !encryptionAvailable()) {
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
    const currentConfig = loadDesktopConfig();
    const beforeSnapshot = snapshotCredentialEnv(process.env, currentConfig);
    const priorWarning = credentialStorageWarning;
    const priorUndecryptable = { ...undecryptableCiphertexts };
    credentialStorageWarning = "";

    const nextConfig = mergeDesktopConfig(currentConfig, payload);
    const runtime = payload.runtimeConfig && typeof payload.runtimeConfig === "object" ? payload.runtimeConfig : {};
    const explicitClearList = [
      ...(Array.isArray(payload.clearUndecryptableCredentials) ? payload.clearUndecryptableCredentials : []),
      ...(Array.isArray(payload.clearCredentials) ? payload.clearCredentials : []),
    ];
    for (const field of CREDENTIAL_FIELDS) {
      if (explicitClearList.includes(field.key) || payload[field.key] === null || runtime[field.key] === null) {
        setCredentialValue(nextConfig, field, "");
      }
    }

    // Preserve on-disk safe:v1: ciphertext for any credential that failed decryption
    // unless the user supplied a new non-empty value or explicitly cleared it.
    const preservedCiphertexts = {};
    for (const field of CREDENTIAL_FIELDS) {
      const savedCipher = priorUndecryptable[field.key];
      if (!savedCipher) {
        continue;
      }
      const nextValue = credentialValue(nextConfig, field).trim();
      const explicitlyCleared = explicitClearList.includes(field.key)
        || payload[field.key] === null
        || runtime[field.key] === null;
      if (!nextValue && !explicitlyCleared) {
        preservedCiphertexts[field.key] = savedCipher;
      }
    }

    // Throws when a plaintext credential would have to be written without
    // safeStorage; callers surface the message instead of silently degrading.
    writeConfigFile(nextConfig, preservedCiphertexts);

    undecryptableCiphertexts = preservedCiphertexts;
    if (Object.keys(preservedCiphertexts).length > 0 && priorWarning && !credentialStorageWarning) {
      credentialStorageWarning = priorWarning;
    }

    const clearedFields = CREDENTIAL_FIELDS.filter((field) => field.envName
      && !preservedCiphertexts[field.key]
      && (explicitClearList.includes(field.key)
        || Object.prototype.hasOwnProperty.call(payload, field.key)
        || Object.prototype.hasOwnProperty.call(runtime, field.key)))
      .map((field) => field.key);
    publishCredentialEnv(nextConfig, clearedFields);
    const afterSnapshot = snapshotCredentialEnv(process.env, nextConfig);
    if (Array.isArray(runningConfigSnapshot)) {
      pendingRestartRequired = !snapshotsEqual(runningConfigSnapshot, afterSnapshot);
    } else if (!snapshotsEqual(beforeSnapshot, afterSnapshot)) {
      pendingRestartRequired = true;
    }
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
      backendRestartRequired: isBackendRestartRequired(config),
      credentialStorageWarning,
      credentialStorageEncrypted: encryptionAvailable(),
      undecryptableCredentials: Object.keys(undecryptableCiphertexts),
    };
  }

  return {
    buildBrowserConfig,
    buildDesktopConfigResponse,
    buildDesktopRuntimeConfig,
    clearBackendRunningConfig,
    clearPendingRestartRequired,
    createDefaultDesktopConfig,
    getRunningConfigSnapshot,
    isBackendRestartRequired,
    isPendingRestartRequired,
    loadDesktopConfig,
    markBackendRunningConfig,
    resolveDesktopConfigPath,
    saveDesktopConfig,
    setPendingRestartRequired,
  };
}

function buildBrowserConfig(config) {
  return {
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
        && !isSensitiveNestedKey(key)
        && !looksLikeSecretHeaderValue(entry)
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
    desktopRuntimeConfig: normalizeDesktopRuntimeSettings(raw.desktopRuntimeConfig),
    ocrProvider: normalizeOcrProvider(raw.ocrProvider),
    mineruToken: normalizeTrimmedString(raw.mineruToken, defaults.mineruToken),
    paddleToken: normalizeTrimmedString(raw.paddleToken, defaults.paddleToken),
    ocrOptions: normalizeOcrOptions(raw.ocrOptions),
    modelApiKey: normalizeTrimmedString(raw.modelApiKey, defaults.modelApiKey),
    model: normalizeTrimmedString(raw.model, defaults.model),
    baseUrl: normalizeTrimmedString(raw.baseUrl, defaults.baseUrl),
    url: normalizeTrimmedString(raw.url, defaults.url),
    translationOptions: sanitizeNestedConfigObject(raw.translationOptions),
    developerConfig: sanitizeNestedConfigObject(raw.developerConfig),
    renderConfig: sanitizeNestedConfigObject(raw.renderConfig),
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

const restartSensitiveEnvNames = [
  ...CREDENTIAL_FIELDS.map((field) => field.envName).filter(Boolean),
  ...DEFAULT_ENV_NAMES,
];

function snapshotCredentialEnv(env = process.env, config = null) {
  const envSnapshot = restartSensitiveEnvNames.map((name) => env[name] || "");
  if (config && typeof config === "object") {
    const runtime = normalizeDesktopRuntimeSettings(config.desktopRuntimeConfig);
    envSnapshot.push(
      String(runtime.trustEnvProxy),
      String(runtime.deepseekStream),
      String(runtime.allowPrivateProviderUrls),
      String(runtime.maxRunningJobs),
      String(runtime.derivedCacheRetentionDays),
      String(runtime.translationCacheTtlDays),
    );
  }
  return envSnapshot;
}

function snapshotsEqual(left, right) {
  return (
    Array.isArray(left)
    && Array.isArray(right)
    && left.length === right.length
    && left.every((value, index) => value === right[index])
  );
}

async function syncCredentialBackend({
  before,
  after,
  runningSnapshot = null,
  pendingRestartRequired = false,
  onPendingRestartChange = null,
  configStore = null,
  external,
  running,
  health,
  restart,
}) {
  const deferred = { backendRestarted: false, backendRestartRequired: true };
  const effectiveRunningSnapshot = Array.isArray(runningSnapshot)
    ? runningSnapshot
    : (configStore && typeof configStore.getRunningConfigSnapshot === "function"
      ? configStore.getRunningConfigSnapshot()
      : null);
  const effectivePendingRestart = Boolean(
    pendingRestartRequired
    || (configStore && typeof configStore.isPendingRestartRequired === "function"
      ? configStore.isPendingRestartRequired()
      : false),
  );
  const updatePendingRestart = (value) => {
    if (typeof onPendingRestartChange === "function") {
      onPendingRestartChange(value);
    }
    if (configStore && typeof configStore.setPendingRestartRequired === "function") {
      configStore.setPendingRestartRequired(value);
    }
  };

  // 优先对比后端实际生效的 runningSnapshot；若缺失（如复用外部后端），
  // 必须结合独立待重启标志 pendingRestartRequired，防止再次原样保存时误清零。
  const hasRunningSnapshot = Array.isArray(effectiveRunningSnapshot);
  const effectiveBaseline = hasRunningSnapshot ? effectiveRunningSnapshot : before;
  const configDrifted = !snapshotsEqual(effectiveBaseline, after);
  const needsRestart = hasRunningSnapshot
    ? configDrifted
    : (effectivePendingRestart || configDrifted);

  if (!needsRestart) {
    updatePendingRestart(false);
    return { backendRestarted: false, backendRestartRequired: false };
  }
  if (external || !running) {
    updatePendingRestart(true);
    return deferred;
  }
  try {
    const idleCheck = await checkBackendIdle(health);
    if (!idleCheck.idle) {
      updatePendingRestart(true);
      return deferred;
    }
    await restart();
    updatePendingRestart(false);
    return { backendRestarted: true, backendRestartRequired: false };
  } catch {
    updatePendingRestart(true);
    return deferred;
  }
}

module.exports = {
  createDesktopConfigStore,
  sanitizeNestedConfigObject,
  snapshotCredentialEnv,
  snapshotsEqual,
  syncCredentialBackend,
};
