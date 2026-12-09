import {
  buildDeveloperConfigWithDefaults,
  workflowHeadline as resolveWorkflowHeadline,
  workflowNeedsCredentials as resolveWorkflowNeedsCredentials,
  workflowNeedsUpload as resolveWorkflowNeedsUpload,
  workflowSubmitLabel as resolveWorkflowSubmitLabel,
  workflowUsesRenderStage as resolveWorkflowUsesRenderStage,
} from "./rules.js";
import {
  buildOcrPayload as buildOcrPayloadRequest,
  buildRenderPayload as buildRenderPayloadRequest,
  buildSourcePayload as buildSourcePayloadRequest,
  buildTranslationPayload as buildTranslationPayloadRequest,
  type WorkflowDeveloperConfig,
  type WorkflowPayloadConstants,
} from "./payload.js";
import { createGlossaryOptionsLoader } from "./glossary-options.js";
import {
  buildDeveloperConfigFromDialog,
  defaultDeveloperDialogReadOptions,
} from "./developer-dialog.js";
import { resolveSubmitControlState } from "./submit-controls.js";
import { resolveTranslationBudgetState } from "./budget.js";
import { defaultWorkflowConfigPort } from "./config-port.js";
import { isOfficialDeepSeekEndpoint } from "../../config/providers.js";

export interface WorkflowSubmitValues {
  ocrProvider?: string;
  ocrToken?: string;
  ocrOptions?: Record<string, Record<string, string | number | boolean>>;
  modelApiKey?: string;
  selectedGlossaryId?: string;
}

export interface LoadGlossaryOptionsParams {
  force?: boolean;
  selectedId?: string;
}

export interface WorkflowConfigPortLike {
  isMock: () => boolean;
  mockScenario: () => string;
}

export interface WorkflowViewPortLike {
  setDeveloperGlossaryOptions: (glossaries?: unknown[], selectedId?: string) => void;
  setDeveloperDialog: (config: unknown) => void;
  readDeveloperWorkflow: () => string;
  setDeveloperWorkflowFormState: (state: {
    workflow: string;
    workflowRender: string;
    workflowTranslate: string;
  }) => void;
  renderBudgetNote: (budget: unknown) => void;
  setSubmitControls: (state: unknown) => void;
  applyMockUpload: (options: {
    mockScenario?: string;
    submitLabel?: string;
    showPageRangeButton?: boolean;
  }) => void;
  applyWorkflowUpload: (options: {
    needsUpload?: boolean;
    uploadReady?: boolean;
    defaultFileLabel?: string;
    headline?: string;
    renderSourceJobId?: string;
  }) => void;
  readDeveloperDialog: (options?: unknown) => unknown;
  closeDeveloperDialog: () => void;
  readSubmitValues?: (options?: {
    defaultOcrProvider?: string;
    defaultPaddleToken?: string;
    defaultMineruToken?: string;
    defaultModelApiKey?: string;
  }) => WorkflowSubmitValues;
}

export interface WorkflowConstants extends WorkflowPayloadConstants {
  DEFAULT_WORKERS: number;
  DEFAULT_BATCH_SIZE: number;
  DEFAULT_CLASSIFY_BATCH_SIZE: number;
  DEFAULT_COMPILE_WORKERS: number;
  DEFAULT_TIMEOUT_SECONDS: number;
  WORKFLOW_BOOK: string;
  WORKFLOW_TRANSLATE: string;
  WORKFLOW_RENDER: string;
}

