import test from "node:test";
import assert from "node:assert/strict";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", {
  url: "http://localhost/index.html",
});
for (const key of [
  "window",
  "document",
  "HTMLElement",
  "HTMLInputElement",
  "HTMLSelectElement",
  "CustomEvent",
  "Event",
  "KeyboardEvent",
  "MouseEvent",
  "Node",
  "MutationObserver",
  "NodeFilter",
]) {
  Object.defineProperty(globalThis, key, {
    value: dom.window[key] ?? dom.window,
    writable: true,
    configurable: true,
  });
}
globalThis.localStorage = dom.window.localStorage;
globalThis.requestAnimationFrame = (fn) => setTimeout(() => fn(0), 0);
globalThis.cancelAnimationFrame = (id) => clearTimeout(id);
globalThis.getComputedStyle = dom.window.getComputedStyle.bind(dom.window);
globalThis.IS_REACT_ACT_ENVIRONMENT = false;

const React = await import("react");
const { createRoot } = await import("react-dom/client");
const {
  resolveOcrUploadLimits,
  isOfficialOrEmptyPaddleUrl,
} = await import("../src/js/config/upload-limits.js");
const {
  mountUploadFeature,
  countEffectiveSelectedPages,
} = await import("../src/js/features/upload/controller.js");
const { createUploadStatePort } = await import("../src/js/features/upload/state.js");
const { useBookDetailTranslate } = await import("../src/pages/home/features/library/detail/use-book-detail-translate.js");
const { BookTranslateLaunchForm } = await import("../src/pages/home/features/library/detail/panels/BookTranslateLaunchForm.jsx");
const { StatusCardEmbedded } = await import("../src/pages/home/features/status/StatusCardEmbedded.jsx");
const { StatusCardMain } = await import("../src/pages/home/features/status/StatusCardMain.jsx");
const { StageRetry } = await import("../src/pages/home/features/status/StageRetry.jsx");
const { BookDetailMoreTab } = await import("../src/pages/home/features/library/detail/tabs/BookDetailMoreTab.jsx");
const { StatusCardIdsContext } = await import("../src/pages/home/features/status/status-card-ids-context.js");
const { EMPTY_STATUS_CARD_SNAPSHOT } = await import("../src/pages/home/features/status/status-card-store.js");
const { HomeServicesProvider } = await import("../src/pages/home/home-services-context.js");
const { createHomeComposition } = await import("../src/pages/home/composition.js");

async function until(predicate, message = "组件状态未在限时内更新") {
  const deadline = Date.now() + 3000;
  while (Date.now() < deadline) {
    const value = predicate();
    if (value) return value;
    await new Promise((resolve) => setTimeout(resolve, 10));
  }
  assert.fail(message);
}

function mountNode(element) {
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  root.render(element);
  return {
    host,
    rerender: (nextElement) => root.render(nextElement),
    unmount: () => {
      root.unmount();
      host.remove();
    },
  };
}

function buildPaddleCaps({ autoChunking = undefined, supportsAutoChunking = true } = {}) {
  const paddle = {
    max_bytes: 100 * 1024 * 1024,
    max_pages: 999,
    supports_auto_chunking: supportsAutoChunking,
  };
  if (autoChunking !== undefined) {
    paddle.auto_chunking = autoChunking;
  }
  return {
    render_engines: { rpr_fit: { available: true } },
    ocr: {
      scan_ocr_installed: false,
      providers: {
        paddle,
        mineru: {
          max_bytes: 200 * 1024 * 1024,
          max_pages: 600,
          supports_auto_chunking: false,
        },
      },
    },
    runtime_assets: { downloads_enabled: false, assets: [] },
  };
}

const FULL_AUTO_CHUNKING = {
  version: 1,
  local_upload_only: true,
  official_endpoint_only: true,
  workflows: ["book", "translate", "ocr"],
  supports_page_ranges: true,
  bypasses_max_bytes: true,
  bypasses_max_pages: true,
  chunk_pages: 20,
  chunk_max_bytes: 50 * 1024 * 1024,
  supports_resume: true,
};

// ===== 1. I-D9 / B-2: useBookDetailTranslate secondary cropping fix =====

