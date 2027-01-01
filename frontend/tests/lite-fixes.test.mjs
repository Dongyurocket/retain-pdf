import test from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { JSDOM } from "jsdom";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const frontendRoot = path.resolve(__dirname, "..");
const generatedVersionPath = path.join(frontendRoot, "src/js/generated/app-version.ts");

const dom = new JSDOM("<!doctype html><html><body></body></html>", {
  url: "http://127.0.0.1/index.html",
});
for (const key of [
  "window",
  "document",
  "HTMLElement",
  "HTMLInputElement",
  "HTMLSelectElement",
  "HTMLTextAreaElement",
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
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

const React = await import("react");
const { act } = React;
const { createRoot } = await import("react-dom/client");

const {
  fetchLatestGithubRelease,
  isNewerVersion,
  normalizeReleaseInfo,
  selectLatestLiteRelease,
} = await import("../src/js/features/app-update/github-release.js");
const { extractMarkdownMath } = await import("../src/js/reader/markdown-math.js");
const { mergeGlossaryEntries } = await import("../src/js/features/glossaries/import.js");
const { buildDeveloperConfigWithDefaults, normalizeHttpUrl } = await import(
  "../src/js/features/workflow/rules.js"
);
const { fetchJobList } = await import("../src/js/api/jobs-query.js");
const { fetchLibraryBookList } = await import("../src/js/api/library-books.js");
const { collectDocumentLibraryPage } = await import(
  "../src/js/features/documents-library/document-library-source.js"
);
const { mountUploadFeature } = await import("../src/js/features/upload/controller.js");
const { createUploadViewFeature } = await import(
  "../src/pages/home/features/upload/upload-view-store.js"
);
const { createUploadStatePort } = await import("../src/js/features/upload/state.js");
const { createHomeComposition } = await import("../src/pages/home/composition.js");
const { HomeServicesProvider } = await import("../src/pages/home/home-services-context.js");
const { PageRangeDialog } = await import("../src/pages/home/features/upload/PageRangeDialog.jsx");
const { RenderOptionsPanel } = await import("../src/pages/home/features/settings/RenderOptionsPanel.jsx");
const { deriveRprCapabilityStatus } = await import("../src/pages/home/features/settings/use-capabilities.js");
const { LibraryFilterMenu } = await import("../src/pages/home/features/library/page/LibraryFilterMenu.jsx");
const { RecentJobsLibrary } = await import("../src/pages/home/features/library/page/RecentJobsLibrary.jsx");
const { SettingDisclosure } = await import("../src/pages/home/features/settings/OptionFields.jsx");
const { resolveSessionBootFromPanes } = await import("../src/pages/reader/hooks/use-reader-session.js");
const { PdfDocumentPane } = await import("../src/pages/reader/pdf/PdfDocumentPane.jsx");
const {
  pageNumberFromUrlAnchor,
  resolveAnchorTargetPage,
} = await import("../src/pages/reader/hooks/use-url-anchor-jump.js");
const { loadNotesDetailed, saveNotes } = await import("../src/pages/reader/annotations/storage.js");
const { notesStorageKey } = await import("../src/pages/reader/annotations/types.js");
const { useReaderAnnotations } = await import("../src/pages/reader/hooks/use-reader-annotations.js");
const { resolveSelectionPageContext } = await import("../src/pages/reader/hooks/use-reader-text-selection.js");
const { matchExcerptRegion } = await import("../src/pages/reader/hooks/use-server-excerpt.js");

async function mount(Component, props = {}, services) {
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const render = async (next) =>
    act(async () => {
      root.render(
        services
          ? React.createElement(HomeServicesProvider, { value: services }, React.createElement(Component, next))
          : React.createElement(Component, next),
      );
    });
  await render(props);
  return {
    host,
    render,
    stop: async () => {
      await act(async () => root.unmount());
      host.remove();
    },
  };
}

async function click(element) {
  assert.ok(element, "clickable element must exist");
  await act(async () => {
    element.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
  });
}

async function until(predicate, timeoutMs = 3000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (predicate()) return;
    await act(async () => {
      await new Promise((r) => setTimeout(r, 10));
    });
  }
  assert.fail("condition timed out");
}

// ===== 1. Lite version generation & isolated lite-v* update channel =====

test("generate-app-version parses lite-v* tags and exports APP_EDITION and RELEASE_TAG_PREFIX", () => {
  const before = fs.readFileSync(generatedVersionPath, "utf8");
  try {
    execFileSync(process.execPath, ["./scripts/generate-app-version.mjs"], {
      cwd: frontendRoot,
      env: {
        ...process.env,
        RETAIN_PDF_VERSION: "",
        GITHUB_REF_TYPE: "tag",
        GITHUB_REF_NAME: "lite-v1.4.2-beta3",
      },
      stdio: ["ignore", "pipe", "pipe"],
    });
    const generated = fs.readFileSync(generatedVersionPath, "utf8");
    assert.match(generated, /export const APP_VERSION = "1\.4\.2-beta3";/);
    assert.match(generated, /export const APP_EDITION = "lite";/);
    assert.match(generated, /export const RELEASE_TAG_PREFIX = "lite-v";/);
  } finally {
    fs.writeFileSync(generatedVersionPath, before, "utf8");
  }
});

test("github-release queries /releases, filters strictly to non-draft lite-v* tags, and strips lite-v", async () => {
  assert.equal(isNewerVersion("lite-v1.2.0", "1.0.0"), true);
  assert.equal(isNewerVersion("lite-v1.0.0", "1.0.0"), false);
  assert.equal(isNewerVersion("lite-v1.0.0-beta2", "1.0.0-beta1"), true);

  const selected = selectLatestLiteRelease([
    { tag_name: "v5.2.9", draft: false, name: "Classic 5.2.9" },
    { tag_name: "lite-v2.0.0", draft: true, name: "Draft Lite 2.0.0" },
    { tag_name: "lite-v1.1.0", draft: false, name: "RetainPDF Lite 1.1.0" },
    { tag_name: "lite-v1.3.0", draft: false, name: "RetainPDF Lite 1.3.0" },
  ]);
  assert.equal(selected?.tag_name, "lite-v1.3.0");

  const beforeFetch = globalThis.fetch;
  let fetchedUrl = "";
  globalThis.fetch = async (url) => {
    fetchedUrl = String(url);
    return Response.json([
      { tag_name: "v9.9.9", draft: false, name: "Classic Latest" },
      { tag_name: "lite-v1.2.0", draft: false, name: "RetainPDF Lite 1.2.0", body: "Lite notes" },
    ]);
  };
  try {
    const release = await fetchLatestGithubRelease();
    assert.match(fetchedUrl, /\/releases$/);
    assert.doesNotMatch(fetchedUrl, /\/releases\/latest$/);
    assert.equal(release.tag_name, "lite-v1.2.0");
    const info = normalizeReleaseInfo(release);
    assert.equal(info.edition, "lite");
    assert.equal(info.tagName, "lite-v1.2.0");
    assert.equal(info.latestVersion, "1.2.0");
    assert.equal(info.title, "RetainPDF Lite 1.2.0");
  } finally {
    globalThis.fetch = beforeFetch;
  }
});

// ===== 2. PageRangeDialog "不使用" glossary button preserves page ranges =====

test("PageRangeDialog 不使用 button clears glossary override without clearing selected page ranges", async () => {
  const beforeFetch = globalThis.fetch;
  globalThis.fetch = async () => Response.json({ code: 0, data: { render_engines: { rpr_fit: { available: false } } } });
  const services = createHomeComposition({
    loadPersistedDeveloperConfig: () => ({ glossaryId: "global-g1" }),
    loadPersistedBrowserConfig: () => ({ modelApiKey: "key", ocrProvider: "paddle", paddleToken: "tok" }),
    fetchGlossaries: async () => ({ items: [{ glossary_id: "global-g1", name: "化学", entry_count: 5 }] }),
  });
  services.ports.uploadStatePort.setUpload({
    uploadId: "u-range",
    uploadedFileName: "paper.pdf",
    uploadedPageCount: 10,
  });
  services.uploadViewActions.patch({
    pageRangeStart: "3",
    pageRangeEnd: "5",
    pageRangeDialogOpen: true,
  });
  services.ports.uploadStatePort.setAppliedPageRange("3-5");

  const panel = await mount(PageRangeDialog, {}, services);
  try {
    await until(() => document.getElementById("page-range-clear-btn"));
    await click(document.getElementById("page-range-clear-btn"));
    assert.equal(services.stores.uploadView.getSnapshot().pageRangeStart, "3");
    assert.equal(services.stores.uploadView.getSnapshot().pageRangeEnd, "5");
    assert.equal(services.ports.uploadStatePort.getSnapshot().appliedPageRange, "3-5");
    assert.equal(services.features.workflowFeature.getTaskOverrides().glossaryId, "");
    const payload = services.features.workflowFeature.collectRunPayload();
    assert.equal(payload.ocr.page_ranges, "3-5");
    assert.equal(payload.translation.glossary_id, "");
  } finally {
    await panel.stop();
    services.dispose();
    globalThis.fetch = beforeFetch;
  }
});

// ===== 3. Upload progress guarded by active selection version =====

test("upload controller & store ignore stale File A progress after File B is ready", async () => {
  const uploadView = createUploadViewFeature();
  const uploadStatePort = createUploadStatePort();
  let selected = null;
  const requests = [];

  const controller = mountUploadFeature({
    uploadStatePort,
    frontMaxBytes: 50 * 1024 * 1024,
    frontMaxPageCount: 200,
    defaultFileLabel: "选择 PDF",
    collectUploadFormData: (file) => file,
    submitUploadRequest: async (_url, file, onProgress) => {
      return await new Promise((resolve) => {
        requests.push({ file, onProgress, resolve });
      });
    },
    resetUploadedFile: () => uploadView.resetUploadedFileView(),
    resetUploadProgress: () => uploadView.resetUploadProgress(),
    setUploadProgress: (loaded, total) => uploadView.setUploadProgress(loaded, total),
    clearFileInputValue: () => uploadView.clearFileInputValue(),
    setText: () => {},
    applyWorkflowMode: () => {},
    refreshSubmitControls: () => {},
    workflowNeedsUpload: () => true,
    viewPort: {
      ...uploadView.viewPort,
      selectedFile: () => selected,
    },
  });

  selected = { name: "file-a.pdf", size: 1000 };
  const pA = controller.handleFileSelected();
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(requests.length, 1);

  selected = { name: "file-b.pdf", size: 2000 };
  const pB = controller.handleFileSelected();
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(requests.length, 2);

  // File B finishes first
  requests[1].onProgress(2000, 2000);
  requests[1].resolve({ upload_id: "u-b", filename: "file-b.pdf", page_count: 8, bytes: 2000 });
  await pB;

  assert.equal(uploadView.store.getSnapshot().ready, true);
  assert.equal(uploadView.store.getSnapshot().uploading, false);
  assert.equal(uploadStatePort.getSnapshot().uploadId, "u-b");

  // Stale File A progress and late completion arrive -> must NOT overwrite ready File B
  requests[0].onProgress(500, 1000);
  requests[0].resolve({ upload_id: "u-a", filename: "file-a.pdf", page_count: 3, bytes: 1000 });
  await pA;

  assert.equal(uploadView.store.getSnapshot().ready, true, "File B must stay ready");
  assert.equal(uploadView.store.getSnapshot().uploading, false, "File A progress must not set uploading=true");
  assert.equal(uploadStatePort.getSnapshot().uploadId, "u-b");

  // Direct store version guard
  const v1 = uploadView.beginUploadSelection();
  uploadView.beginUploadSelection();
  uploadView.setUploadProgress(50, 100, v1);
  assert.equal(uploadView.store.getSnapshot().uploading, false, "stale selection token ignored");
});

// ===== 4. useCapabilities & RenderOptionsPanel distinguish loading / available / unavailable / error =====

test("deriveRprCapabilityStatus and RenderOptionsPanel distinguish loading, error, unavailable, and available", async () => {
  assert.equal(deriveRprCapabilityStatus({ loading: true, error: "", capabilities: null }), "loading");
  assert.equal(deriveRprCapabilityStatus({ loading: false, error: "timeout", capabilities: null }), "error");
  assert.equal(
    deriveRprCapabilityStatus({ loading: false, error: "", capabilities: { render_engines: { rpr_fit: { available: false } } } }),
    "unavailable",
  );
  assert.equal(
    deriveRprCapabilityStatus({ loading: false, error: "", capabilities: { render_engines: { rpr_fit: { available: true } } } }),
    "available",
  );

  const beforeFetch = globalThis.fetch;
  let resolveProbe;
  let attempt = 0;
  globalThis.fetch = async (url) => {
    if (String(url).endsWith("/capabilities")) {
      attempt += 1;
      if (attempt === 1) {
        return await new Promise((res, rej) => { resolveProbe = { res, rej }; });
      }
      return Response.json({
        code: 0,
        data: { render_engines: { rpr_fit: { available: true, node_version: "24.0.0" } } },
      });
    }
    return Response.json({ code: 0, data: { downloads_enabled: false, assets: [] } });
  };
  const services = createHomeComposition({
    loadPersistedDeveloperConfig: () => ({}),
    loadPersistedBrowserConfig: () => ({}),
    fetchGlossaries: async () => ({ items: [] }),
  });

  const panel = await mount(RenderOptionsPanel, { active: true }, services);
  try {
    // Loading state: no false "精准排版引擎未就绪" disclosure
    assert.ok(document.querySelector('[data-rpr-status="loading"]'));
    assert.equal(document.querySelector(".render-probe-details"), null);

    // Reject first probe -> error state with retry button
    await act(async () => {
      resolveProbe.rej(new Error("服务超时"));
    });
    await until(() => document.querySelector('[data-rpr-status="error"]'));
    assert.match(document.body.textContent, /能力探测失败/);
    const retryBtn = [...document.querySelectorAll("button")].find((b) => b.textContent.trim() === "重试检测");
    await click(retryBtn);

    // Retry succeeds -> available state
    await until(() => document.querySelector('[data-rpr-status="available"]'));
    assert.equal(document.querySelector('select[aria-label="排版引擎"] option[value="rpr_fit"]').disabled, false);
  } finally {
    await panel.stop();
    services.dispose();
    globalThis.fetch = beforeFetch;
  }
});

// ===== 5. RecentJobsLibrary error retry, unified batch mode, and filter/settings ARIA =====

test("RecentJobsLibrary shows in-place retry on initial error and resets parent batch mode on unmount", async () => {
  const beforeFetch = globalThis.fetch;
  globalThis.fetch = async () => new Response(
    JSON.stringify({ message: "后端暂时不可用" }),
    { status: 503, headers: { "content-type": "application/json" } },
  );
  const services = createHomeComposition({
    loadPersistedDeveloperConfig: () => ({}),
    loadPersistedBrowserConfig: () => ({}),
    fetchGlossaries: async () => ({ items: [] }),
  });
  let refreshCount = 0;
  services.library.actions.refresh = async () => { refreshCount += 1; };
  services.stores.homeState.actions.setRecentJobsLoadingState("error", "后端暂时不可用");
  services.library.viewPort.store.actions.setErrorReset("后端暂时不可用");

  const batchChanges = [];
  const panel = await mount(
    RecentJobsLibrary,
    { batchMode: true, onBatchModeChange: (v) => batchChanges.push(v) },
    services,
  );
  try {
    const retryBtn = document.getElementById("recent-jobs-retry-btn");
    assert.ok(retryBtn, "error state exposes in-place retry button");
    await click(retryBtn);
    assert.equal(refreshCount, 1);

    // Escape exits batch mode
    await act(async () => {
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    });
    assert.equal(batchChanges.at(-1), false);
  } finally {
    await panel.stop();
    services.dispose();
    globalThis.fetch = beforeFetch;
  }
  assert.equal(batchChanges.at(-1), false, "unmount guarantees batchMode resets to false");
});

test("LibraryFilterMenu & SettingDisclosure expose aria-expanded, aria-selected, and Escape close", async () => {
  let statusFilter = "all";
  const panel = await mount(LibraryFilterMenu, {
    statusFilter,
    setStatusFilter: (v) => { statusFilter = v; },
    tagFilter: "",
    setTagFilter: () => {},
    tags: ["chem"],
    statusCounts: { done: 2 },
  });
  try {
    const trigger = panel.host.querySelector("button");
    assert.equal(trigger.getAttribute("aria-expanded"), "false");
    await click(trigger);
    assert.equal(trigger.getAttribute("aria-expanded"), "true");
    const options = [...panel.host.querySelectorAll('[role="option"]')];
    assert.ok(options.length >= 5);
    assert.equal(options[0].getAttribute("aria-selected"), "true");
    assert.equal(options[1].getAttribute("aria-selected"), "false");

    await act(async () => {
      document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    });
    assert.equal(trigger.getAttribute("aria-expanded"), "false");
  } finally {
    await panel.stop();
  }

  const disc = await mount(SettingDisclosure, { title: "高级选项", children: "内容" });
  try {
    const summary = disc.host.querySelector("summary");
    assert.equal(summary.getAttribute("aria-expanded"), "false");
  } finally {
    await disc.stop();
  }
});

// ===== 6. Reader independent panes + URL anchor deep links (page_idx=0 & block_id-only) =====

test("resolveSessionBootFromPanes keeps source readable when translated fails and PdfDocumentPane supports per-pane retry", async () => {
  const partialFail = resolveSessionBootFromPanes({
    sourceUrl: "/source.pdf",
    translatedUrl: "/translated.pdf",
    sourceState: { status: "ready", error: "" },
    translatedState: { status: "error", error: "404" },
  });
  assert.equal(partialFail.loading, false);
  assert.equal(partialFail.failed, false);

  const slowTranslated = resolveSessionBootFromPanes({
    sourceUrl: "/source.pdf",
    translatedUrl: "/translated.pdf",
    sourceState: { status: "ready", error: "" },
    translatedState: { status: "loading", error: "" },
  });
  assert.equal(slowTranslated.loading, false);
  assert.equal(slowTranslated.failed, false);

  const bothFailed = resolveSessionBootFromPanes({
    sourceUrl: "/source.pdf",
    translatedUrl: "/translated.pdf",
    sourceState: { status: "error", error: "500" },
    translatedState: { status: "error", error: "404" },
  });
  assert.equal(bothFailed.failed, true);

  let retried = 0;
  const pane = await mount(PdfDocumentPane, {
    pane: "translated",
    url: "/translated.pdf",
    paneState: { status: "error", error: "读取 PDF 失败 (404)" },
    onRetry: () => { retried += 1; },
  });
  try {
    const btn = pane.host.querySelector('[data-reader-pane-retry="translated"]');
    assert.ok(btn, "failed pane renders retry button");
    await click(btn);
    assert.equal(retried, 1);
  } finally {
    await pane.stop();
  }
});

test("URL anchor resolution supports page_idx=0 and block_id-only deep links", () => {
  assert.equal(pageNumberFromUrlAnchor({ pageIdx: 0, blockId: "" }), 1);
  assert.equal(pageNumberFromUrlAnchor({ pageIdx: null, blockId: "p004-b0002" }), 4);
  assert.equal(
    resolveAnchorTargetPage(
      { pageIdx: null, blockId: "custom-block-9" },
      [{ item_id: "custom-block-9", source: { page: 7 } }],
    ),
    7,
  );
  assert.equal(
    resolveAnchorTargetPage(
      { pageIdx: null, blockId: "p002-b0003" },
      [{ item_id: "p002-b003", page_idx: 1 }],
    ),
    2,
  );
});

// ===== 7. Annotations storage corruption preservation & honest failure reporting =====

test("annotations storage preserves corrupted payload byte-for-byte and reports storage/clipboard failures honestly", async () => {
  localStorage.clear();
  const docKey = { jobId: "job-corrupt", documentId: "" };
  const key = notesStorageKey(docKey);
  const corruptRaw = "{not-valid-json-bytes!!!";
  localStorage.setItem(key, corruptRaw);

  const loaded = loadNotesDetailed(docKey);
  assert.equal(loaded.status, "corrupted");
  assert.equal(loaded.raw, corruptRaw);

  let api;
  function Harness({ target }) {
    api = useReaderAnnotations(target);
    return null;
  }
  const panel = await mount(Harness, { target: docKey });
  try {
    assert.equal(api.storageStatus, "corrupted");
    assert.ok(api.storageError.length > 0);
    assert.equal(localStorage.getItem(key), corruptRaw, "mount must NEVER overwrite corrupted localStorage");

    // Adding a note while corrupted preserves original corrupted payload
    await act(async () => {
      api.addFromQuote({ page: 1, pane: "source", quote: "keep safe" });
    });
    assert.equal(localStorage.getItem(key), corruptRaw, "corrupted bytes remain intact");

    // Clipboard unavailable -> exportMarkdown MUST return false and set exportError
    const prevClipboard = navigator.clipboard;
    Object.defineProperty(navigator, "clipboard", { value: undefined, configurable: true });
    try {
      let ok;
      await act(async () => {
        ok = await api.exportMarkdown("Test");
      });
      assert.equal(ok, false);
      assert.ok(api.exportError.length > 0);
    } finally {
      Object.defineProperty(navigator, "clipboard", { value: prevClipboard, configurable: true });
    }
  } finally {
    await panel.stop();
  }

  // Quota error reporting
  const prevStorage = globalThis.localStorage;
  globalThis.localStorage = {
    getItem: () => null,
    setItem: () => { throw new Error("QuotaExceededError"); },
  };
  try {
    const saveRes = saveNotes({ jobId: "job-quota" }, []);
    assert.equal(saveRes.ok, false);
    assert.match(saveRes.error, /QuotaExceededError/);
  } finally {
    globalThis.localStorage = prevStorage;
    localStorage.clear();
  }
});

// ===== 8. Cross-page text selection & side-aware excerpt matching =====

test("resolveSelectionPageContext attributes cross-page selections instead of dropping them", () => {
  const root = document.createElement("div");
  const p2 = document.createElement("div");
  p2.setAttribute("data-reader-page", "2");
  p2.setAttribute("data-reader-pane", "source");
  const t2 = document.createTextNode("End of page two");
  p2.appendChild(t2);

  const p3 = document.createElement("div");
  p3.setAttribute("data-reader-page", "3");
  p3.setAttribute("data-reader-pane", "source");
  const t3 = document.createTextNode("Start of page three");
  p3.appendChild(t3);

  root.appendChild(p2);
  root.appendChild(p3);

  const ctx = resolveSelectionPageContext(
    {
      startContainer: t2,
      startOffset: 0,
      endContainer: t3,
      endOffset: 5,
      commonAncestorContainer: root,
    },
    root,
  );
  assert.deepEqual(ctx, { page: 2, endPage: 3, pane: "source" });
});

test("matchExcerptRegion uses side-aware page numbers and text fields", () => {
  const regions = [
    {
      block_id: "p002-b0001",
      page_idx: 1,
      source: { page: 2, text: "Original block" },
      translated: { page: 3, text: "译文第三页内容" },
    },
    {
      block_id: "p003-b0001",
      page_idx: 2,
      source: { page: 3, text: "译文第三页内容" },
      translated: { page: 4, text: "其他页译文" },
    },
  ];
  const matched = matchExcerptRegion(regions, {
    page: 3,
    pane: "translated",
    quote: "译文第三页内容",
  });
  assert.equal(matched?.block_id, "p002-b0001");
});

// ===== 9. Markdown math code protection, currency exclusion & adjacent formulas =====

test("extractMarkdownMath protects inline/fenced code, ignores $5 and $7, and extracts adjacent $a$$b$", () => {
  const codeInline = extractMarkdownMath("Use `$x$` and ``$$y$$`` literally, plus $z$.");
  assert.deepEqual(codeInline.slots.map((s) => s.tex), ["z"]);
  assert.ok(codeInline.text.includes("`$x$`"));
  assert.ok(codeInline.text.includes("``$$y$$``"));

  const fenced = extractMarkdownMath("```tex\n$$a+b$$\n$c$\n```\nOutside $d$.");
  assert.deepEqual(fenced.slots.map((s) => s.tex), ["d"]);
  assert.ok(fenced.text.includes("$$a+b$$"));
  assert.ok(fenced.text.includes("$c$"));

  const currency = extractMarkdownMath("Costs $5 and $7, or $5.00 to $10.00.");
  assert.equal(currency.slots.length, 0);

  const mixedCurrencyAndMath = extractMarkdownMath("Price $5 or formula $x$ here.");
  assert.deepEqual(mixedCurrencyAndMath.slots.map((s) => s.tex), ["x"]);

  const adjacent = extractMarkdownMath("Adjacent $a$$b$ inline.");
  assert.deepEqual(adjacent.slots.map((s) => s.tex), ["a", "b"]);
  assert.equal(adjacent.slots.every((s) => s.display === false), true);

  const leadingDigitMath = extractMarkdownMath("Value $1 - x$ is valid.");
  assert.deepEqual(leadingDigitMath.slots.map((s) => s.tex), ["1 - x"]);
});

// ===== 10. Glossary duplicate key alignment with Rust (mode, source, context) =====

test("mergeGlossaryEntries keys duplicates by (match_mode, source, context) with case-folding only for case_insensitive", () => {
  const res = mergeGlossaryEntries(
    [
      { source: "Bond", target: "精确键", match_mode: "exact", context: "" },
      { source: "Bond", target: "正则键", match_mode: "regex", context: "" },
      { source: "[A-Z]+", target: "大写", match_mode: "regex", context: "" },
      { source: "[a-z]+", target: "小写", match_mode: "regex", context: "" },
      { source: "Cell", target: "电池", match_mode: "case_insensitive", context: "battery" },
      { source: "Cell", target: "细胞", match_mode: "case_insensitive", context: "biology" },
    ],
    [
      { source: "bond", target: "小写精确键", match_mode: "exact", context: "" },
      { source: "cell", target: "蓄电池", match_mode: "case_insensitive", context: "BATTERY" },
    ],
    "append",
  );
  assert.equal(res.duplicateCount, 1);
  assert.equal(res.entries.length, 7);
  assert.equal(res.entries.find((e) => e.context.toLowerCase() === "battery")?.target, "蓄电池");
  assert.equal(res.entries.find((e) => e.context.toLowerCase() === "biology")?.target, "细胞");
});

// ===== 11. Workflow URL normalization preserves uppercase protocols =====

test("normalizeHttpUrl & buildDeveloperConfigWithDefaults normalize uppercase HTTP(S) protocols", () => {
  assert.equal(normalizeHttpUrl("HTTPS://example.test/v1"), "https://example.test/v1");
  assert.equal(normalizeHttpUrl("  HTTP://Example.TEST:8080/api  "), "http://example.test:8080/api");
  assert.equal(normalizeHttpUrl("https://example.test"), "https://example.test");
  assert.equal(normalizeHttpUrl("ftp://example.test/v1"), "");
  assert.equal(normalizeHttpUrl("not a url"), "");

  const config = buildDeveloperConfigWithDefaults({
    saved: { url: "HTTPS://example.test/v1/chat/completions" },
    normalizeWorkflow: (v) => v || "book",
    normalizeMathMode: (v) => v || "direct_typst",
    defaults: { workers: 0, batchSize: 1, classifyBatchSize: 12, compileWorkers: 2, timeoutSeconds: 1800 },
    defaultModelName: () => "deepseek-chat",
    defaultModelBaseUrl: () => "https://api.deepseek.com",
  });
  assert.equal(config.url, "https://example.test/v1/chat/completions");
});

// ===== 12. Lite task history uses /api/v1/jobs?job_ids= instead of retired /api/v1/library/books (410) =====

test("fetchJobList and fetchLibraryBookList query /api/v1/jobs?job_ids= and never hit retired /api/v1/library/books", async () => {
  const beforeFetch = globalThis.fetch;
  const requestedUrls = [];
  globalThis.fetch = async (url) => {
    const raw = String(url);
    requestedUrls.push(raw);
    if (raw.includes("/library/books")) {
      return new Response(
        JSON.stringify({ code: "feature_retired", message: "retired" }),
        { status: 410, headers: { "content-type": "application/json" } },
      );
    }
    return Response.json({
      code: 0,
      message: "ok",
      data: {
        items: [
          {
            job_id: "20270101-job1",
            display_name: "paper.pdf",
            workflow: "book",
            status: "running",
            stage_snapshot: {
              display_stage: "translate",
              stage: "translate",
              substage: "chunks",
              lane: "main",
              stage_detail: "translating",
              progress: { current: 3, total: 10, percent: 30, unit: "chunks" },
            },
            background_snapshots: [],
            page_count: 10,
            source_file_name: "paper.pdf",
            cover_url: "http://127.0.0.1:41000/api/v1/jobs/20270101-job1/cover",
            thumbnail_url: "http://127.0.0.1:41000/api/v1/jobs/20270101-job1/thumbnail",
            output_pdf_ready: false,
            markdown_ready: false,
            bundle_ready: false,
            created_at: "2027-01-01T05:00:00Z",
            updated_at: "2027-01-01T05:05:00Z",
          },
        ],
        invocation_summary: { stage_spec_count: 1, unknown_count: 0 },
      },
    });
  };
  try {
    const direct = await fetchJobList("/api/v1", {
      limit: 5,
      offset: 0,
      jobIds: ["20270101-job1", " 20270101-job2 "],
    });
    assert.equal(direct.items.length, 1);
    const directUrl = new URL(requestedUrls[0], "http://127.0.0.1:41000");
    assert.equal(directUrl.pathname, "/api/v1/jobs");
    assert.equal(directUrl.searchParams.get("job_ids"), "20270101-job1,20270101-job2");

    const page = await collectDocumentLibraryPage({
      fetchDocumentList: async () => ({
        documents: [
          {
            document_id: "doc-1",
            title: "Acoustic Feedback",
            source_filename: "paper.pdf",
            page_count: 10,
            active_job_id: "20270101-job1",
            cover_url: "http://127.0.0.1:41000/api/v1/documents/doc-1/cover",
            updated_at: "2027-01-01T05:05:00Z",
          },
        ],
        total: 1,
      }),
      fetchLibraryBookList,
      apiPrefix: "/api/v1",
      startOffset: 0,
      pageSize: 24,
      existingJobIds: new Set(),
      query: "",
    });
    assert.equal(requestedUrls.some((u) => u.includes("/library/books")), false);
    const pageJobUrl = new URL(requestedUrls[1], "http://127.0.0.1:41000");
    assert.equal(pageJobUrl.pathname, "/api/v1/jobs");
    assert.equal(pageJobUrl.searchParams.get("job_ids"), "20270101-job1");
    assert.equal(page.collected.length, 1);
    assert.equal(page.collected[0].job_id, "20270101-job1");
    assert.equal(page.collected[0].status, "running");
    assert.equal(page.collected[0].stage, "translate");
    assert.equal(page.collected[0].progress.percent, 30);
    assert.equal(page.collected[0].title, "Acoustic Feedback");
    assert.equal(page.collected[0].display_name, "paper.pdf");
  } finally {
    globalThis.fetch = beforeFetch;
  }
});
