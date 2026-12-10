// 主页「软打开」阅读器：不 location.assign，用 history.pushState + 全屏层，
// 主页 DOM 不卸载 → 关闭不刷新、滚动天然保留。
// 地址栏会变成 reader.html?…，但 document 仍是主页 SPA。

export const SOFT_READER_HISTORY_FLAG = "retainpdfSoftReader";
export const SOFT_READER_OPEN_EVENT = "retainpdf:soft-reader-open";
export const SOFT_READER_FORCE_CLOSE_EVENT = "retainpdf:soft-reader-force-close";
/** iframe → 父页：请求关闭软阅读层 */
export const SOFT_READER_CLOSE_MESSAGE = "retainpdf:soft-reader-close";

/** history.back() 后等 popstate 落地的兜底时长（iframe 内部历史可能截停） */
export const SOFT_READER_HISTORY_FALLBACK_MS = 120;
/** 关闭守卫：期间 popstate 不得把刚关闭的阅读器重新挂起 */
export const SOFT_READER_CLOSE_GUARD_MS = 600;

// 跨帧消息的 origin 兼容（file:// 下 origin 为 "null"）由 runtime 统一实现；
// 从 shared 转出，避免 pages/reader、pages/home/features 直接 import src/js/*。
export {
  isTrustedWindowMessage,
  readerMessageTargetOrigin,
} from "../../js/config/runtime.js";

export type SoftReaderHistoryState = {
  [SOFT_READER_HISTORY_FLAG]?: boolean;
  readerUrl?: string;
  /** 本次软开是否真的新建了 history 条目（pushState 成功） */
  pushed?: boolean;
  /** 打开前的主页 URL；关闭时 replaceState 回到这里 */
  returnUrl?: string;
};

export type SoftOpenReaderOptions = {
  /** 深链启动等场景：不新增 history 条目 */
  replace?: boolean;
};

let closingSoftReaderUntil = 0;

/** 关闭流程进行中（用于阻止被 iframe 内部历史截停的 popstate 重开阅读器） */
export function isSoftReaderClosing(): boolean {
  return Date.now() < closingSoftReaderUntil;
}

/** 开启关闭守卫；重复调用取更晚的截止时间 */
export function markSoftReaderClosing(ms = SOFT_READER_CLOSE_GUARD_MS) {
  const until = Date.now() + Math.max(0, Number(ms) || 0);
  if (until > closingSoftReaderUntil) {
    closingSoftReaderUntil = until;
  }
}

/** 明确重新打开 / 测试复位时解除守卫 */
export function clearSoftReaderClosing() {
  closingSoftReaderUntil = 0;
}

export function isHomeDocumentPath(pathname = ""): boolean {
  const p = `${pathname || ""}`;
  if (/reader\.html/i.test(p)) return false;
  if (/detail\.html/i.test(p)) return false;
  return true;
}

export function isSoftReaderHistoryState(state: unknown): state is SoftReaderHistoryState {
  return Boolean(
    state
    && typeof state === "object"
    && (state as SoftReaderHistoryState)[SOFT_READER_HISTORY_FLAG],
  );
}

/** 主页 SPA 是否仍挂着（软打开后 URL 已是 reader.html，但 #app-shell 还在） */
export function isHomeSpaAlive(doc: Document = globalThis.document): boolean {
  if (typeof doc === "undefined" || !doc) return false;
  return Boolean(
    doc.getElementById("app-shell")
    || doc.querySelector(".app-shell")
    || doc.getElementById("soft-reader-host")
    || doc.querySelector("[data-home-spa]"),
  );
}

/** reader.html?x → index.html?x（保留目录前缀/查询/哈希）；主页路径原样保留 */
function readerHomeHref(href = ""): string {
  const current = `${href || ""}`.trim();
  if (!current) return "./index.html";
  try {
    const url = new URL(current);
    if (/reader\.html$/i.test(url.pathname)) {
      url.pathname = url.pathname.replace(/reader\.html$/i, "index.html");
    }
    return url.href;
  } catch {
    return "./index.html";
  }
}

/** file:// 没有可比较的 origin（Chromium 下为 "null"），只要求同协议 */
function isSameSoftReaderOrigin(absolute: string): boolean {
  try {
    const target = new URL(absolute);
    if (window.location.protocol === "file:" || target.protocol === "file:") {
      return target.protocol === window.location.protocol;
    }
    return target.origin === window.location.origin;
  } catch {
    return false;
  }
}

/**
 * 在主页 SPA 上软打开；成功返回 true。
 * 注意：软打开后 location.pathname 会变成 reader.html，但 document 仍是主页。
 * 因此不能只用 pathname 判断，否则第二次打开会误走 location.assign → 白屏/整页跳。
 */
