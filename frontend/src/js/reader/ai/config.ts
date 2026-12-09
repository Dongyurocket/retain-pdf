import {
  defaultModelBaseUrl,
  defaultModelName,
} from "../../config/runtime.js";
import {
  loadBrowserStoredConfig,
  loadDeveloperStoredConfig,
} from "../../config/persisted-config.js";
import { defaultCredentialsStatePort } from "../../features/credentials/default-state-port.js";
import { normalizeAiAskConfig } from "../../config/runtime-settings.js";

/** 取第一个 trim 后非空的字符串；空白 / 空串不算有效凭据。 */
function firstNonEmpty(...candidates: unknown[]): string {
  for (const candidate of candidates) {
    const value = `${candidate ?? ""}`.trim();
    if (value) {
      return value;
    }
  }
  return "";
}

/**
 * 读取「设置 → API 设置」里的模型 API Key。
 * 优先级：内存 credentials 状态 → 持久化配置（桌面 snapshot / localStorage）。
 * 不读 runtime-config 密钥。
 */
export function readSettingsModelApiKey(
  browserConfig = loadBrowserStoredConfig(),
): string {
  try {
    const live = defaultCredentialsStatePort.getCredentials?.()?.modelApiKey;
    const fromLive = `${live ?? ""}`.trim();
    if (fromLive) {
      return fromLive;
    }
  } catch {
    /* ignore */
  }
  return `${browserConfig?.modelApiKey ?? ""}`.trim();
}

export function resolveReaderAiConfig({
  browserConfig = loadBrowserStoredConfig(),
  developerConfig = loadDeveloperStoredConfig(),
} = {}) {
  const separate = normalizeAiAskConfig(browserConfig?.aiAskConfig);
  if (separate.useSeparateModel) {
    return {
      apiKey: separate.apiKey,
      ...(separate.url ? { url: separate.url } : {}),
      baseUrl: separate.baseUrl || defaultModelBaseUrl(),
      model: separate.model || defaultModelName(),
      provider: "deepseek",
    };
  }
  // 模型 Key：仅用户设置；baseUrl / model 可回退 runtime 默认（非密钥）
  return {
    apiKey: readSettingsModelApiKey(browserConfig),
    ...(firstNonEmpty(developerConfig?.url, browserConfig?.url) ? { url: firstNonEmpty(developerConfig?.url, browserConfig?.url) } : {}),
    baseUrl: firstNonEmpty(developerConfig?.baseUrl, browserConfig?.baseUrl, defaultModelBaseUrl()),
    model: firstNonEmpty(developerConfig?.model, browserConfig?.model, defaultModelName()),
    provider: "deepseek",
  };
}

/** 是否已在设置中配置下游模型 API Key（对话前置门禁）。 */
export function hasModelApiKey(): boolean {
  return Boolean(resolveReaderAiConfig().apiKey);
}

/** 凭据保存后派发，供 AI 输入门禁立刻刷新。 */
export const CREDENTIALS_CHANGED_EVENT = "retainpdf:credentials-changed";

export function notifyCredentialsChanged(): void {
  try {
    document.dispatchEvent(new CustomEvent(CREDENTIALS_CHANGED_EVENT));
  } catch {
    /* ignore non-DOM env */
  }
}

export const MISSING_MODEL_API_KEY_MESSAGE =
  "缺少模型 API Key：请到设置 → API 设置填写 DeepSeek 等模型 Key（不是后端 X-API-Key）。";
