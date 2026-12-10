// 阅读器键盘快捷键（输入框内不抢键）。
// j/↓/PageDown 下页 · k/↑/PageUp 上页 · Home/End 首末页
// +/- 缩放 · 0 重置模式默认缩放 · 1/2/3 原文/译文/对照
// Escape 优先关浮层/选区，否则由调用方关闭阅读器（onEscape）。

import { useEffect } from "react";
import type { ReaderMode } from "./use-reader-session.js";
import {
  defaultZoomForMode,
  stepReaderZoom,
} from "../pdf/reader-zoom.js";
import { clampPageNumber } from "../pdf/scroll-to-page.js";

export type ReaderKeyboardApi = {
  mode: ReaderMode;
  sourceOnly: boolean;
  setMode: (mode: ReaderMode) => void;
  userZoom: number;
  onZoomChange: (zoom: number) => void;
  currentPage: number;
  numPages: number;
  goToPage: (page: number) => void;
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

function isEditableTarget(target: EventTarget | null): boolean {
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
      if (isEditableTarget(event.target)) {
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

      // 翻页
      if (numPages <= 0) {
        return;
      }
      if (lower === "j" || key === "ArrowDown" || key === "PageDown") {
        event.preventDefault();
        goToPage(clampPageNumber(currentPage + 1, numPages));
        return;
      }
      if (lower === "k" || key === "ArrowUp" || key === "PageUp") {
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
    onEscape,
  ]);
}
