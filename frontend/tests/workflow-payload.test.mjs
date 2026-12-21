import test from "node:test";
import assert from "node:assert/strict";

import {
  buildOcrPayload,
  buildRenderPayload,
  buildSourcePayload,
  buildTranslationPayload,
  resolveProcessTimeoutSeconds,
} from "../src/js/features/workflow/payload.js";
import { mountWorkflowFeature } from "../src/js/features/workflow/controller.js";
import {
  createWorkflowConfigPort,
  resolveMockScenario,
} from "../src/js/features/workflow/config-port.js";

const constants = {
  DEFAULT_MODEL_VERSION: "PP-StructureV3",
  DEFAULT_LANGUAGE: "ch",
  DEFAULT_MODE: "full",
  DEFAULT_RULE_PROFILE: "retain-layout",
  DEFAULT_RENDER_MODE: "overlay",
  DEFAULT_TYPST_FONT_FAMILY: "Noto Serif CJK SC",
  DEFAULT_PDF_COMPRESS_DPI: 0,
  DEFAULT_TRANSLATED_PDF_NAME: "translated.pdf",
  DEFAULT_BODY_FONT_SIZE_FACTOR: 1,
  DEFAULT_BODY_LEADING_FACTOR: 1,
  DEFAULT_INNER_BBOX_SHRINK_X: 0,
  DEFAULT_INNER_BBOX_SHRINK_Y: 0,
  DEFAULT_INNER_BBOX_DENSE_SHRINK_X: 0,
  DEFAULT_INNER_BBOX_DENSE_SHRINK_Y: 0,
  DEFAULT_FONT_UNIFY_MODE: "role_min",
  WORKFLOW_BOOK: "book",
  WORKFLOW_TRANSLATE: "translate",
  WORKFLOW_RENDER: "render",
  DEFAULT_WORKERS: 4,
  DEFAULT_BATCH_SIZE: 12,
  DEFAULT_CLASSIFY_BATCH_SIZE: 8,
  DEFAULT_COMPILE_WORKERS: 2,
  DEFAULT_TIMEOUT_SECONDS: 3600,
};

function developerConfig(overrides = {}) {
  return {
    workflow: "book",
    renderSourceJobId: "",
    mathMode: "direct_typst",
    model: "deepseek-chat",
    baseUrl: "https://api.deepseek.com",
    glossaryId: "glossary-saved",
    workers: 4,
    batchSize: 12,
    classifyBatchSize: 8,
    compileWorkers: 2,
    timeoutSeconds: 3600,
    translateTitles: true,
    ...overrides,
  };
}

test("buildTranslationPayload uses injected glossary and model key without DOM", () => {
  const payload = buildTranslationPayload({
    developerConfig: developerConfig(),
    modelApiKey: "model-key",
    selectedGlossaryId: "glossary-selected",
    constants,
  });

  assert.equal(payload.api_key, "model-key");
  assert.equal(payload.glossary_id, "glossary-selected");
  assert.equal(payload.model, "deepseek-chat");
  assert.equal(payload.base_url, "https://api.deepseek.com");
  assert.equal(payload.skip_title_translation, false);
});

test("buildTranslationPayload falls back to developer glossary id", () => {
  const payload = buildTranslationPayload({
    developerConfig: developerConfig({ glossaryId: "glossary-fallback", translateTitles: false }),
    modelApiKey: "model-key",
    selectedGlossaryId: "",
    constants,
  });

  assert.equal(payload.glossary_id, "glossary-fallback");
  assert.equal(payload.skip_title_translation, true);
});

