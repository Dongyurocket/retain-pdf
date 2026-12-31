import test from "node:test";
import assert from "node:assert/strict";
import { JSDOM } from "jsdom";

// RetainPDF Lite：旧阅读器 AI 问答已退役——不自动恢复历史会话，不调用远端问答，不回退本地 Markdown 检索。

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://localhost/" });
for (const k of ["window", "document", "HTMLElement", "CustomEvent", "Event", "Node", "MutationObserver"]) {
  Object.defineProperty(globalThis, k, { value: dom.window[k] ?? dom.window, writable: true, configurable: true });
}
globalThis.window = dom.window;
globalThis.requestAnimationFrame = (cb) => setTimeout(() => cb(0), 0);
globalThis.cancelAnimationFrame = (id) => clearTimeout(id);
globalThis.getComputedStyle = dom.window.getComputedStyle.bind(dom.window);
globalThis.IS_REACT_ACT_ENVIRONMENT = false;

const { createRoot } = await import("react-dom/client");
const React = await import("react");
const { ReaderAiChat } = await import("../src/pages/reader/legacy/components/ReaderAiChat.jsx");
const { READER_AI_RETIRED_MESSAGE } = await import("../src/pages/reader/legacy/ai/use-reader-ai-chat.js");

function wait(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function waitFor(predicate, description) {
  const deadline = Date.now() + 3000;
  while (Date.now() < deadline) {
    if (predicate()) return;
    await wait(15);
  }
  assert.fail(`等待超时:${description}`);
}

const documentRef = dom.window.document;
const chatHost = documentRef.createElement("div");
documentRef.body.appendChild(chatHost);
const chatRoot = createRoot(chatHost);

test("Lite 退役：ReaderAiChat 呈禁用态，不自动恢复历史，不触发远端问答或本地 Markdown 回退", async () => {
  let remoteCalled = 0;
  let fallbackCalled = 0;
  let historyLoadCalled = 0;
  const controllerRef = { current: null };

  chatRoot.render(React.createElement(ReaderAiChat, {
    controllerRef,
    ports: {
      jobId: "job-conv",
      historyStore: {
        load: () => { historyLoadCalled += 1; return { messages: [{ role: "user", text: "旧消息" }], history: [] }; },
        save() {},
        clear() {},
        listSessions: () => [{ id: "s1", title: "旧会话", active: true }],
        activeSessionId: () => "s1",
      },
      remoteAnswerer: {
        ensureLoaded: async () => { remoteCalled += 1; return true; },
        answer: async () => { remoteCalled += 1; throw new Error("502 provider failed"); },
      },
      fallbackAnswerer: {
        ensureLoaded: async () => { fallbackCalled += 1; return true; },
        answer: async () => { fallbackCalled += 1; return { answer: "Local fallback", citations: [] }; },
      },
    },
  }));

  await waitFor(() => controllerRef.current !== null, "ReaderAiChat 挂载");
  await wait(40);

  assert.equal(documentRef.getElementById("reader-ai-status")?.textContent, READER_AI_RETIRED_MESSAGE);
  assert.equal(documentRef.getElementById("reader-ai-input")?.disabled, true);
  assert.equal(historyLoadCalled, 0, "不得自动恢复本地 AI 会话");
  assert.equal(remoteCalled, 0, "不得发起远端问答请求");
  assert.equal(fallbackCalled, 0, "不得触发本地 Markdown 检索回退");

  const result = await controllerRef.current.submit("任意问题");
  assert.equal(result, null);
  assert.equal(remoteCalled, 0);
  assert.equal(fallbackCalled, 0);
});
