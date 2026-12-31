import test from "node:test";
import assert from "node:assert/strict";
import { JSDOM } from "jsdom";

// RetainPDF Lite：旧阅读器 AI 流式问答入口已退役，提交不再触发远端流式调用。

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

function wait(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

test("Lite 退役：ReaderAiChat 禁用输入且不触发流式问答请求", async () => {
  const documentRef = dom.window.document;
  let answerCalled = 0;
  const host = documentRef.createElement("div");
  documentRef.body.appendChild(host);
  createRoot(host).render(React.createElement(ReaderAiChat, {
    ports: {
      jobId: "job-stream",
      remoteAnswerer: {
        ensureLoaded: async () => true,
        answer: async () => {
          answerCalled += 1;
          return { answer: "should not run", citations: [] };
        },
      },
    },
  }));

  await wait(40);
  const input = documentRef.getElementById("reader-ai-input");
  assert.ok(input);
  assert.equal(input.disabled, true);
  assert.equal(answerCalled, 0);
});