test("workflow normalization preserves task options, drops legacy precise mode and separates timeout defaults", () => {
  const saved = developerConfig({
    url: "https://proxy.example/chat/completions", temperature: 0, topP: 0.9,
    maxRetries: 0, reasoningEffort: "high", translationMode: "fast",
    contextMode: "none", glossaryMode: "none", customRulesText: "保留公式",
    workers: 0, translationOptions: { engine: "agent" },
    renderConfig: { source_cleanup_strategy: "typst_fill" },
  });
  const feature = mountWorkflowHarness({ developerConfig: saved });
  const payload = feature.collectRunPayload();
  assert.equal(payload.translation.url, saved.url);
  assert.equal(payload.translation.workers, 0);
  assert.equal(payload.translation.temperature, 0);
  assert.equal(payload.translation.top_p, 0.9);
  assert.equal(payload.translation.max_retries, 0);
  assert.equal(payload.translation.reasoning_effort, "high");
  assert.equal(payload.translation.mode, "fast");
  assert.equal(payload.translation.context_mode, "off");
  assert.equal(payload.translation.glossary_mode, "off");
  assert.equal(payload.translation.custom_rules_text, saved.customRulesText);
  assert.deepEqual(payload.translation.options, { engine: "agent" });
  assert.equal(payload.render.source_cleanup_strategy, "typst_fill");
  // Legacy translationMode="precise" safely falls back to "sci".
  const legacyPrecise = mountWorkflowHarness({ developerConfig: developerConfig({ translationMode: "precise" }) }).collectRunPayload();
  assert.equal(legacyPrecise.translation.mode, "sci");
  const fresh = mountWorkflowHarness().collectRunPayload();
  assert.equal(fresh.translation.timeout_seconds, 120);
  assert.equal(fresh.runtime.timeout_seconds, 3600);
  const library = feature.buildTranslateJobConfig("1-3");
  assert.deepEqual(library.render, payload.render);
  assert.deepEqual(library.runtime, payload.runtime);
});

test("buildTranslationPayload maps custom model URL, temperature, topP, and reasoning parameters", () => {
  const payload = buildTranslationPayload({
    developerConfig: developerConfig({
      url: "https://my-proxy.com/v1/chat/completions",
      temperature: 0.5,
      topP: 0.9,
      timeoutSeconds: 180,
      maxRetries: 3,
      reasoningEffort: "medium",
      customRulesText: "保持专业词汇英文原文",
      translationMode: "sci",
      contextMode: "needed",
      glossaryMode: "matched",
    }),
    modelApiKey: "sk-custom",
    selectedGlossaryId: "",
    constants,
  });

  assert.equal(payload.url, "https://my-proxy.com/v1/chat/completions");
  assert.equal(payload.temperature, 0.5);
  assert.equal(payload.top_p, 0.9);
  assert.equal(payload.timeout_seconds, 180);
  assert.equal(payload.max_retries, 3);
  assert.equal(payload.reasoning_effort, "medium");
  assert.equal(payload.custom_rules_text, "保持专业词汇英文原文");
  assert.equal(payload.mode, "sci");
  assert.equal(payload.context_mode, "needed");
  assert.equal(payload.glossary_mode, "matched");
});

test("buildOcrPayload maps provider token field and paddle api url", () => {
  const payload = buildOcrPayload({
    pageRanges: "1-3",
    ocrProvider: "paddle",
    ocrToken: "ocr-token",
    defaultPaddleApiUrl: () => "https://paddle.example/v1",
    constants,
  });

  assert.equal(payload.provider, "paddle");
  assert.equal(payload.paddle_token, "ocr-token");
  assert.equal(payload.paddle_api_url, "https://paddle.example/v1");
  assert.equal(payload.paddle_model, "PaddleOCR-VL-1.6");
  assert.equal(payload.model_version, constants.DEFAULT_MODEL_VERSION);
  assert.equal(payload.language, constants.DEFAULT_LANGUAGE);
  assert.equal(payload.page_ranges, "1-3");
});

test("buildOcrPayload leaves paddle_api_url empty when unconfigured instead of filling default official URL", () => {
  const payload = buildOcrPayload({
    pageRanges: "",
    ocrProvider: "paddle",
    ocrToken: "ocr-token",
    ocrOptions: { paddle: { paddleApiUrl: "" } },
    defaultPaddleApiUrl: () => "",
    constants,
  });

  assert.equal(payload.paddle_api_url, "");
  assert.notEqual(payload.paddle_api_url, "https://paddleocr.aistudio-app.com");
});

