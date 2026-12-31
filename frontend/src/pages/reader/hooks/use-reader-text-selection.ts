// 在 PDF 文本层上监听选区，给出浮条位置与创建批注所需字段（支持跨页选区与键盘选区）。

import { useCallback, useEffect, useState } from "react";
import type { RefObject } from "react";
import type { ReaderNotePane } from "../annotations/types.js";

export type ReaderTextSelection = {
  quote: string;
  page: number;
  endPage?: number;
  pane: ReaderNotePane;
  /** 视口坐标，用于浮条定位 */
  rect: { left: number; top: number; width: number; height: number };
};

function findPageElementForEndpoint(
  node: Node | null,
  offset: number,
  root: HTMLElement,
): HTMLElement | null {
  if (!node) return null;
  let el: HTMLElement | null =
    node.nodeType === Node.TEXT_NODE
      ? node.parentElement
      : (node as HTMLElement);
  if (!el) return null;

  const direct = el.closest?.("[data-reader-page]") as HTMLElement | null;
  if (direct && root.contains(direct)) {
    return direct;
  }

  // 若容器是包含多个页槽的祖先节点，按偏移定位子元素上的页节点
  if (el.childNodes && el.childNodes.length > 0) {
    const clamped = Math.max(0, Math.min(offset, el.childNodes.length - 1));
    const child = el.childNodes[clamped] as HTMLElement | null;
    if (child) {
      const childEl = child.nodeType === Node.TEXT_NODE ? child.parentElement : child;
      const fromChild = (
        childEl?.closest?.("[data-reader-page]")
        || childEl?.querySelector?.("[data-reader-page]")
      ) as HTMLElement | null;
      if (fromChild && root.contains(fromChild)) {
        return fromChild;
      }
    }
  }
  return null;
}

export function resolveSelectionPageContext(
  range: Pick<Range, "startContainer" | "startOffset" | "endContainer" | "endOffset" | "commonAncestorContainer">,
  root: HTMLElement,
): { page: number; endPage?: number; pane: ReaderNotePane } | null {
  const startPageEl = findPageElementForEndpoint(range.startContainer, range.startOffset, root);
  const endPageEl = findPageElementForEndpoint(range.endContainer, range.endOffset, root);
  const fallbackEl = !startPageEl && !endPageEl
    ? findPageElementForEndpoint(range.commonAncestorContainer, 0, root)
    : null;

  const primaryEl = startPageEl || endPageEl || fallbackEl;
  if (!primaryEl) {
    return null;
  }

  const startPage = Math.max(1, Math.floor(Number(primaryEl.getAttribute("data-reader-page")) || 1));
  const endPageRaw = endPageEl
    ? Math.max(1, Math.floor(Number(endPageEl.getAttribute("data-reader-page")) || startPage))
    : startPage;
  const page = Math.min(startPage, endPageRaw);
  const endPage = Math.max(startPage, endPageRaw);
  const paneAttr = primaryEl.getAttribute("data-reader-pane");
  const pane: ReaderNotePane = paneAttr === "translated" ? "translated" : "source";

  return endPage > page
    ? { page, endPage, pane }
    : { page, pane };
}

export function useReaderTextSelection(
  rootRef: RefObject<HTMLElement | null>,
  enabled = true,
): {
  selection: ReaderTextSelection | null;
  clearSelection: () => void;
} {
  const [selection, setSelection] = useState<ReaderTextSelection | null>(null);

  const clearSelection = useCallback(() => {
    setSelection(null);
    const sel = globalThis.getSelection?.();
    sel?.removeAllRanges?.();
  }, []);

  useEffect(() => {
    if (!enabled) {
      return;
    }

    const readSelection = () => {
      const root = rootRef.current;
      const sel = globalThis.getSelection?.();
      if (!root || !sel || sel.isCollapsed || !sel.rangeCount) {
        setSelection(null);
        return;
      }
      const range = sel.getRangeAt(0);
      if (!root.contains(range.commonAncestorContainer)) {
        setSelection(null);
        return;
      }
      const quote = `${sel.toString() || ""}`.replace(/\s+/g, " ").trim();
      if (quote.length < 2) {
        setSelection(null);
        return;
      }

      const pageCtx = resolveSelectionPageContext(range, root);
      if (!pageCtx) {
        setSelection(null);
        return;
      }

      const rects = range.getClientRects();
      const last = rects[rects.length - 1] || range.getBoundingClientRect();
      if (!last || (last.width === 0 && last.height === 0)) {
        setSelection(null);
        return;
      }

      setSelection({
        quote,
        page: pageCtx.page,
        ...(pageCtx.endPage ? { endPage: pageCtx.endPage } : {}),
        pane: pageCtx.pane,
        rect: {
          left: last.left,
          top: last.top,
          width: last.width,
          height: last.height,
        },
      });
    };

    const onMouseUp = () => {
      // 等浏览器完成选区
      window.setTimeout(readSelection, 0);
    };
    const onKeyUp = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        clearSelection();
        return;
      }
      if (event.shiftKey || event.key.startsWith("Arrow") || event.key === "Home" || event.key === "End") {
        window.setTimeout(readSelection, 0);
      }
    };
    const onScroll = () => {
      // 滚动后选区屏幕坐标失效，清浮条（保留浏览器选区）
      setSelection((prev) => (prev ? null : prev));
    };

    document.addEventListener("mouseup", onMouseUp);
    document.addEventListener("keyup", onKeyUp);
    rootRef.current?.addEventListener("scroll", onScroll, { passive: true });

    return () => {
      document.removeEventListener("mouseup", onMouseUp);
      document.removeEventListener("keyup", onKeyUp);
      rootRef.current?.removeEventListener("scroll", onScroll);
    };
  }, [enabled, rootRef, clearSelection]);

  return { selection, clearSelection };
}
