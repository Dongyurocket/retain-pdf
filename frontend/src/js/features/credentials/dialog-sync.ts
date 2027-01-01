import { normalizeOcrOptions, normalizeOcrProvider } from "../../config/providers.js";
import { formatTopPValue } from "../../config/model-constants.js";
import { createCredentialDialogElementsPort } from "./dialog-elements-port.js";

function syncOptionInputs(optionInputs: any = {}, ocrOptions: any = {}) {
  for (const [providerId, inputs] of Object.entries(optionInputs || {})) {
    const saved = normalizeOcrOptions(providerId, (ocrOptions || {})[providerId]);
    for (const [key, node] of Object.entries(inputs || {})) {
      if (!node) {
        continue;
      }
      const value = saved[key];
      if ((node as HTMLElement).dataset && "optionPresent" in (node as HTMLElement).dataset) {
        (node as HTMLElement).dataset.optionPresent = value === undefined ? "false" : "true";
      }
      if ((node as HTMLInputElement).type === "checkbox") {
        const paddleDefault = providerId === "paddle" && (
          (saved.paddleModel !== "PaddleOCR-VL-1.8"
            && ["restructure_pages", "merge_tables", "relevel_titles"].includes(key))
          || (saved.paddleModel === "PaddleOCR-VL-1.8" && key === "layout_split_formula")
        );
        (node as HTMLInputElement).checked = value === undefined ? paddleDefault : Boolean(value);
      } else if (value !== undefined) {
        (node as HTMLInputElement).value = `${value}`;
      }
    }
  }
}

export function syncCredentialDialogFields({
  credentials,
  taskOptions = {},
  defaultModelBaseUrl,
  defaultModelApiKey,
  elementsPort = createCredentialDialogElementsPort(),
}: any) {
  const {
    paddleInput,
    mineruInput,
    optionInputs,
    apiKeyInput,
    modelBaseUrlInput,
    modelNameInput,
    modelUrlInput,
    mathModeSelect,
    temperatureSelect,
    topPSelect,
    timeoutSelect,
    maxRetriesSelect,
    reasoningEffortSelect,
    translationModeSelect,
    workersSelect,
    contextModeSelect,
    glossaryModeSelect,
    customRulesInput,
  } = elementsPort.elements();

  const translationOpts = credentials?.translationOptions || {};

  if (paddleInput) {
    paddleInput.value = credentials.paddleToken || "";
  }
  if (mineruInput) {
    mineruInput.value = credentials.mineruToken || "";
  }
  syncOptionInputs(optionInputs, credentials.ocrOptions);
  if (apiKeyInput) {
    // 只展示设置里已存的 Key，不从 runtime 回填（避免「设置空白却仍能问答」）
    void defaultModelApiKey;
    apiKeyInput.value = `${credentials.modelApiKey || ""}`.trim();
  }
  if (modelBaseUrlInput) {
    modelBaseUrlInput.value = taskOptions.baseUrl || credentials.baseUrl || defaultModelBaseUrl?.() || "";
  }
  if (modelNameInput) {
    modelNameInput.value = taskOptions.model || credentials.model || "";
  }
  if (modelUrlInput) {
    modelUrlInput.value = taskOptions.url || credentials.url || "";
  }
  if (mathModeSelect) {
    const mathMode = taskOptions.mathMode || translationOpts.mathMode;
    mathModeSelect.value = mathMode === "placeholder" ? "placeholder" : "direct_typst";
  }
  if (temperatureSelect) {
    const temp = translationOpts.temperature ?? taskOptions.temperature;
    temperatureSelect.value = temp !== undefined && temp !== null ? `${temp}` : "0.2";
  }
  if (topPSelect) {
    const topP = translationOpts.topP ?? taskOptions.topP;
    topPSelect.value = topP !== undefined && topP !== null ? formatTopPValue(topP) : formatTopPValue();
  }
  if (timeoutSelect) {
    const timeout = translationOpts.timeoutSeconds ?? taskOptions.timeoutSeconds;
    timeoutSelect.value = timeout !== undefined && timeout !== null ? `${timeout}` : "120";
  }
  if (maxRetriesSelect) {
    const retries = translationOpts.maxRetries ?? taskOptions.maxRetries;
    maxRetriesSelect.value = retries !== undefined && retries !== null ? `${retries}` : "2";
  }
  if (reasoningEffortSelect) {
    reasoningEffortSelect.value = taskOptions.reasoningEffort || translationOpts.reasoningEffort || "auto";
  }
  if (translationModeSelect) {
    const mode = taskOptions.translationMode || translationOpts.translationMode || "sci";
    translationModeSelect.value = mode === "fast" ? "fast" : "sci";
  }
  if (workersSelect) {
    const workers = taskOptions.workers ?? translationOpts.workers;
    workersSelect.value = workers !== undefined && workers !== null ? `${workers}` : "0";
  }
  if (contextModeSelect) {
    contextModeSelect.value = taskOptions.contextMode || translationOpts.contextMode || "needed";
  }
  if (glossaryModeSelect) {
    glossaryModeSelect.value = taskOptions.glossaryMode || translationOpts.glossaryMode || "matched";
  }
  if (customRulesInput) {
    const customRules = taskOptions.customRulesText !== undefined
      ? taskOptions.customRulesText
      : translationOpts.customRulesText;
    customRulesInput.value = typeof customRules === "string" ? customRules : "";
  }
  elementsPort.syncOcrProviderControls(normalizeOcrProvider(credentials.ocrProvider));
}
