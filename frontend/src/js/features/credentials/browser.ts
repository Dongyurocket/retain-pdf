import {
  getOcrProviderDefinition,
  normalizeOcrProvider,
  OCR_PROVIDER_DEFINITIONS,
  TRANSLATION_PROVIDER_DEFINITION,
} from "../../config/providers.js";
import {
  runOcrTokenValidation,
  type ProviderValidationResult,
} from "./validation.js";
import { handleBrowserDeepSeekValidate as runBrowserDeepSeekValidate } from "./deepseek-flow.js";
import {
  ocrTokenFromDialogValues,
  readCredentialDialogValues,
  buildTaskOptionsFromDialogValues,
} from "./dialog-values.js";
import {
  defaultCredentialsStatePort,
} from "./default-state-port.js";
import { syncCredentialDialogFields } from "./dialog-sync.js";
import { ensureOcrCredentialValidationReady } from "./ocr-readiness-flow.js";
import {
  persistBrowserCredentialsFromDialog as persistBrowserCredentials,
  persistDesktopCredentialsFromDialog as persistDesktopCredentials,
} from "./persistence.js";
import { createCredentialRuntimeEnvPort } from "./runtime-env-port.js";
import { createCredentialUploadReadinessPort } from "./upload-readiness-port.js";
import { loadBrowserStoredConfig, savePersistedBrowserStoredConfig } from "../../config/persisted-config.js";
import { savePersistedDesktopConfig } from "../../config/desktop-persistence.js";
import { notifyCredentialsChanged } from "../../reader/ai/config.js";
import type {
  CredentialsFields,
  CredentialsStatePort,
} from "./state.js";
import type {
  BindCredentialViewEventsOptions,
  OpenCredentialDialogOptions,
  UpdateCredentialGateViewOptions,
} from "./view.js";

export interface CredentialDialogElements {
  dialog?: HTMLDialogElement | HTMLElement | boolean | null;
  paddleInput?: HTMLInputElement | null;
  apiKeyInput?: HTMLInputElement | null;
  modelBaseUrlInput?: HTMLInputElement | null;
  modelNameInput?: HTMLInputElement | null;
  modelUrlInput?: HTMLInputElement | null;
  mathModeSelect?: HTMLSelectElement | null;
}

export interface CredentialDialogElementsPort {
  elements: () => CredentialDialogElements;
  syncOcrProviderControls?: (providerId?: string) => void;
}

export interface CredentialsViewPort {
  activateTab?: (tabName?: string) => void;
  bindEvents?: (handlers: BindCredentialViewEventsOptions) => void;
  closeDialog?: () => void;
  dialogElements?: () => CredentialDialogElements;
  openDialog?: () => void;
  setDeepSeekTopUpVisible?: (visible?: boolean) => void;
  setDeepSeekValidationMessage?: (message?: string, tone?: string) => void;
  setDialogMode?: (options?: {
    setupMode?: boolean;
    activateCredentialTab?: (tabName?: string) => void;
  }) => void;
  setDialogStatus?: (message?: string, tone?: string) => void;
  setBackendRestartRequired?: (required?: boolean) => void;
  setHiddenOcrProvider?: (providerId?: string) => void;
  setOcrValidationMessage?: (message?: string, tone?: string, providerId?: string) => void;
  syncOcrProviderControls?: (providerId?: string) => void;
  updateCredentialGate?: (options?: UpdateCredentialGateViewOptions) => boolean | void;
}

export interface CredentialsRuntimeEnvPort {
  isDesktopMode?: () => boolean;
}

export interface CredentialsUploadStatePort {
  getSnapshot?: () => {
    uploadId?: string;
  };
}

export interface CredentialsBalanceStatePort {
  resetDeepSeekBalance?: () => void;
}

export interface CredentialsSetupModePort {
  currentSetupMode?: () => boolean;
}