test("useBookDetailTranslate submits ONLY ocr.page_ranges without translation.start_page/end_page", async () => {
  const beforeFetch = globalThis.fetch;
  globalThis.fetch = async () => Response.json({ code: 0, data: { items: [] } });
  const calls = [];
  const errors = [];
  let hookApi = null;

  function Harness({ pageCount }) {
    hookApi = useBookDetailTranslate({
      open: true,
      documentId: "doc-1169",
      pageCount,
      actions: {
        translateDocument: async (documentId, payload) => {
          calls.push({ documentId, payload });
        },
      },
      withBusy: async (_key, fn) => { await fn(); },
      setError: (msg) => errors.push(msg),
    });
    return null;
  }

  const mounted = mountNode(React.createElement(Harness, { pageCount: 1169 }));
  try {
    await until(() => hookApi && hookApi.endPage === "1169", "endPage 初始化为总页数");

    // 1) Range enabled (501-1000), no glossary -> ONLY payload.ocr.page_ranges, NO payload.translation
    hookApi.setRangeOn(true);
    hookApi.setStartPage("501");
    hookApi.setEndPage("1000");
    await until(() => hookApi.rangeOn === true && hookApi.startPage === "501" && hookApi.endPage === "1000");
    await hookApi.handleTranslate();

    assert.equal(errors.length, 0);
    assert.equal(calls.length, 1);
    assert.deepEqual(calls[0], {
      documentId: "doc-1169",
      payload: { ocr: { page_ranges: "501-1000" } },
    });
    assert.equal(calls[0].payload.translation, undefined, "不得叠加 translation.start_page/end_page");

    // 2) Range enabled (1000-1169) + glossary selected -> glossary_id kept, still no start_page/end_page
    hookApi.setStartPage("1000");
    hookApi.setEndPage("1169");
    hookApi.setGlossaryId("gloss-aero");
    await until(() => hookApi.startPage === "1000" && hookApi.endPage === "1169" && hookApi.glossaryId === "gloss-aero");
    await hookApi.handleTranslate();

    assert.equal(calls.length, 2);
    assert.deepEqual(calls[1], {
      documentId: "doc-1169",
      payload: {
        ocr: { page_ranges: "1000-1169" },
        translation: { glossary_id: "gloss-aero" },
      },
    });
    assert.equal("start_page" in calls[1].payload.translation, false);
    assert.equal("end_page" in calls[1].payload.translation, false);

    // 3) Range enabled + glossary __off__ -> glossary_id normalized to ""
    hookApi.setGlossaryId("__off__");
    await until(() => hookApi.glossaryId === "__off__");
    await hookApi.handleTranslate();
    assert.deepEqual(calls[2].payload, {
      ocr: { page_ranges: "1000-1169" },
      translation: { glossary_id: "" },
    });

    // 4) Range disabled -> empty payload (full-book translation)
    hookApi.setRangeOn(false);
    hookApi.setGlossaryId("");
    await until(() => hookApi.rangeOn === false && hookApi.glossaryId === "");
    await hookApi.handleTranslate();
    assert.deepEqual(calls[3].payload, {});

    // 5) Out-of-bounds range rejected locally
    hookApi.setRangeOn(true);
    hookApi.setStartPage("1");
    hookApi.setEndPage("1200");
    await until(() => hookApi.rangeOn === true && hookApi.endPage === "1200");
    await hookApi.handleTranslate();
    assert.equal(calls.length, 4, "越界页码不发起请求");
    assert.match(errors.at(-1), /1–1169/);
  } finally {
    mounted.unmount();
    globalThis.fetch = beforeFetch;
  }
});

// ===== 2. I-D8: resolveOcrUploadLimits 4-quadrant compatibility matrix =====

test("isOfficialOrEmptyPaddleUrl normalizes empty, official, case and trailing slashes", () => {
  assert.equal(isOfficialOrEmptyPaddleUrl(""), true);
  assert.equal(isOfficialOrEmptyPaddleUrl("   "), true);
  assert.equal(isOfficialOrEmptyPaddleUrl(undefined), true);
  assert.equal(isOfficialOrEmptyPaddleUrl("https://paddleocr.aistudio-app.com"), true);
  assert.equal(isOfficialOrEmptyPaddleUrl("  HTTPS://PADDLEOCR.AISTUDIO-APP.COM/// "), true);
  assert.equal(isOfficialOrEmptyPaddleUrl("https://custom-paddle.example.com"), false);
  assert.equal(isOfficialOrEmptyPaddleUrl("https://paddleocr.aistudio-app.com/custom-proxy"), false);
});

