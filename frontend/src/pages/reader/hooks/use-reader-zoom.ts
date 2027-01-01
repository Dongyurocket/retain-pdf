// 阅读器缩放：50% = 半屏宽，100% = 全屏宽，最高 250%；
// 变更前经 useReadingAnchor.lockFromShell() 锁定页级锚点，避免缩放抖动与漂移；
// 同时支持 Ctrl+滚轮 缩放。

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import type { RefObject } from "react";
import {
  clampReaderZoom,
  defaultZoomForMode,
  preserveScrollCenter,
  stepReaderZoom,
} from "../pdf/reader-zoom.js";
import {
  alignShellToProgress,
  type PageScrollProgress,
} from "../pdf/scroll-to-page.js";

export type ReaderZoomApi = {
  userZoom: number;
  onZoomChange: (zoom: number) => void;
  stepZoom: (direction: 1 | -1) => void;
  resetZoom: (mode?: string) => void;
};

export type UseReaderZoomOptions = {
  lockFromShell?: () => PageScrollProgress;
  primaryPane?: "source" | "translated";
  shellEl?: HTMLElement | null;
};

export function useReaderZoom(
  initialMode?: string,
  shellRef?: RefObject<HTMLElement | null>,
  options: UseReaderZoomOptions = {},
): ReaderZoomApi {
  const { lockFromShell, primaryPane = "source", shellEl } = options;
  const [userZoom, setUserZoom] = useState(() => defaultZoomForMode(initialMode));
  const zoomRef = useRef(userZoom);
  zoomRef.current = userZoom;
  const pendingRatioRef = useRef(1);
  const pendingAnchorRef = useRef<PageScrollProgress | null>(null);
  const lockFromShellRef = useRef(lockFromShell);
  lockFromShellRef.current = lockFromShell;
  const primaryPaneRef = useRef(primaryPane);
  primaryPaneRef.current = primaryPane;

  const onZoomChange = useCallback((zoom: number) => {
    const next = clampReaderZoom(zoom);
    const prev = zoomRef.current;
    if (Math.abs(next - prev) < 0.0005) {
      return;
    }
    if (typeof lockFromShellRef.current === "function") {
      pendingAnchorRef.current = lockFromShellRef.current();
    }
    pendingRatioRef.current = next / (prev || 1);
    setUserZoom(next);
  }, []);

  const stepZoom = useCallback((direction: 1 | -1) => {
    onZoomChange(stepReaderZoom(zoomRef.current, direction));
  }, [onZoomChange]);

  const resetZoom = useCallback((mode?: string) => {
    onZoomChange(defaultZoomForMode(mode));
  }, [onZoomChange]);

  // Ctrl + 滚轮（或 macOS Meta + 滚轮）缩放
  useEffect(() => {
    const target = shellEl || shellRef?.current;
    if (!target) return;
    const onWheel = (event: WheelEvent) => {
      if (!event.ctrlKey && !event.metaKey) return;
      if (!Number.isFinite(event.deltaY) || event.deltaY === 0) return;
      event.preventDefault();
      stepZoom(event.deltaY < 0 ? 1 : -1);
    };
    target.addEventListener("wheel", onWheel, { passive: false });
    return () => target.removeEventListener("wheel", onWheel);
  }, [shellEl, shellRef, stepZoom]);

  // 页宽变更提交后，优先按锁定页级锚点回钉，辅以水平居中保持
  useLayoutEffect(() => {
    const ratio = pendingRatioRef.current;
    const lockedAnchor = pendingAnchorRef.current;
    if (Math.abs(ratio - 1) < 0.001 && !lockedAnchor) {
      return;
    }
    pendingRatioRef.current = 1;
    pendingAnchorRef.current = null;
    if (lockedAnchor && shellRef?.current) {
      const cancel = alignShellToProgress(
        () => shellRef.current,
        lockedAnchor,
        {
          behavior: "auto",
          pane: primaryPaneRef.current,
          delaysMs: [0, 32, 120],
        },
      );
      return cancel;
    }
    preserveScrollCenter(shellRef?.current, ratio);
    return undefined;
  }, [userZoom, shellRef]);

  return { userZoom, onZoomChange, stepZoom, resetZoom };
}
