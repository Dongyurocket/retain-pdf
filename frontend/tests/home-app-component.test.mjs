import test from "node:test";
import assert from "node:assert/strict";
import { JSDOM } from "jsdom";

// HomeApp(Phase 3a:app-shell / upload / workflow 三域 React 骨架)组件级测试。
// 校验:DOM 契约 id 逐一存在、idle 复位链落 store、工作流对话框开合的
// APP_EVENTS 契约(蓝图风险 5)、错误盒 setText 通道、页码区间约束、
// 状态区可见性 → 对话框模式同步、3b 回调桥接口定型。

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://localhost/index.html" });
for (const key of ["window", "document", "HTMLElement", "HTMLInputElement", "CustomEvent", "Event", "KeyboardEvent", "MouseEvent", "Node", "MutationObserver", "NodeFilter"]) {
  Object.defineProperty(globalThis, key, {
    value: dom.window[key] ?? dom.window,
    writable: true,
    configurable: true,
  });
}
globalThis.window = dom.window;
globalThis.requestAnimationFrame = (callback) => setTimeout(() => callback(0), 0);
// Radix Presence/Tabs(阶段 B 引入)在 jsdom 下需要 cancelAnimationFrame
// (TabsContent 的 mount 动画计时器清理)和 getComputedStyle(Presence 读取
// animation-name 判断退场动画是否结束)——jsdom 的 window 上有实现,只是没有
// 像 requestAnimationFrame 一样被复制到裸 global 上,这里一并补上。
globalThis.cancelAnimationFrame = (id) => clearTimeout(id);
globalThis.getComputedStyle = dom.window.getComputedStyle.bind(dom.window);
globalThis.IS_REACT_ACT_ENVIRONMENT = false;

const { createRoot } = await import("react-dom/client");
const React = await import("react");
const { createHomeComposition } = await import("../src/pages/home/composition.js");
const { HomeApp } = await import("../src/pages/home/HomeApp.jsx");
const { APP_EVENTS } = await import("../src/js/contracts/app-contract.js");