test("buildOcrPayload honors configured paddle options", () => {
  const payload = buildOcrPayload({
    pageRanges: "",
    ocrProvider: "paddle",
    ocrToken: "ocr-token",
    ocrOptions: {
      paddle: { paddleApiUrl: "https://paddle.custom/api", paddleModel: "PaddleOCR-VL-1.5" },
    },
    defaultPaddleApiUrl: () => "https://paddle.example/v1",
    constants,
  });

  assert.equal(payload.paddle_api_url, "https://paddle.custom/api");
  assert.equal(payload.paddle_model, "PaddleOCR-VL-1.5");
});

test("buildOcrPayload maps mineru token field and mineru options", () => {
  const payload = buildOcrPayload({
    pageRanges: "2-5",
    ocrProvider: "mineru",
    ocrToken: "mineru-token",
    defaultPaddleApiUrl: () => "https://paddle.example/v1",
    constants,
  });

  assert.equal(payload.provider, "mineru");
  assert.equal(payload.mineru_token, "mineru-token");
  assert.equal(payload.model_version, "vlm");
  assert.equal(payload.language, "ch");
  assert.equal(payload.disable_formula, false);
  assert.equal(payload.disable_table, false);
  assert.equal(payload.page_ranges, "2-5");
  assert.equal("paddle_api_url" in payload, false);
  assert.equal("paddle_model" in payload, false);
});

test("buildOcrPayload honors configured mineru options", () => {
  const payload = buildOcrPayload({
    pageRanges: "",
    ocrProvider: "mineru",
    ocrToken: "mineru-token",
    ocrOptions: {
      mineru: { modelVersion: "pipeline", language: "en", disableFormula: true, disableTable: true },
    },
    defaultPaddleApiUrl: () => "",
    constants,
  });

  assert.equal(payload.model_version, "pipeline");
  assert.equal(payload.language, "en");
  assert.equal(payload.disable_formula, true);
  assert.equal(payload.disable_table, true);
});

test("buildSourcePayload and buildRenderPayload preserve render-only inputs", () => {
  const source = buildSourcePayload({
    workflow: "render",
    developerConfig: developerConfig({ renderSourceJobId: "job-source" }),
    uploadId: "upload-id",
    workflowNeedsUpload: (workflow) => workflow !== constants.WORKFLOW_RENDER,
  });
  const render = buildRenderPayload({
    developerConfig: developerConfig({ compileWorkers: 6 }),
    constants,
  });

  assert.deepEqual(source, { artifact_job_id: "job-source" });
  assert.equal(render.compile_workers, 6);
  assert.equal(render.font_unify_mode, "role_min");
});

test("workflow config port owns mock mode and scenario", () => {
  assert.equal(resolveMockScenario({ search: "?mock=render" }), "render");
  assert.equal(resolveMockScenario({ search: "" }), "running");

  const port = createWorkflowConfigPort({
    isMock: () => true,
    search: () => "?mock=queued",
  });
  assert.equal(port.isMock(), true);
  assert.equal(port.mockScenario(), "queued");
});

