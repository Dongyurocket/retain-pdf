import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { JSDOM } from "jsdom";
import { createElement } from "react";
import {
  SOFT_READER_CLOSE_MESSAGE,
  SOFT_READER_FORCE_CLOSE_EVENT,
  SOFT_READER_OPEN_EVENT,
  SOFT_READER_HISTORY_FALLBACK_MS,
  clearSoftReaderClosing,
  closeSoftReaderOnHost,
  isSoftReaderClosing,
  isSoftReaderHistoryState,
  isTrustedWindowMessage,
  markSoftReaderClosing,
  readerMessageTargetOrigin,
  trySoftOpenReader,
} from "../src/shared/navigation/soft-reader.ts";
import {
  navigateReaderToHome,
} from "../src/pages/reader/components/react-pdf/ReaderCloseHome.tsx";
import {
  navigateToReader,
  setReaderNavigateForTests,
} from "../src/pages/home/features/reader/navigate-to-reader.ts";
import {
  resolveReaderEscapeAction,
  useReaderKeyboard,
} from "../src/pages/reader/hooks/use-reader-keyboard.ts";
import { SoftReaderHost } from "../src/pages/home/features/reader/SoftReaderHost.tsx";

const PROJECT_ROOT = process.cwd();

function tick(ms = 0) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function waitFor(predicate, description, timeout = 8000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    if (predicate()) return;
    await tick(10);
  }
  assert.fail(`等待超时：${description}`);
}

// ---------------------------------------------------------------------------
// 纯逻辑测试：用最小 fake window 精确控制 history / location / postMessage。
// 覆盖 file://（origin === "null"）、http://、深链 replace、iframe 历史污染。
// ---------------------------------------------------------------------------

function createFakeWindow({
  href = "http://localhost/index.html",
  origin,
  spaAlive = true,
  historyLength = 1,
  throwOnPush = false,
  throwOnReplace = false,
  postMessageImpl,
} = {}) {
  const ops = [];
  const timers = [];
  const initialUrl = new URL(href);
  let length = historyLength;

  const location = {
    href: initialUrl.href,
    pathname: initialUrl.pathname,
    search: initialUrl.search,
    hash: initialUrl.hash,
    protocol: initialUrl.protocol,
    origin: origin ?? (initialUrl.protocol === "file:" ? "null" : initialUrl.origin),
    assign(next) {
      ops.push(`assign:${next}`);
    },
    replace(next) {
      ops.push(`replace:${next}`);
    },
  };

  function applyUrl(nextUrl) {
    if (!nextUrl) return;
    const url = new URL(nextUrl, location.href);
    location.href = url.href;
    location.pathname = url.pathname;
    location.search = url.search;
    location.hash = url.hash;
  }

  const history = {
    state: null,
    get length() {
      return length;
    },
    pushState(next, _title, nextUrl) {
      if (throwOnPush) throw new Error("pushState denied");
      history.state = next;
      length += 1;
      ops.push("pushState");
      applyUrl(nextUrl);
    },
    replaceState(next, _title, nextUrl) {
      if (throwOnReplace) throw new Error("replaceState denied");
      history.state = next;
      ops.push("replaceState");
      applyUrl(nextUrl);
    },
    back() {
      ops.push("back");
    },
  };

  const document = {
    referrer: "",
    getElementById(id) {
      return spaAlive ? { id } : null;
    },
    querySelector() {
      return null;
    },
  };

  const parent = {
    postMessage(data, targetOrigin) {
      if (postMessageImpl) {
        postMessageImpl(data, targetOrigin);
        return;
      }
      // Chromium 对 "null" targetOrigin 的真实行为：抛 SyntaxError
      if (targetOrigin === "null") {
        throw new SyntaxError("Invalid target origin 'null' in a window.postMessage call");
      }
      ops.push(`post:${targetOrigin}`);
    },
  };

  const window = {
    location,
    history,
    document,
    parent,
    self: null,
    top: {},
    dispatchEvent(event) {
      ops.push(`event:${event.type}`);
      return true;
    },
    addEventListener() {},
    removeEventListener() {},
    setTimeout(fn, ms) {
      ops.push(`timer:${ms}`);
      timers.push(fn);
      return timers.length;
    },
    clearTimeout() {},
  };
  window.self = window;

  return { window, ops, timers, history, location };
}

