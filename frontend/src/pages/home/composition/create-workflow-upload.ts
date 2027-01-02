// workflow + upload 特性。

import {
  API_PREFIX,
  apiBase,
  defaultMineruToken,
  defaultModelApiKey,
  defaultModelBaseUrl,
  defaultModelName,
  defaultOcrProvider,
  defaultPaddleApiUrl,
  defaultPaddleToken,
  DEFAULT_FILE_LABEL,
  FRONT_MAX_BYTES,
  FRONT_MAX_PAGE_COUNT,
  getDeveloperConfig,
  resetDeveloperConfig,
  setDeveloperConfig,
  isDesktopMode,
  savePersistedDeveloperStoredConfig,
  mountUploadFeature,
  mountWorkflowFeature,
  defaultWorkflowConfigPort,
  countPdfPages,
  collectUploadFormData,
  fetchCapabilities,
  resolveOcrUploadLimits,
} from "./external.js";
import {
  normalizeMathMode,
  normalizeWorkflow,
  workflowConstants,
} from "../features/workflow/workflow-config.js";
import type {
  AsyncFn,
  CredentialsStatePort,
  HomeFeatures,
  UploadFeature,
  UploadStatePort,
  WorkflowFeature,
} from "./types.js";

type WorkflowViewPort = {
  selectedGlossaryId: () => string;
  viewPort: unknown;
};

type UploadViewPort = {
  viewPort: unknown;
  setUploadProgress: (loaded: number, total: number) => void;
  clearFileInputValue: () => void;
};

type CreateWorkflowAndUploadArgs = {
  features: HomeFeatures;
  credentialsStatePort: CredentialsStatePort;
  workflowView: WorkflowViewPort;
  uploadView: UploadViewPort;
  uploadStatePort: UploadStatePort;
  bridge: { resetUploadedFile: () => void; resetUploadProgress: () => void };
  legacyState: Record<string, unknown>;
  setText: (id: string, value?: string) => void;
  fetchGlossaries: AsyncFn;
  submitUploadRequest: AsyncFn;
};

