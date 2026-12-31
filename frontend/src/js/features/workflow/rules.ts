import { normalizeTranslationOptions } from "../../config/capability-options.js";

export function positiveInteger(value, fallback) {
  const fallbackNumber = Number(fallback);
  const normalizedFallback = Number.isFinite(fallbackNumber) && fallbackNumber > 0
    ? Math.floor(fallbackNumber)
    : 1;
  const number = Number(value);
  if (!Number.isFinite(number) || Math.floor(number) <= 0) {
    return normalizedFallback;
  }
  return Math.floor(number);
}

export function nonNegativeInteger(value, fallback = 0) {
  if (value === "" || value == null) return nonNegativeInteger(fallback, 0);
  const number = Number(value);
  return Number.isFinite(number) && number >= 0 ? Math.floor(number) : Math.max(0, Number(fallback) || 0);
}

function boundedNumber(value, fallback, min, max) {
  if (value === "" || value == null) return fallback;
  const number = Number(value);
  return Number.isFinite(number) && number >= min && number <= max ? number : fallback;
}

function choice(value, choices, fallback) {
  return choices.includes(value) ? value : fallback;
}

export function normalizeControlMode(value, fallback) {
  value = typeof value === "string" ? value.trim().toLowerCase() : value;
  const migrated = value === "none" ? "off" : value === "full" ? "all" : value;
  return choice(migrated, [fallback, "all", "off"], fallback);
}

export function normalizeHttpUrl(raw: unknown): string {
  if (typeof raw !== "string") {
    return "";
  }
  const trimmed = raw.trim();
  if (!trimmed || /\s/.test(trimmed)) {
    return "";
  }
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
      return "";
    }
    if (!parsed.hostname) {
      return "";
    }
    if (parsed.pathname === "/" && !parsed.search && !parsed.hash && !trimmed.endsWith("/")) {
      return parsed.href.replace(/\/$/, "");
    }
    return parsed.href;
  } catch {
    return "";
  }
}

export function buildDeveloperConfigWithDefaults({
  saved,
  normalizeWorkflow,
  normalizeMathMode,
  defaults,
  defaultModelName,
  defaultModelBaseUrl,
}: any) {
  const object = (value) => value && typeof value === "object" && !Array.isArray(value) ? value : {};
  const source = { ...object(saved?.translationOptions), ...object(saved) };
  // Legacy timeoutSeconds <= 300 was a request timeout; larger values were the worker wall.
  const legacyTimeout = Number(source.timeoutSeconds);
  const translationTimeoutSeconds = positiveInteger(
    source.translationTimeoutSeconds ?? (legacyTimeout <= 300 ? source.timeoutSeconds : undefined), 120,
  );
  const processTimeoutSeconds = positiveInteger(
    source.processTimeoutSeconds ?? (legacyTimeout > 300 ? legacyTimeout : undefined),
    defaults.processTimeoutSeconds ?? defaults.timeoutSeconds ?? 1800,
  );
  return {
    workflow: normalizeWorkflow(source.workflow),
    renderSourceJobId: `${source.renderSourceJobId || ""}`.trim(),
    mathMode: normalizeMathMode(source.mathMode),
    model: source.model || defaultModelName(),
    baseUrl: source.baseUrl || defaultModelBaseUrl(),
    url: normalizeHttpUrl(source.url),
    temperature: boundedNumber(source.temperature, 0.2, 0, 2),
    topP: boundedNumber(source.topP, 1, 0, 1),
    maxRetries: nonNegativeInteger(source.maxRetries, 2),
    reasoningEffort: choice(source.reasoningEffort, ["auto", "disabled", "low", "medium", "high"], "auto"),
    translationMode: choice(source.translationMode, ["sci", "fast"], "sci"),
    contextMode: normalizeControlMode(source.contextMode, "needed"),
    glossaryMode: normalizeControlMode(source.glossaryMode, "matched"),
    memoryMode: choice(source.memoryMode, ["matched", "broad", "off"], "matched"),
    ruleProfileName: choice(source.ruleProfileName, ["general_sci", "computational_chemistry", "software_manual"], "general_sci"),
    customRulesText: typeof source.customRulesText === "string" ? source.customRulesText : "",
    translationOptions: normalizeTranslationOptions(source.translationOptions),
    renderConfig: { ...object(source.renderConfig ?? source.renderOptions) },
    glossaryId: `${source.glossaryId || source.glossary_id || ""}`.trim(),
    workers: nonNegativeInteger(source.workers, defaults.workers),
    batchSize: positiveInteger(source.batchSize, defaults.batchSize),
    classifyBatchSize: positiveInteger(source.classifyBatchSize, defaults.classifyBatchSize),
    compileWorkers: nonNegativeInteger(source.compileWorkers, defaults.compileWorkers),
    timeoutSeconds: translationTimeoutSeconds,
    translationTimeoutSeconds,
    processTimeoutSeconds,
    translateTitles: source.translateTitles !== false,
  };
}

export function workflowNeedsUpload(workflow, constants) {
  return workflow !== constants.WORKFLOW_RENDER;
}

export function workflowNeedsCredentials(workflow, constants) {
  return workflow !== constants.WORKFLOW_RENDER;
}

export function workflowUsesRenderStage(workflow, constants) {
  return workflow === constants.WORKFLOW_BOOK || workflow === constants.WORKFLOW_RENDER;
}

export function workflowSubmitLabel(workflow, constants) {
  // UI 文案：上传弹窗主按钮「直接翻译」；render 仍用「开始渲染」
  switch (workflow) {
    case constants.WORKFLOW_RENDER:
      return "开始渲染";
    case constants.WORKFLOW_TRANSLATE:
      return "直接翻译";
    case constants.WORKFLOW_BOOK:
      return "直接翻译";
    default:
      return "直接翻译";
  }
}

export function workflowHeadline(workflow, constants) {
  switch (workflow) {
    case constants.WORKFLOW_RENDER:
      return "当前工作流会复用已有任务产物重新生成 PDF。";
    default:
      return "选择 PDF 后，可直接翻译或仅收藏到书架。";
  }
}
