import test from "node:test";
import assert from "node:assert/strict";
import { JSDOM } from "jsdom";
import { normalizeOcrOptions, getOcrProviderDefinition } from "../src/js/config/providers.js";
import { resolveOcrUploadLimits } from "../src/js/config/upload-limits.js";
import { buildOcrPayload } from "../src/js/features/workflow/payload.js";
import { buildRenderDiagnostics } from "../src/js/status-detail/render-diagnostics.js";
import { normalizeBrowserStoredConfig, writeBrowserStoredConfig, readBrowserStoredConfig } from "../src/js/config/storage.js";
import { readCredentialDialogValues } from "../src/js/features/credentials/dialog-values.js";
import { hasCompleteCredentials, ocrTokenFromCredentials } from "../src/js/features/credentials/state.js";
import { ensureOcrCredentialValidationReady } from "../src/js/features/credentials/ocr-readiness-flow.js";
import { fetchOcrProviders } from "../src/js/api/providers.js";
import { buildJobArtifactUrl, fetchJobSideBySide, fetchJobBundle, fetchJobNormalizedDocument,
  fetchJobNormalizationReport } from "../src/js/api/jobs-artifacts.js";
import { setRuntimeConfig } from "../src/js/config/runtime.js";
import { mountUploadFeature } from "../src/js/features/upload/controller.js";

const dom = new JSDOM("", { url: "http://localhost/" });
globalThis.window = dom.window;
globalThis.document = dom.window.document;
const advanced = { use_seal_recognition: true, restructure_pages: false, merge_tables: true, relevel_titles: false,
  use_layout_deform: true, layout_deform_conf_thresh: 0.65, layout_deform_min_roll: 1.5,
  layout_deform_min_shear: 2, layout_deform_min_keystone: 3, layout_split_formula: false };
const ocr = (provider, options) => buildOcrPayload({ ocrProvider: provider, ocrOptions: { [provider]: options },
  pageRanges: "2-7", ocrToken: "test-token", constants: {}, defaultPaddleApiUrl: () => "" });

test("Paddle V4 options preserve numbers, false and omissions through Web storage and payload", () => {
  writeBrowserStoredConfig({ ocrProvider: "paddle", ocrOptions: {
    paddle: { paddleModel: "PaddleOCR-VL-1.8", ...advanced, command: "unsafe", raw_provider: "unsafe" },
  } });
  const saved = normalizeBrowserStoredConfig(readBrowserStoredConfig());
  assert.deepEqual(ocr("paddle", saved.ocrOptions.paddle).options, advanced);
  assert.equal(ocr("paddle", {}).options, undefined, "缺省不覆盖后端模型默认值");
  const invalid = normalizeOcrOptions("paddle", { layout_deform_conf_thresh: 2, layout_deform_min_roll: -1,
    merge_tables: "true", layout_deform_min_shear: Infinity });
  for (const key of ["layout_deform_conf_thresh", "layout_deform_min_roll", "merge_tables", "layout_deform_min_shear"])
    assert.equal(invalid[key], undefined);
});

test("MinerU advanced options retain scalar types at top level and drop removed extra_formats", () => {
  const result = ocr("mineru", { is_ocr: true, poll_interval: 5, poll_timeout: 1800, extra_formats: "docx,html" });
  assert.equal(result.is_ocr, true); assert.equal(result.poll_interval, 5);
  assert.equal(result.poll_timeout, 1800); assert.equal(result.extra_formats, undefined);
  assert.equal(result.no_cache, undefined); assert.equal(result.cache_tolerance, undefined);
});

test("server configured local provider has no client credential and cannot submit executable options", async () => {
  assert.deepEqual(ocr("local", { command: "unsafe", raw_provider: "unsafe", unknown: true }), { provider: "local", page_ranges: "2-7" });
  assert.equal(getOcrProviderDefinition("local").tokenField, "");
  assert.equal(ocrTokenFromCredentials({ ocrProvider: "local", paddleToken: "secret" }), "");
  assert.equal(hasCompleteCredentials({ ocrProvider: "local", modelApiKey: "model-key" }), true);
  const ready = await ensureOcrCredentialValidationReady({ providerId: "local", credentials: {},
    validateOcrToken: () => assert.fail("不应探测 Paddle Token") });
  assert.equal(ready.ok, true);
  assert.equal(ready.status, "server_configured");
});

test("optional dialog values omit untouched controls and read numeric V4 controls", () => {
  const result = readCredentialDialogValues({ elementsPort: { elements: () => ({ optionInputs: { paddle: {
    merge_tables: { type: "checkbox", checked: true, dataset: { optionPresent: "false" } },
    layout_deform_conf_thresh: { type: "number", value: "0.65", dataset: { optionPresent: "true" } },
    use_layout_deform: { type: "checkbox", checked: false, dataset: { optionPresent: "true" } },
  } } }) } });
  assert.equal(result.ocrOptions.paddle.merge_tables, undefined);
  assert.equal(result.ocrOptions.paddle.layout_deform_conf_thresh, 0.65);
  assert.equal(result.ocrOptions.paddle.use_layout_deform, false);
});