function mountWorkflowHarness({
  developerConfig: savedDeveloperConfig,
  uploadState = { uploadId: "upload-1", uploadedPageCount: 12 },
  pageRanges = "2-4",
  viewPort,
  submitValues = {
    ocrProvider: "paddle",
    ocrToken: "ocr-token",
    modelApiKey: "model-key",
    selectedGlossaryId: "glossary-selected",
  },
} = {}) {
  const options = {
    configPort: createWorkflowConfigPort({
      isMock: () => false,
      search: () => "",
    }),
    saveDeveloperStoredConfig: async () => {},
    getDeepSeekBalanceState: () => ({ balanceCny: 100, balanceChecked: true }),
    getDeveloperConfig: () => savedDeveloperConfig,
    getUploadState: () => uploadState,
    isDesktopMode: () => false,
    resetDeveloperConfig: () => {},
    setDeveloperConfig: () => {},
    defaultModelName: () => "deepseek-chat",
    defaultModelBaseUrl: () => "https://api.deepseek.com",
    defaultPaddleApiUrl: () => "https://paddle.example/v1",
    defaultPaddleToken: () => "paddle-default",
    defaultOcrProvider: () => "paddle",
    defaultModelApiKey: () => "model-default",
    defaultFileLabel: "选择 PDF",
    normalizeWorkflow: (value) => value || "book",
    normalizeMathMode: (value) => value || "direct_typst",
    constants,
    currentPageRanges: () => pageRanges,
    renderPageRangeSummary: () => {},
    hasBrowserCredentials: () => true,
    updateCredentialGate: () => {},
    fetchGlossaries: async () => ({ items: [] }),
    apiPrefix: "/api",
    setText: () => {},
  };
  // controller.js 不再自带默认 viewPort(旧 DOM 直写实现已随 cutover 删除),
  // 未显式传 viewPort 的用例用最小 no-op stub 桥接(只关心 collectRunPayload
  // 等纯逻辑返回值,不断言这些 UI 副作用调用)。
  options.viewPort = viewPort || {
    applyMockUpload: () => {},
    applyWorkflowUpload: () => {},
    closeDeveloperDialog: () => {},
    readDeveloperDialog: () => ({}),
    readDeveloperWorkflow: () => "book",
    readSubmitValues: () => submitValues || {},
    renderBudgetNote: () => {},
    setDeveloperDialog: () => {},
    setDeveloperGlossaryOptions: () => {},
    setDeveloperWorkflowFormState: () => {},
    setSubmitControls: () => {},
  };
  if (submitValues !== null) {
    options.readSubmitValues = () => submitValues;
  }
  return mountWorkflowFeature(options);
}

test("per-request timeout is not copied into the python worker wall", () => {
  assert.equal(resolveProcessTimeoutSeconds(120, 1800), 1800);
  assert.equal(resolveProcessTimeoutSeconds(300, 1800), 1800);
  assert.equal(resolveProcessTimeoutSeconds(1800, 3600), 1800);
  assert.equal(resolveProcessTimeoutSeconds(undefined, 1800), 1800);

  const feature = mountWorkflowHarness({
    developerConfig: developerConfig({
      workflow: "book",
      timeoutSeconds: 120,
    }),
  });
  const payload = feature.collectRunPayload();
  assert.equal(payload.runtime.timeout_seconds, 3600);
  assert.equal(payload.translation.timeout_seconds, 120);
});

test("collectRunPayload builds book submit payload from resolved workflow inputs", () => {
  const feature = mountWorkflowHarness({
    developerConfig: developerConfig({
      workflow: "book",
      timeoutSeconds: 1800,
      compileWorkers: 5,
    }),
  });

  const payload = feature.collectRunPayload();

  assert.equal(payload.workflow, "book");
  assert.deepEqual(payload.source, { upload_id: "upload-1" });
  assert.equal(payload.runtime.timeout_seconds, 1800);
  assert.equal(payload.ocr.provider, "paddle");
  assert.equal(payload.ocr.paddle_token, "ocr-token");
  assert.equal(payload.ocr.page_ranges, "2-4");
  assert.equal(payload.translation.api_key, "model-key");
  assert.equal(payload.translation.glossary_id, "glossary-selected");
  assert.equal(payload.render.compile_workers, 5);
});

test("collectRunPayload builds render-only payload from artifact source", () => {
  const feature = mountWorkflowHarness({
    developerConfig: developerConfig({
      workflow: "render",
      renderSourceJobId: "job-source",
      compileWorkers: 7,
    }),
    uploadState: { uploadId: "", uploadedPageCount: 0 },
  });

  const payload = feature.collectRunPayload();

  assert.equal(payload.workflow, "render");
  assert.deepEqual(payload.source, { artifact_job_id: "job-source" });
  assert.equal(payload.runtime.timeout_seconds, 3600);
  assert.equal(payload.ocr, undefined);
  assert.equal(payload.translation, undefined);
  assert.equal(payload.render.compile_workers, 7);
});