function installFakeWindow(fake) {
  globalThis.window = fake.window;
  globalThis.document = fake.window.document;
  // 防止已安装的 jsdom sessionStorage 干扰主页回程状态读取
  delete globalThis.sessionStorage;
  return fake;
}

test("file://：ReaderCloseHome 用 * 发送关闭消息，origin=null 不再抛 SyntaxError", () => {
  clearSoftReaderClosing();
  const fake = createFakeWindow({
    href: "file:///C:/RetainPDF/reader.html?job_id=job-1",
    origin: "null",
    historyLength: 1,
  });
  installFakeWindow(fake);

  assert.equal(fake.window.location.origin, "null");
  assert.equal(readerMessageTargetOrigin(), "*");

  navigateReaderToHome();

  assert.deepEqual(fake.ops.filter((op) => op.startsWith("post:")), ["post:*"]);
  assert.equal(fake.ops.some((op) => op.startsWith("assign:")), false);
  assert.equal(fake.ops.some((op) => op.startsWith("back")), false);
});

test("嵌入态 postMessage 失败：绝不在 iframe 内 location.assign(index.html)", () => {
  clearSoftReaderClosing();
  const fake = createFakeWindow({
    href: "http://localhost/reader.html?job_id=job-1",
    historyLength: 3,
    postMessageImpl() {
      throw new Error("parent channel blocked");
    },
  });
  installFakeWindow(fake);

  navigateReaderToHome();

  assert.equal(fake.ops.some((op) => op.startsWith("assign:")), false);
  assert.equal(fake.ops.some((op) => op.startsWith("replace:")), false);
  assert.equal(fake.ops.some((op) => op.startsWith("back")), false);
});

test("http://：正常 push 打开记录 pushed/returnUrl，关闭先卸层再 back，历史截停有兜底", () => {
  clearSoftReaderClosing();
  const fake = createFakeWindow({
    href: "http://localhost/index.html?tab=library",
    historyLength: 1,
  });
  installFakeWindow(fake);

  const homeUrl = "http://localhost/index.html?tab=library";
  const readerUrl = "http://localhost/reader.html?job_id=job-1";

  assert.equal(trySoftOpenReader(readerUrl), true);
  assert.equal(fake.ops.filter((op) => op === "pushState").length, 1);
  assert.equal(fake.window.location.href, readerUrl);
  assert.equal(isSoftReaderHistoryState(fake.history.state), true);
  assert.equal(fake.history.state.pushed, true);
  assert.equal(fake.history.state.returnUrl, homeUrl);
  assert.equal(fake.history.state.readerUrl, readerUrl);
  assert.equal(
    fake.ops.filter((op) => op === `event:${SOFT_READER_OPEN_EVENT}`).length,
    1,
  );

  fake.ops.length = 0;
  closeSoftReaderOnHost();

  // 第一步必须是同步强制卸层，且先于 history.back
  assert.equal(fake.ops[0], `event:${SOFT_READER_FORCE_CLOSE_EVENT}`);
  assert.equal(fake.ops.includes("back"), true);
  assert.equal(fake.ops.includes(`timer:${SOFT_READER_HISTORY_FALLBACK_MS}`), true);
  assert.equal(isSoftReaderClosing(), true);

  // iframe 内部历史把 back() 截停：state 仍停在软阅读态 → 超时兜底改写地址
  assert.equal(isSoftReaderHistoryState(fake.history.state), true);
  fake.timers[fake.timers.length - 1]();

  assert.equal(fake.history.state, null);
  assert.equal(fake.window.location.href, homeUrl);
  clearSoftReaderClosing();
});

test("深链 replace 且 history.length === 1：关闭不 back，直接 replaceState 回 returnUrl", () => {
  clearSoftReaderClosing();
  const fake = createFakeWindow({
    href: "http://localhost/index.html?view=reader&job_id=job-1",
    historyLength: 1,
  });
  installFakeWindow(fake);

  const returnUrl = "http://localhost/index.html?view=reader&job_id=job-1";
  const readerUrl = "http://localhost/reader.html?job_id=job-1";

  assert.equal(trySoftOpenReader(readerUrl, { replace: true }), true);
  assert.equal(fake.ops.includes("pushState"), false);
  assert.equal(fake.history.state.pushed, false);
  assert.equal(fake.history.state.returnUrl, returnUrl);
  assert.equal(fake.history.length, 1);

  fake.ops.length = 0;
  closeSoftReaderOnHost();

  assert.equal(fake.ops[0], `event:${SOFT_READER_FORCE_CLOSE_EVENT}`);
  assert.equal(fake.ops.includes("back"), false);
  assert.equal(fake.ops.includes("replaceState"), true);
  assert.equal(fake.history.state, null);
  assert.equal(fake.window.location.href, returnUrl);
  assert.equal(isSoftReaderClosing(), false);
});

