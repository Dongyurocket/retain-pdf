import {
  BROWSER_CONFIG_STORAGE_KEY,
  DEVELOPER_CONFIG_STORAGE_KEY,
} from "./storage-keys.js";
import { normalizeOcrOptionsMap, normalizeOcrProvider } from "./providers.js";
import { normalizeAiAskConfig, type AiAskConfig } from "./runtime-settings.js";

/** Per-provider OCR options keyed by provider id (paddle/mineru). */
export type OcrOptionsMap = Record<string, Record<string, string | number | boolean>>;

/** Browser-local credential / OCR settings (localStorage + desktop shadow). */
export interface BrowserStoredConfig {
  aiAskConfig?: AiAskConfig;
  ocrProvider: string;
  paddleToken: string;
  mineruToken: string;
  ocrOptions: OcrOptionsMap;
  modelApiKey: string;
  model?: string;
  baseUrl?: string;
  url?: string;
  translationOptions?: Record<string, unknown>;
  renderConfig?: Record<string, unknown>;
  [key: string]: unknown;
}

/** Developer model overrides (optional model / baseUrl / url / options plus future keys). */
export interface DeveloperStoredConfig {
  model?: string;
  baseUrl?: string;
  url?: string;
  temperature?: number;
  topP?: number;
  timeoutSeconds?: number;
  maxRetries?: number;
  reasoningEffort?: string;
  customRulesText?: string;
  mathMode?: string;
  translationMode?: string;
  workers?: number;
  contextMode?: string;
  glossaryMode?: string;
  translationOptions?: Record<string, unknown>;
  renderConfig?: Record<string, unknown>;
  [key: string]: unknown;
}

/**
 * Merged runtime config applied to the running frontend
 * (window.__FRONT_RUNTIME_CONFIG__ + browser + developer overlays).
 */
export interface RuntimeConfig {
  aiAskConfig?: AiAskConfig;
  ocrProvider?: string;
  paddleToken?: string;
  mineruToken?: string;
  modelApiKey?: string;
  model?: string;
  baseUrl?: string;
  url?: string;
  apiBase?: string;
  xApiKey?: string;
  paddleApiUrl?: string;
  translationOptions?: Record<string, unknown>;
  renderConfig?: Record<string, unknown>;
  developerConfig?: DeveloperStoredConfig;
  [key: string]: unknown;
}

export const SENSITIVE_BROWSER_CREDENTIAL_KEYS = [
  "paddleToken",
  "mineruToken",
  "modelApiKey",
] as const;

/**
 * Keep boolean (not a type predicate) so callers that pass `any` /
 * loose JSON retain assignability — narrowing to Record would cascade
 * `unknown` through desktop-persistence and other config consumers.
 */