test("workflow controller routes UI side effects through view port", async () => {
  const calls = [];
  const viewPort = {
    applyMockUpload: () => calls.push(["mock-upload"]),
    applyWorkflowUpload: (payload) => calls.push(["workflow-upload", payload.headline, payload.defaultFileLabel]),
    closeDeveloperDialog: () => calls.push(["close-dialog"]),
    readDeveloperDialog: () => developerConfig({
      workflow: "book",
      glossaryId: "glossary-dialog",
    }),
    readDeveloperWorkflow: () => "book",
    readSubmitValues: () => ({
      ocrProvider: "paddle",
      ocrToken: "ocr-token",
      modelApiKey: "model-key",
      selectedGlossaryId: "glossary-selected",
    }),
    renderBudgetNote: (budget) => calls.push(["budget", budget.visible]),
    setDeveloperDialog: (config) => calls.push(["developer-dialog", config.workflow]),
    setDeveloperGlossaryOptions: (items, selectedId) => calls.push(["glossaries", items.length, selectedId]),
    setDeveloperWorkflowFormState: (payload) => calls.push(["workflow-form", payload.workflow]),
    setSubmitControls: (payload) => calls.push(["submit", payload.label]),
  };
  let savedConfig = developerConfig({ workflow: "book" });
  const feature = mountWorkflowHarness({
    developerConfig: savedConfig,
    submitValues: null,
  });
  const injected = mountWorkflowFeature({
    configPort: createWorkflowConfigPort({
      isMock: () => false,
      search: () => "",
    }),
    saveDeveloperStoredConfig: async () => {},
    getDeepSeekBalanceState: () => ({ balanceCny: 100, balanceChecked: true }),
    getDeveloperConfig: () => savedConfig,
    getUploadState: () => ({ uploadId: "upload-1", uploadedPageCount: 12 }),
    isDesktopMode: () => false,
    resetDeveloperConfig: () => {},
    setDeveloperConfig: (next) => {
      savedConfig = next;
    },
    defaultModelName: () => "deepseek-chat",
    defaultModelBaseUrl: () => "https://api.deepseek.com",
    defaultPaddleApiUrl: () => "https://paddle.example/v1",
    defaultPaddleToken: () => "paddle-default",
    defaultOcrProvider: () => "paddle",
    defaultModelApiKey: () => "model-default",
    defaultFileLabel: "自定义上传标签",
    normalizeWorkflow: (value) => value || "book",
    normalizeMathMode: (value) => value || "direct_typst",
    constants,
    currentPageRanges: () => "1-3",
    renderPageRangeSummary: () => calls.push(["page-range"]),
    hasBrowserCredentials: () => true,
    updateCredentialGate: () => calls.push(["credential-gate"]),
    fetchGlossaries: async () => ({ items: [{ glossary_id: "glossary-1", name: "Terms" }] }),
    apiPrefix: "/api",
    setText: () => {},
    viewPort,
  });

  injected.syncDeveloperDialogFromState();
  injected.applyWorkflowMode();
  injected.refreshSubmitControls();
  injected.saveDeveloperDialog();
  await injected.loadGlossaryOptions({ force: true, selectedId: "glossary-1" });

  assert.equal(feature.currentWorkflow(), "book");
  assert.equal(calls.some(([kind]) => kind === "workflow-upload"), true);
  assert.equal(calls.some(([kind, , label]) => kind === "workflow-upload" && label === "自定义上传标签"), true);
  assert.equal(calls.some(([kind]) => kind === "submit"), true);
  assert.equal(calls.some(([kind]) => kind === "budget"), true);
  assert.equal(calls.some(([kind]) => kind === "developer-dialog"), true);
  assert.equal(calls.some(([kind]) => kind === "close-dialog"), true);
  assert.equal(calls.some(([kind, count]) => kind === "glossaries" && count === 1), true);
});
