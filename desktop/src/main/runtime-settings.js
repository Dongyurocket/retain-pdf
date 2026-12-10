function normalizeDesktopRuntimeSettings(value = {}) {
  const source = value && typeof value === "object" ? value : {};
  const workers = Number(source.maxRunningJobs);
  return {
    trustEnvProxy: typeof source.trustEnvProxy === "boolean" ? source.trustEnvProxy : true,
    deepseekStream: typeof source.deepseekStream === "boolean" ? source.deepseekStream : true,
    allowPrivateProviderUrls: source.allowPrivateProviderUrls === true,
    maxRunningJobs: Number.isInteger(workers) && workers >= 1 && workers <= 8 ? workers : 4,
    derivedCacheRetentionDays: [0, 7, 14, 30].includes(source.derivedCacheRetentionDays) ? source.derivedCacheRetentionDays : 14,
    translationCacheTtlDays: [30, 90, 365].includes(source.translationCacheTtlDays) ? source.translationCacheTtlDays : 90,
  };
}

function normalizeAiAskConfig(value = {}) {
  const source = value && typeof value === "object" ? value : {};
  const text = (key) => typeof source[key] === "string" ? source[key].trim() : "";
  return { useSeparateModel: source.useSeparateModel === true,
    model: text("model"), baseUrl: text("baseUrl"), url: text("url"), apiKey: text("apiKey") };
}

module.exports = { normalizeDesktopRuntimeSettings, normalizeAiAskConfig };