export interface MountWorkflowFeatureOptions {
  configPort?: WorkflowConfigPortLike;
  saveDeveloperStoredConfig: (config?: unknown) => unknown;
  getDeepSeekBalanceState: () => {
    balanceCny?: number | null;
    balanceChecked?: boolean;
    balanceUnsupported?: boolean;
  };
  getDeveloperConfig: () => WorkflowDeveloperConfig | Record<string, unknown> | null | undefined;
  getUploadState: () => {
    uploadId?: string;
    uploadedPageCount?: number;
  };
  isDesktopMode: () => boolean;
  resetDeveloperConfig: () => void;
  setDeveloperConfig: (config: unknown) => void;
  defaultModelName: () => string;
  defaultModelBaseUrl: () => string;
  defaultPaddleApiUrl: () => string;
  defaultPaddleToken: () => string;
  defaultMineruToken?: () => string;
  defaultOcrProvider: () => string;
  defaultModelApiKey: () => string;
  defaultFileLabel?: string;
  normalizeWorkflow: (value?: unknown) => string;
  normalizeMathMode: (value?: unknown) => string;
  constants: WorkflowConstants;
  currentPageRanges: () => string;
  viewPort: WorkflowViewPortLike;
  readSubmitValues?: WorkflowViewPortLike["readSubmitValues"];
  renderPageRangeSummary: () => void;
  hasBrowserCredentials?: () => boolean;
  updateCredentialGate?: (options?: {
    workflowNeedsCredentials?: () => boolean;
    workflowNeedsUpload?: () => boolean;
    refreshSubmitControls?: () => void;
  }) => void;
  fetchGlossaries?: (apiPrefix?: string) => Promise<{ items?: unknown[] } | unknown>;
  apiPrefix?: string;
  setText?: (id: string, value?: string) => void;
}

export interface WorkflowRunPayload {
  workflow: string;
  source: unknown;
  runtime: {
    job_id: string;
    timeout_seconds: number | undefined;
  };
  ocr?: unknown;
  translation?: unknown;
  render?: unknown;
}