function wait(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function waitFor(predicate, description) {
  const deadline = Date.now() + 3000;
  while (Date.now() < deadline) {
    if (predicate()) {
      return;
    }
    await wait(15);
  }
  assert.fail(`等待超时：${description}`);
}

function byId(id) {
  return dom.window.document.getElementById(id);
}

function click(element) {
  // Radix Tabs 的 Trigger 激活逻辑挂在 onMouseDown(不是 onClick)——
  // LibraryTopTabs(分类改造)是本文件第一处 Radix Tabs,补上 mousedown 让
  // 模拟点击贴近真实交互(同 status-detail-dialog-component.test.mjs 的
  // 既有先例),对纯 <button> 元素无影响。
  element.dispatchEvent(new dom.window.MouseEvent("mousedown", { bubbles: true, button: 0 }));
  element.dispatchEvent(new dom.window.MouseEvent("click", { bubbles: true }));
}

// 控制端输入:绕开 React 的 value 追踪,用原生 setter 写入再冒泡 input
function typeInput(element, value) {
  const setter = Object.getOwnPropertyDescriptor(dom.window.HTMLInputElement.prototype, "value").set;
  setter.call(element, value);
  element.dispatchEvent(new dom.window.Event("input", { bubbles: true }));
}

function createServices() {
  return createHomeComposition({
    fetchGlossaries: async () => ({
      items: [{ glossary_id: "g-1", name: "术语表甲", entry_count: 3 }],
    }),
    loadPersistedDeveloperConfig: () => ({}),
    loadPersistedBrowserConfig: () => ({}),
  });
}

test("HomeApp：契约 id、idle 链、工作流对话框事件契约与交互", async () => {
  const host = dom.window.document.createElement("div");
  host.id = "home-root";
  dom.window.document.body.appendChild(host);

  const services = createServices();
  services.initialize();

  const events = { open: 0, close: 0 };
  dom.window.document.addEventListener(APP_EVENTS.openTranslationWorkflow, () => { events.open += 1; });
  dom.window.document.addEventListener(APP_EVENTS.closeTranslationWorkflow, () => { events.close += 1; });

  const root = createRoot(host);
  root.render(React.createElement(HomeApp, { services }));
  await waitFor(() => byId("app-shell"), "HomeApp 首帧渲染");
  // React 18 的 useSyncExternalStore 订阅落在 passive effect 里；首帧 DOM
  // 提交（上面的 waitFor 已满足）与订阅真正生效之间有一拍时间差——jsdom 下
  // 没有 act() 自动 flush passive effects，这里让出一个宏任务，确保
  // dialog/statusArea 等 store 的订阅已建立，避免下面的首次交互在订阅生效
  // 前触发 store 变更而被错过（表现为「工作流对话框打开」等待超时）。
  await wait(0);

  // ---- DOM 契约:顶层 + 常驻挂载区块逐一存在 ----
  // 注意:"translation-workflow-dialog"及其内部整个 job-form 家族(job-form/
  // ocr_provider/.../status-section/job-status-card)、"app-update-dialog"/
  // "app-update-status"/"app-update-check-btn"、"page-range-dialog"及其内部
  // 契约 id 都不在这个列表里——阶段 C(shadcn 改造)后 TranslationWorkflowDialog/
  // SettingsHubDialog/AppUpdateBanner/PageRangeDialog 换成 Radix Dialog,不
  // forceMount Content,这些 id 挂在各自 Content 子树下,只有对应对话框被
  // 打开过之后才存在于 DOM(此前原生 <dialog> 或 bespoke <div> 是常驻挂载,
  // 只是显示态切换)。它们的存在性挪到下面分别打开对话框后再断言。
  const contractIds = [
    // app-shell
    "app-shell", "developer-btn", "open-output-btn",
    // library 骨架(3b 占位)——load-more-jobs-btn 已被真分页控件(library-pagination)
    // 取代,分页控件只在总数 > 一页时渲染,不在常驻契约清单里。
    "library-view", "recent-jobs-scroll-body", "recent-jobs-summary", "recent-jobs-empty",
    "library-grid", "recent-jobs-list", "open-query-btn", "library-search-input",
    "library-add-pdf-btn", "app-settings-btn",
  ];
  for (const id of contractIds) {
    assert.ok(byId(id), `契约 id 缺失：#${id}`);
  }

  // ---- app-update-* 三个契约 id:"app-update-btn" 挂在 SettingsHubDialog
  //      Content 下(TabsPrimitive.Content 的 forceMount 让"更新"tab 面板即使
  //      非激活也常驻挂载,只是 hidden),打开设置对话框即存在;
  //      "app-update-dialog"/"app-update-status"/"app-update-check-btn" 则是
  //      AppUpdateBanner 自己的详情 dialog 内容(阶段 C 换血后不
  //      forceMount),还需要点一次"检查更新"按钮才会挂载。 ----
  click(byId("app-settings-btn"));
  await waitFor(() => byId("app-update-btn"), "设置对话框打开后 app-update-btn 挂载");
  click(byId("app-update-btn"));
  await waitFor(() => byId("app-update-dialog"), "点击检查更新后 app-update-dialog 挂载");
  for (const id of ["app-update-status", "app-update-check-btn"]) {
    assert.ok(byId(id), `契约 id 缺失：#${id}`);
  }
  services.settingsHub.dialogStore.close();
  await waitFor(() => byId("app-update-dialog") === null, "关闭设置对话框");

  // ---- 打开:添加按钮 → dispatch openTranslationWorkflow → 对话框开(第一次
  //      打开,同时挂载 job-form 家族 + job-status-card 契约 id) ----
  assert.equal(byId("translation-workflow-dialog"), null, "初始未打开时不挂载");
  click(byId("library-add-pdf-btn"));
  await waitFor(() => byId("translation-workflow-dialog") !== null, "工作流对话框打开");
  let dialog = byId("translation-workflow-dialog");
  assert.equal(events.open, 1, "打开必须经 APP_EVENTS.openTranslationWorkflow(3b 刷新挂起依赖)");
  assert.equal(dialog.dataset.open, "1");
  assert.equal(dialog.classList.contains("is-upload-mode"), true);
  assert.equal(byId("translation-workflow-title").textContent, "添加 PDF");
  assert.equal(dom.window.document.documentElement.classList.contains("translation-workflow-open"), true);
  await waitFor(() => byId("library-add-pdf-btn").getAttribute("aria-expanded") === "true", "触发按钮 aria 同步");
  assert.equal(byId("library-add-pdf-btn").dataset.workflowOpen, "1");

  // ---- job-form 家族 + status 区占位契约 id(挂在工作流对话框内部,只有打开
  //      过才存在于 DOM) ----
  const workflowContractIds = [
    "translation-workflow-close-btn", "job-warning",
    "job-form", "ocr_provider", "paddle_token", "api_key",
    "file", "upload-fill", "credential-gate", "credential-gate-title", "credential-gate-help", "credential-gate-action",
    "upload-glyph", "file-label", "upload-help", "upload-status", "upload-progress-panel", "upload-progress-text",
    "inline-page-range", "page-range-start", "page-range-end", "translation-budget-note",
    "upload-action-slot", "page-range-btn", "submit-btn", "error-box-inline",
    "status-section", "job-status-card",
  ];
  for (const id of workflowContractIds) {
    assert.ok(byId(id), `契约 id 缺失：#${id}`);
  }

  // ---- 专业翻译对话框(PageRangeDialog,阶段 C 收官批换 Radix,不
  //      forceMount,只有点开过才挂载于 DOM):点击 #page-range-btn 打开,
  //      契约 id 逐一存在,关闭按钮点击后卸载。背板点击/Esc 的纯关闭语义
  //      统一(顺手修的真实 bug:原来背板点击会触发 applyPageRanges(),Esc
  //      走另一条只清 flag 的路径,两者不一致)靠 fresh Playwright 实测验证——
  //      jsdom 下 Radix DismissableLayer 的 outside-pointerdown 检测不可靠,
  //      同其余已迁移对话框的既有测试先例(credentials-dialog-component.test.mjs
  //      等同样只在这里测挂载/关闭按钮,不测背板/Esc)。 ----
  assert.equal(byId("page-range-dialog"), null, "初始未打开时不挂载");
  click(byId("page-range-btn"));
  await waitFor(() => byId("page-range-dialog") !== null, "专业翻译对话框打开");
  for (const id of [
    "page-range-title", "page-range-limit-text", "job-glossary-id",
    "page-range-close-btn", "page-range-clear-btn", "page-range-apply-btn",
  ]) {
    assert.ok(byId(id), `契约 id 缺失：#${id}`);
  }
  click(byId("page-range-close-btn"));
  await waitFor(() => byId("page-range-dialog") === null, "关闭按钮点击后对话框卸载");

  // ---- idle 复位链:上传瓦片回到默认态,提交按钮置灰 ----
  assert.equal(byId("file-label").textContent, "点击选择文件或拖到这里");
  assert.equal(byId("upload-help").textContent, "选择 PDF 后，可直接翻译或仅收藏到书架。");
  assert.equal(byId("submit-btn").disabled, true);
  assert.equal(byId("submit-btn").textContent, "直接翻译");
  assert.equal(byId("job-warning").classList.contains("hidden"), true);
  assert.equal(byId("status-section").classList.contains("hidden"), true);

  // ---- setText("error-box") 通道:inline-error-box 显隐(对话框仍处于打开
  //      状态,元素挂载中) ----
  services.bridge.setText("error-box", "上传通道异常");
  await waitFor(() => byId("error-box-inline").classList.contains("hidden") === false, "错误盒显示");
  assert.match(byId("error-box-inline").textContent, /上传通道异常/);
  services.bridge.setText("error-box", "-");
  await waitFor(() => byId("error-box-inline").classList.contains("hidden") === true, "错误盒隐藏");

  // ---- 页码区间:上传态就位后可见,输入过程中不中断打字,失焦后约束越界 ----
  services.ports.uploadStatePort.setUpload({ uploadId: "u-1", uploadedPageCount: 10 });
  services.features.uploadFeature.renderPageRangeSummary();
  await waitFor(() => byId("inline-page-range").classList.contains("hidden") === false, "页码区间显示");
  typeInput(byId("page-range-start"), "99");
  assert.equal(byId("page-range-start").value, "99", "输入期间不强制改写，避免打断两位数/退格编辑");
  byId("page-range-start").dispatchEvent(new dom.window.FocusEvent("focusout", { bubbles: true }));
  await waitFor(() => byId("page-range-start").value === "10", "失焦后起始页被约束到总页数");

  // ---- 状态区可见性 → 对话框模式同步(statusAreaVisibilityChanged 契约,
  //      对话框全程保持打开,不需要重新点击"添加") ----
  services.bridge.setWorkflowSections({ job_id: "job-1", status: "running" });
  await waitFor(() => byId("status-section").classList.contains("hidden") === false, "状态区显示");
  await waitFor(() => dialog.classList.contains("is-status-mode"), "对话框切到状态模式");
  assert.equal(byId("translation-workflow-title").textContent, "任务进度");
  services.bridge.setWorkflowSections(null);
  await waitFor(() => byId("status-section").classList.contains("hidden") === true, "状态区隐藏");
  await waitFor(() => dialog.classList.contains("is-upload-mode"), "对话框回到上传模式");

  // ---- 状态模式下点 × = 一次点击直接关闭(不再是两段式:不 returnHome、不
  //      弹回上传表单;中止任务由 StatusCard 的"取消任务"按钮负责) ----
  services.bridge.setWorkflowSections({ job_id: "job-2", status: "running" });
  await waitFor(() => dialog.classList.contains("is-status-mode"), "回到状态模式");
  let returnHomeCount = 0;
  dom.window.document.addEventListener(APP_EVENTS.returnHome, () => { returnHomeCount += 1; });
  const closesBefore = events.close;
  click(byId("translation-workflow-close-btn"));
  await waitFor(() => byId("translation-workflow-dialog") === null, "状态模式点 × 直接关闭对话框");
  assert.equal(returnHomeCount, 0, "状态模式关闭不应再走 returnHome(两段式已废除)");
  assert.equal(events.close, closesBefore + 1, "状态模式关闭应 dispatch 一次 closeTranslationWorkflow");
  assert.equal(dom.window.document.documentElement.classList.contains("translation-workflow-open"), false);

  // ---- Escape 关闭路径(重新打开→Escape,验证 Escape 也一次到位、且经
  //      closeTranslationWorkflow 事件,3b 库刷新恢复依赖) ----
  click(byId("library-add-pdf-btn"));
  await waitFor(() => byId("translation-workflow-dialog") !== null, "再次打开(上传态)");
  dom.window.document.dispatchEvent(new dom.window.KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
  await waitFor(() => byId("translation-workflow-dialog") === null, "Escape 关闭对话框");
  assert.equal(events.close, closesBefore + 2, "Escape 关闭必须经 APP_EVENTS.closeTranslationWorkflow");

  // ---- 关闭按钮路径(重新打开后走关闭按钮;顺带验证 openUpload 的会话复位) ----
  click(byId("library-add-pdf-btn"));
  await waitFor(() => byId("translation-workflow-dialog") !== null, "再次打开");
  // openUpload 会复位上传会话(uploadId 清空)
  assert.equal(services.ports.uploadStatePort.getSnapshot().uploadId, "");
  dialog = byId("translation-workflow-dialog");
  click(byId("translation-workflow-close-btn"));
  await waitFor(() => byId("translation-workflow-dialog") === null, "关闭按钮关闭对话框");
  assert.equal(events.close, closesBefore + 3);

  root.unmount();
  services.dispose();
  host.remove();
});

test("HomeApp：RetainPDF Lite 仅保留任务历史主导航，移除合集/收藏/AI问答/全库检索并安全回退旧状态", async () => {
  const { normalizeHomeTab } = await import("../src/pages/home/features/library/page/useHomeReturnRestore.js");
  assert.equal(normalizeHomeTab("ask"), "library");
  assert.equal(normalizeHomeTab("favorites"), "library");
  assert.equal(normalizeHomeTab("categories"), "library");
  assert.equal(normalizeHomeTab("", "#ask"), "library");
  assert.equal(normalizeHomeTab("", "#favorites"), "library");
  assert.equal(normalizeHomeTab("", "#categories"), "library");
  assert.equal(normalizeHomeTab("", "#search"), "library");

  // 模拟旧返回态指向已移除的 ask tab → 挂载后自动落回任务历史
  dom.window.sessionStorage.setItem("retainpdf.home.return-state.v1", JSON.stringify({
    activeTab: "ask",
    libraryScrollTop: 0,
    panelScrollTop: 0,
    windowScrollY: 0,
    ts: Date.now(),
  }));

  const host = dom.window.document.createElement("div");
  host.id = "home-root-lite";
  dom.window.document.body.appendChild(host);

  const services = createServices();
  services.initialize();

  const root = createRoot(host);
  root.render(React.createElement(HomeApp, { services }));
  await waitFor(() => byId("app-shell"), "HomeApp 首帧渲染");
  await wait(0);

  assert.match(dom.window.document.querySelector(".ws-brand")?.textContent || "", /RetainPDF.*Lite/);
  assert.equal(byId("library-top-tab-library"), null, "v1.2 移除冗余顶部单标签栏");
  assert.equal(byId("library-top-tab-categories"), null, "已移除合集 tab");
  assert.equal(byId("library-top-tab-favorites"), null, "已移除收藏 tab");
  assert.equal(byId("library-top-tab-ask"), null, "已移除 AI 问答 tab");
  assert.ok(byId("library-view"), "默认落在任务历史视图");
  assert.ok(byId("ws-sidebar"), "挂载统一工作台左侧导航栏");
  assert.ok(byId("library-add-pdf-btn"), "保留新建翻译主按钮");
  assert.ok(byId("app-settings-btn"), "保留设置入口按钮");
  assert.equal(byId("categories-view"), null, "不挂载合集视图");
  assert.equal(byId("favorites-view"), null, "不挂载收藏视图");
  assert.equal(byId("home-ask-view"), null, "不挂载 AI 问答视图");
  assert.equal(dom.window.document.querySelector("library-search-island"), null, "已移除跨书全文检索浮层");
  assert.ok(byId("library-search-input"), "保留任务历史筛选输入框");

  root.unmount();
  services.dispose();
  host.remove();
});

test("HomeApp：3b 回调桥接口定型(蓝图 §4)", () => {
  const services = createServices();
  // mountJobRuntimeFeature / status-detail / credentials 接线所需的回调名
  const bridgeContract = [
    "setText",
    "setWorkflowSections",
    "setLinearProgress",
    "updateActionButtons",
    "renderPageRangeSummary",
    "resetUploadProgress",
    "resetUploadedFile",
    "applyWorkflowMode",
    "updateJobWarning",
    "resetEventsList",
    "activateDetailTab",
    "setSubmitBusy",
    "submitForm",
  ];
  for (const name of bridgeContract) {
    assert.equal(typeof services.bridge[name], "function", `bridge.${name} 缺失`);
  }
  // 3b workflow-open-port 注入口
  assert.equal(typeof services.workflowDialog.isOpen, "function");
  assert.equal(services.workflowDialog.isOpen(), false);
  services.dispose();
});