test("resolveOcrUploadLimits satisfies 4-quadrant compatibility matrix", () => {
  // Quadrant 1: Old backend without auto_chunking (even with supports_auto_chunking: true)
  const oldBackendCaps = buildPaddleCaps({ supportsAutoChunking: true });
  const oldRes = resolveOcrUploadLimits("paddle", oldBackendCaps, { workflow: "book", paddleApiUrl: "" });
  assert.equal(oldRes.capabilitiesReachable, true);
  assert.equal(oldRes.providerMaxBytes, 100 * 1024 * 1024);
  assert.equal(oldRes.providerMaxPages, 999);
  assert.equal(oldRes.bypassesMaxBytes, true);
  assert.equal(oldRes.bypassesMaxPages, false, "旧后端缺失 auto_chunking 时绝不放行超 999 页");
  assert.equal(oldRes.maxBytes, 0);
  assert.equal(oldRes.maxPages, 999);
  assert.equal(oldRes.chunkPages, 20);
  assert.equal(oldRes.chunkMaxBytes, 50 * 1024 * 1024);
  assert.equal(oldRes.supportsResume, false);
  assert.equal(oldRes.byteLabel, "大文件自动分片");
  assert.equal(oldRes.pageLabel, "最多 999 页");

  // Quadrant 2: New backend with auto_chunking.bypasses_max_pages = false (flag off)
  const flagOffCaps = buildPaddleCaps({
    autoChunking: { ...FULL_AUTO_CHUNKING, bypasses_max_pages: false },
  });
  const flagOffRes = resolveOcrUploadLimits("paddle", flagOffCaps, { workflow: "book" });
  assert.equal(flagOffRes.bypassesMaxBytes, true);
  assert.equal(flagOffRes.bypassesMaxPages, false);
  assert.equal(flagOffRes.maxBytes, 0);
  assert.equal(flagOffRes.maxPages, 999);
  assert.equal(flagOffRes.supportsResume, false, "bypassesMaxPages 为 false 时不得宣称支持分片断点续传");
  assert.equal(flagOffRes.pageLabel, "最多 999 页");

  // Quadrant 3: New backend with auto_chunking.bypasses_max_pages = true (flag on)
  const newCaps = buildPaddleCaps({ autoChunking: FULL_AUTO_CHUNKING });
  for (const workflow of ["book", "translate", "ocr", "Book"]) {
    const res = resolveOcrUploadLimits("paddle", newCaps, {
      workflow,
      paddleApiUrl: "https://PADDLEOCR.AISTUDIO-APP.COM/",
    });
    assert.equal(res.capabilitiesReachable, true);
    assert.equal(res.bypassesMaxBytes, true);
    assert.equal(res.bypassesMaxPages, true, `workflow=${workflow} 放行超长分片`);
    assert.equal(res.maxBytes, 0);
    assert.equal(res.maxPages, 0);
    assert.equal(res.providerMaxPages, 999);
    assert.equal(res.chunkPages, 20);
    assert.equal(res.chunkMaxBytes, 50 * 1024 * 1024);
    assert.equal(res.supportsResume, true);
    assert.equal(res.byteLabel, "大文件自动分片");
    assert.equal(res.pageLabel, "超长文档自动分片");
  }

  // Unsupported workflow (e.g. render)
  const renderWf = resolveOcrUploadLimits("paddle", newCaps, { workflow: "render" });
  assert.equal(renderWf.bypassesMaxBytes, false);
  assert.equal(renderWf.bypassesMaxPages, false);
  assert.equal(renderWf.supportsResume, false);
  assert.equal(renderWf.maxPages, 999);
  assert.equal(renderWf.maxBytes, 100 * 1024 * 1024);

  // Custom Paddle endpoint disables auto chunking & supportsResume
  const customUrlRes = resolveOcrUploadLimits("paddle", newCaps, {
    workflow: "book",
    paddleApiUrl: "https://custom.paddle.internal/api",
  });
  assert.equal(customUrlRes.bypassesMaxBytes, false);
  assert.equal(customUrlRes.bypassesMaxPages, false);
  assert.equal(customUrlRes.supportsResume, false);
  assert.equal(customUrlRes.maxBytes, 100 * 1024 * 1024);
  assert.equal(customUrlRes.maxPages, 999);
  assert.equal(customUrlRes.byteLabel, "最大 100MB");
  assert.equal(customUrlRes.pageLabel, "最多 999 页");

  // Remote URL disables local auto chunking & supportsResume
  const remoteRes = resolveOcrUploadLimits("paddle", newCaps, {
    workflow: "book",
    isRemoteUrl: true,
  });
  assert.equal(remoteRes.bypassesMaxBytes, false);
  assert.equal(remoteRes.bypassesMaxPages, false);
  assert.equal(remoteRes.supportsResume, false);
  assert.equal(remoteRes.maxBytes, 100 * 1024 * 1024);
  assert.equal(remoteRes.maxPages, 999);

  // official_cli transport disables bypassesMaxBytes, bypassesMaxPages, and supportsResume
  for (const transport of ["official_cli", " OFFICIAL_CLI "]) {
    const cliRes = resolveOcrUploadLimits("paddle", newCaps, {
      workflow: "book",
      transport,
    });
    assert.equal(cliRes.bypassesMaxBytes, false, `transport=${transport} 禁用大文件自动分片`);
    assert.equal(cliRes.bypassesMaxPages, false, `transport=${transport} 禁用超长页数自动分片`);
    assert.equal(cliRes.supportsResume, false, `transport=${transport} 不得报告 supportsResume`);
    assert.equal(cliRes.maxBytes, 100 * 1024 * 1024);
    assert.equal(cliRes.maxPages, 999);
    assert.equal(cliRes.byteLabel, "最大 100MB");
    assert.equal(cliRes.pageLabel, "最多 999 页");

    // Also gates legacy capabilities without auto_chunking
    const legacyCliRes = resolveOcrUploadLimits("paddle", oldBackendCaps, {
      workflow: "book",
      transport,
    });
    assert.equal(legacyCliRes.bypassesMaxBytes, false);
    assert.equal(legacyCliRes.bypassesMaxPages, false);
    assert.equal(legacyCliRes.supportsResume, false);
  }

  // auto_chunking.supports_page_ranges: false with hasPageRanges: true disables auto-chunking bypass
  const noPageRangesCaps = buildPaddleCaps({
    autoChunking: { ...FULL_AUTO_CHUNKING, supports_page_ranges: false },
  });
  const rangedDisabled = resolveOcrUploadLimits("paddle", noPageRangesCaps, {
    workflow: "book",
    hasPageRanges: true,
  });
  assert.equal(rangedDisabled.bypassesMaxBytes, false);
  assert.equal(rangedDisabled.bypassesMaxPages, false);
  assert.equal(rangedDisabled.supportsResume, false);
  assert.equal(rangedDisabled.maxBytes, 100 * 1024 * 1024);
  assert.equal(rangedDisabled.maxPages, 999);

  // Same backend still allows full-book chunking when hasPageRanges is false
  const fullBookAllowed = resolveOcrUploadLimits("paddle", noPageRangesCaps, {
    workflow: "book",
    hasPageRanges: false,
  });
  assert.equal(fullBookAllowed.bypassesMaxBytes, true);
  assert.equal(fullBookAllowed.bypassesMaxPages, true);
  assert.equal(fullBookAllowed.supportsResume, true);

  // Backend with supports_page_ranges: true allows hasPageRanges: true
  const rangedAllowed = resolveOcrUploadLimits("paddle", newCaps, {
    workflow: "book",
    hasPageRanges: true,
  });
  assert.equal(rangedAllowed.bypassesMaxBytes, true);
  assert.equal(rangedAllowed.bypassesMaxPages, true);
  assert.equal(rangedAllowed.supportsResume, true);

  // MinerU stays at 200MB / 600 pages
  const mineruRes = resolveOcrUploadLimits("mineru", newCaps, { workflow: "book" });
  assert.equal(mineruRes.bypassesMaxBytes, false);
  assert.equal(mineruRes.bypassesMaxPages, false);
  assert.equal(mineruRes.supportsResume, false);
  assert.equal(mineruRes.maxBytes, 200 * 1024 * 1024);
  assert.equal(mineruRes.maxPages, 600);
  assert.equal(mineruRes.byteLabel, "最大 200MB");
  assert.equal(mineruRes.pageLabel, "最多 600 页");

  // Quadrant 4: Capabilities unreachable (null / undefined)
  const offlineRes = resolveOcrUploadLimits("paddle", null);
  assert.equal(offlineRes.capabilitiesReachable, false);
  assert.equal(offlineRes.bypassesMaxBytes, true);
  assert.equal(offlineRes.bypassesMaxPages, false);
  assert.equal(offlineRes.supportsResume, false);
  assert.equal(offlineRes.maxPages, 999);
});