export function mountWorkflowFeature({
  configPort = defaultWorkflowConfigPort,
  saveDeveloperStoredConfig,
  getDeepSeekBalanceState,
  getDeveloperConfig,
  getUploadState,
  isDesktopMode,
  resetDeveloperConfig,
  setDeveloperConfig,
  defaultModelName,
  defaultModelBaseUrl,
  defaultPaddleApiUrl,
  defaultPaddleToken,
  defaultMineruToken = () => "",
  defaultOcrProvider,
  defaultModelApiKey,
  defaultFileLabel = "选择 PDF",
  normalizeWorkflow,
  normalizeMathMode,
  constants,
  currentPageRanges,
  viewPort,
  readSubmitValues = viewPort.readSubmitValues,
  renderPageRangeSummary,
  hasBrowserCredentials,
  updateCredentialGate: updateCredentialGatePort,
  fetchGlossaries,
  apiPrefix,
  setText,
}: MountWorkflowFeatureOptions) {
  const {
    DEFAULT_WORKERS,
    DEFAULT_BATCH_SIZE,
    DEFAULT_CLASSIFY_BATCH_SIZE,
    DEFAULT_COMPILE_WORKERS,
    DEFAULT_TIMEOUT_SECONDS,
    WORKFLOW_BOOK,
    WORKFLOW_TRANSLATE,
    WORKFLOW_RENDER,
  } = constants;

  let refreshSubmitControlsRef = null;
  let applyWorkflowModeRef = null;
  let taskOverrides: Record<string, any> = {};
  let taskUploadId: string | undefined;

  function getTaskOverrides() {
    const uploadId = getUploadState().uploadId;
    if (taskUploadId !== uploadId) {
      taskOverrides = {};
      taskUploadId = uploadId;
    }
    return { ...taskOverrides };
  }

  function setTaskOverrides(patch: Record<string, unknown>) {
    taskOverrides = { ...getTaskOverrides(), ...patch };
    for (const key of Object.keys(taskOverrides)) {
      if (taskOverrides[key] === undefined) delete taskOverrides[key];
    }
    applyWorkflowMode();
  }

  function taskConfigWithDefaults() {
    const config = developerConfigWithDefaults();
    const overrides = getTaskOverrides();
    return {
      ...config, ...overrides,
      renderConfig: { ...config.renderConfig, ...overrides.renderConfig },
    };
  }

  async function saveConfiguration(patch: Record<string, unknown>) {
    const next = { ...getDeveloperConfig(), ...patch };
    await saveDeveloperStoredConfig(next);
    setDeveloperConfig(next);
    syncDeveloperDialogFromState();
    applyWorkflowMode();
  }
  const glossaryOptionsLoader = createGlossaryOptionsLoader({
    fetchGlossaries,
    apiPrefix,
    setDeveloperGlossaryOptions: viewPort.setDeveloperGlossaryOptions,
    setText,
    getDefaultSelectedId: () => developerConfigWithDefaults().glossaryId,
  });

  function developerConfigWithDefaults() {
    return buildDeveloperConfigWithDefaults({
      saved: getDeveloperConfig(),
      normalizeWorkflow,
      normalizeMathMode,
      defaults: {
        workers: DEFAULT_WORKERS,
        batchSize: DEFAULT_BATCH_SIZE,
        classifyBatchSize: DEFAULT_CLASSIFY_BATCH_SIZE,
        compileWorkers: DEFAULT_COMPILE_WORKERS,
        timeoutSeconds: DEFAULT_TIMEOUT_SECONDS,
      },
      defaultModelName,
      defaultModelBaseUrl,
    });
  }

  function syncDeveloperDialogFromState() {
    const config = developerConfigWithDefaults();
    glossaryOptionsLoader.applyOptions(config.glossaryId);
    viewPort.setDeveloperDialog(config);
    updateDeveloperWorkflowFormState();
    void loadGlossaryOptions();
  }

  function currentWorkflow() {
    return taskConfigWithDefaults().workflow;
  }

  function currentRenderSourceJobId() {
    return developerConfigWithDefaults().renderSourceJobId;
  }

  function workflowNeedsUpload(workflow = currentWorkflow()) {
    return resolveWorkflowNeedsUpload(workflow, constants);
  }

  function workflowNeedsCredentials(workflow = currentWorkflow()) {
    return resolveWorkflowNeedsCredentials(workflow, constants);
  }

  function workflowUsesRenderStage(workflow = currentWorkflow()) {
    return resolveWorkflowUsesRenderStage(workflow, constants);
  }

  function workflowSubmitLabel(workflow = currentWorkflow()) {
    return resolveWorkflowSubmitLabel(workflow, constants);
  }

  function workflowUsesTranslation(workflow = currentWorkflow()) {
    return workflow === WORKFLOW_BOOK || workflow === WORKFLOW_TRANSLATE;
  }

  function workflowHeadline(workflow = currentWorkflow()) {
    return resolveWorkflowHeadline(workflow, constants);
  }

  function updateDeveloperWorkflowFormState() {
    const workflow = normalizeWorkflow(viewPort.readDeveloperWorkflow());
    viewPort.setDeveloperWorkflowFormState({
      workflow,
      workflowRender: WORKFLOW_RENDER,
      workflowTranslate: WORKFLOW_TRANSLATE,
    });
  }

  function refreshSubmitControls() {
    const workflow = currentWorkflow();
    const uploadState = getUploadState();
    const budget = currentBudgetState(workflow);
    const submitState = resolveSubmitControlState({
      workflow,
      isMock: configPort.isMock(),
      desktopMode: isDesktopMode(),
      uploadId: uploadState.uploadId,
      renderSourceJobId: currentRenderSourceJobId(),
      hasBrowserCredentials: Boolean(hasBrowserCredentials?.()),
      budgetBlocking: budget.blocking,
      workflowNeedsUpload,
      workflowNeedsCredentials,
      workflowSubmitLabel,
    });
    viewPort.renderBudgetNote(budget);
    viewPort.setSubmitControls(submitState);
  }

  function currentBudgetState(workflow = currentWorkflow(), documentOptions?: { pageRanges?: string; pageCount?: number }) {
    const uploadState = getUploadState();
    const balanceState = getDeepSeekBalanceState();
    // 自定义 OpenAI 兼容接口不做余额校验：余额接口是 DeepSeek 官方私有接口，
    // 中转/自建网关通常既无 /user/balance，也可能不支持 /models 探测。
    const savedDeveloperConfig = getDeveloperConfig?.() || {};
    const configuredEndpoint = `${savedDeveloperConfig.url || ""}`.trim()
      || `${developerConfigWithDefaults().baseUrl || ""}`.trim();
    const balanceUnsupported = Boolean(balanceState.balanceUnsupported)
      || !isOfficialDeepSeekEndpoint(configuredEndpoint);
    return resolveTranslationBudgetState({
      pageRanges: documentOptions?.pageRanges ?? currentPageRanges(),
      uploadedPageCount: documentOptions?.pageCount ?? uploadState.uploadedPageCount,
      balanceCny: balanceState.balanceCny,
      balanceChecked: balanceState.balanceChecked,
      balanceUnsupported,
      needsTranslation: workflowUsesTranslation(workflow) && (Boolean(documentOptions) || Boolean(uploadState.uploadId)),
    });
  }

  function updateCredentialGate() {
    if (configPort.isMock()) {
      return;
    }
    updateCredentialGatePort?.({
      workflowNeedsCredentials: () => workflowNeedsCredentials(currentWorkflow()),
      workflowNeedsUpload: () => workflowNeedsUpload(currentWorkflow()),
      refreshSubmitControls,
    });
  }

  function applyWorkflowMode() {
    const workflow = currentWorkflow();
    const needsUpload = workflowNeedsUpload(workflow);
    const showPageRangeButton = workflowNeedsUpload(workflow);
    if (configPort.isMock()) {
      viewPort.applyMockUpload({
        mockScenario: configPort.mockScenario(),
        submitLabel: workflowSubmitLabel(workflow),
        showPageRangeButton,
      });
      renderPageRangeSummary();
      updateCredentialGate();
      return;
    }
    const uploadState = getUploadState();
    viewPort.applyWorkflowUpload({
      needsUpload,
      uploadReady: Boolean(uploadState.uploadId),
      defaultFileLabel,
      headline: workflowHeadline(workflow),
      renderSourceJobId: currentRenderSourceJobId(),
    });
    renderPageRangeSummary();
    refreshSubmitControls();
    updateCredentialGate();
    void loadGlossaryOptions();
  }

  function saveDeveloperDialog() {
    const currentConfig = developerConfigWithDefaults();
    const values = viewPort.readDeveloperDialog(defaultDeveloperDialogReadOptions({
      defaultModelName,
      defaultModelBaseUrl,
      defaults: {
        workers: DEFAULT_WORKERS,
        batchSize: DEFAULT_BATCH_SIZE,
        classifyBatchSize: DEFAULT_CLASSIFY_BATCH_SIZE,
        compileWorkers: DEFAULT_COMPILE_WORKERS,
        timeoutSeconds: DEFAULT_TIMEOUT_SECONDS,
      },
    }));
    setDeveloperConfig(buildDeveloperConfigFromDialog({
      currentConfig,
      values,
      normalizeWorkflow,
    }));
    viewPort.setDeveloperDialog(developerConfigWithDefaults());
    void saveDeveloperStoredConfig(getDeveloperConfig());
    applyWorkflowMode();
    viewPort.closeDeveloperDialog();
  }

  function resetDeveloperDialog() {
    resetDeveloperConfig();
    void saveDeveloperStoredConfig({});
    syncDeveloperDialogFromState();
    applyWorkflowMode();
  }

  function currentWorkflowSubmitValues(): WorkflowSubmitValues {
    return readSubmitValues?.({
      defaultOcrProvider: defaultOcrProvider(),
      defaultPaddleToken: defaultPaddleToken(),
      defaultMineruToken: defaultMineruToken(),
      defaultModelApiKey: defaultModelApiKey(),
    }) || {};
  }

  function buildOcrPayload(pageRanges, submitValues: WorkflowSubmitValues = currentWorkflowSubmitValues()) {
    return buildOcrPayloadRequest({
      pageRanges,
      ocrProvider: submitValues.ocrProvider,
      ocrToken: submitValues.ocrToken,
      ocrOptions: submitValues.ocrOptions,
      defaultPaddleApiUrl,
      constants,
    });
  }

  function buildTranslationPayload(
    developerConfig: WorkflowDeveloperConfig,
    submitValues: WorkflowSubmitValues = currentWorkflowSubmitValues(),
  ) {
    return buildTranslationPayloadRequest({
      developerConfig,
      modelApiKey: submitValues.modelApiKey,
      selectedGlossaryId: submitValues.selectedGlossaryId,
      constants,
    });
  }

  async function loadGlossaryOptions({ force = false, selectedId = "" }: LoadGlossaryOptionsParams = {}) {
    return glossaryOptionsLoader.loadGlossaryOptions({ force, selectedId });
  }

  function buildRenderPayload(developerConfig: WorkflowDeveloperConfig) {
    return buildRenderPayloadRequest({
      developerConfig,
      constants,
    });
  }

  // 馆藏文档"翻译整本/选定页码"(F5)复用主流程的凭据组装:从当前已配置的
  // 凭据(credentialsStatePort,与对话框是否打开无关——readSubmitValues 读的是
  // 凭据 state 而非弹窗 DOM)拼出 ocr(PaddleOCR)+ translation(DeepSeek)。
  // 不含 source——后端会从文档已存的 upload 注入 upload_id。pageRanges 缺省
  // 空串=整本。
  function buildTranslateJobConfig(pageRanges = "") {
    const developerConfig = developerConfigWithDefaults();
    const submitValues = { ...currentWorkflowSubmitValues(), selectedGlossaryId: developerConfig.glossaryId };
    return {
      workflow: WORKFLOW_BOOK,
      ocr: buildOcrPayload(pageRanges, submitValues),
      translation: buildTranslationPayload(developerConfig, submitValues),
      render: buildRenderPayload(developerConfig),
      runtime: { job_id: "", timeout_seconds: developerConfig.processTimeoutSeconds },
    };
  }

  function collectRunPayload(): WorkflowRunPayload {
    const pageRanges = currentPageRanges();
    const developerConfig = taskConfigWithDefaults();
    const workflow = developerConfig.workflow;
    const uploadState = getUploadState();
    const submitValues = { ...currentWorkflowSubmitValues() };
    if ("glossaryId" in getTaskOverrides()) submitValues.selectedGlossaryId = developerConfig.glossaryId;
    const payload: WorkflowRunPayload = {
      workflow,
      source: buildSourcePayloadRequest({
        workflow,
        developerConfig,
        uploadId: uploadState.uploadId,
        workflowNeedsUpload,
      }),
      runtime: {
        job_id: "",
        // timeoutSeconds 是单次请求超时，只进 translation.timeout_seconds。
        // 进程墙单独取默认 1800，避免 120 秒把仍在渲染的 worker 杀掉。
        timeout_seconds: developerConfig.processTimeoutSeconds,
      },
    };
    if (workflow === WORKFLOW_BOOK || workflow === WORKFLOW_TRANSLATE) {
      payload.ocr = buildOcrPayload(pageRanges, submitValues);
      payload.translation = buildTranslationPayload(developerConfig, submitValues);
    }
    if (workflowUsesRenderStage(workflow)) {
      payload.render = buildRenderPayload(developerConfig);
    }
    return payload;
  }

  return {
    saveConfiguration,
    getTaskOverrides,
    setTaskOverrides,
    applyWorkflowMode,
    buildTranslateJobConfig,
    collectRunPayload,
    currentRenderSourceJobId,
    currentWorkflow,
    currentBudgetState,
    developerConfigWithDefaults,
    loadGlossaryOptions,
    refreshSubmitControls,
    resetDeveloperDialog,
    saveDeveloperDialog,
    syncDeveloperDialogFromState,
    updateCredentialGate,
    updateDeveloperWorkflowFormState,
    workflowNeedsCredentials,
    workflowNeedsUpload,
  };
}