export interface DeepSeekViewPort {
  elements?: () => CredentialDialogElements;
  setTopUpVisible?: (visible?: boolean) => void;
  setValidationMessage?: (message?: string, tone?: string) => void;
}

export interface OpenBrowserCredentialsDialogOptions {
  setupMode?: boolean;
}

export interface EnsureOcrCredentialsReadyOptions {
  onMissingToken?: () => void;
  onInvalidToken?: (result?: ProviderValidationResult | null) => void;
}

export interface UpdateCredentialGateOptions {
  workflowNeedsCredentials?: () => boolean;
  workflowNeedsUpload?: () => boolean;
  refreshSubmitControls?: () => void;
}

export interface RefreshDeepSeekBalanceOptions {
  silent?: boolean;
}

export interface MountBrowserCredentialsFeatureOptions {
  apiPrefix?: string;
  state?: unknown;
  applyHiddenCredentialInputs?: (credentials?: Partial<CredentialsFields> | unknown) => unknown;
  defaultPaddleToken?: () => string;
  defaultMineruToken?: () => string;
  defaultModelApiKey?: () => string;
  defaultModelBaseUrl?: () => string;
  getTaskOptions?: () => Record<string, unknown> | unknown;
  saveTaskOptions?: (options?: Record<string, unknown> | unknown) => unknown;
  saveBrowserStoredConfig?: (credentials?: CredentialsFields | Record<string, unknown> | unknown) => unknown;
  readHiddenCredentialInputs?: () => CredentialsFields | Record<string, unknown> | unknown;
  saveDesktopConfig?: (
    browserConfig?: Record<string, unknown> | unknown,
    afterSave?: () => unknown,
  ) => Promise<unknown> | unknown;
  checkApiConnectivity?: () => Promise<unknown> | unknown;
  validateOcrToken?: (
    apiPrefix?: unknown,
    providerId?: unknown,
    token?: unknown,
    providerOptions?: Record<string, string | number | boolean> | unknown,
  ) => Promise<ProviderValidationResult | unknown> | ProviderValidationResult | unknown;
  validateDeepSeekToken?: (
    apiPrefix?: unknown,
    payload?: unknown,
  ) => Promise<ProviderValidationResult | unknown> | ProviderValidationResult | unknown;
  queryDeepSeekBalance?: (
    apiPrefix?: unknown,
    payload?: unknown,
  ) => Promise<ProviderValidationResult | unknown> | ProviderValidationResult | unknown;
  onCredentialStateChange?: () => void;
  uploadStatePort?: CredentialsUploadStatePort;
  credentialsStatePort?: CredentialsStatePort;
  runtimeEnvPort?: CredentialsRuntimeEnvPort;
  balanceStatePort?: CredentialsBalanceStatePort;
  legacyRuntimePort?: unknown;
  legacyValidationCachePort?: unknown;
  viewPort?: CredentialsViewPort;
  dialogElementsPort?: CredentialDialogElementsPort;
  deepSeekViewPort?: DeepSeekViewPort;
  setupModePort?: CredentialsSetupModePort;
}

function dialogDataset(dialog: CredentialDialogElements["dialog"]): DOMStringMap | undefined {
  if (dialog && typeof dialog === "object" && "dataset" in dialog) {
    return (dialog as HTMLElement).dataset;
  }
  return undefined;
}