test("navigateToReader：replace 语义透传给软开，不新增 history 条目", () => {
  clearSoftReaderClosing();
  const fake = createFakeWindow({
    href: "http://localhost/index.html?view=reader&job_id=job-deep",
    historyLength: 1,
  });
  installFakeWindow(fake);

  try {
    navigateToReader("http://localhost/reader.html?job_id=job-deep", { replace: true });

    assert.equal(fake.ops.includes("replaceState"), true);
    assert.equal(fake.ops.includes("pushState"), false);
    assert.equal(fake.history.state.pushed, false);
    assert.equal(fake.history.length, 1);
  } finally {
    setReaderNavigateForTests(null);
    clearSoftReaderClosing();
  }
});

test("file:// 受限环境 pushState 抛异常：仍派发打开事件，关闭直接卸层", () => {
  clearSoftReaderClosing();
  const fake = createFakeWindow({
    href: "file:///C:/RetainPDF/index.html",
    origin: "null",
    historyLength: 1,
    throwOnPush: true,
  });
  installFakeWindow(fake);

  const readerUrl = "file:///C:/RetainPDF/reader.html?job_id=job-1";

  assert.equal(trySoftOpenReader(readerUrl), true);
  assert.equal(fake.history.state, null);
  assert.equal(
    fake.ops.filter((op) => op === `event:${SOFT_READER_OPEN_EVENT}`).length,
    1,
  );

  fake.ops.length = 0;
  closeSoftReaderOnHost();

  assert.equal(fake.ops[0], `event:${SOFT_READER_FORCE_CLOSE_EVENT}`);
  assert.equal(fake.ops.includes("back"), false);
  assert.equal(fake.history.state, null);
  // push 失败时地址栏仍是主页，关闭不应跳走
  assert.equal(fake.window.location.href, "file:///C:/RetainPDF/index.html");
});

test("isTrustedWindowMessage：file:// 接受 null/空 origin，但严格校验 event.source", () => {
  const fake = createFakeWindow({ href: "file:///C:/RetainPDF/index.html", origin: "null" });
  installFakeWindow(fake);
  const frameWindow = {};

  assert.equal(isTrustedWindowMessage({ origin: "null", source: frameWindow }, frameWindow), true);
  assert.equal(isTrustedWindowMessage({ origin: "", source: frameWindow }, frameWindow), true);
  assert.equal(isTrustedWindowMessage({ origin: "null", source: {} }, frameWindow), false);
});

test("resolveReaderEscapeAction：工具面板 > 文本选区 > 关闭阅读器", () => {
  assert.equal(resolveReaderEscapeAction({ activeTool: "ai" }), "close-tool");
  assert.equal(
    resolveReaderEscapeAction({ activeTool: "ai", hasSelection: true }),
    "close-tool",
  );
  assert.equal(resolveReaderEscapeAction({ hasSelection: true }), "clear-selection");
  assert.equal(resolveReaderEscapeAction({}), "close-reader");
});

// ---------------------------------------------------------------------------
// 组件级测试：jsdom + React，验证宿主兜底按钮 / 消息源校验 / Escape / popstate 守卫。
// ---------------------------------------------------------------------------

let jsdom = null;
let createRoot = null;

async function setupJsdom() {
  if (!jsdom) {
    jsdom = new JSDOM("<!doctype html><html><body></body></html>", {
      url: "http://localhost/index.html",
      pretendToBeVisual: true,
    });
    const w = jsdom.window;
    for (const key of [
      "window", "document", "HTMLElement", "HTMLIFrameElement", "HTMLInputElement",
      "CustomEvent", "Event", "KeyboardEvent", "MouseEvent", "MessageEvent",
      "PopStateEvent", "Node", "MutationObserver",
    ]) {
      Object.defineProperty(globalThis, key, {
        value: key === "window" ? w : w[key],
        writable: true,
        configurable: true,
      });
    }
    globalThis.requestAnimationFrame = (callback) => setTimeout(() => callback(0), 0);
    globalThis.cancelAnimationFrame = (id) => clearTimeout(id);
    globalThis.getComputedStyle = w.getComputedStyle.bind(w);
    globalThis.IS_REACT_ACT_ENVIRONMENT = false;
    createRoot = (await import("react-dom/client")).createRoot;
  }
  return jsdom.window;
}