// ===== 3. Upload controller: >999 pages, subset ranges, unreachable caps, constrainPageRanges =====

test("countEffectiveSelectedPages handles single, ranges, comma lists, overlaps and all", () => {
  assert.equal(countEffectiveSelectedPages("", 1169), 1169);
  assert.equal(countEffectiveSelectedPages("all", 1169), 1169);
  assert.equal(countEffectiveSelectedPages("ALL", 1169), 1169);
  assert.equal(countEffectiveSelectedPages("1-500", 1169), 500);
  assert.equal(countEffectiveSelectedPages("501-1000", 1169), 500);
  assert.equal(countEffectiveSelectedPages("1000-1169", 1169), 170);
  assert.equal(countEffectiveSelectedPages("1,3-5,4-7,1000-1169", 1169), 176);
  assert.equal(countEffectiveSelectedPages("42", 1169), 1);
});

test("upload controller allows 1169-page PDF across all 3 checks when bypassesMaxPages is true", async () => {
  const uploadStatePort = createUploadStatePort();
  const file = { name: "fundamentals-of-aerodynamics.pdf", size: 150 * 1024 * 1024 };
  let pageRangeInputs = { start: "", end: "" };
  const errors = [];
  const uploads = [];
  const newCaps = buildPaddleCaps({ autoChunking: FULL_AUTO_CHUNKING });

  const feature = mountUploadFeature({
    uploadStatePort,
    frontMaxBytes: 50 * 1024 * 1024,
    frontMaxPageCount: 999,
    getUploadLimits: async () => resolveOcrUploadLimits("paddle", newCaps, { workflow: "book" }),
    countPdfPages: async () => 1169,
    defaultFileLabel: "选择 PDF",
    collectUploadFormData: (input) => input,
    submitUploadRequest: async (_url, input) => {
      uploads.push(input.name);
      return {
        upload_id: "upload-1169",
        filename: input.name,
        page_count: 1169,
        bytes: input.size,
      };
    },
    resetUploadedFile() {},
    resetUploadProgress() {},
    clearFileInputValue() {},
    setText: (_id, text) => errors.push(text),
    applyWorkflowMode() {},
    refreshSubmitControls() {},
    workflowNeedsUpload: () => true,
    viewPort: {
      selectedFile: () => file,
      clearPageRanges: () => { pageRangeInputs = { start: "", end: "" }; },
      setFileLabel() {},
      showUploadStatus() {},
      markUploadReady() {},
      readPageRanges: () => pageRangeInputs,
      writePageRanges: (next) => { pageRangeInputs = { start: next.start || "", end: next.end || "" }; },
      setInlinePageRangeVisible() {},
      openPageRangeDialog() {},
      closePageRangeDialog() {},
    },
  });

  await feature.handleFileSelected();

  assert.deepEqual(uploads, ["fundamentals-of-aerodynamics.pdf"]);
  assert.equal(uploadStatePort.getSnapshot().uploadedPageCount, 1169);
  assert.deepEqual(pageRangeInputs, { start: "1", end: "1169" });
  assert.equal(await feature.validateUploadLimits(), true, "整本 1169 页在自动分片下通过提交校验");
  assert.equal(feature.validatePageRanges(), true, "1-1169 通过页码区间校验");

  // constrainPageRanges allows up to 1169 (not clamped to 999)
  pageRangeInputs = { start: "1000", end: "1169" };
  assert.deepEqual(feature.constrainPageRanges({ source: "end" }), {
    start: "1000",
    end: "1169",
    maxPage: 1169,
  });
  pageRangeInputs = { start: "1000", end: "1500" };
  assert.deepEqual(feature.constrainPageRanges({ source: "end" }), {
    start: "1000",
    end: "1169",
    maxPage: 1169,
  });
  assert.ok(!errors.some((item) => String(item).includes("限制")));
});