export function mountBrowserCredentialsFeature({
  apiPrefix,
  state,
  applyHiddenCredentialInputs,
  defaultPaddleToken,
  defaultMineruToken,
  defaultModelApiKey,
  defaultModelBaseUrl,
  getTaskOptions,
  saveTaskOptions,
  saveBrowserStoredConfig,
  readHiddenCredentialInputs,
  saveDesktopConfig,
  checkApiConnectivity,
  validateOcrToken,
  validateDeepSeekToken,
  queryDeepSeekBalance,
  onCredentialStateChange,
  uploadStatePort,
  credentialsStatePort = defaultCredentialsStatePort,
  runtimeEnvPort,
  balanceStatePort,
  legacyRuntimePort,
  legacyValidationCachePort,
  viewPort,
  dialogElementsPort,
  deepSeekViewPort = {
    elements: dialogElementsPort.elements,
    setTopUpVisible: viewPort.setDeepSeekTopUpVisible,
    setValidationMessage: viewPort.setDeepSeekValidationMessage,
  },
  setupModePort = {
    currentSetupMode: () => Boolean(dialogDataset(viewPort.dialogElements()?.dialog)?.setupMode === "1"),
  },
}: MountBrowserCredentialsFeatureOptions) {
  const uploadState = uploadStatePort || createCredentialUploadReadinessPort(state);
  const runtimeEnv = runtimeEnvPort || createCredentialRuntimeEnvPort(state);
  const balanceState = balanceStatePort || {
    resetDeepSeekBalance: () => credentialsStatePort.resetDeepSeekBalance?.(),
  };

  function readUploadState() {
    return uploadState.getSnapshot?.() || {};
  }

  function setCredentialDialogMode(setupMode = false) {
    viewPort.setDialogMode({ setupMode, activateCredentialTab });
  }

  function activateCredentialTab(tabName = "api") {
    viewPort.activateTab(tabName);
  }

  function currentOcrProvider() {
    return normalizeOcrProvider(credentialsStatePort.getCredentials?.().ocrProvider);
  }

  function syncOcrProviderControls(providerId = currentOcrProvider()) {
    const activeProvider = normalizeOcrProvider(providerId);
    viewPort.syncOcrProviderControls(activeProvider);
  }

  function readCurrentCredentials(): CredentialsFields {
    return (credentialsStatePort.getCredentials?.() || readHiddenCredentialInputs()) as CredentialsFields;
  }

  /**
   * 余额检测必须基于“真实生效的翻译端点”，不能只读设置弹窗 DOM：
   * 弹窗未挂载时输入框为 null，会被后端当作空 base_url 回落到 DeepSeek 官方地址，
   * 从而拿第三方 Key 去查官方余额。这里按 完整 URL → Base URL → 已保存任务选项 →
   * 运行时默认值 的顺序解析，保证自定义接口在设置未打开时也能被识别。
   */
  function resolveModelEndpoint() {
    const elements = deepSeekViewPort.elements?.() || {};
    const fromFullUrl = `${elements.modelUrlInput?.value || ""}`.trim();
    if (fromFullUrl) {
      return fromFullUrl;
    }
    const fromBaseUrl = `${elements.modelBaseUrlInput?.value || ""}`.trim();
    if (fromBaseUrl) {
      return fromBaseUrl;
    }
    const taskOptions = (getTaskOptions?.() || {}) as Record<string, unknown>;
    const savedFullUrl = `${taskOptions.url || ""}`.trim();
    if (savedFullUrl) {
      return savedFullUrl;
    }
    const savedBaseUrl = `${taskOptions.baseUrl || ""}`.trim();
    if (savedBaseUrl) {
      return savedBaseUrl;
    }
    return `${defaultModelBaseUrl?.() || ""}`.trim();
  }

  function syncBrowserDialogFromCredentialState() {
    syncCredentialDialogFields({
      credentials: readCurrentCredentials(),
      taskOptions: getTaskOptions?.() || {},
      defaultModelBaseUrl,
      defaultModelApiKey,
      elementsPort: dialogElementsPort,
    });
    for (const definition of OCR_PROVIDER_DEFINITIONS) {
      viewPort.setOcrValidationMessage("", "", definition.id);
    }
    viewPort.setDeepSeekValidationMessage("", "");
    viewPort.setDeepSeekTopUpVisible(false);
    balanceState.resetDeepSeekBalance();
    viewPort.setDialogStatus("", "");
  }

  function hasBrowserCredentials() {
    return Boolean(credentialsStatePort.hasComplete?.({
      defaultPaddleToken,
      defaultMineruToken,
    }));
  }

  function openBrowserCredentialsDialog(options: OpenBrowserCredentialsDialogOptions = {}) {
    const { dialog } = viewPort.dialogElements();
    if (!dialog) {
      return;
    }
    syncBrowserDialogFromCredentialState();
    setCredentialDialogMode(!!options.setupMode);
    activateCredentialTab("api");
    viewPort.openDialog();
  }

  /**
   * 设置面板内嵌模式（SettingsHubDialog API 区）：只做"从凭据状态回填表单 +
   * 复位到 api tab"，不经 viewPort.openDialog()——表单宿主是设置面板本身，
   * 没有独立弹窗可开。首次配置门（setupMode）仍走 openBrowserCredentialsDialog。
   */
  function prepareCredentialsPanels() {
    syncBrowserDialogFromCredentialState();
    setCredentialDialogMode(false);
    activateCredentialTab("api");
  }

  async function ensureOcrCredentialsReady({
    onMissingToken,
    onInvalidToken,
  }: EnsureOcrCredentialsReadyOptions = {}) {
    const provider = currentOcrProvider();
    const readiness = await ensureOcrCredentialValidationReady({
      apiPrefix,
      state,
      providerId: provider,
      credentials: readCurrentCredentials(),
      defaultPaddleToken,
      defaultMineruToken,
      validateOcrToken,
      setOcrValidationMessage: viewPort.setOcrValidationMessage,
      showResult: !runtimeEnv.isDesktopMode(),
      credentialsStatePort,
      legacyRuntimePort,
      legacyValidationCachePort,
    });
    if (readiness.status === "missing_token") {
      onMissingToken?.();
      viewPort.setOcrValidationMessage(readiness.definition.validationMissingMessage, "error", readiness.definition.id);
      return false;
    }
    if (readiness.ok) {
      return true;
    }
    onInvalidToken?.(readiness.result);
    return false;
  }

  function updateCredentialGate({
    workflowNeedsCredentials,
    workflowNeedsUpload,
    refreshSubmitControls,
  }: UpdateCredentialGateOptions) {
    const uploadEnabled = workflowNeedsUpload();
    const desktopMode = runtimeEnv.isDesktopMode();
    const uploadSnapshot = readUploadState();
    if (desktopMode) {
      if (!viewPort.updateCredentialGate({
        desktopMode: true,
        show: false,
        uploadEnabled,
        uploadReady: !!uploadSnapshot.uploadId,
      })) {
        return;
      }
      refreshSubmitControls();
      return;
    }
    const show = workflowNeedsCredentials() && !hasBrowserCredentials();
    if (!viewPort.updateCredentialGate({
      desktopMode: false,
      show,
      uploadEnabled,
      uploadReady: !!uploadSnapshot.uploadId,
    })) {
      return;
    }
    refreshSubmitControls();
  }

  async function handleBrowserOcrValidate() {
    const provider = currentOcrProvider();
    const values = readCredentialDialogValues({ elementsPort: dialogElementsPort });
    await runOcrTokenValidation({
      apiPrefix,
      state,
      providerId: provider,
      token: ocrTokenFromDialogValues(values, provider),
      providerOptions: values.ocrOptions?.[provider],
      validateOcrToken,
      setOcrValidationMessage: viewPort.setOcrValidationMessage,
      showResult: true,
      credentialsStatePort,
      legacyRuntimePort,
    });
  }

  async function handleBrowserDeepSeekValidate() {
    await runBrowserDeepSeekValidate({
      apiPrefix,
      state,
      defaultModelApiKey,
      validateDeepSeekToken,
      queryDeepSeekBalance,
      onBalanceChange: onCredentialStateChange,
      credentialsStatePort,
      legacyRuntimePort,
      viewPort: deepSeekViewPort,
      modelEndpoint: resolveModelEndpoint(),
    });
  }

  async function refreshDeepSeekBalance({ silent = true }: RefreshDeepSeekBalanceOptions = {}) {
    return runBrowserDeepSeekValidate({
      apiPrefix,
      state,
      defaultModelApiKey,
      validateDeepSeekToken,
      queryDeepSeekBalance,
      onBalanceChange: onCredentialStateChange,
      silent,
      credentialsStatePort,
      legacyRuntimePort,
      viewPort: deepSeekViewPort,
      modelEndpoint: resolveModelEndpoint(),
    });
  }

  async function handleBrowserCredentialSave() {
    const definition = getOcrProviderDefinition(currentOcrProvider());
    const existing = readCurrentCredentials();
    const raw = readCredentialDialogValues({ elementsPort: dialogElementsPort });
    // 密码框未回填/被清空时：空串表示「沿用已保存值」，避免把 localStorage 冲掉
    const values = {
      ...raw,
      paddleToken: `${raw.paddleToken || ""}`.trim() || `${existing.paddleToken || ""}`.trim(),
      mineruToken: `${raw.mineruToken || ""}`.trim() || `${existing.mineruToken || ""}`.trim(),
      ocrOptions: {
        ...(existing.ocrOptions || {}),
        ...(raw.ocrOptions || {}),
      },
      modelApiKey: `${raw.modelApiKey || ""}`.trim() || `${existing.modelApiKey || ""}`.trim(),
    };
    const ocrToken = ocrTokenFromDialogValues(values, currentOcrProvider());
    const modelApiKey = `${values.modelApiKey || ""}`.trim();
    if ((definition.tokenField && !ocrToken) || !modelApiKey) {
      if (definition.tokenField && !ocrToken) {
        viewPort.setOcrValidationMessage(definition.validationMissingMessage, "error", definition.id);
      }
      if (!modelApiKey) {
        viewPort.setDeepSeekValidationMessage(TRANSLATION_PROVIDER_DEFINITION.validationMissingMessage, "error");
      }
      viewPort.setDialogStatus("请填写 OCR Token 与模型 API Key 后再保存", "error");
      return false;
    }

    const nextCredentials = {
      ...loadBrowserStoredConfig(),
      ocrProvider: currentOcrProvider(),
      paddleToken: values.paddleToken,
      mineruToken: values.mineruToken,
      ocrOptions: values.ocrOptions,
      modelApiKey,
      model: values.modelName,
      baseUrl: values.modelBaseUrl,
      url: values.modelUrl,
      translationOptions: buildTaskOptionsFromDialogValues({ values, defaultModelBaseUrl }),
    };

    // 保存只做落盘；联网校验留给「检测」按钮。
    // P0-D2：先发 IPC / 持久化保存，仅在成功后更新当前运行态；保存失败时完整回滚，绝不留脏运行态。
    // 桌面模式下走单次原子 IPC（含凭证 + developerConfig + firstRunCompleted），
    // 避免多次串行 IPC 覆盖并保留主进程返回的 backendRestartRequired / warning 状态。
    let saveResult: Record<string, unknown> | null = null;
    const previousCredentials = { ...readCurrentCredentials() };
    try {
      if (runtimeEnv.isDesktopMode() && saveDesktopConfig) {
        saveResult = (await persistDesktopCredentials({
          currentOcrProvider,
          defaultModelApiKey,
          defaultModelBaseUrl,
          saveTaskOptions,
          saveDesktopConfig,
          checkApiConnectivity: async () => {
            try {
              await checkApiConnectivity?.();
            } catch {
              /* ignore connectivity on save */
            }
          },
          values: { ...values, modelApiKey },
          setupModePort,
        })) as Record<string, unknown>;
      } else if (runtimeEnv.isDesktopMode()) {
        saveResult = (await savePersistedBrowserStoredConfig(nextCredentials)) as Record<string, unknown>;
        await saveTaskOptions?.(buildTaskOptionsFromDialogValues({
          values,
          defaultModelBaseUrl,
        }));
      } else {
        await savePersistedBrowserStoredConfig(nextCredentials);
        await persistBrowserCredentials({
          applyCredentialInputs: applyHiddenCredentialInputs,
          currentOcrProvider,
          defaultModelApiKey,
          defaultModelBaseUrl,
          saveTaskOptions,
          saveBrowserStoredConfig,
          values: { ...values, modelApiKey },
        });
      }
      // 仅在持久化/IPC 成功后更新内存运行态。
      // 若 await 期间用户已切换 OCR 引擎，provider 以最新状态为准。
      const latestCredentials: Partial<CredentialsFields> = credentialsStatePort.getCredentials?.() || {};
      const persistedBrowser = (saveResult?.browserConfig && typeof saveResult.browserConfig === "object")
        ? (saveResult.browserConfig as Partial<CredentialsFields>)
        : {};
      credentialsStatePort.setCredentials?.({
        ...nextCredentials,
        ...persistedBrowser,
        ocrProvider: latestCredentials.ocrProvider || persistedBrowser.ocrProvider || nextCredentials.ocrProvider,
      });
    } catch (error) {
      // IPC 或持久化失败：回滚至保存前的运行态，绝不保留未持久化的新凭证。
      credentialsStatePort.setCredentials?.(previousCredentials);
      const message = (error as { message?: string })?.message || String(error);
      viewPort.setBackendRestartRequired?.(false);
      viewPort.setDialogStatus(message, "error");
      viewPort.setDeepSeekValidationMessage(message, "error");
      return false;
    }
    const backendRestartRequired = Boolean(saveResult?.backendRestartRequired);
    const backendRestarted = Boolean(saveResult?.backendRestarted);
    const credentialStorageWarning = typeof saveResult?.credentialStorageWarning === "string"
      ? saveResult.credentialStorageWarning.trim()
      : "";
    // 写回可见输入，避免保存后输入框仍显示空
    syncBrowserDialogFromCredentialState();
    onCredentialStateChange?.();
    notifyCredentialsChanged();
    viewPort.setBackendRestartRequired?.(backendRestartRequired);
    if (backendRestartRequired) {
      const warningText = credentialStorageWarning
        ? `配置已保存，需重启本地后端生效。${credentialStorageWarning}`
        : "配置已保存，但当前有任务正在运行或使用外部后端，需重启本地后端生效。";
      viewPort.setDialogStatus(warningText, "warning");
    } else if (credentialStorageWarning) {
      viewPort.setDialogStatus(`已保存（注意：${credentialStorageWarning}）`, "warning");
    } else if (backendRestarted) {
      viewPort.setDialogStatus("已保存，本地后端已自动重启生效", "valid");
    } else {
      viewPort.setDialogStatus("已保存", "valid");
    }
    // 首次配置弹窗保存后关闭；若需重启本地后端提示则保持展示或由用户一键重启
    if (setupModePort.currentSetupMode?.() && !backendRestartRequired) {
      viewPort.closeDialog();
    }
    return true;
  }

  /**
   * P0-D2：显式清空单个敏感凭证（区别于“密码框留空沿用旧值”），
   * 桌面模式下携带 clearUndecryptableCredentials 通知主进程同时清理不可解密密文与环境变量。
   * 同样遵循先持久化/IPC、成功后更新运行态、失败时完整回滚的原则。
   */
  async function handleClearCredential(fieldKey: "paddleToken" | "mineruToken" | "modelApiKey") {
    const fieldLabels: Record<string, string> = {
      paddleToken: "Paddle OCR 令牌",
      mineruToken: "MinerU OCR 令牌",
      modelApiKey: "模型 API 密钥",
    };
    const label = fieldLabels[fieldKey];
    if (!label) {
      return false;
    }
    const previousCredentials = { ...readCurrentCredentials() };
    const nextCredentials: CredentialsFields = {
      ...loadBrowserStoredConfig(),
      ...previousCredentials,
      [fieldKey]: "",
    };
    let saveResult: Record<string, unknown> | null = null;
    try {
      if (runtimeEnv.isDesktopMode() && saveDesktopConfig) {
        saveResult = (await saveDesktopConfig({
          ...nextCredentials,
          [fieldKey]: "",
          clearUndecryptableCredentials: [fieldKey],
        })) as Record<string, unknown>;
      } else if (runtimeEnv.isDesktopMode()) {
        saveResult = (await savePersistedDesktopConfig({
          browserConfig: { ...nextCredentials, [fieldKey]: "" },
          clearUndecryptableCredentials: [fieldKey],
        })) as Record<string, unknown>;
      } else {
        await savePersistedBrowserStoredConfig(nextCredentials);
        await saveBrowserStoredConfig?.(nextCredentials);
      }
      const persistedBrowser = (saveResult?.browserConfig && typeof saveResult.browserConfig === "object")
        ? (saveResult.browserConfig as Partial<CredentialsFields>)
        : {};
      credentialsStatePort.setCredentials?.({
        ...nextCredentials,
        ...persistedBrowser,
        [fieldKey]: "",
      });
    } catch (error) {
      credentialsStatePort.setCredentials?.(previousCredentials);
      const message = (error as { message?: string })?.message || String(error);
      viewPort.setDialogStatus(`清空 ${label} 失败：${message}`, "error");
      return false;
    }
    syncBrowserDialogFromCredentialState();
    onCredentialStateChange?.();
    notifyCredentialsChanged();
    const backendRestartRequired = Boolean(saveResult?.backendRestartRequired);
    const backendRestarted = Boolean(saveResult?.backendRestarted);
    viewPort.setBackendRestartRequired?.(backendRestartRequired);
    if (backendRestartRequired) {
      viewPort.setDialogStatus(`已清空 ${label}，需重启本地后端生效。`, "warning");
    } else if (backendRestarted) {
      viewPort.setDialogStatus(`已清空 ${label}，本地后端已自动重启生效。`, "valid");
    } else {
      viewPort.setDialogStatus(`已清空 ${label}`, "valid");
    }
    return true;
  }

  viewPort.bindEvents({
    resetPaddleValidation: () => {
      credentialsStatePort.resetOcrValidationCache?.();
      viewPort.setOcrValidationMessage("", "", "paddle");
    },
    resetOcrValidation: (providerId = "") => {
      credentialsStatePort.resetOcrValidationCache?.();
      viewPort.setOcrValidationMessage("", "", normalizeOcrProvider(providerId));
    },
    resetDeepSeekValidation: () => {
      viewPort.setDeepSeekValidationMessage("", "");
      viewPort.setDeepSeekTopUpVisible(false);
      balanceState.resetDeepSeekBalance();
      onCredentialStateChange?.();
    },
    validateOcr: handleBrowserOcrValidate,
    validateDeepSeek: handleBrowserDeepSeekValidate,
    save: handleBrowserCredentialSave,
    clearCredential: handleClearCredential,
    open: openBrowserCredentialsDialog,
    activateCredentialTab,
    changeProvider: (event) => {
      const target = event.currentTarget as HTMLSelectElement | HTMLInputElement | null;
      const provider = normalizeOcrProvider(target?.value);
      credentialsStatePort.patchCredentials?.({ ocrProvider: provider });
      viewPort.setHiddenOcrProvider(provider);
      syncOcrProviderControls(provider);
    },
  });

  return {
    activateCredentialTab,
    clearCredential: handleClearCredential,
    ensureOcrCredentialsReady,
    hasBrowserCredentials,
    openBrowserCredentialsDialog,
    prepareCredentialsPanels,
    refreshDeepSeekBalance,
    setDialogStatus: viewPort.setDialogStatus,
    updateCredentialGate,
  };
}