function resetHistory(w) {
  w.history.replaceState(null, "", "http://localhost/index.html");
  w.document.body.classList.remove("is-soft-reader-open");
  clearSoftReaderClosing();
}

async function mountHost(w) {
  resetHistory(w);
  const container = w.document.createElement("div");
  w.document.body.appendChild(container);
  const root = createRoot(container);
  root.render(createElement(SoftReaderHost));
  await tick(10);
  return {
    container,
    host() {
      return container.querySelector("#soft-reader-host");
    },
    frame() {
      return container.querySelector("#soft-reader-frame");
    },
    fallback() {
      return container.querySelector("#soft-reader-fallback-close-btn");
    },
    async unmount() {
      root.unmount();
      container.remove();
      w.document.body.classList.remove("is-soft-reader-open");
      await tick(0);
    },
  };
}

function openFrame(w, url = "http://localhost/reader.html?job_id=job-1", nonce = 1) {
  w.dispatchEvent(new w.CustomEvent(SOFT_READER_OPEN_EVENT, {
    detail: { url, nonce },
  }));
}

/**
 * React passive effect（事件监听注册）在 jsdom + 并行测试负载下可能晚于首帧。
 * 反复派发打开事件直到浮层出现，避免"事件早于监听注册"造成的偶发超时。
 */
async function openHost(
  w,
  mounted,
  url = "http://localhost/reader.html?job_id=job-1",
  nonce = 1,
) {
  const deadline = Date.now() + 8000;
  while (Date.now() < deadline) {
    openFrame(w, url, nonce);
    await tick(20);
    if (mounted.host()) {
      return mounted.host();
    }
  }
  assert.fail("等待超时：SoftReaderHost 未响应打开事件");
}

/** Escape 同理：监听 effect 可能晚于首帧，重复派发直到浮层关闭。 */
async function escapeUntilClosed(w, mounted) {
  const deadline = Date.now() + 8000;
  while (Date.now() < deadline) {
    w.dispatchEvent(new w.KeyboardEvent("keydown", {
      key: "Escape",
      bubbles: true,
      cancelable: true,
    }));
    await tick(20);
    if (!mounted.host()) {
      return;
    }
  }
  assert.fail("等待超时：Escape 未关闭 SoftReaderHost");
}

test("SoftReaderHost：未加载时显示宿主兜底关闭按钮，点击立即卸层", async () => {
  const w = await setupJsdom();
  const mounted = await mountHost(w);
  try {
    await openHost(w, mounted);
    await waitFor(() => mounted.fallback(), "iframe 与兜底按钮渲染");
    await waitFor(
      () => w.document.body.classList.contains("is-soft-reader-open"),
      "body 滚动锁生效",
    );

    mounted.fallback().dispatchEvent(new w.MouseEvent("click", { bubbles: true }));
    await waitFor(() => !mounted.host(), "点击兜底按钮后应立即卸层");
    await waitFor(
      () => !w.document.body.classList.contains("is-soft-reader-open"),
      "body 滚动锁释放",
    );
  } finally {
    await mounted.unmount();
  }
});

test("SoftReaderHost：onLoad 后隐藏兜底按钮，onError 时重新露出", async () => {
  const w = await setupJsdom();
  const mounted = await mountHost(w);
  try {
    await openHost(w, mounted, "http://localhost/reader.html?job_id=job-load", 2);
    await waitFor(() => mounted.frame() && mounted.fallback(), "未加载态兜底按钮");
    // 等原生 error listener effect 挂载完成，避免事件早于监听的偶发失败
    await tick(30);

    const iframe = mounted.frame();
    iframe.dispatchEvent(new w.Event("load"));
    await waitFor(() => !mounted.fallback(), "onLoad 后应隐藏兜底按钮");

    iframe.dispatchEvent(new w.Event("error"));
    await waitFor(() => Boolean(mounted.fallback()), "onError 后应重新露出兜底按钮");
  } finally {
    w.dispatchEvent(new w.CustomEvent(SOFT_READER_FORCE_CLOSE_EVENT));
    await tick(10);
    await mounted.unmount();
  }
});