test("upload controller allows subset 1-500 on 1169-page PDF even when maxPages is 600", async () => {
  const uploadStatePort = createUploadStatePort();
  const file = { name: "large-textbook.pdf", size: 250 * 1024 * 1024 };
  let pageRangeInputs = { start: "", end: "" };
  const errors = [];
  const statuses = [];
  const mineruLimits = {
    ...resolveOcrUploadLimits("mineru", buildPaddleCaps({ autoChunking: FULL_AUTO_CHUNKING })),
    allowLibraryIngestOverLimit: true,
  };

  const feature = mountUploadFeature({
    uploadStatePort,
    frontMaxBytes: 50 * 1024 * 1024,
    frontMaxPageCount: 999,
    getUploadLimits: async () => mineruLimits,
    countPdfPages: async () => 1169,
    defaultFileLabel: "选择 PDF",
    collectUploadFormData: (input) => input,
    submitUploadRequest: async () => ({
      upload_id: "upload-mineru-1169",
      filename: file.name,
      page_count: 1169,
      bytes: file.size,
    }),
    resetUploadedFile() {},
    resetUploadProgress() {},
    clearFileInputValue() {},
    setText: (_id, text) => errors.push(text),
    applyWorkflowMode() {},
    refreshSubmitControls() {},
    workflowNeedsUpload: () => true,
    viewPort: {
      selectedFile: () => file,
      clearPageRanges: () => { pageRangeInputs = { start: "", end: "" }; },
      setFileLabel() {},
      showUploadStatus: (msg) => statuses.push(msg),
      markUploadReady() {},
      readPageRanges: () => pageRangeInputs,
      writePageRanges: (next) => { pageRangeInputs = { start: next.start || "", end: next.end || "" }; },
      setInlinePageRangeVisible() {},
      openPageRangeDialog() {},
      closePageRangeDialog() {},
    },
  });

  // Upload succeeds for library ingest even with MinerU selected
  await feature.handleFileSelected();
  assert.equal(uploadStatePort.getSnapshot().uploadId, "upload-mineru-1169");
  assert.equal(uploadStatePort.getSnapshot().uploadedPageCount, 1169);
  assert.match(statuses.at(-1), /600 页/);

  // Full 1-1169 is rejected at submit time
  assert.equal(await feature.validateUploadLimits(), false);

  // Narrowing page ranges to 1-500 passes submit check (500 <= 600, subset defers full-file byte cap)
  pageRangeInputs = { start: "1", end: "500" };
  assert.equal(await feature.validateUploadLimits(), true, "子集 1-500 满足 600 页限制");

  // Narrowing page ranges to 1-650 still fails (650 > 600)
  pageRangeInputs = { start: "1", end: "650" };
  assert.equal(await feature.validateUploadLimits(), false);
  assert.match(errors.at(-1), /600 页/);
});

test("upload controller does not hard-block when capabilities endpoint is unreachable", async () => {
  const uploadStatePort = createUploadStatePort();
  const file = { name: "offline-1169.pdf", size: 120 * 1024 * 1024 };
  let pageRangeInputs = { start: "", end: "" };
  let uploaded = false;

  const feature = mountUploadFeature({
    uploadStatePort,
    frontMaxBytes: 50 * 1024 * 1024,
    frontMaxPageCount: 999,
    getUploadLimits: async () => resolveOcrUploadLimits("paddle", null),
    countPdfPages: async () => 1169,
    defaultFileLabel: "选择 PDF",
    collectUploadFormData: (input) => input,
    submitUploadRequest: async () => {
      uploaded = true;
      return { upload_id: "u-offline", filename: file.name, page_count: 1169, bytes: file.size };
    },
    resetUploadedFile() {},
    resetUploadProgress() {},
    clearFileInputValue() {},
    setText() {},
    applyWorkflowMode() {},
    refreshSubmitControls() {},
    workflowNeedsUpload: () => true,
    viewPort: {
      selectedFile: () => file,
      clearPageRanges: () => { pageRangeInputs = { start: "", end: "" }; },
      setFileLabel() {},
      showUploadStatus() {},
      markUploadReady() {},
      readPageRanges: () => pageRangeInputs,
      writePageRanges: (next) => { pageRangeInputs = { start: next.start || "", end: next.end || "" }; },
      setInlinePageRangeVisible() {},
      openPageRangeDialog() {},
      closePageRangeDialog() {},
    },
  });

  await feature.handleFileSelected();
  assert.equal(uploaded, true, "能力接口不可达时不前端硬拦截上传");
  assert.equal(await feature.validateUploadLimits(), true, "能力接口不可达时交给服务端权威校验");
});

// ===== 4. BookTranslateLaunchForm large-document chunking notice =====