export function isObject(value: unknown): boolean {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function readStoredConfig(key: string): Record<string, unknown> {
  if (typeof window === "undefined" || typeof window.localStorage === "undefined") {
    return {};
  }
  try {
    const raw = window.localStorage.getItem(key);
    if (!raw) {
      return {};
    }
    const parsed = JSON.parse(raw);
    return isObject(parsed) ? (parsed as Record<string, unknown>) : {};
  } catch (_err) {
    return {};
  }
}

export function writeStoredConfig(key: string, payload: object = {}): void {
  if (typeof window === "undefined" || typeof window.localStorage === "undefined") {
    return;
  }
  try {
    window.localStorage.setItem(key, JSON.stringify(payload));
  } catch (_err) {
    // Ignore storage quota / privacy mode failures.
  }
}

export function normalizeBrowserStoredConfig(
  payload: Partial<BrowserStoredConfig> | object | null | undefined = {},
): BrowserStoredConfig {
  const source = (isObject(payload) ? payload : {}) as Partial<BrowserStoredConfig> & Record<string, unknown>;
  return {
    aiAskConfig: normalizeAiAskConfig(source.aiAskConfig),
    ocrProvider: normalizeOcrProvider(source.ocrProvider),
    paddleToken: typeof source.paddleToken === "string" ? source.paddleToken : "",
    mineruToken: typeof source.mineruToken === "string" ? source.mineruToken : "",
    ocrOptions: normalizeOcrOptionsMap(source.ocrOptions) as OcrOptionsMap,
    modelApiKey: typeof source.modelApiKey === "string" ? source.modelApiKey : "",
    model: typeof source.model === "string" ? source.model.trim() : undefined,
    baseUrl: typeof source.baseUrl === "string" ? source.baseUrl.trim() : undefined,
    url: typeof source.url === "string" ? source.url.trim() : undefined,
    translationOptions: isObject(source.translationOptions)
      ? { ...(source.translationOptions as Record<string, unknown>) }
      : undefined,
    renderConfig: isObject(source.renderConfig) ? { ...(source.renderConfig as object) } : undefined,
  };
}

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

function isSensitiveNestedKey(key: string): boolean {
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

function looksLikeSecretHeaderValue(value: unknown): boolean {
  return typeof value === "string" && /^\s*(?:Bearer|Basic|Token)\s+\S+/i.test(value);
}

function sanitizeNestedObject(value: unknown, insideHeaders = false): { value: unknown; stripped: boolean } {
  if (Array.isArray(value)) {
    let stripped = false;
    const next = value.map((item) => {
      const res = sanitizeNestedObject(item, insideHeaders);
      if (res.stripped) stripped = true;
      return res.value;
    });
    return { value: next, stripped };
  }
  if (!isObject(value)) {
    return { value, stripped: false };
  }
  let stripped = false;
  const result: Record<string, unknown> = {};
  for (const [key, entry] of Object.entries(value as Record<string, unknown>)) {
    const lowerKey = key.trim().toLowerCase();
    const isHeadersBag = insideHeaders || lowerKey === "extra_headers" || lowerKey === "extraheaders" || lowerKey === "headers";
    if (isSensitiveNestedKey(key) || (insideHeaders && looksLikeSecretHeaderValue(entry))) {
      if (entry !== "" && entry !== null && entry !== undefined) {
        stripped = true;
      }
      continue;
    }
    const nested = sanitizeNestedObject(entry, isHeadersBag);
    if (nested.stripped) stripped = true;
    result[key] = nested.value;
  }
  return { value: result, stripped };
}

/**
 * 桌面模式写入 localStorage 影子副本前剥离所有敏感凭证，
 * 包括顶层密钥、aiAskConfig.apiKey 以及嵌套在 ocrOptions / translationOptions / renderConfig 中的
 * credential / token / api_key / extra_headers.Authorization 等敏感字段。
 */
export function stripSensitiveBrowserConfig(
  payload: Partial<BrowserStoredConfig> | object | null | undefined = {},
): BrowserStoredConfig {
  const normalized = normalizeBrowserStoredConfig(payload);
  const sanitizedOcrOptions = sanitizeNestedObject(normalized.ocrOptions).value as OcrOptionsMap;
  const sanitizedTranslationOptions = normalized.translationOptions
    ? (sanitizeNestedObject(normalized.translationOptions).value as Record<string, unknown>)
    : undefined;
  const sanitizedRenderConfig = normalized.renderConfig
    ? (sanitizeNestedObject(normalized.renderConfig).value as Record<string, unknown>)
    : undefined;
  return {
    ...normalized,
    paddleToken: "",
    mineruToken: "",
    modelApiKey: "",
    ocrOptions: sanitizedOcrOptions,
    translationOptions: sanitizedTranslationOptions,
    renderConfig: sanitizedRenderConfig,
    aiAskConfig: normalized.aiAskConfig
      ? { ...normalized.aiAskConfig, apiKey: "" }
      : undefined,
  };
}

export function stripSensitiveDeveloperConfig(
  payload: Partial<DeveloperStoredConfig> | object | null | undefined = {},
): DeveloperStoredConfig {
  const normalized = normalizeDeveloperStoredConfig(payload);
  return sanitizeNestedObject(normalized).value as DeveloperStoredConfig;
}

/**
 * 桌面端启动/加载配置时一次性清理旧版 localStorage 残留的明文密钥（含嵌套敏感字段），
 * 同时保留非敏感设置（OCR 选项、模型名、渲染选项等）。
 */
export function scrubLegacyLocalStorageSecrets(): boolean {
  if (typeof window === "undefined" || typeof window.localStorage === "undefined") {
    return false;
  }
  let scrubbedAny = false;
  const raw = readBrowserStoredConfig();
  if (raw && Object.keys(raw).length > 0) {
    const hasTopLevelSecret = SENSITIVE_BROWSER_CREDENTIAL_KEYS.some(
      (key) => typeof raw[key] === "string" && `${raw[key]}`.trim().length > 0,
    );
    const rawAi = isObject(raw.aiAskConfig) ? (raw.aiAskConfig as Record<string, unknown>) : null;
    const hasAiSecret = Boolean(rawAi && typeof rawAi.apiKey === "string" && rawAi.apiKey.trim().length > 0);
    const ocrNested = sanitizeNestedObject(raw.ocrOptions);
    const transNested = sanitizeNestedObject(raw.translationOptions);
    const renderNested = sanitizeNestedObject(raw.renderConfig);
    if (hasTopLevelSecret || hasAiSecret || ocrNested.stripped || transNested.stripped || renderNested.stripped) {
      writeStoredConfig(BROWSER_CONFIG_STORAGE_KEY, stripSensitiveBrowserConfig(raw));
      scrubbedAny = true;
    }
  }
  const rawDev = readDeveloperStoredConfig();
  if (rawDev && Object.keys(rawDev).length > 0) {
    const devSanitized = sanitizeNestedObject(rawDev);
    if (devSanitized.stripped) {
      writeStoredConfig(DEVELOPER_CONFIG_STORAGE_KEY, devSanitized.value as object);
      scrubbedAny = true;
    }
  }
  return scrubbedAny;
}

export function normalizeDeveloperStoredConfig(
  payload: Partial<DeveloperStoredConfig> | object | null | undefined = {},
): DeveloperStoredConfig {
  return isObject(payload) ? { ...(payload as DeveloperStoredConfig) } : {};
}

export function desktopRuntimeToBrowserConfig(
  runtime: Partial<RuntimeConfig> | object | null | undefined = {},
): BrowserStoredConfig {
  const source = (isObject(runtime) ? runtime : {}) as Partial<RuntimeConfig> & Record<string, unknown>;
  return normalizeBrowserStoredConfig({
    aiAskConfig: source.aiAskConfig,
    ocrProvider: source.ocrProvider as string | undefined,
    paddleToken: source.paddleToken as string | undefined,
    mineruToken: source.mineruToken as string | undefined,
    ocrOptions: source.ocrOptions,
    modelApiKey: source.modelApiKey as string | undefined,
    model: source.model as string | undefined,
    baseUrl: source.baseUrl as string | undefined,
    url: source.url as string | undefined,
    translationOptions: source.translationOptions as Record<string, unknown> | undefined,
    renderConfig: source.renderConfig,
  });
}

export function buildRuntimeConfig(
  browserConfig: Partial<BrowserStoredConfig> | object | null | undefined = {},
  developerConfig: Partial<DeveloperStoredConfig> | object | null | undefined = {},
  baseRuntimeConfig: Partial<RuntimeConfig> | object | null | undefined = {},
): RuntimeConfig {
  const nextBrowserConfig = normalizeBrowserStoredConfig(browserConfig);
  const nextDeveloperConfig = normalizeDeveloperStoredConfig(developerConfig);
  const nextRuntimeConfig: RuntimeConfig = {
    ...(isObject(baseRuntimeConfig) ? (baseRuntimeConfig as RuntimeConfig) : {}),
    ocrProvider: nextBrowserConfig.ocrProvider,
    paddleToken: nextBrowserConfig.paddleToken,
    mineruToken: nextBrowserConfig.mineruToken,
    modelApiKey: nextBrowserConfig.modelApiKey,
    aiAskConfig: nextBrowserConfig.aiAskConfig,
    developerConfig: nextDeveloperConfig,
  };
  if (typeof nextDeveloperConfig.model === "string" && nextDeveloperConfig.model.trim()) {
    nextRuntimeConfig.model = nextDeveloperConfig.model.trim();
  } else if (nextBrowserConfig.model) {
    nextRuntimeConfig.model = nextBrowserConfig.model;
  }
  if (typeof nextDeveloperConfig.baseUrl === "string" && nextDeveloperConfig.baseUrl.trim()) {
    nextRuntimeConfig.baseUrl = nextDeveloperConfig.baseUrl.trim();
  } else if (nextBrowserConfig.baseUrl) {
    nextRuntimeConfig.baseUrl = nextBrowserConfig.baseUrl;
  }
  if (typeof nextDeveloperConfig.url === "string" && nextDeveloperConfig.url.trim()) {
    nextRuntimeConfig.url = nextDeveloperConfig.url.trim();
  } else if (typeof nextBrowserConfig.url === "string" && nextBrowserConfig.url.trim()) {
    nextRuntimeConfig.url = nextBrowserConfig.url.trim();
  }
  if (nextDeveloperConfig.translationOptions && isObject(nextDeveloperConfig.translationOptions)) {
    nextRuntimeConfig.translationOptions = { ...nextDeveloperConfig.translationOptions };
  } else if (nextBrowserConfig.translationOptions && isObject(nextBrowserConfig.translationOptions)) {
    nextRuntimeConfig.translationOptions = { ...nextBrowserConfig.translationOptions };
  }
  const renderConfig = nextDeveloperConfig.renderConfig ?? nextBrowserConfig.renderConfig;
  if (isObject(renderConfig)) nextRuntimeConfig.renderConfig = { ...(renderConfig as object) };
  return nextRuntimeConfig;
}

export function readBrowserStoredConfig(): Record<string, unknown> {
  return readStoredConfig(BROWSER_CONFIG_STORAGE_KEY);
}

export function writeBrowserStoredConfig(
  payload: Partial<BrowserStoredConfig> | object = {},
  options: { stripSecrets?: boolean } = {},
): void {
  const normalized = options.stripSecrets
    ? stripSensitiveBrowserConfig(payload)
    : normalizeBrowserStoredConfig(payload);
  writeStoredConfig(BROWSER_CONFIG_STORAGE_KEY, normalized);
}

export function readDeveloperStoredConfig(): Record<string, unknown> {
  return readStoredConfig(DEVELOPER_CONFIG_STORAGE_KEY);
}

export function writeDeveloperStoredConfig(
  payload: Partial<DeveloperStoredConfig> | object = {},
): void {
  writeStoredConfig(DEVELOPER_CONFIG_STORAGE_KEY, normalizeDeveloperStoredConfig(payload));
}