export function createWorkflowAndUpload({
  features,
  credentialsStatePort,
  workflowView,
  uploadView,
  uploadStatePort,
  bridge,
  legacyState,
  setText,
  fetchGlossaries,
  submitUploadRequest,
}: CreateWorkflowAndUploadArgs): {
  workflowFeature: WorkflowFeature;
  uploadFeature: UploadFeature;
} {
  const constants = workflowConstants();

  function readSubmitValues({
    defaultOcrProvider: ocrProviderFallback,
    defaultPaddleToken: paddleTokenFallback,
    defaultMineruToken: mineruTokenFallback,
    defaultModelApiKey: modelApiKeyFallback,
  }: {
    defaultOcrProvider?: string;
    defaultPaddleToken?: string;
    defaultMineruToken?: string;
    defaultModelApiKey?: string;
  } = {}) {
    const credentials = credentialsStatePort.getCredentials();
    const ocrProvider = credentials?.ocrProvider || ocrProviderFallback;
    const ocrToken = credentialsStatePort.getOcrToken({
      providerId: ocrProvider,
      defaultPaddleToken: () => paddleTokenFallback || "",
      defaultMineruToken: () => mineruTokenFallback || "",
    }) || "";
    return {
      ocrProvider,
      ocrToken,
      ocrOptions: credentials?.ocrOptions,
      modelApiKey: credentials?.modelApiKey || modelApiKeyFallback,
      selectedGlossaryId: workflowView.selectedGlossaryId(),
    };
  }

  const workflowFeature = mountWorkflowFeature({
    configPort: defaultWorkflowConfigPort,
    saveDeveloperStoredConfig: savePersistedDeveloperStoredConfig,
    getDeepSeekBalanceState: () => credentialsStatePort.getDeepSeekBalanceState(),
    getDeveloperConfig: () => getDeveloperConfig(legacyState),
    getUploadState: uploadStatePort.getSnapshot,
    isDesktopMode: () => isDesktopMode(legacyState),
    resetDeveloperConfig: () => resetDeveloperConfig(legacyState),
    setDeveloperConfig: (config: Record<string, unknown>) => setDeveloperConfig(legacyState, config),
    defaultModelName,
    defaultModelBaseUrl,
    defaultPaddleApiUrl,
    defaultPaddleToken,
    defaultMineruToken,
    defaultOcrProvider,
    defaultModelApiKey,
    defaultFileLabel: DEFAULT_FILE_LABEL,
    normalizeWorkflow,
    normalizeMathMode,
    constants,
    currentPageRanges: () => features.uploadFeature.currentPageRanges() || "",
    viewPort: workflowView.viewPort as import("../../../js/features/workflow/controller.js").WorkflowViewPortLike,
    readSubmitValues,
    renderPageRangeSummary: () => features.uploadFeature.renderPageRangeSummary(),
    hasBrowserCredentials: () => Boolean(features.browserCredentialsFeature.hasBrowserCredentials()),
    updateCredentialGate: (options?: unknown) => features.browserCredentialsFeature.updateCredentialGate(options),
    fetchGlossaries,
    apiPrefix: API_PREFIX,
    setText,
  }) as WorkflowFeature;

  // mountUploadFeature 签名要求 state，但 uploadStatePort 在运行时已足够；下层 nocheck 签名未放宽。
  const uploadFeature = mountUploadFeature({
    uploadStatePort,
    viewPort: uploadView.viewPort as import("../../../js/features/upload/controller.js").UploadViewPort,
    apiBase: typeof apiBase === "function" ? apiBase() : apiBase,
    apiPrefix: API_PREFIX,
    frontMaxBytes: FRONT_MAX_BYTES,
    frontMaxPageCount: FRONT_MAX_PAGE_COUNT,
    getUploadLimits: async () => {
      const credentials = credentialsStatePort.getCredentials();
      const provider = credentials?.ocrProvider || defaultOcrProvider();
      const paddleApiUrl = `${credentials?.ocrOptions?.paddle?.paddleApiUrl ?? ""}`.trim()
        || `${defaultPaddleApiUrl?.() || ""}`.trim();
      const transport = `${credentials?.ocrOptions?.paddle?.transport ?? ""}`.trim();
      const workflow = workflowFeature.currentWorkflow();
      const rawPageRanges = `${features.uploadFeature?.currentPageRanges?.() || uploadStatePort.getSnapshot()?.appliedPageRange || ""}`.trim();
      const hasPageRanges = Boolean(rawPageRanges) && rawPageRanges.toLowerCase() !== "all";
      const caps = await fetchCapabilities().catch(() => null);
      return {
        ...resolveOcrUploadLimits(provider, caps, { workflow, paddleApiUrl, transport, hasPageRanges }),
        allowLibraryIngestOverLimit: true,
      };
    },
    countPdfPages,
    defaultFileLabel: DEFAULT_FILE_LABEL,
    collectUploadFormData,
    submitUploadRequest: submitUploadRequest as import("../../../js/features/upload/controller.js").MountUploadFeatureOptions["submitUploadRequest"],
    resetUploadedFile: bridge.resetUploadedFile,
    resetUploadProgress: bridge.resetUploadProgress,
    setUploadProgress: uploadView.setUploadProgress,
    clearFileInputValue: uploadView.clearFileInputValue,
    setText,
    applyWorkflowMode: () => workflowFeature.applyWorkflowMode(),
    refreshSubmitControls: () => workflowFeature.refreshSubmitControls(),
    refreshDeepSeekBalance: null,
    workflowNeedsUpload: (workflow?: string) => workflowFeature.workflowNeedsUpload(workflow),
  }) as UploadFeature;

  return { workflowFeature, uploadFeature };
}