test("BookTranslateLaunchForm renders large-document chunking notice and hides it when rangeOn is checked", async () => {
  const newCaps = buildPaddleCaps({ autoChunking: FULL_AUTO_CHUNKING });
  const chunkingLimits = resolveOcrUploadLimits("paddle", newCaps, { workflow: "book" });
  const baseProps = {
    canTranslate: true,
    rangeOn: false,
    startPage: "1",
    endPage: "1169",
    pageCount: 1169,
    ocrLimits: chunkingLimits,
    onRangeOnChange() {},
    onStartPageChange() {},
    onEndPageChange() {},
    onTranslate() {},
  };

  const mounted = mountNode(React.createElement(BookTranslateLaunchForm, baseProps));
  try {
    const banner = await until(
      () => mounted.host.querySelector('#book-detail-chunk-notice[role="status"]'),
      "应渲染超长文档分片提示条",
    );
    assert.equal(
      banner.textContent.trim(),
      "本文档共 1169 页，将自动按约 20 页/片分片识别（预计约 59 片）。整本翻译耗时较长并消耗对应页数的 OCR 与翻译额度；若仅需部分章节，可勾选「指定页码范围」。",
    );

    // Checking rangeOn hides the full-book chunking notice
    mounted.rerender(React.createElement(BookTranslateLaunchForm, { ...baseProps, rangeOn: true }));
    await until(() => mounted.host.querySelector("#book-detail-chunk-notice") === null, "勾选指定页码范围后隐藏整本分片提示");

    // When bypassesMaxPages is false, notice is hidden
    mounted.rerender(React.createElement(BookTranslateLaunchForm, {
      ...baseProps,
      rangeOn: false,
      ocrLimits: { ...chunkingLimits, bypassesMaxPages: false },
    }));
    await until(() => mounted.host.querySelector("#book-detail-chunk-notice") === null);

    // When pageCount <= providerMaxPages (999), notice is hidden
    mounted.rerender(React.createElement(BookTranslateLaunchForm, {
      ...baseProps,
      rangeOn: false,
      pageCount: 999,
      ocrLimits: chunkingLimits,
    }));
    await until(() => mounted.host.querySelector("#book-detail-chunk-notice") === null);
  } finally {
    mounted.unmount();
  }
});

// ===== 5. Normal OCR retry vs forced/current-settings rerun copy distinction =====

