// 阅读器「返回主页」
//
// 1) 软打开（主页 SoftReaderHost iframe）→ postMessage 父页立即卸层，主页不刷新
// 2) 独立 reader.html 且从主页 assign 进来 → history.back
// 3) 深链直达 → location.assign(index.html)
//
// file:// 下 window.location.origin 为 "null"，不能直接当 postMessage 的
// targetOrigin（Chromium 会抛 SyntaxError）；统一走 readerMessageTargetOrigin()。

import { X } from "lucide-react";
import { peekHomeReturnState } from "../../../../shared/navigation/home-return-state.js";
import {
  SOFT_READER_CLOSE_MESSAGE,
  readerMessageTargetOrigin,
} from "../../../../shared/navigation/soft-reader.js";

function homeIndexUrl() {
  return new URL("./index.html", window.location.href).href;
}

function postSoftReaderClose(targetOrigin: string): boolean {
  try {
    window.parent.postMessage(
      { type: SOFT_READER_CLOSE_MESSAGE },
      targetOrigin,
    );
    return true;
  } catch {
    return false;
  }
}

function requestSoftHostClose(): boolean {
  if (typeof window === "undefined") return false;
  if (window.self === window.top) return false;

  // file:// → "*"；http(s):// → 当前 origin。接收端再校验 event.source。
  const targetOrigin = readerMessageTargetOrigin();
  if (postSoftReaderClose(targetOrigin)) {
    return true;
  }
  // 极端兜底：仅在还没用过 "*" 时补一次；仍由宿主校验消息源是当前 iframe
  if (targetOrigin !== "*" && postSoftReaderClose("*")) {
    return true;
  }
  return false;
}

/** 从阅读页回主页 */
export function navigateReaderToHome() {
  if (typeof window === "undefined") return;

  const embedded = window.self !== window.top;

  // 软阅读层：让父页卸层，绝不在 iframe 里 assign 主页
  if (requestSoftHostClose()) {
    return;
  }

  // 嵌入态消息通道失败时，禁止把主页 location.assign 进 iframe（画中画套娃）；
  // 留给宿主兜底关闭按钮 / Escape 处理。
  if (embedded) {
    return;
  }

  const saved = peekHomeReturnState();
  if (saved?.allowBack && window.history.length > 1) {
    window.history.back();
    return;
  }

  try {
    const ref = document.referrer ? new URL(document.referrer) : null;
    if (
      ref
      && ref.origin === window.location.origin
      && !/reader\.html/i.test(ref.pathname)
      && window.history.length > 1
    ) {
      window.history.back();
      return;
    }
  } catch {
    /* ignore */
  }

  window.location.assign(homeIndexUrl());
}

export function ReaderCloseHome() {
  return (
    <button
      id="reader-close-home-btn"
      type="button"
      className="reader-close-home-btn"
      aria-label="返回主页"
      title="返回主页"
      onClick={navigateReaderToHome}
    >
      <X className="reader-close-home-icon" size={18} strokeWidth={2.25} aria-hidden />
      <span className="reader-close-home-label">关闭</span>
    </button>
  );
}