export function trySoftOpenReader(
  url: string,
  options: SoftOpenReaderOptions = {},
): boolean {
  if (typeof window === "undefined") return false;
  const target = `${url || ""}`.trim();
  if (!target) return false;

  const onHomePath = isHomeDocumentPath(window.location.pathname);
  const previousState = window.history.state;
  const alreadySoft = isSoftReaderHistoryState(previousState);
  const spaAlive = isHomeSpaAlive();

  // 仅当主页 SPA 还在时才能软开；独立打开的 reader.html 整页不走这条
  if (!onHomePath && !alreadySoft && !spaAlive) {
    return false;
  }
  // pathname 已是 reader.html 且 SPA 已卸掉 → 交给 location.assign
  if (!spaAlive && !onHomePath) {
    return false;
  }

  let absolute = "";
  try {
    absolute = new URL(target, window.location.href).href;
  } catch {
    return false;
  }
  if (!isSameSoftReaderOrigin(absolute)) {
    return false;
  }

  // 已在软阅读层 / 深链 replace / 软层内换 reader：改写当前条目，避免堆一串 reader
  const replaceHistory = Boolean(options.replace) || alreadySoft || (!onHomePath && spaAlive);
  const returnUrl = alreadySoft && previousState.returnUrl
    ? previousState.returnUrl
    : readerHomeHref(window.location.href);

  const state: SoftReaderHistoryState = {
    [SOFT_READER_HISTORY_FLAG]: true,
    readerUrl: absolute,
    pushed: !replaceHistory,
    returnUrl,
  };

  let historyDriven = false;
  try {
    if (replaceHistory) {
      window.history.replaceState(state, "", absolute);
      state.pushed = false;
    } else {
      window.history.pushState(state, "", absolute);
      state.pushed = true;
    }
    historyDriven = true;
  } catch {
    // file:// / 沙箱 / 隐私模式可能禁用 history 改写：
    // 只要主页 SPA 还活着就仍用浮层打开（非 history 驱动，关闭时直接卸层）。
    state.pushed = false;
    historyDriven = false;
  }

  if (!historyDriven && !spaAlive) {
    return false;
  }

  // 显式重新打开：解除上一条关闭流程留下的防重开守卫
  clearSoftReaderClosing();

  window.dispatchEvent(
    new CustomEvent(SOFT_READER_OPEN_EVENT, {
      detail: { url: absolute, nonce: Date.now(), historyDriven },
    }),
  );
  return true;
}

function restoreHomeUrl(href: string): boolean {
  try {
    window.history.replaceState(null, "", href);
    return true;
  } catch {
    return false;
  }
}

/**
 * 父页收到关闭请求 / 宿主按钮 / Escape：
 * 1) 先同步强制卸层（不依赖 history/popstate 是否按预期触发）；
 * 2) 再安全还原历史：只有真 push 过且可回退时才 back，否则直接 replaceState。
 */
export function closeSoftReaderOnHost() {
  if (typeof window === "undefined") return;

  // 第一步：无条件立即卸层，杜绝「点关闭无反应」或「闪一下又重开」
  window.dispatchEvent(new CustomEvent(SOFT_READER_FORCE_CLOSE_EVENT));

  // 连点 / 重复 Escape：只重复卸层，避免第二次 back 退过头
  if (isSoftReaderClosing()) {
    return;
  }

  const currentState = window.history.state;
  const softState = isSoftReaderHistoryState(currentState) ? currentState : null;
  const returnUrl = softState?.returnUrl || readerHomeHref(window.location.href);
  const canHistoryBack = Boolean(softState?.pushed)
    && Number(window.history.length || 0) > 1;

  // 非 push 打开（深链 replace / history 改写失败）：直接还原地址，不调用 back
  if (!canHistoryBack) {
    restoreHomeUrl(returnUrl);
    return;
  }

  // 第二步：守卫先于 back() 生效，防止 iframe 内部历史截停后的 popstate 重开
  markSoftReaderClosing();
  try {
    window.history.back();
  } catch {
    restoreHomeUrl(returnUrl);
    return;
  }

  if (typeof window.setTimeout !== "function") {
    return;
  }
  window.setTimeout(() => {
    // 已重新打开 / 守卫已复位：不要覆盖新会话的地址
    if (!isSoftReaderClosing()) return;
    // 地址栏仍停留在软阅读态（popstate 未到，或被 iframe 内部历史截停）→ 兜底改写
    if (isSoftReaderHistoryState(window.history.state)) {
      restoreHomeUrl(returnUrl);
    }
  }, SOFT_READER_HISTORY_FALLBACK_MS);
}