test("OCR retry buttons use honest conditional wording, clarify no_cache failed jobs, and keep forced rerun clear", async () => {
  const EXPECTED_NORMAL_TITLE = "继续或重试 OCR 识别（如存在已完成的分片缓存将自动复用）";
  const EXPECTED_NO_CACHE_TITLE = "重新执行 OCR 识别（上次为忽略缓存重跑，本次重试将正常启用分片缓存）";

  const services = createHomeComposition({
    fetchGlossaries: async () => ({ items: [] }),
    loadPersistedDeveloperConfig: () => ({}),
    loadPersistedBrowserConfig: () => ({ modelApiKey: "k" }),
  });
  services.statusCard.store.actions.setSnapshot({
    ...EMPTY_STATUS_CARD_SNAPSHOT,
    jobId: "job-ocr-retry",
    status: "failed",
    stageKey: "ocr",
    job: {
      job_id: "job-ocr-retry",
      status: "failed",
      stage: "ocr",
      request_payload: { ocr: { provider: "paddle", no_cache: false } },
    },
    stageRetryActions: {
      ocr: { stage: "ocr", label: "重新 OCR", canRetry: true, disabledReason: "" },
    },
  });

  const mounted = mountNode(
    React.createElement(
      HomeServicesProvider,
      { value: services },
      React.createElement(StatusCardEmbedded, { visible: true }),
    ),
  );
  try {
    const normalBtn = await until(
      () => mounted.host.querySelector('#book-detail-status-stage-retry[data-retry-stage="ocr"]'),
      "普通重新 OCR 按钮渲染",
    );
    const forceCurrentBtn = mounted.host.querySelector('[data-force-full-reprocess="true"]');
    assert.ok(forceCurrentBtn, "按当前设置重跑按钮渲染");
    assert.equal(normalBtn.title, EXPECTED_NORMAL_TITLE);
    assert.match(forceCurrentBtn.title, /忽略已有分片与 OCR\/翻译缓存，从头彻底重跑/);
    assert.match(forceCurrentBtn.nextElementSibling.title, /忽略已有分片与 OCR\/翻译缓存，从头彻底重跑/);

    // When the failed job ran with ocr.no_cache === true, tooltip clarifies no prior chunks were cached
    services.statusCard.store.actions.setSnapshot({
      ...EMPTY_STATUS_CARD_SNAPSHOT,
      jobId: "job-ocr-retry",
      status: "failed",
      stageKey: "ocr",
      job: {
        job_id: "job-ocr-retry",
        status: "failed",
        stage: "ocr",
        request_payload: { ocr: { provider: "paddle", no_cache: true } },
      },
      stageRetryActions: {
        ocr: { stage: "ocr", label: "重新 OCR", canRetry: true, disabledReason: "" },
      },
    });
    await until(
      () => mounted.host.querySelector('#book-detail-status-stage-retry[data-retry-stage="ocr"]')?.title === EXPECTED_NO_CACHE_TITLE,
      "no_cache 失败任务切换为诚实重跑提示",
    );
  } finally {
    mounted.unmount();
    services.dispose();
  }

  // Also check StageRetry & StatusCardMain for both default conditional wording and no_cache: true
  const stageServices = createHomeComposition({ fetchGlossaries: async () => ({ items: [] }) });
  const stageMounted = mountNode(
    React.createElement(
      HomeServicesProvider,
      { value: stageServices },
      React.createElement(
        StatusCardIdsContext.Provider,
        { value: { stageRetry: "main-stage-retry" } },
        React.createElement(StageRetry, {
          selectedStageKey: "ocr",
          action: { stage: "ocr", label: "重新 OCR", canRetry: true, disabledReason: "" },
        }),
      ),
    ),
  );
  try {
    const btn = await until(
      () => stageMounted.host.querySelector('#main-stage-retry [data-retry-stage="ocr"]'),
      "主卡普通重新 OCR 按钮渲染",
    );
    assert.equal(btn.title, EXPECTED_NORMAL_TITLE);

    stageMounted.rerender(
      React.createElement(
        HomeServicesProvider,
        { value: stageServices },
        React.createElement(
          StatusCardIdsContext.Provider,
          { value: { stageRetry: "main-stage-retry" } },
          React.createElement(StageRetry, {
            selectedStageKey: "ocr",
            action: { stage: "ocr", label: "重新 OCR", canRetry: true, disabledReason: "" },
            job: { request_payload: { ocr: { provider: "paddle", no_cache: true } } },
          }),
        ),
      ),
    );
    await until(
      () => stageMounted.host.querySelector('#main-stage-retry [data-retry-stage="ocr"]')?.title === EXPECTED_NO_CACHE_TITLE,
      "主卡 StageRetry 对 no_cache 任务显示诚实重跑提示",
    );
  } finally {
    stageMounted.unmount();
    stageServices.dispose();
  }

  // Check StatusCardMain passes snapshot.job to StageRetry
  const mainServices = createHomeComposition({ fetchGlossaries: async () => ({ items: [] }) });
  mainServices.statusCard.store.actions.setSnapshot({
    ...EMPTY_STATUS_CARD_SNAPSHOT,
    jobId: "job-main-nocache",
    status: "failed",
    stageKey: "ocr",
    job: {
      job_id: "job-main-nocache",
      status: "failed",
      stage: "ocr",
      request_payload: { ocr: { provider: "paddle", no_cache: true } },
    },
    stageRetryActions: {
      ocr: { stage: "ocr", label: "重新 OCR", canRetry: true, disabledReason: "" },
    },
  });
  const mainMounted = mountNode(
    React.createElement(
      HomeServicesProvider,
      { value: mainServices },
      React.createElement(StatusCardMain, { visible: true }),
    ),
  );
  try {
    const mainRetryBtn = await until(
      () => mainMounted.host.querySelector('#status-stage-retry [data-retry-stage="ocr"]'),
      "StatusCardMain 普通重新 OCR 按钮渲染",
    );
    assert.equal(mainRetryBtn.title, EXPECTED_NO_CACHE_TITLE);
    const mainForceBtn = mainMounted.host.querySelector('[data-force-full-reprocess="true"]');
    assert.match(mainForceBtn.title, /忽略已有分片与 OCR\/翻译缓存，从头彻底重跑/);
  } finally {
    mainMounted.unmount();
    mainServices.dispose();
  }

  // Check BookDetailMoreTab forced retranslate copy
  const moreMounted = mountNode(
    React.createElement(BookDetailMoreTab, {
      jobId: "job-more-tab",
      isActive: false,
      readingStatus: "unread",
      busy: "",
      onReadingStatusChange() {},
      confirmingDelete: false,
      onDelete() {},
    }),
  );
  try {
    const section = await until(
      () => moreMounted.host.querySelector('section[aria-label="彻底重新翻译"]'),
      "BookDetailMoreTab 彻底重新翻译区块渲染",
    );
    assert.match(section.textContent, /忽略已有分片与 OCR\/翻译缓存，从头彻底重跑/);
  } finally {
    moreMounted.unmount();
  }
});

// ===== 6. useOcrUploadLimits & createWorkflowAndUpload context wiring =====

