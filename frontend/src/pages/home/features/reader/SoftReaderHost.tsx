// 主页内全屏阅读层：iframe 载入 reader.html，主页不卸载。
// 关闭：子页 postMessage / 宿主兜底按钮 / Escape → closeSoftReaderOnHost 立即卸层。

import { useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import {
  SOFT_READER_CLOSE_MESSAGE,
  SOFT_READER_FORCE_CLOSE_EVENT,
  SOFT_READER_OPEN_EVENT,
  clearSoftReaderClosing,
  closeSoftReaderOnHost,
  isSoftReaderClosing,
  isSoftReaderHistoryState,
  isTrustedWindowMessage,
} from "../../../../shared/navigation/soft-reader.js";
import {
  apiBase,
  DESKTOP_API_BASE_CHANGED_EVENT,
  DESKTOP_API_BASE_MESSAGE,
  isDesktopRuntime,
  normalizeLoopbackApiBase,
} from "../../composition/external.js";

function attachDesktopApiBase(rawUrl: string): string {
  const next = `${rawUrl || ""}`.trim();
  if (!next) return "";
  const isDesktopContext = isDesktopRuntime()
    || (typeof window !== "undefined" && window.location?.protocol === "file:");
  if (!isDesktopContext) {
    return next;
  }
  const loopbackBase = normalizeLoopbackApiBase(apiBase());
  if (!loopbackBase) return next;
  try {
    const parsed = new URL(next, window.location?.href || "http://127.0.0.1/");
    if (!parsed.searchParams.has("api_base")) {
      parsed.searchParams.set("api_base", loopbackBase);
    }
    return parsed.toString();
  } catch {
    return next;
  }
}

type ReaderFrame = { url: string; nonce: number };

export function SoftReaderHost() {
  const [frame, setFrame] = useState<ReaderFrame | null>(null);
  const [frameLoaded, setFrameLoaded] = useState(false);
  const [frameFailed, setFrameFailed] = useState(false);
  const iframeRef = useRef<HTMLIFrameElement | null>(null);

  useEffect(() => {
    function openUrl(nextUrl: string, nonce = Date.now()) {
      const next = attachDesktopApiBase(nextUrl);
      if (!next) return;
      // 显式打开先解除上一条关闭流程的防重开守卫
      clearSoftReaderClosing();
      setFrameLoaded(false);
      setFrameFailed(false);
      // 强制换 key 重挂 iframe，避免同 URL 二次打开仍空白
      setFrame({ url: next, nonce });
    }

    function onOpen(event: Event) {
      const detail = (event as CustomEvent)?.detail || {};
      const next = `${detail.url || ""}`.trim();
      const nonce = Number(detail.nonce) || Date.now();
      openUrl(next, nonce);
    }

    function onForceClose() {
      // 关闭消息/按钮后立即卸层；body 滚动锁也同步放开，不等 React 下一帧
      document.body.classList.remove("is-soft-reader-open");
      setFrame(null);
    }

    function onPopState() {
      // 关闭流程中（history.back 可能被 iframe 内部历史截停）：
      // 无论 state 是否仍带软阅读标记，都只卸层、不重开。
      if (isSoftReaderClosing()) {
        setFrame(null);
        return;
      }
      if (isSoftReaderHistoryState(window.history.state) && window.history.state.readerUrl) {
        openUrl(window.history.state.readerUrl);
        return;
      }
      setFrame(null);
    }

    function onMessage(event: MessageEvent) {
      if (event.data?.type !== SOFT_READER_CLOSE_MESSAGE) return;
      // file:// 下 event.origin 为 "null"：交给 runtime 工具统一兼容，
      // 同时严格校验消息源就是当前挂载的阅读器 iframe。
      const sourceWindow = iframeRef.current?.contentWindow;
      if (!sourceWindow) return;
      if (!isTrustedWindowMessage(event, sourceWindow)) return;
      closeSoftReaderOnHost();
    }

    window.addEventListener(SOFT_READER_OPEN_EVENT, onOpen as EventListener);
    window.addEventListener(SOFT_READER_FORCE_CLOSE_EVENT, onForceClose);
    window.addEventListener("popstate", onPopState);
    window.addEventListener("message", onMessage);

    const onApiBaseChanged = (event: Event) => {
      const nextApiBase = normalizeLoopbackApiBase((event as CustomEvent)?.detail?.apiBase || apiBase());
      const contentWindow = iframeRef.current?.contentWindow;
      if (!nextApiBase || !contentWindow) return;
      try {
        contentWindow.postMessage(
          { type: DESKTOP_API_BASE_MESSAGE, apiBase: nextApiBase },
          window.location.protocol === "file:" ? "*" : window.location.origin,
        );
      } catch {
        // Ignore cross-origin postMessage failures.
      }
    };
    window.addEventListener(DESKTOP_API_BASE_CHANGED_EVENT, onApiBaseChanged as EventListener);

    // 前进/后退恢复
    onPopState();

    return () => {
      window.removeEventListener(SOFT_READER_OPEN_EVENT, onOpen as EventListener);
      window.removeEventListener(SOFT_READER_FORCE_CLOSE_EVENT, onForceClose);
      window.removeEventListener("popstate", onPopState);
      window.removeEventListener("message", onMessage);
      window.removeEventListener(DESKTOP_API_BASE_CHANGED_EVENT, onApiBaseChanged as EventListener);
    };
  }, []);

  // 浮层挂载期间监听父页 Escape；iframe 内的 Escape 由阅读器自身处理。
  useEffect(() => {
    if (!frame) return;
    function onKeyDown(event: KeyboardEvent) {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      closeSoftReaderOnHost();
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [frame]);

  // iframe 的 error 事件不冒泡，React 的 onError 在 iframe 上不会触发；
  // 这里直连原生 listener，保证 reader.html 加载失败时兜底按钮重新露出。
  useEffect(() => {
    const node = iframeRef.current;
    if (!node) return;
    const onError = () => {
      setFrameLoaded(false);
      setFrameFailed(true);
    };
    node.addEventListener("error", onError);
    return () => node.removeEventListener("error", onError);
  }, [frame]);

  useEffect(() => {
    document.body.classList.toggle("is-soft-reader-open", Boolean(frame));
    return () => {
      document.body.classList.remove("is-soft-reader-open");
    };
  }, [frame]);

  if (!frame) return null;

  // iframe 尚未 onLoad / onError 时露出宿主兜底关闭；加载完成后隐藏，
  // 避免和 iframe 内 #reader-close-home-btn 重叠。
  const showFallbackClose = !frameLoaded || frameFailed;

  return (
    <div
      id="soft-reader-host"
      className="soft-reader-host"
      role="dialog"
      aria-modal="true"
      aria-label="阅读器"
      data-soft-reader-url={frame.url}
    >
      <iframe
        ref={iframeRef}
        id="soft-reader-frame"
        key={`${frame.nonce}:${frame.url}`}
        className="soft-reader-frame"
        title="阅读器"
        src={frame.url}
        onLoad={() => {
          setFrameLoaded(true);
          setFrameFailed(false);
        }}
        onError={() => {
          setFrameLoaded(false);
          setFrameFailed(true);
        }}
        // 允许同源脚本；阅读器在 iframe 内跑自己的 bundle
      />
      {showFallbackClose ? (
        <button
          id="soft-reader-fallback-close-btn"
          type="button"
          className="soft-reader-fallback-close-btn"
          aria-label="关闭阅读器"
          title="关闭阅读器"
          onClick={closeSoftReaderOnHost}
        >
          <X className="soft-reader-fallback-close-icon" size={18} strokeWidth={2.25} aria-hidden />
          <span className="soft-reader-fallback-close-label">关闭</span>
        </button>
      ) : null}
    </div>
  );
}