test("SoftReaderHost：只接受当前 iframe 来源的关闭消息", async () => {
  const w = await setupJsdom();
  const mounted = await mountHost(w);
  try {
    await openHost(w, mounted, "http://localhost/reader.html?job_id=job-msg", 3);
    await waitFor(() => mounted.frame(), "iframe 渲染");
    await tick(20);
    const iframe = mounted.frame();

    // 非当前 iframe 的 source：忽略
    w.dispatchEvent(new w.MessageEvent("message", {
      data: { type: SOFT_READER_CLOSE_MESSAGE },
      origin: "http://localhost",
      source: w,
    }));
    await tick(30);
    assert.ok(mounted.host(), "伪造 source 不应关闭");

    // source 正确但 origin 不符：忽略
    w.dispatchEvent(new w.MessageEvent("message", {
      data: { type: SOFT_READER_CLOSE_MESSAGE },
      origin: "http://evil.example",
      source: iframe.contentWindow,
    }));
    await tick(30);
    assert.ok(mounted.host(), "跨源消息不应关闭");

    // source + origin 均正确：关闭
    w.dispatchEvent(new w.MessageEvent("message", {
      data: { type: SOFT_READER_CLOSE_MESSAGE },
      origin: "http://localhost",
      source: iframe.contentWindow,
    }));
    await waitFor(() => !mounted.host(), "可信关闭消息应立即卸层");
  } finally {
    w.dispatchEvent(new w.CustomEvent(SOFT_READER_FORCE_CLOSE_EVENT));
    await tick(10);
    await mounted.unmount();
  }
});

test("SoftReaderHost：父页 Escape 关闭浮层", async () => {
  const w = await setupJsdom();
  const mounted = await mountHost(w);
  try {
    await openHost(w, mounted, "http://localhost/reader.html?job_id=job-esc", 4);
    await waitFor(() => mounted.host(), "浮层挂载");
    await escapeUntilClosed(w, mounted);
    assert.equal(mounted.host(), null);
  } finally {
    await mounted.unmount();
  }
});

test("SoftReaderHost：关闭守卫期间 popstate 不重开，解除后恢复", async () => {
  const w = await setupJsdom();
  const mounted = await mountHost(w);
  try {
    const readerUrl = "http://localhost/reader.html?job_id=job-guard";
    await openHost(w, mounted, readerUrl, 5);
    await waitFor(() => mounted.host(), "浮层挂载");
    await tick(20);

    w.history.replaceState({
      retainpdfSoftReader: true,
      readerUrl,
      pushed: true,
      returnUrl: "http://localhost/index.html",
    }, "", readerUrl);
    markSoftReaderClosing(1000);

    w.dispatchEvent(new w.PopStateEvent("popstate"));
    await waitFor(() => !mounted.host(), "守卫期间 popstate 不得重开");

    clearSoftReaderClosing();
    w.dispatchEvent(new w.PopStateEvent("popstate"));
    await waitFor(() => Boolean(mounted.host()), "守卫解除后 popstate 应恢复浮层");
    assert.equal(
      mounted.host().getAttribute("data-soft-reader-url"),
      readerUrl,
    );
  } finally {
    w.dispatchEvent(new w.CustomEvent(SOFT_READER_FORCE_CLOSE_EVENT));
    resetHistory(w);
    await tick(10);
    await mounted.unmount();
  }
});

function EscapeProbe({ onEscape, enabled = true }) {
  useReaderKeyboard({
    mode: "source",
    sourceOnly: true,
    setMode() {},
    userZoom: 0.5,
    onZoomChange() {},
    currentPage: 1,
    numPages: 10,
    goToPage() {},
    enabled,
    onEscape,
  });
  return null;
}

