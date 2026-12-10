export interface AiAskConfig {
  useSeparateModel: boolean;
  model: string;
  baseUrl: string;
  url: string;
  apiKey: string;
}

export interface DesktopRuntimeSettings {
  trustEnvProxy: boolean;
  deepseekStream: boolean;
  allowPrivateProviderUrls: boolean;
  maxRunningJobs: number;
  derivedCacheRetentionDays: number;
  translationCacheTtlDays: number;
}

export function normalizeAiAskConfig(value: unknown = {}): AiAskConfig {
  const source = value && typeof value === "object" ? value as Record<string, unknown> : {};
  const text = (key: string) => typeof source[key] === "string" ? (source[key] as string).trim() : "";
  return { useSeparateModel: source.useSeparateModel === true,
    model: text("model"), baseUrl: text("baseUrl"), url: text("url"), apiKey: text("apiKey") };
}

export function normalizeDesktopRuntimeSettings(value: unknown = {}): DesktopRuntimeSettings {
  const source = value && typeof value === "object" ? value as Record<string, unknown> : {};
  const workers = Number(source.maxRunningJobs);
  return {
    trustEnvProxy: typeof source.trustEnvProxy === "boolean" ? source.trustEnvProxy : true,
    deepseekStream: typeof source.deepseekStream === "boolean" ? source.deepseekStream : true,
    allowPrivateProviderUrls: source.allowPrivateProviderUrls === true,
    maxRunningJobs: Number.isInteger(workers) && workers >= 1 && workers <= 8 ? workers : 4,
    derivedCacheRetentionDays: [0, 7, 14, 30].includes(source.derivedCacheRetentionDays as number) ? source.derivedCacheRetentionDays as number : 14,
    translationCacheTtlDays: [30, 90, 365].includes(source.translationCacheTtlDays as number) ? source.translationCacheTtlDays as number : 90,
  };
}