test("useOcrUploadLimits threads paddleApiUrl, transport, hasPageRanges and workflow context", async () => {
  const beforeFetch = globalThis.fetch;
  let currentCaps = buildPaddleCaps({ autoChunking: FULL_AUTO_CHUNKING });
  globalThis.fetch = async (url) => {
    if (String(url).endsWith("/capabilities")) {
      return Response.json({
        code: 0,
        data: currentCaps,
      });
    }
    return Response.json({ code: 0, data: {} });
  };
  const { useOcrUploadLimits } = await import("../src/pages/home/features/upload/use-ocr-upload-limits.js");
  const services = createHomeComposition({
    fetchGlossaries: async () => ({ items: [] }),
    loadPersistedDeveloperConfig: () => ({}),
    loadPersistedBrowserConfig: () => ({
      ocrProvider: "paddle",
      ocrOptions: { paddle: { paddleApiUrl: "" } },
    }),
  });
  let latest = null;
  function Probe({ workflow, hasPageRanges = false }) {
    latest = useOcrUploadLimits({ workflow, hasPageRanges });
    return null;
  }
  const mounted = mountNode(
    React.createElement(
      HomeServicesProvider,
      { value: services },
      React.createElement(Probe, { workflow: "book", hasPageRanges: false }),
    ),
  );
  try {
    await until(() => latest && latest.capabilitiesReachable === true && latest.bypassesMaxPages === true);
    assert.equal(latest.pageLabel, "超长文档自动分片");
    assert.equal(latest.supportsResume, true);

    // Switching paddleApiUrl to custom endpoint disables bypassesMaxPages and supportsResume reactively
    services.ports.credentialsStatePort.patchCredentials({
      ocrOptions: { paddle: { paddleApiUrl: "https://custom-paddle.example.com" } },
    });
    await until(() => latest && latest.bypassesMaxPages === false);
    assert.equal(latest.maxPages, 999);
    assert.equal(latest.supportsResume, false);
    assert.equal(latest.pageLabel, "最多 999 页");

    // Restoring official endpoint and setting transport: "official_cli" disables chunking & resume
    services.ports.credentialsStatePort.patchCredentials({
      ocrOptions: { paddle: { paddleApiUrl: "", transport: "official_cli" } },
    });
    await until(() => latest && latest.bypassesMaxBytes === false && latest.bypassesMaxPages === false);
    assert.equal(latest.supportsResume, false);
    assert.equal(latest.maxBytes, 100 * 1024 * 1024);
    assert.equal(latest.maxPages, 999);

    // Clearing transport restores chunking
    services.ports.credentialsStatePort.patchCredentials({
      ocrOptions: { paddle: { paddleApiUrl: "", transport: "" } },
    });
    await until(() => latest && latest.bypassesMaxPages === true && latest.supportsResume === true);
  } finally {
    mounted.unmount();
    services.dispose();
  }

  // Verify supports_page_ranges: false + hasPageRanges: true disables chunking in useOcrUploadLimits
  currentCaps = buildPaddleCaps({
    autoChunking: { ...FULL_AUTO_CHUNKING, supports_page_ranges: false },
  });
  const rangeServices = createHomeComposition({
    fetchGlossaries: async () => ({ items: [] }),
    loadPersistedDeveloperConfig: () => ({}),
    loadPersistedBrowserConfig: () => ({
      ocrProvider: "paddle",
      ocrOptions: { paddle: { paddleApiUrl: "" } },
    }),
  });
  latest = null;
  const rangeMounted = mountNode(
    React.createElement(
      HomeServicesProvider,
      { value: rangeServices },
      React.createElement(Probe, { workflow: "book", hasPageRanges: true }),
    ),
  );
  try {
    await until(() => latest && latest.capabilitiesReachable === true);
    assert.equal(latest.bypassesMaxBytes, false);
    assert.equal(latest.bypassesMaxPages, false);
    assert.equal(latest.supportsResume, false);

    rangeMounted.rerender(
      React.createElement(
        HomeServicesProvider,
        { value: rangeServices },
        React.createElement(Probe, { workflow: "book", hasPageRanges: false }),
      ),
    );
    await until(() => latest && latest.bypassesMaxPages === true);
    assert.equal(latest.bypassesMaxBytes, true);
    assert.equal(latest.supportsResume, true);
  } finally {
    rangeMounted.unmount();
    rangeServices.dispose();
    globalThis.fetch = beforeFetch;
  }
});

test("createWorkflowAndUpload forwards paddle transport and hasPageRanges into getUploadLimits", async () => {
  const beforeFetch = globalThis.fetch;
  let currentCaps = buildPaddleCaps({ autoChunking: FULL_AUTO_CHUNKING });
  globalThis.fetch = async (url) => {
    if (String(url).endsWith("/capabilities")) {
      return Response.json({ code: 0, data: currentCaps });
    }
    return Response.json({ code: 0, data: {} });
  };

  const services = createHomeComposition({
    fetchGlossaries: async () => ({ items: [] }),
    loadPersistedDeveloperConfig: () => ({}),
    loadPersistedBrowserConfig: () => ({
      ocrProvider: "paddle",
      ocrOptions: { paddle: { paddleApiUrl: "", transport: "official_cli" } },
    }),
  });
  try {
    services.ports.uploadStatePort.setUpload({
      uploadId: "upload-cli-1169",
      uploadedFileName: "big.pdf",
      uploadedPageCount: 1169,
      uploadedBytes: 150 * 1024 * 1024,
    });
    // official_cli disables auto-chunking -> 1169 pages / 150MB rejected at submit validation
    assert.equal(await services.features.uploadFeature.validateUploadLimits(), false);

    // Removing transport allows 1169 pages / 150MB under FULL_AUTO_CHUNKING
    services.ports.credentialsStatePort.patchCredentials({
      ocrOptions: { paddle: { paddleApiUrl: "", transport: "" } },
    });
    assert.equal(await services.features.uploadFeature.validateUploadLimits(), true);

    // When backend sets supports_page_ranges: false and page ranges are applied (1-1100), bypass is disabled -> rejected (>999)
    currentCaps = buildPaddleCaps({
      autoChunking: { ...FULL_AUTO_CHUNKING, supports_page_ranges: false },
    });
    services.uploadViewActions.patch({ pageRangeStart: "1", pageRangeEnd: "1100" });
    services.ports.uploadStatePort.setAppliedPageRange("1-1100");
    assert.equal(await services.features.uploadFeature.validateUploadLimits(), false);

    // Clearing page ranges restores full-book auto-chunking bypass -> allowed
    services.uploadViewActions.patch({ pageRangeStart: "", pageRangeEnd: "" });
    services.ports.uploadStatePort.clearAppliedPageRange();
    assert.equal(await services.features.uploadFeature.validateUploadLimits(), true);
  } finally {
    services.dispose();
    globalThis.fetch = beforeFetch;
  }
});
