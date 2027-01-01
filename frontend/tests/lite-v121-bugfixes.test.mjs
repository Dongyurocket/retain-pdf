import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { JSDOM } from "jsdom";

const FRONTEND_ROOT = fileURLToPath(new URL("..", import.meta.url));

function setupDom() {
  const dom = new JSDOM("<!doctype html><html><body></body></html>", {
    url: "http://localhost/index.html?mock=parallel",
  });
  const keys = [
    "window", "document", "HTMLElement", "HTMLInputElement", "HTMLSelectElement",
    "CustomEvent", "Event", "KeyboardEvent", "MouseEvent", "Node", "MutationObserver", "NodeFilter",
  ];
  const saved = new Map(keys.map((k) => [k, Object.getOwnPropertyDescriptor(globalThis, k)]));
  for (const k of keys) {
    Object.defineProperty(globalThis, k, { value: dom.window[k] ?? dom.window, writable: true, configurable: true });
  }
  const prevRaf = globalThis.requestAnimationFrame;
  const prevCancelRaf = globalThis.cancelAnimationFrame;
  const prevCS = globalThis.getComputedStyle;
  globalThis.requestAnimationFrame = (fn) => setTimeout(() => fn(0), 0);
  globalThis.cancelAnimationFrame = (id) => clearTimeout(id);
  globalThis.getComputedStyle = dom.window.getComputedStyle.bind(dom.window);
  globalThis.IS_REACT_ACT_ENVIRONMENT = false;
  return {
    dom,
    cleanup() {
      dom.window.close();
      for (const [k, desc] of saved) {
        if (desc) Object.defineProperty(globalThis, k, desc);
        else delete globalThis[k];
      }
      globalThis.requestAnimationFrame = prevRaf;
      globalThis.cancelAnimationFrame = prevCancelRaf;
      globalThis.getComputedStyle = prevCS;
    },
  };
}

test("v1.2.1 #1: 已保存 Paddle/DeepSeek 凭据未检测时显示「已配置」，未填时显示「未配置」", async () => {
  const env = setupDom();
  try {
    const React = await import("react");
    const { createRoot } = await import("react-dom/client");
    const { createHomeComposition } = await import("../src/pages/home/composition.js");
    const { HomeServicesProvider } = await import("../src/pages/home/home-services-context.js");
    const { OcrProviderPanels } = await import("../src/pages/home/features/credentials/OcrProviderPanels.jsx");
    const { DeepSeekPanel } = await import("../src/pages/home/features/credentials/DeepSeekPanel.jsx");

    const services = createHomeComposition({
      fetchGlossaries: async () => ({ items: [] }),
      loadPersistedDeveloperConfig: () => ({}),
      loadPersistedBrowserConfig: () => ({
        ocrProvider: "paddle",
        paddleToken: "saved-paddle-token",
        modelApiKey: "saved-deepseek-key",
      }),
    });
    services.ports.credentialsStatePort.setCredentials({
      ocrProvider: "paddle",
      paddleToken: "saved-paddle-token",
      modelApiKey: "saved-deepseek-key",
    });

    const host = env.dom.window.document.createElement("div");
    env.dom.window.document.body.appendChild(host);
    const root = createRoot(host);
    globalThis.IS_REACT_ACT_ENVIRONMENT = true;
    await React.act(async () => {
      root.render(
        React.createElement(
          HomeServicesProvider,
          { value: services },
          React.createElement(React.Fragment, null,
            React.createElement(OcrProviderPanels, { active: false }),
            React.createElement(DeepSeekPanel),
          ),
        ),
      );
    });

    const paddleBadge = env.dom.window.document.getElementById("browser-paddle-validation");
    const deepSeekBadge = env.dom.window.document.getElementById("browser-deepseek-validation");
    assert.ok(paddleBadge?.textContent?.includes("已配置"), `Paddle 应显示已配置，实际: ${paddleBadge?.textContent}`);
    assert.ok(paddleBadge?.classList.contains("is-configured"), "Paddle 徽标应带 is-configured");
    assert.ok(deepSeekBadge?.textContent?.includes("已配置"), `DeepSeek 应显示已配置，实际: ${deepSeekBadge?.textContent}`);
    assert.ok(deepSeekBadge?.classList.contains("is-configured"), "DeepSeek 徽标应带 is-configured");

    // 清空凭据后恢复显示「未配置」
    await React.act(async () => {
      services.ports.credentialsStatePort.setCredentials({
        ocrProvider: "paddle",
        paddleToken: "",
        modelApiKey: "",
      });
    });
    const paddleAfter = env.dom.window.document.getElementById("browser-paddle-validation");
    const deepSeekAfter = env.dom.window.document.getElementById("browser-deepseek-validation");
    assert.ok(paddleAfter?.textContent?.includes("未配置"), `清空 Paddle 凭据后应显示未配置，实际: ${paddleAfter?.textContent}`);
    assert.ok(deepSeekAfter?.textContent?.includes("未配置"), `清空 DeepSeek 密钥后应显示未配置，实际: ${deepSeekAfter?.textContent}`);

    await React.act(async () => {
      root.unmount();
    });
    services.dispose();
  } finally {
    env.cleanup();
  }
});

