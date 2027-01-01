// 阅读器键盘快捷键（输入框内不抢键）。
// j/PageDown 下页 · k/PageUp 上页 · ↑/↓ 平滑滚动 · Home/End 首末页
// +/- 缩放 · 0 重置模式默认缩放 · 1/2/3 原文/译文/对照
// Escape 在非可编辑元素内优先关浮层/选区，否则关闭阅读器（onEscape）。

import { useEffect, type RefObject } from "react";
import type { ReaderMode } from "./use-reader-session.js";
import {
  defaultZoomForMode,
  stepReaderZoom,
} from "../pdf/reader-zoom.js";
import { clampPageNumber } from "../pdf/scroll-to-page.js";

const ARROW_SCROLL_STEP_PX = 160;

export type ReaderKeyboardApi = {
  mode: ReaderMode;
  sourceOnly: boolean;
  setMode: (mode: ReaderMode) => void;
  userZoom: number;
  onZoomChange: (zoom: number) => void;
  currentPage: number;
  numPages: number;
  goToPage: (page: number) => void;
  shellRef?: RefObject<HTMLElement | null>;
  enabled?: boolean;
  /** Escape：存在工具面板/文本选区时先关它们，否则关闭阅读器 */
  onEscape?: () => void;
};

export type ReaderEscapeAction = "close-tool" | "clear-selection" | "close-reader";

/** Escape 的优先级：工具面板 > 文本选区 > 关闭阅读器 */
export function resolveReaderEscapeAction(options: {
  activeTool?: unknown;
  hasSelection?: boolean;
} = {}): ReaderEscapeAction {
  if (options.activeTool) return "close-tool";
  if (options.hasSelection) return "clear-selection";
  return "close-reader";
}

export function isEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) {
    return false;
  }
  const tag = target.tagName;
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") {
    return true;
  }
  if (target.isContentEditable) {
    return true;
  }
  return Boolean(target.closest("input, textarea, select, [contenteditable='true']"));
}

export function useReaderKeyboard(api: ReaderKeyboardApi) {
  const {
    mode,
    sourceOnly,
    setMode,
    userZoom,
    onZoomChange,
    currentPage,
    numPages,
    goToPage,
    shellRef,
    enabled = true,
    onEscape,
  } = api;

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey) {
        return;
      }

      const key = event.key;
      const lower = key.length === 1 ? key.toLowerCase() : key;

      // 可编辑输入框内（批注输入、页码跳转等）按 Escape 不误退出阅读器
      if (isEditableTarget(event.target)) {
        return;
      }

      // Escape 不受 enabled 限制：PDF 仍在加载/失败时也应能退出阅读器。
      // FAB 菜单/帮助浮层等也监听 Escape 并 preventDefault；延后一拍执行，
      // 确认没有其他浮层消费后再关面板/选区/阅读器。
      if (key === "Escape") {
        if (!onEscape) return;
        window.setTimeout(() => {
          if (event.defaultPrevented) return;
          onEscape();
        }, 0);
        return;
      }

      if (!enabled) {
        return;
      }

      // 模式
      if (lower === "1") {
        event.preventDefault();
        setMode("source");
        return;
      }
      if (lower === "2" && !sourceOnly) {
        event.preventDefault();
        setMode("translated");
        return;
      }
      if (lower === "3" && !sourceOnly) {
        event.preventDefault();
        setMode("compare");
        return;
      }

      // 缩放
      if (key === "+" || key === "=") {
        event.preventDefault();
        onZoomChange(stepReaderZoom(userZoom, 1));
        return;
      }
      if (key === "-" || key === "_") {
        event.preventDefault();
        onZoomChange(stepReaderZoom(userZoom, -1));
        return;
      }
      if (lower === "0") {
        event.preventDefault();
        onZoomChange(defaultZoomForMode(mode));
        return;
      }

      // 方向键恢复平滑滚动
      if (key === "ArrowDown" || key === "ArrowUp") {
        const shell = shellRef?.current;
        if (shell) {
          event.preventDefault();
          const delta = key === "ArrowDown" ? ARROW_SCROLL_STEP_PX : -ARROW_SCROLL_STEP_PX;
          if (typeof shell.scrollBy === "function") {
            shell.scrollBy({ top: delta, behavior: "smooth" });
          } else {
            shell.scrollTop += delta;
          }
        }
        return;
      }

      // 翻页（保留 PageUp/PageDown 与 j/k）
      if (numPages <= 0) {
        return;
      }
      if (lower === "j" || key === "PageDown") {
        event.preventDefault();
        goToPage(clampPageNumber(currentPage + 1, numPages));
        return;
      }
      if (lower === "k" || key === "PageUp") {
        event.preventDefault();
        goToPage(clampPageNumber(currentPage - 1, numPages));
        return;
      }
      if (key === "Home") {
        event.preventDefault();
        goToPage(1);
        return;
      }
      if (key === "End") {
        event.preventDefault();
        goToPage(numPages);
      }
    };

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [
    enabled,
    mode,
    sourceOnly,
    setMode,
    userZoom,
    onZoomChange,
    currentPage,
    numPages,
    goToPage,
    shellRef,
    onEscape,
  ]);
}
