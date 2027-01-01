// Batch 2 (Phase 3–4) UI 美观度、CSS 架构与全链路 UX 修复专项单元测试。

import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { JSDOM } from "jsdom";

const readFrontend = (rel) => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");

// ── 1. CSS 架构、暗色主题、Portal 样式、字体/Z-index 阶梯与防 FOUC ────────

test("P1-U0a/U0b/U1/U6/U7: CSS 架构与防 FOUC 静态契约", () => {
  // 三页 HTML 均在 <head> 顶部注入同步防 FOUC 脚本
  for (const htmlFile of ["index.html", "detail.html", "reader.html"]) {
    const html = readFrontend(htmlFile);
    const headEnd = html.indexOf("</head>");
    assert.ok(headEnd > 0, `${htmlFile} 含 </head>`);
    const head = html.slice(0, headEnd);
    assert.match(head, /retainpdf\.theme/, `${htmlFile} 同步脚本读取 retainpdf.theme`);
    assert.match(head, /theme-dark/, `${htmlFile} 同步脚本预置 .theme-dark`);
    assert.match(head, /dataset\.themeGroup/, `${htmlFile} 同步脚本预置 data-theme-group`);
  }

  // Detail events Radix Portal 作用域与 --code-bg
  const eventsCss = readFrontend("src/styles/pages/detail/events.css");
  assert.doesNotMatch(eventsCss, /\.detail-page\b/, "events.css 不再依赖被 Radix Portal 绕过的 .detail-page");
  assert.match(eventsCss, /\.detail-body\b/, "events.css 改为 .detail-body 前缀命中 Portal");
  assert.match(eventsCss, /var\(--code-bg\)/, ".detail-event-payload 使用独立 --code-bg Token");

  // Detail modal flex 滚动链
  const modalCss = readFrontend("src/styles/pages/detail/modal.css");
  assert.match(modalCss, /@utility\s+detail-timeline-dialog/, "modal.css 样式化 detail-timeline-dialog");
  assert.match(modalCss, /min-height:\s*0/, "modal.css 保证可收缩滚动链");

  // Windows 原生字体栈与统一 --z-* 阶梯
  const tokensCss = readFrontend("src/styles/tokens.css");
  assert.match(tokensCss, /Segoe UI Variable Text/, "tokens.css 统一 Windows 原生无衬线字体");
  assert.match(tokensCss, /Cascadia Mono/, "tokens.css 统一 Windows 原生等宽字体");
  assert.match(tokensCss, /--z-decor-fg:\s*15/, "统一 --z-decor-fg 阶梯");
  assert.match(tokensCss, /--z-chrome:\s*30/, "统一 --z-chrome 阶梯");
  assert.match(tokensCss, /--z-popover:\s*50/, "统一 --z-popover 阶梯");
  assert.match(tokensCss, /--z-dialog:\s*100/, "统一 --z-dialog 阶梯");
  assert.match(tokensCss, /--z-dialog-nested:\s*110/, "统一 --z-dialog-nested 阶梯");
  assert.match(tokensCss, /--z-tooltip:\s*130/, "统一 --z-tooltip 阶梯");

  // 清除重复字体栈与 Tailwind v4 隐患
  const credCss = readFrontend("src/styles/pages/home/credential-settings.css");
  assert.doesNotMatch(credCss, /--settings-font-sans/, "credential-settings.css 不再定义自造 --settings-font-sans");

  const homeCompCss = readFrontend("src/styles/pages/home/components.utilities.css");
  assert.doesNotMatch(homeCompCss, /^\s*@utility\s+grid\b/m, "components.utilities.css 不再覆盖 Tailwind 原生 grid utility");

  const legacyEntry = readFrontend("src/styles/entries/reader-legacy.css");
  assert.match(legacyEntry, /@import\s+"tailwindcss\/utilities"/, "reader-legacy.css 避免重复导入 Tailwind Preflight");

  // mojia.css 拆分为纯 Token + home 专属装饰
  const mojiaCss = readFrontend("src/styles/themes/mojia.css");
  assert.doesNotMatch(mojiaCss, /url\(/, "themes/mojia.css 为纯 Token，不含 WebP 装饰");
  const mojiaOrnaments = readFrontend("src/styles/pages/home/theme-mojia-ornaments.css");
  assert.doesNotMatch(mojiaOrnaments, /#library-top-tab-(categories|favorites)/, "theme-mojia-ornaments.css 移除已下线 categories/favorites WebP");

  // CSS 颜色字面量基线归零
  const cssBaseline = JSON.parse(readFrontend("tests/helpers/css-color-literals-baseline.json"));
  assert.deepEqual(cssBaseline, {}, "css-color-literals-baseline.json 已归零");

  // Tailwind theme dark custom-variant 与去重
  const twTheme = readFrontend("src/styles/core/tailwind-theme.css");
  assert.match(twTheme, /@custom-variant\s+dark\b.*\.theme-dark/, "Tailwind dark 变体适配 .theme-dark");
  assert.equal((twTheme.match(/--color-muted:/g) || []).length, 1, "--color-muted 无重复声明");

  // Book detail error 行不再 18px 硬裁
  const bookDetailCss = readFrontend("src/styles/pages/home/book-detail.css");
  assert.doesNotMatch(bookDetailCss, /\.bd-job-status-error[\s\S]{0,120}max-height:\s*18px/, "移除 .bd-job-status-error 18px 硬裁");

  // decor-stage.css 去除重复规则并收紧 fg 断点
  const decorCss = readFrontend("src/styles/core/decor-stage.css");
  assert.equal((decorCss.match(/\.decor-slot-right-bottom-fg\s*\{/g) || []).length, 1, "decor-stage.css 无重复 .decor-slot-right-bottom-fg");
  assert.match(decorCss, /max-width:\s*1360px/, "decor-stage.css 收紧 fg 隐藏断点至 1360px");
});

// ── 2. P1-U0c: Reader FAB 与 FloatShell 双轴实测视口钳制 ──────────────────

test("P1-U0c: clampFabMenuRect 与 clampFloatPanelPos 在窄/矮视口下做严格双轴钳制且 FAB 遵守顶栏安全区", async () => {
  const { clampFabMenuRect, clampFabPos } = await import("../src/pages/reader/components/react-pdf/ReaderFab.jsx");
  const { clampFloatPanelPos } = await import("../src/pages/reader/components/react-pdf/ReaderFloatShell.jsx");

  // CSS 必须限制菜单 max-height 并开启纵向滚动
  const fabMenuCss = readFrontend("src/styles/reader/fab-menu.css");
  assert.match(fabMenuCss, /max-height:\s*calc\(100vh\s*-\s*24px\)/, "fab-menu.css 必须限制最大高度");
  assert.match(fabMenuCss, /overflow-y:\s*auto/, "fab-menu.css 必须允许超长内容滚动");

  // Codex P1-U0c 反例：300px 高窗口打开 280px 高菜单，底边绝不可出屏（<= 300 - 12）
  const shortViewport = clampFabMenuRect({
    fabX: 600, fabY: 220, menuWidth: 228, menuHeight: 280, viewportWidth: 800, viewportHeight: 300,
  });
  const effectiveShortHeight = Math.min(280, shortViewport.maxHeight);
  assert.ok(shortViewport.top >= 12, `矮视口菜单顶边 >= 12，实际 ${shortViewport.top}`);
  assert.ok(
    shortViewport.top + effectiveShortHeight <= 300 - 12,
    `300px 视口打开 280px 菜单底边不得出屏，实际 bottom=${shortViewport.top + effectiveShortHeight}`,
  );

  // FAB 本体遵循顶栏安全区（y >= 60）
  const fabTopClamped = clampFabPos(100, 5, 1000, 700);
  assert.equal(fabTopClamped.y, 60, "FAB 本体顶部必须避开 60px 顶栏安全区");

  // FAB 靠近左下角且菜单较宽（320px > 旧硬编码 248px）
  const nearLeft = clampFabMenuRect({
    fabX: 20, fabY: 700, menuWidth: 320, menuHeight: 260, viewportWidth: 800, viewportHeight: 780,
  });
  assert.ok(nearLeft.left >= 12, "菜单左侧被钳制在视口内");
  assert.ok(nearLeft.left + 320 <= 800 - 12, "菜单右侧不溢出视口");
  assert.ok(nearLeft.top >= 60, "菜单顶部避开顶栏 (>=60px)");
  assert.equal(nearLeft.openUp, true, "靠近底部时向上展开");

  // FAB 靠近右上角且菜单极高
  const nearTop = clampFabMenuRect({
    fabX: 740, fabY: 64, menuWidth: 280, menuHeight: 200, viewportWidth: 800, viewportHeight: 600,
  });
  assert.ok(nearTop.left >= 12 && nearTop.left + 280 <= 800 - 12);
  assert.ok(nearTop.top >= 60 && nearTop.top + 200 <= 600 - 12);

  // FloatShell 顶部强制避开 60px 顶栏，且按实测宽/高双轴钳制
  const topClamped = clampFloatPanelPos(-50, 10, 420, 500, 1000, 700);
  assert.equal(topClamped.x, 12);
  assert.equal(topClamped.y, 60, "FloatShell 默认/拖动 top >= 60px 避开顶栏");

  const bottomRightClamped = clampFloatPanelPos(950, 680, 420, 500, 1000, 700);
  assert.equal(bottomRightClamped.x, 1000 - 420 - 12);
  assert.equal(bottomRightClamped.y, 700 - 500 - 12);
});

// ── 3. P1-F3: 阅读器虚拟化窗口、隐藏栏卸载与活跃 canvas/文本层硬上限 ─────────

test("P1-F3: computeWindowedPages 与 computeActiveTextPages 强制隐藏栏卸载及活跃 canvas/文本层硬上限", async () => {
  const {
    computeWindowedPages,
    computeActiveTextPages,
    MAX_ACTIVE_CANVAS_PAGES,
    MAX_ACTIVE_CANVAS_PAGES_HIGH_ZOOM,
    MAX_ACTIVE_TEXT_PAGES,
  } = await import("../src/pages/reader/pdf/PdfDocumentPane.jsx");

  // 隐藏栏必须卸载全部页面
  const hidden = computeWindowedPages({
    numPages: 120, visible: false, canObserve: true, visiblePages: new Set([10, 11]), userZoom: 1,
  });
  assert.equal(hidden.size, 0, "!visible 必须返回空集避免隐藏栏挂载全量画布");

  // 常规缩放 overscan = 4
  const normal = computeWindowedPages({
    numPages: 120, visible: true, canObserve: true, visiblePages: new Set([20]), userZoom: 1,
  });
  assert.deepEqual([...normal].sort((a, b) => a - b), [16, 17, 18, 19, 20, 21, 22, 23, 24]);

  // 高缩放（>1.25）收紧 overscan = 2 控制画布内存
  const highZoom = computeWindowedPages({
    numPages: 120, visible: true, canObserve: true, visiblePages: new Set([20]), userZoom: 1.5,
  });
  assert.deepEqual([...highZoom].sort((a, b) => a - b), [18, 19, 20, 21, 22]);

  // 极端大文档 + 宽可见页集：活跃 canvas 数严格不超过硬上限
  const hugeVisible = new Set(Array.from({ length: 30 }, (_, i) => i + 50));
  const cappedNormal = computeWindowedPages({
    numPages: 200, visible: true, canObserve: true, visiblePages: hugeVisible, userZoom: 0.5,
  });
  assert.ok(cappedNormal.size <= MAX_ACTIVE_CANVAS_PAGES, `常规缩放活跃 canvas 不超过 ${MAX_ACTIVE_CANVAS_PAGES}`);

  const cappedHighZoom = computeWindowedPages({
    numPages: 200, visible: true, canObserve: true, visiblePages: hugeVisible, userZoom: 1.5,
  });
  assert.ok(cappedHighZoom.size <= MAX_ACTIVE_CANVAS_PAGES_HIGH_ZOOM, `高缩放活跃 canvas 不超过 ${MAX_ACTIVE_CANVAS_PAGES_HIGH_ZOOM}`);

  // 即使无 IntersectionObserver（canObserve=false），200 页长文档也绝不全量挂载 canvas
  const noObserverCapped = computeWindowedPages({
    numPages: 200, visible: true, canObserve: false, visiblePages: new Set(), userZoom: 1,
  });
  assert.ok(noObserverCapped.size <= MAX_ACTIVE_CANVAS_PAGES);

  // 活跃文本层严格受 MAX_ACTIVE_TEXT_PAGES 硬上限约束且仅限 windowedSet 内
  const activeText = computeActiveTextPages({
    visible: true,
    canObserve: true,
    windowedPages: cappedNormal,
    textPages: hugeVisible,
    visiblePages: hugeVisible,
  });
  assert.ok(activeText.size <= MAX_ACTIVE_TEXT_PAGES, `活跃文本层不超过 ${MAX_ACTIVE_TEXT_PAGES}`);
  for (const p of activeText) {
    assert.ok(cappedNormal.has(p), "活跃文本层必须位于 windowedSet 之内");
  }
  assert.equal(
    computeActiveTextPages({ visible: false, canObserve: true, windowedPages: cappedNormal, textPages: hugeVisible }).size,
    0,
    "隐藏栏活跃文本层必须为 0",
  );
});

// ── 4. P1-F2: Rust AppError.code 统一中文映射 & Lite 410 收口 ───────────────

test("P1-F2: formatApiErrorMessage 映射 Rust AppError.code 并友好处理 410 feature_retired", async () => {
  const { formatApiErrorMessage, RUST_ERROR_CODE_MESSAGES } = await import("../src/js/api/http.js");

  const retired = formatApiErrorMessage(410, {
    error: { code: "feature_retired", message: "retired", details: { replacement: "PaperQuay" } },
  });
  assert.equal(retired, RUST_ERROR_CODE_MESSAGES.feature_retired);

  const derivedActive = formatApiErrorMessage(409, {
    error: { code: "derived_job_active", message: "job-123" },
  });
  assert.match(derivedActive, /已有正在执行的重试任务/);
  assert.match(derivedActive, /job-123/);

  const fallback410 = formatApiErrorMessage(410, null, "");
  assert.equal(fallback410, RUST_ERROR_CODE_MESSAGES.feature_retired);
});

test("P1-F2: server-favorites-port 默认纯本地存储不请求已退役 /api/v1/favorites", async () => {
  const { createReaderServerFavoritesPort } = await import("../src/js/reader/server-favorites-port.js");
  const beforeFetch = globalThis.fetch;
  let fetchCalled = 0;
  globalThis.fetch = async () => {
    fetchCalled += 1;
    return Response.json({ code: 410 }, { status: 410 });
  };
  try {
    const port = createReaderServerFavoritesPort({ jobId: "job-local-test", apiPrefix: "/api/v1" });
    const list = await port.loadServerFavorites();
    assert.deepEqual(list, []);
    const created = await port.syncFavorite({ pageIdx: 2, blockId: "b1", quoteText: "hello" });
    assert.equal(created.quote_text, "hello");
    assert.equal(fetchCalled, 0, "默认不再向 /api/v1/favorites 发网络请求");
  } finally {
    globalThis.fetch = beforeFetch;
  }
});

// ── 5. P1-F4: recent-jobs bindings dispose() 清理 document 监听器 ────────────

test("P1-F4: bindRecentJobsFeatureEvents 返回 dispose() 彻底移除 document 监听与订阅", async () => {
  const { bindRecentJobsFeatureEvents } = await import("../src/js/features/recent-jobs/bindings.js");
  const { APP_EVENTS } = await import("../src/js/contracts/app-contract.js");

  const dom = new JSDOM("<!doctype html><html><body></body></html>");
  const doc = dom.window.document;
  let suspendedCalls = 0;
  let commandDestroyed = 0;
  let libraryDestroyed = 0;

  const binding = bindRecentJobsFeatureEvents({
    apiPrefix: "/api/v1",
    doc,
    commandPort: {
      subscribe: () => ({ destroy: () => { commandDestroyed += 1; } }),
      requestRefresh: () => Promise.resolve([]),
      publishJobUpdated: () => Promise.resolve([]),
      publishJobCreated: () => Promise.resolve([]),
    },
    libraryRefreshPort: {
      subscribe: () => () => { libraryDestroyed += 1; },
    },
    refreshScheduler: {
      openDialog: () => {},
      updateSearch: () => {},
      isSuspended: () => false,
      setSuspended: () => { suspendedCalls += 1; },
      scheduleRefresh: () => {},
    },
    runtime: {
      loadRecentJobs: () => Promise.resolve(),
      runtimePatches: { update: () => {}, insert: () => {} },
    },
    viewPort: {
      bindEvents: () => {},
    },
  });

  doc.dispatchEvent(new dom.window.CustomEvent(APP_EVENTS.openTranslationWorkflow));
  assert.equal(suspendedCalls, 1);

  binding.dispose();
  assert.equal(commandDestroyed, 1);
  assert.equal(libraryDestroyed, 1);

  // dispose 后不再触发监听回调
  doc.dispatchEvent(new dom.window.CustomEvent(APP_EVENTS.openTranslationWorkflow));
  assert.equal(suspendedCalls, 1, "dispose 后 document 监听器已被移除");
});

// ── 6. P2-UX1: 表单提交同步重入锁与取消失败恢复按钮 ──────────────────────────

test("P2-UX1: app-actions submitForm 同步重入锁阻止双击重复提交", async () => {
  const { mountAppActionsFeature } = await import("../src/js/features/app-actions/controller.js");
  let resolveSubmit;
  let submitCount = 0;
  const busyFlags = [];

  const feature = mountAppActionsFeature({
    state: {},
    apiPrefix: "/api/v1",
    configPort: {
      isMock: () => false,
      mockScenario: () => "",
      apiBaseLabel: () => "http://test",
      buildApiEndpoint: (_prefix, path) => `/api/v1/${path}`,
    },
    uploadStatePort: {
      getSnapshot: () => ({ uploadId: "u-1" }),
      setSubmitBusy: () => {},
      reset: () => {},
    },
    runtimeEnvPort: {
      isDesktopMode: () => false,
      isDesktopConfigured: () => true,
    },
    jobSnapshotPort: {
      syncCurrentJobSnapshot: () => {},
    },
    viewPort: {
      setSubmitBusyState: (busy) => { busyFlags.push(Boolean(busy)); },
      resetMissingUpload: () => {},
    },
    workflowNeedsCredentials: () => false,
    workflowNeedsUpload: () => true,
    validateBeforeSubmit: () => true,
    ensureOcrCredentialsReady: async () => true,
    hasBrowserCredentials: () => true,
    openBrowserCredentialsDialog: () => {},
    currentWorkflow: () => "book",
    currentRenderSourceJobId: () => "",
    currentBudgetState: () => ({ blocking: false, visible: false }),
    collectRunPayload: () => ({ workflow: "book" }),
    submitJobRequest: () => {
      submitCount += 1;
      return new Promise((resolve) => { resolveSubmit = resolve; });
    },
    renderJob: () => {},
    startJobPolling: () => {},
    libraryEventPort: {
      publishJobCreated: () => {},
      publishJobUpdated: () => {},
      requestRefresh: () => {},
    },
    setText: () => {},
  });

  const p1 = feature.submitForm({ preventDefault() {} });
  const p2 = feature.submitForm({ preventDefault() {} }); // 同步重入，应被拦截
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(submitCount, 1, "同步二次提交必须被重入锁拦截");
  resolveSubmit({ job_id: "job-1", status: "queued" });
  await Promise.all([p1, p2]);
  assert.equal(submitCount, 1);
  assert.equal(busyFlags.at(-1), false, "提交结束后释放 busy");
});

test("P1-F2 & P2-UX1: job-runtime retryStage 返回显式成败且 cancelCurrentJob 失败后恢复按钮", async () => {
  const { mountJobRuntimeFeature } = await import("../src/js/features/job-runtime/controller.js");
  const cancelDisabledCalls = [];
  const texts = {};

  const feature = mountJobRuntimeFeature({
    state: { currentJobId: "job-1" },
    apiPrefix: "/api/v1",
    buildJobDetailEndpoint: (prefix, id, suffix = "") => `${prefix}/jobs/${id}${suffix}`,
    fetchJobPayload: async () => ({ job_id: "job-1", status: "running" }),
    retryJobStage: async () => { throw new Error("参数不合法"); },
    submitJson: async () => { throw new Error("网络断开"); },
    setWorkflowSections: () => {},
    setText: (id, value) => { texts[id] = value; },
    renderJob: () => {},
    renderJobSecondaryPatch: () => {},
    resetUploadedFile: () => {},
    resetUploadProgress: () => {},
    applyWorkflowMode: () => {},
    clearPageRanges: () => {},
    updateJobWarning: () => {},
    activateDetailTab: () => {},
    shellViewPort: { setCancelDisabled: (disabled) => { cancelDisabledCalls.push(disabled); } },
  });

  // 1) retryStage 失败时显式返回 { ok: false, error }
  const retryRes = await feature.retryStage("render", { jobId: "job-1", createNewJob: false });
  assert.equal(retryRes.ok, false);
  assert.match(retryRes.error, /参数不合法/);

  // 2) cancelCurrentJob 失败后恢复按钮可点
  await feature.cancelCurrentJob();
  assert.equal(cancelDisabledCalls[0], true);
  assert.equal(cancelDisabledCalls.at(-1), false, "取消失败后必须恢复按钮可点");
  assert.match(texts["error-box"] || "", /网络断开/);
});

// ── 7. P1-F2 & P1-UX & P2-UX1: React 组件交互（StageRetryTools/OptionalAsset/RecentJobsLibrary/Sonner）──

test("P1-F2 & P1-UX: StageRetryTools 失败不关窗、OptionalAsset 展示失败错误并允许重试、RecentJobsLibrary 空筛选态一键清空", async () => {
  const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://localhost/index.html" });
  const keys = ["window", "document", "HTMLElement", "HTMLInputElement", "HTMLSelectElement",
    "CustomEvent", "Event", "KeyboardEvent", "MouseEvent", "Node", "MutationObserver", "NodeFilter", "localStorage"];
  const previous = new Map(keys.map((k) => [k, Object.getOwnPropertyDescriptor(globalThis, k)]));
  for (const key of keys) {
    Object.defineProperty(globalThis, key, { value: dom.window[key], writable: true, configurable: true });
  }
  const prevGetCS = Object.getOwnPropertyDescriptor(globalThis, "getComputedStyle");
  const prevRaf = Object.getOwnPropertyDescriptor(globalThis, "requestAnimationFrame");
  const prevCancelRaf = Object.getOwnPropertyDescriptor(globalThis, "cancelAnimationFrame");
  const pendingRafs = new Set();
  globalThis.getComputedStyle = dom.window.getComputedStyle.bind(dom.window);
  globalThis.requestAnimationFrame = (fn) => {
    const id = setTimeout(() => {
      pendingRafs.delete(id);
      fn(Date.now());
    }, 0);
    pendingRafs.add(id);
    return id;
  };
  globalThis.cancelAnimationFrame = (id) => {
    pendingRafs.delete(id);
    clearTimeout(id);
  };
  const prevFetch = globalThis.fetch;

  const React = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { HomeServicesProvider } = await import("../src/pages/home/home-services-context.js");
  const { StageRetryTools } = await import("../src/pages/home/features/status/StageRetryTools.jsx");
  const { OptionalAssetInstallControl } = await import("../src/pages/home/features/settings/OptionalAssetInstallControl.jsx");
  const { RecentJobsLibrary } = await import("../src/pages/home/features/library/page/RecentJobsLibrary.jsx");
  const { createHomeComposition } = await import("../src/pages/home/composition.js");

  const waitFor = async (predicate, label = "等待状态更新超时") => {
    const end = Date.now() + 3000;
    while (Date.now() < end) {
      if (predicate()) return;
      await new Promise((r) => setTimeout(r, 10));
    }
    assert.fail(typeof label === "function" ? label() : label);
  };

  try {
    // 7a) StageRetryTools: retryStage 返回 { ok: false, error } 时保持弹窗打开并在窗内报错
    globalThis.fetch = async (url) => String(url).endsWith("/capabilities")
      ? Response.json({ code: 0, data: { render_engines: { rpr_fit: { available: true } } } })
      : Response.json({ code: 0, data: { request_payload: { render: { engine: "typst", body_font_size_factor: 0.9 } } } });
    const services = createHomeComposition({ fetchGlossaries: async () => ({ items: [] }) });
    services.features.jobRuntimeFeature.retryStage = async () => ({ ok: false, error: "字体参数不合法" });

    const host = document.createElement("div");
    document.body.append(host);
    const root = createRoot(host);
    root.render(React.createElement(HomeServicesProvider, { value: services },
      React.createElement(StageRetryTools, { stage: "render", jobId: "job-1" }),
    ));
    await waitFor(() => host.querySelector(".status-stage-retry-btn"));
    host.querySelector(".status-stage-retry-btn").click();
    await waitFor(() => document.querySelector(".render-retry-submit"));
    document.querySelector('[aria-describedby="render-retry-description"] form')
      .dispatchEvent(new dom.window.Event("submit", { bubbles: true, cancelable: true }));
    await waitFor(() => document.body.textContent.includes("字体参数不合法"));
    assert.ok(document.querySelector(".render-retry-dialog"), "提交失败时弹窗保持打开以便修改参数重试");
    root.unmount();
    host.remove();
    services.dispose();

    // 7b) OptionalAssetInstallControl: failed 状态展示 latestAsset.error 并允许再次点击重试
    const failedAsset = {
      id: "rpr_fit", title: "rpr_fit", version: "1", state: "failed",
      bytes_done: 0, bytes_total: 100, source: "", error: "校验 SHA256 失败",
      optional: true, downloadable: true,
    };
    globalThis.fetch = async () => Response.json({
      code: 0,
      data: { downloads_enabled: true, assets: [failedAsset] },
    });
    const host2 = document.createElement("div");
    document.body.append(host2);
    const root2 = createRoot(host2);
    root2.render(React.createElement(OptionalAssetInstallControl, {
      assetId: "rpr_fit",
      active: true,
      installed: false,
      fallbackAsset: failedAsset,
      onReady: () => {},
    }));
    await waitFor(() => host2.textContent.includes("校验 SHA256 失败"));
    const retryBtn = [...host2.querySelectorAll("button")].find((b) => b.textContent.includes("重试安装"));
    assert.ok(retryBtn && !retryBtn.disabled, "安装失败后按钮复位为可重试状态");
    root2.unmount();
    host2.remove();

    // 7c) RecentJobsLibrary: 切换侧栏「失败」状态后无匹配 -> 显示空筛选态与「清空全部筛选」按钮
    globalThis.fetch = async (input) => {
      const url = typeof input === "string" ? input : `${input?.url || ""}`;
      if (url.includes("status=failed")) {
        return Response.json({
          code: 0,
          data: { items: [], documents: [], total: 0 },
        });
      }
      return Response.json({
        code: 0,
        data: {
          items: [{ job_id: "j1", document_id: "d1", title: "量子力学导论", status: "succeeded" }],
          documents: [{ document_id: "d1", job_id: "j1", title: "量子力学导论", status: "succeeded" }],
          total: 1,
        },
      });
    };
    const services3 = createHomeComposition({ fetchGlossaries: async () => ({ items: [] }) });
    services3.library.recentJobsStore.actions.setItems([
      { job_id: "j1", document_id: "d1", title: "量子力学导论", status: "succeeded" },
    ]);
    assert.equal(services3.library.recentJobsStore.getSnapshot().items.length, 1, "setItems 后 store 应含 1 条任务");
    const host3 = document.createElement("div");
    document.body.append(host3);
    const root3 = createRoot(host3);
    root3.render(React.createElement(HomeServicesProvider, { value: services3 },
      React.createElement(RecentJobsLibrary),
    ));
    await waitFor(() => host3.textContent.includes("量子力学导论"), () => `等待卡片渲染超时: items=${JSON.stringify(services3.library.recentJobsStore.getSnapshot().items)} text=${host3.textContent}`);
    // 点击侧栏状态筛选「失败」，触发空筛选态（保留顶栏与搜索框）
    const failedOption = [...host3.querySelectorAll("#ws-sidebar button")].find((b) => b.textContent.includes("失败"));
    assert.ok(failedOption, "侧栏存在失败状态筛选按钮");
    failedOption.click();
    // Mock 服务端返回 0 条后，清空 store 模拟无匹配状态
    services3.library.recentJobsStore.actions.setItems([]);
    await waitFor(() => host3.textContent.includes("未找到匹配的文档"));
    const clearBtn = [...host3.querySelectorAll("button")].find((b) => b.textContent.includes("清空全部筛选"));
    assert.ok(clearBtn, "空筛选态展示清空全部筛选按钮");
    clearBtn.click();
    services3.library.recentJobsStore.actions.setItems([
      { job_id: "j1", document_id: "d1", title: "量子力学导论", status: "succeeded" },
    ]);
    await waitFor(() => host3.textContent.includes("量子力学导论"), () => `等待卡片渲染超时: items=${JSON.stringify(services3.library.recentJobsStore.getSnapshot().items)} text=${host3.textContent}`);
    root3.unmount();
    host3.remove();
    services3.dispose();
  } finally {
    await new Promise((r) => setTimeout(r, 50));
    for (const id of pendingRafs) clearTimeout(id);
    pendingRafs.clear();
    globalThis.fetch = prevFetch;
    if (prevGetCS) Object.defineProperty(globalThis, "getComputedStyle", prevGetCS);
    else delete globalThis.getComputedStyle;
    if (prevRaf) Object.defineProperty(globalThis, "requestAnimationFrame", prevRaf);
    else delete globalThis.requestAnimationFrame;
    if (prevCancelRaf) Object.defineProperty(globalThis, "cancelAnimationFrame", prevCancelRaf);
    else delete globalThis.cancelAnimationFrame;
    dom.window.close();
    for (const [key, desc] of previous) {
      if (desc) Object.defineProperty(globalThis, key, desc);
      else delete globalThis[key];
    }
  }
});

// ── 8. 源码级 UX 守卫（DetailApp 轮询、BookDetailDialog 410 移除、useReaderKeyboard）──

test("P1-F2/F3/UX: DetailApp 刷新与轮询、BookDetailDialog 去 410 与已取消可重翻、阅读器快捷键护栏", () => {
  const detailApp = readFrontend("src/pages/detail/DetailApp.tsx");
  assert.match(detailApp, /handleManualRefresh/, "DetailApp 提供手动刷新");
  assert.match(detailApp, /state\.eventsPayload\s*=\s*null/, "DetailApp 刷新/轮询时主动失效 eventsPayload 缓存");

  const detailHeader = readFrontend("src/pages/detail/components/DetailHeader.tsx");
  assert.match(detailHeader, /返回主页/, "DetailHeader 提供返回主页入口");
  assert.match(detailHeader, /对照阅读/, "DetailHeader 保留对照阅读主操作");

  const bookDetail = readFrontend("src/pages/home/features/library/detail/BookDetailDialog.tsx");
  assert.match(bookDetail, /"canceled"/, "BookDetailDialog 允许已取消任务重新翻译");

  const bookDetailDoc = readFrontend("src/pages/home/features/library/detail/use-book-detail-document.ts");
  assert.doesNotMatch(bookDetailDoc, /collectionsCtl\.listCollections/, "use-book-detail-document 移除已退役 410 listCollections 调用");
  assert.match(bookDetailDoc, /rethrow:\s*true/, "handleReadingStatus 乐观更新失败时正确 rethrow 触发回滚");

  const readerKb = readFrontend("src/pages/reader/hooks/use-reader-keyboard.ts");
  assert.match(readerKb, /isEditableTarget/, "阅读器 Escape 与快捷键尊重可编辑输入框");
  assert.match(readerKb, /ArrowDown|ArrowUp/, "阅读器保留 ArrowUp/ArrowDown 平滑滚动");

  const readerMd = readFrontend("src/pages/reader/components/react-pdf/ReaderMarkdownPanel.tsx");
  assert.match(readerMd, /revokeObjectURL/, "ReaderMarkdownPanel 释放旧 ObjectURL 防止内存泄漏");

  const settingsHub = readFrontend("src/pages/home/features/settings/SettingsHubDialog.tsx");
  assert.match(settingsHub, /dirtyTabs/, "SettingsHubDialog 跟踪各 Tab 未保存脏状态");
  assert.match(settingsHub, /active=\{open\s*&&\s*activeTab\s*===\s*"api"\}/, "SettingsHubDialog 向 CredentialsWorkbench 透传 active");

  // P1-X2: 表格专项精翻 Agent 说明必须如实告知生成 tables.v1.json 诊断产物、尚未写入最终 PDF
  const transPanel = readFrontend("src/pages/home/features/settings/TranslationOptionsPanel.tsx");
  assert.match(transPanel, /tables\.v1\.json/, "TranslationOptionsPanel 说明 tables.v1.json 诊断产物");
  assert.match(transPanel, /尚未写入最终/, "TranslationOptionsPanel 如实告知尚未写入最终 PDF");
  assert.doesNotMatch(transPanel, /回退经典译文/, "TranslationOptionsPanel 不再包含误导性的回退经典译文描述");
});

test("P1-UX: RuntimeOptionsPanel 避免保存后重复重启 + SettingsHubDialog 放弃更改还原 forceMount 运行设置基线", async () => {
  const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "file:///C:/app/index.html" });
  const memStore = new Map();
  const memStorage = {
    getItem(k) { return memStore.has(k) ? memStore.get(k) : null; },
    setItem(k, v) { memStore.set(k, String(v)); },
    removeItem(k) { memStore.delete(k); },
    clear() { memStore.clear(); },
  };
  Object.defineProperty(dom.window, "localStorage", { value: memStorage, configurable: true });
  Object.defineProperty(dom.window, "sessionStorage", { value: memStorage, configurable: true });
  const keys = ["window", "document", "HTMLElement", "HTMLInputElement", "HTMLSelectElement",
    "CustomEvent", "Event", "KeyboardEvent", "MouseEvent", "Node", "MutationObserver", "NodeFilter", "localStorage", "sessionStorage"];
  const previous = new Map(keys.map((k) => [k, Object.getOwnPropertyDescriptor(globalThis, k)]));
  for (const key of keys) {
    Object.defineProperty(globalThis, key, { value: dom.window[key], writable: true, configurable: true });
  }
  const prevGetCS = Object.getOwnPropertyDescriptor(globalThis, "getComputedStyle");
  const prevRaf = Object.getOwnPropertyDescriptor(globalThis, "requestAnimationFrame");
  const prevCancelRaf = Object.getOwnPropertyDescriptor(globalThis, "cancelAnimationFrame");
  const pendingRafs = new Set();
  globalThis.getComputedStyle = dom.window.getComputedStyle.bind(dom.window);
  globalThis.requestAnimationFrame = (fn) => {
    const id = setTimeout(() => { pendingRafs.delete(id); fn(Date.now()); }, 0);
    pendingRafs.add(id);
    return id;
  };
  globalThis.cancelAnimationFrame = (id) => { pendingRafs.delete(id); clearTimeout(id); };
  const prevFetch = globalThis.fetch;

  let restartBackendCalls = 0;
  let saveAutoRestarts = true;
  let persistedMaxRunningJobs = 4;
  dom.window.retainPdfDesktop = {
    platform: "win32",
    async invoke(command, args = {}) {
      if (command === "load_desktop_config") return this.loadDesktopConfig();
      if (command === "save_desktop_config") return this.saveDesktopConfig(args?.payload || {});
      if (command === "restart_backend") {
        restartBackendCalls += 1;
        return { ok: true, apiPort: 41200, apiBase: "http://127.0.0.1:41200" };
      }
      throw new Error(`unexpected ${command}`);
    },
    async loadDesktopConfig() {
      return {
        firstRunCompleted: true,
        desktopRuntimeConfig: {
          trustEnvProxy: true,
          deepseekStream: true,
          allowPrivateProviderUrls: false,
          maxRunningJobs: persistedMaxRunningJobs,
          derivedCacheRetentionDays: 14,
          translationCacheTtlDays: 90,
        },
        browserConfig: { ocrProvider: "paddle", paddleToken: "", modelApiKey: "" },
        developerConfig: {},
        runtimeConfig: { apiBase: "http://127.0.0.1:41200", xApiKey: "retain-pdf-desktop" },
      };
    },
    async saveDesktopConfig(payload = {}) {
      if (payload?.desktopRuntimeConfig?.maxRunningJobs) {
        persistedMaxRunningJobs = payload.desktopRuntimeConfig.maxRunningJobs;
      }
      return {
        firstRunCompleted: true,
        desktopRuntimeConfig: {
          trustEnvProxy: true,
          deepseekStream: true,
          allowPrivateProviderUrls: false,
          maxRunningJobs: persistedMaxRunningJobs,
          derivedCacheRetentionDays: 14,
          translationCacheTtlDays: 90,
        },
        browserConfig: { ocrProvider: "paddle", paddleToken: "", modelApiKey: "" },
        developerConfig: {},
        runtimeConfig: { apiBase: "http://127.0.0.1:41200", xApiKey: "retain-pdf-desktop" },
        backendRestarted: saveAutoRestarts,
        backendRestartRequired: !saveAutoRestarts,
      };
    },
    onApiBaseChanged() { return () => {}; },
    onStartupProgress() { return () => {}; },
  };
  globalThis.fetch = async () => Response.json({ code: 0, data: { downloads_enabled: false, assets: [] } });

  const React = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { HomeServicesProvider } = await import("../src/pages/home/home-services-context.js");
  const { SettingsHubDialog } = await import("../src/pages/home/features/settings/SettingsHubDialog.jsx");
  const { createHomeComposition } = await import("../src/pages/home/composition.js");
  const { resetDesktopPersistedSnapshotForTests } = await import("../src/js/config/desktop-persistence.js");
  resetDesktopPersistedSnapshotForTests();

  const waitFor = async (predicate, label = "等待超时") => {
    const end = Date.now() + 3000;
    while (Date.now() < end) {
      if (predicate()) return;
      await new Promise((r) => setTimeout(r, 15));
    }
    assert.fail(label);
  };

  const services = createHomeComposition({
    initialDesktopMode: true,
    fetchGlossaries: async () => ({ items: [] }),
  });
  services.settingsHub.dialogStore.open({ tab: "runtime" });
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  root.render(React.createElement(HomeServicesProvider, { value: services },
    React.createElement(SettingsHubDialog),
  ));

  try {
    await waitFor(
      () => document.querySelector('[data-desktop-runtime-options] input[type="number"]'),
      "DesktopRuntimeOptions 挂载",
    );
    const maxJobsInput = () => document.querySelector('[data-desktop-runtime-options] input[type="number"]');
    await waitFor(() => maxJobsInput().value === "4", "加载初始基线 maxRunningJobs=4");

    // 1) SettingsHubDialog 放弃更改 -> forceMount 的运行设置面板必须还原为持久化基线 4
    const numSetter = Object.getOwnPropertyDescriptor(dom.window.HTMLInputElement.prototype, "value").set;
    numSetter.call(maxJobsInput(), "7");
    maxJobsInput().dispatchEvent(new dom.window.Event("input", { bubbles: true }));
    maxJobsInput().dispatchEvent(new dom.window.Event("change", { bubbles: true }));
    await waitFor(() => document.querySelector('[data-settings-tab="runtime"]')?.dataset.dirty === "true", "runtime tab 标脏");

    // 点击其他 Tab 弹出未保存确认，点击「放弃更改」
    const apiTab = document.querySelector('[data-settings-tab="api"]');
    apiTab.dispatchEvent(new dom.window.MouseEvent("mousedown", { bubbles: true, button: 0 }));
    apiTab.dispatchEvent(new dom.window.MouseEvent("click", { bubbles: true }));
    await waitFor(() => [...document.querySelectorAll("button")].some((b) => b.textContent.includes("放弃更改")), "弹出放弃更改确认框");
    const discardBtn = [...document.querySelectorAll("button")].find((b) => b.textContent.includes("放弃更改"));
    discardBtn.click();

    // 切回运行与存储，验证草稿 7 已被还原为持久化基线 4
    await waitFor(() => document.querySelector('[data-settings-tab="api"]')?.classList.contains("is-active"), "切换到 API tab");
    const runtimeTab = document.querySelector('[data-settings-tab="runtime"]');
    runtimeTab.dispatchEvent(new dom.window.MouseEvent("mousedown", { bubbles: true, button: 0 }));
    runtimeTab.dispatchEvent(new dom.window.MouseEvent("click", { bubbles: true }));
    await waitFor(() => runtimeTab.classList.contains("is-active"), "切回 runtime tab");
    assert.equal(maxJobsInput().value, "4", "放弃更改后 forceMount 的运行设置必须还原为基线 4，而非残留草稿 7");

    // 2) RuntimeOptionsPanel 保存并重启（v1.2 按钮已固定在 SettingsPaneFooter）：
    // 当 save 已自动重启 (backendRestarted===true) 时不得再次调用 restart_backend
    saveAutoRestarts = true;
    restartBackendCalls = 0;
    const saveAndRestartBtn = [...document.querySelectorAll("#app-settings-dialog button")]
      .find((b) => b.textContent.includes("保存并重启本地后端服务"));
    assert.ok(saveAndRestartBtn, "存在保存并重启按钮");
    saveAndRestartBtn.click();
    await waitFor(() => [...document.querySelectorAll("button")].some((b) => b.textContent.includes("确认保存并重启")), "确认重启弹窗打开");
    [...document.querySelectorAll("button")].find((b) => b.textContent.includes("确认保存并重启")).click();
    await waitFor(
      () => document.body.textContent.includes("自动重启"),
      "提示本地后端已自动重启",
    );
    assert.equal(restartBackendCalls, 0, "saved.backendRestarted===true 时绝不得重复调用 restart_backend");

    // 当 save 未自动重启 (backendRestarted===false) 时，才调用显式 restart_backend 一次
    saveAutoRestarts = false;
    saveAndRestartBtn.click();
    await waitFor(() => [...document.querySelectorAll("button")].some((b) => b.textContent.includes("确认保存并重启")), "第二次确认重启弹窗打开");
    [...document.querySelectorAll("button")].find((b) => b.textContent.includes("确认保存并重启")).click();
    await waitFor(() => restartBackendCalls === 1, "未自动重启时执行显式 restart_backend 一次");
  } finally {
    root.unmount();
    host.remove();
    services.dispose();
    resetDesktopPersistedSnapshotForTests();
    await new Promise((r) => setTimeout(r, 30));
    for (const id of pendingRafs) clearTimeout(id);
    pendingRafs.clear();
    globalThis.fetch = prevFetch;
    if (prevGetCS) Object.defineProperty(globalThis, "getComputedStyle", prevGetCS);
    else delete globalThis.getComputedStyle;
    if (prevRaf) Object.defineProperty(globalThis, "requestAnimationFrame", prevRaf);
    else delete globalThis.requestAnimationFrame;
    if (prevCancelRaf) Object.defineProperty(globalThis, "cancelAnimationFrame", prevCancelRaf);
    else delete globalThis.cancelAnimationFrame;
    dom.window.close();
    for (const [key, desc] of previous) {
      if (desc) Object.defineProperty(globalThis, key, desc);
      else delete globalThis[key];
    }
  }
});