test("useReaderKeyboard：Escape 在 disabled 时仍触发，且被其他浮层 preventDefault 时让路", async () => {
  const w = await setupJsdom();
  let root = null;
  let container = null;
  let secondRoot = null;
  let second = null;
  try {
    container = w.document.createElement("div");
    w.document.body.appendChild(container);
    root = createRoot(container);
    let calls = 0;
    root.render(createElement(EscapeProbe, { onEscape: () => { calls += 1; } }));
    await tick(10);

    w.dispatchEvent(new w.KeyboardEvent("keydown", {
      key: "Escape",
      bubbles: true,
      cancelable: true,
    }));
    await waitFor(() => calls === 1, "Escape 触发 onEscape");

    const prevent = (event) => event.preventDefault();
    w.addEventListener("keydown", prevent);
    w.dispatchEvent(new w.KeyboardEvent("keydown", {
      key: "Escape",
      bubbles: true,
      cancelable: true,
    }));
    await tick(30);
    assert.equal(calls, 1, "preventDefault 后不应再关闭阅读器");
    w.removeEventListener("keydown", prevent);

    root.unmount();
    root = null;
    container.remove();
    container = null;

    second = w.document.createElement("div");
    w.document.body.appendChild(second);
    secondRoot = createRoot(second);
    secondRoot.render(createElement(EscapeProbe, {
      onEscape: () => { calls += 1; },
      enabled: false,
    }));
    await tick(10);

    w.dispatchEvent(new w.KeyboardEvent("keydown", {
      key: "Escape",
      bubbles: true,
      cancelable: true,
    }));
    await waitFor(() => calls === 2, "加载中（enabled=false）Escape 仍应可关闭");
  } finally {
    root?.unmount();
    secondRoot?.unmount();
    container?.remove();
    second?.remove();
  }
});

// ---------------------------------------------------------------------------
// CSS / 源码契约
// ---------------------------------------------------------------------------

function cssRuleBody(css, selector) {
  const start = css.indexOf(`${selector} {`);
  if (start < 0) return "";
  const open = css.indexOf("{", start);
  let depth = 0;
  for (let i = open; i < css.length; i += 1) {
    if (css[i] === "{") depth += 1;
    if (css[i] === "}") {
      depth -= 1;
      if (depth === 0) return css.slice(open + 1, i);
    }
  }
  return "";
}

function cssZIndex(body) {
  const match = /z-index\s*:\s*(\d+)/.exec(body);
  return match ? Number(match[1]) : NaN;
}

test("CSS 契约：阅读器关闭按钮 z-index 高于加载遮罩", () => {
  const chrome = readFileSync(
    join(PROJECT_ROOT, "src/styles/reader/chrome.css"),
    "utf8",
  );
  const closeIndex = cssZIndex(cssRuleBody(chrome, ".reader-close-home-btn"));
  const bootIndex = cssZIndex(cssRuleBody(chrome, ".reader-boot-loading"));

  assert.equal(closeIndex, 45);
  assert.equal(bootIndex, 40);
  assert.ok(closeIndex > bootIndex, "关闭按钮必须高于加载遮罩");
});

test("CSS 契约：宿主兜底按钮高于软阅读层，且复用主题 token 无字面色", () => {
  const css = readFileSync(
    join(PROJECT_ROOT, "src/styles/pages/home/library-shell.css"),
    "utf8",
  );
  const hostIndex = cssZIndex(cssRuleBody(css, ".soft-reader-host"));
  const fallbackBody = cssRuleBody(css, ".soft-reader-fallback-close-btn");
  const fallbackIndex = cssZIndex(fallbackBody);

  assert.equal(hostIndex, 10050);
  assert.ok(Number.isFinite(fallbackIndex));
  assert.ok(fallbackIndex > hostIndex, "兜底按钮必须盖在软阅读层之上");
  assert.match(fallbackBody, /position\s*:\s*fixed/);
  assert.doesNotMatch(fallbackBody, /#[0-9a-fA-F]{3,8}\b|\b(?:rgba?|hsla?)\(/);
});

test("源码契约：跨帧关闭路径复用 runtime 工具并带宿主兜底", () => {
  const closeHome = readFileSync(
    join(PROJECT_ROOT, "src/pages/reader/components/react-pdf/ReaderCloseHome.tsx"),
    "utf8",
  );
  const host = readFileSync(
    join(PROJECT_ROOT, "src/pages/home/features/reader/SoftReaderHost.tsx"),
    "utf8",
  );

  assert.match(closeHome, /readerMessageTargetOrigin\(\)/);
  assert.doesNotMatch(
    closeHome,
    /postMessage\([\s\S]{0,120}window\.location\.origin/,
    "postMessage 不得再直接使用 window.location.origin",
  );
  assert.match(closeHome, /window\.self !== window\.top/);

  assert.match(host, /iframeRef/);
  assert.match(host, /iframeRef\.current\?\.contentWindow/);
  assert.match(host, /isTrustedWindowMessage\(event, sourceWindow\)/);
  assert.match(host, /soft-reader-fallback-close-btn/);
  assert.match(host, /onError=/);
  assert.match(host, /addEventListener\("keydown"/);
  assert.match(host, /isSoftReaderClosing\(\)/);
});