test("v1.2.1 #2: 编译后 CSS 必含任务详情/术语表/阅读器所有滚动容器声明（防止 Tailwind v4 @utility 丢声明）", () => {
  const homeCss = readFileSync(join(FRONTEND_ROOT, "dist/css/home.css"), "utf-8");
  const readerCss = readFileSync(join(FRONTEND_ROOT, "dist/css/reader.css"), "utf-8");
  const readerLegacyCss = readFileSync(join(FRONTEND_ROOT, "dist/css/reader-legacy.css"), "utf-8");

  assert.match(homeCss, /\.detail-tab-panel\{[^}]*(?:overflow-y:\s*auto|overflow:\s*(?:hidden\s+)?auto)/, "home.css 必须保留 .detail-tab-panel 垂直滚动");
  assert.match(homeCss, /\.glossary-editor-scroll\{[^}]*(?:overflow-y:\s*auto|overflow:\s*(?:hidden\s+)?auto)/, "home.css 必须保留 .glossary-editor-scroll 垂直滚动");
  assert.match(homeCss, /\.recent-jobs-sidebar-body\{[^}]*(?:overflow-y:\s*auto|overflow:\s*(?:hidden\s+)?auto)/, "home.css 必须保留 .recent-jobs-sidebar-body 垂直滚动");
  assert.match(readerCss, /\.reader-markdown\{[^}]*(?:overflow-y:\s*auto|overflow:\s*(?:hidden\s+)?auto)/, "reader.css 必须保留 .reader-markdown 滚动");
  assert.match(readerLegacyCss, /\.reader-annotations-panel\{[^}]*(?:overflow-y:\s*auto|overflow:\s*(?:hidden\s+)?auto)/, "reader-legacy.css 必须保留 .reader-annotations-panel 滚动");
});

test("v1.2.1 #4: mergeBookDetailPayloadWithLive 与 BookDetailDialog 在任务完成时立即同步退出「翻译中」并显示「对照阅读」", async () => {
  const { mergeBookDetailPayloadWithLive } = await import(
    "../src/pages/home/features/library/detail/use-book-detail-live-item.js"
  );

  // 1) 书架 live 行到达终态时，不得被打开弹窗时的旧 running payloadItem 覆盖
  const merged = mergeBookDetailPayloadWithLive(
    { document_id: "doc-1", job_id: "job-1", status: "running", stage: "translate", title: "Paper" },
    { document_id: "doc-1", job_id: "job-1", status: "succeeded", stage: "done", display_stage: "done", title: "Paper" },
  );
  assert.equal(merged.status, "succeeded", "live 的终态 succeeded 必须覆盖旧的 running payload");
  assert.equal(merged.stage, "done");

  // 2) BookDetailDialog 打开于 running 态，随后 statusCard.store 推入终态 succeeded -> 立即退出翻译中并露出对照阅读
  const env = setupDom();
  try {
    const React = await import("react");
    const { createRoot } = await import("react-dom/client");
    const { createHomeComposition } = await import("../src/pages/home/composition.js");
    const { HomeServicesProvider } = await import("../src/pages/home/home-services-context.js");
    const { BookDetailDialog } = await import("../src/pages/home/features/library/detail/BookDetailDialog.jsx");

    const services = createHomeComposition({
      fetchGlossaries: async () => ({ items: [] }),
      loadPersistedDeveloperConfig: () => ({}),
      loadPersistedBrowserConfig: () => ({}),
    });

    const runningItem = {
      document_id: "doc-sync-1",
      job_id: "job-sync-1",
      active_job_id: "job-sync-1",
      title: "Aeroacoustics Paper",
      status: "running",
      stage: "translate",
      display_stage: "translate",
      library_only: false,
    };
    services.library.recentJobsStore.actions.setItems([runningItem]);
    services.bookDetail.dialogStore.open(runningItem);
    services.statusCard.store.actions.setSnapshot({
      jobId: "job-sync-1",
      status: "running",
      job: runningItem,
    });

    const host = env.dom.window.document.createElement("div");
    env.dom.window.document.body.appendChild(host);
    const root = createRoot(host);
    root.render(
      React.createElement(HomeServicesProvider, { value: services }, React.createElement(BookDetailDialog)),
    );
    await new Promise((r) => setTimeout(r, 40));

    assert.equal(env.dom.window.document.getElementById("book-detail-compare-btn"), null, "翻译中时暂不显示对照阅读");

    // 模拟 statusCard 轮询到完成态（即使 recentJobsStore 和 payloadItem 尚未刷新）
    services.statusCard.store.actions.setSnapshot({
      jobId: "job-sync-1",
      status: "succeeded",
      job: { ...runningItem, status: "succeeded", stage: "done", display_stage: "done" },
    });
    await new Promise((r) => setTimeout(r, 60));

    const dlg = env.dom.window.document.getElementById("book-detail-dialog");
    assert.ok(dlg, "详情弹窗仍在打开状态");
    assert.ok(
      dlg.querySelector(".book-detail-status")?.textContent?.includes("已完成"),
      `完成后外层状态应立即切换为「已完成」，实际: ${dlg.querySelector(".book-detail-status")?.textContent}`,
    );
    assert.ok(
      env.dom.window.document.getElementById("book-detail-compare-btn"),
      "完成后左侧应立即出现「对照阅读」按钮",
    );
    assert.ok(
      !dlg.textContent?.includes("翻译进行中，进度在本 Tab 内自动刷新"),
      "完成后底部不应再残留「翻译进行中」提示",
    );

    root.unmount();
    services.dispose();
  } finally {
    env.cleanup();
  }
});