test("upload limits honor capability overrides, chunking and provider-specific offline fallbacks", () => {
  assert.equal(resolveOcrUploadLimits("paddle").maxBytes, 0);
  assert.equal(resolveOcrUploadLimits("paddle").maxPages, 999);
  assert.equal(resolveOcrUploadLimits("mineru").maxBytes, 200 * 1024 * 1024);
  assert.equal(resolveOcrUploadLimits("mineru").maxPages, 600);
  const caps = { ocr: { providers: { local: { max_bytes: 1234, max_pages: 90, supports_auto_chunking: false } } } };
  assert.equal(resolveOcrUploadLimits("local", caps).maxBytes, 1234);
  assert.equal(resolveOcrUploadLimits("local", caps).maxPages, 90);
  caps.ocr.providers.local.supports_auto_chunking = true;
  assert.equal(resolveOcrUploadLimits("local", caps).maxBytes, 0);
  assert.equal(resolveOcrUploadLimits("mineru", { ocr: { providers: { mineru: { max_pages: -1 } } } }).maxPages, 600);
});

test("upload controller enforces dynamic limits and discards an earlier selection during capability lookup", async () => {
  let selected = { name: "first.pdf", size: 100 };
  let resolveFirst;
  let currentLimits = { maxBytes: 0, maxPages: 90 };
  let probes = 0; const sent = []; const errors = [];
  const feature = mountUploadFeature({
    frontMaxBytes: 1, frontMaxPageCount: 1, defaultFileLabel: "", countPdfPages: async () => 80,
    getUploadLimits: () => ++probes === 1 ? new Promise((resolve) => { resolveFirst = resolve; })
      : Promise.resolve(currentLimits),
    collectUploadFormData: (file) => file,
    submitUploadRequest: async (_url, file) => { sent.push(file.name); return { upload_id: "id", page_count: 80 }; },
    resetUploadedFile() {}, resetUploadProgress() {}, clearFileInputValue() {}, setText: (_id, text) => errors.push(text),
    applyWorkflowMode() {}, refreshSubmitControls() {}, workflowNeedsUpload: () => true,
    viewPort: { selectedFile: () => selected, clearPageRanges() {}, setFileLabel() {}, showUploadStatus() {},
      markUploadReady() {}, readPageRanges: () => ({ start: "", end: "" }), writePageRanges() {},
      setInlinePageRangeVisible() {}, openPageRangeDialog() {}, closePageRangeDialog() {} },
  });
  const first = feature.handleFileSelected();
  selected = { name: "second.pdf", size: 400 * 1024 * 1024 };
  await feature.handleFileSelected();
  resolveFirst({ maxBytes: 0, maxPages: 90 }); await first;
  assert.deepEqual(sent, ["second.pdf"]);
  assert.ok(!errors.some((error) => String(error).includes("限制")));
  currentLimits = { maxBytes: 200 * 1024 * 1024, maxPages: 600 };
  assert.equal(await feature.validateUploadLimits(), false, "上传后切换引擎仍校验大小");
  assert.match(errors.at(-1), /200MB/);
  currentLimits = { maxBytes: 0, maxPages: 60 };
  assert.equal(await feature.validateUploadLimits(), false);
  assert.match(errors.at(-1), /60 页/);
});

test("render diagnostic presentation supports metadata, bounded and raw lists, replacement counts", () => {
  const result = buildRenderDiagnostics({ render_diagnostics: { render_engine_metadata: {
    requested: "rpr_fit", effective: "typst", fallback_reason: "node_unavailable", fallback_message: "Node 版本过低",
  }, typst_cover_fallback_pages: { count: 3, head: [2, 5], tail: [9] }, typst_cover_fallback_items: ["p2-b1"],
  toc_replace: { replaced: 2 }, symbol_replace: { replaced: 4 } } });
  assert.equal(result[0].value, "typst"); assert.match(result[2].value, /node_unavailable.*Node/);
  assert.match(result[3].value, /3 项：2、5、9/); assert.match(result[4].value, /p2-b1/);
  assert.match(result[5].value, /2/); assert.match(result[6].value, /4/);
  assert.equal(buildRenderDiagnostics(null), null);
});

test("discovery and export wrappers use authenticated canonical endpoints", async () => {
  const saved = globalThis.fetch; const requests = [];
  setRuntimeConfig({ xApiKey: "test-secret" });
  globalThis.fetch = async (url, options) => {
    requests.push({ url: String(url), headers: options?.headers });
    return Response.json({ code: 0, data: [{ key: "local", display_name: "Local OCR" }] });
  };
  try {
    assert.equal((await fetchOcrProviders("/api/v1"))[0].key, "local");
    for (const fetcher of [fetchJobSideBySide, fetchJobBundle, fetchJobNormalizedDocument, fetchJobNormalizationReport])
      await fetcher("job-test", "/api/v1");
    assert.deepEqual(requests.map((request) => new URL(request.url, "http://localhost").pathname), [
      "/api/v1/providers/ocr", "/api/v1/jobs/job-test/pdf/side-by-side", "/api/v1/jobs/job-test/download",
      "/api/v1/jobs/job-test/normalized-document", "/api/v1/jobs/job-test/normalization-report",
    ]);
    assert.ok(requests.every((request) => request.headers["X-API-Key"] === "test-secret"));
    assert.equal(new URL(buildJobArtifactUrl("job-test", "markdown-zip"), "http://localhost").pathname, "/api/v1/jobs/job-test/artifacts/markdown_bundle_zip");
    assert.throws(() => buildJobArtifactUrl("job-test", "../bad"));
  } finally { globalThis.fetch = saved; setRuntimeConfig({ xApiKey: "" }); }
});
