// 单栏 PDF：栏不滚动；纵向由共享 scroll shell 负责（对齐旧 reader-scroll-shell）。
// 对照等高由父级 usePageRowSync 完成，不做 display:contents。

import {
  forwardRef,
  memo,
  useCallback,
  useEffect,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
} from "react";
import { Document } from "react-pdf";
import {
  useProtectedPdfFile,
  type ProtectedPdfFile,
} from "./useProtectedPdfFile.js";
import { setupReactPdf } from "./setup-react-pdf.js";
import { pageWidthFromShell } from "./reader-zoom.js";
import { DEFAULT_ASPECT, PdfPageSlot } from "./PdfPageSlot.js";
import type { PageRowHeights } from "./usePageRowSync.js";
import { READER_PAGE_SLOT_CLASS, type ReaderPaneId } from "./reader-dom-contract.js";

const OVERSCAN = 4;
const HIGH_ZOOM_OVERSCAN = 2;
export const MAX_ACTIVE_CANVAS_PAGES = 11;
export const MAX_ACTIVE_CANVAS_PAGES_HIGH_ZOOM = 7;
export const MAX_ACTIVE_TEXT_PAGES = 7;
const TEXT_ROOT_MARGIN = "25% 0px";

function capPagesAroundAnchor(pages: Set<number>, anchor: number, limit: number): Set<number> {
  if (pages.size <= limit) {
    return pages;
  }
  const ordered = Array.from(pages).sort((a, b) => {
    const distDiff = Math.abs(a - anchor) - Math.abs(b - anchor);
    return distDiff !== 0 ? distDiff : a - b;
  });
  return new Set(ordered.slice(0, limit));
}

function resolveAnchorPage(visiblePages: ReadonlySet<number>, numPages: number): number {
  if (visiblePages.size === 0) return 1;
  const sorted = Array.from(visiblePages).filter((p) => p >= 1 && p <= numPages).sort((a, b) => a - b);
  if (sorted.length === 0) return 1;
  return sorted[Math.floor(sorted.length / 2)];
}

/** 纯函数：供单测直接验证虚拟化窗口边界、隐藏栏卸载与活跃 canvas 硬上限 */
export function computeWindowedPages(options: {
  numPages: number;
  visible: boolean;
  canObserve: boolean;
  visiblePages: ReadonlySet<number>;
  userZoom?: number;
}): Set<number> {
  const { numPages, visible, canObserve, visiblePages, userZoom = 1 } = options;
  // 隐藏栏必须卸载画布与文本层，严禁回退全量页集合
  if (!visible || numPages <= 0) {
    return new Set<number>();
  }
  const highZoom = userZoom > 1.25;
  const maxCanvas = highZoom ? MAX_ACTIVE_CANVAS_PAGES_HIGH_ZOOM : MAX_ACTIVE_CANVAS_PAGES;
  if (!canObserve) {
    const end = Math.min(numPages, maxCanvas);
    return new Set(Array.from({ length: end }, (_, i) => i + 1));
  }
  const overscan = highZoom ? HIGH_ZOOM_OVERSCAN : OVERSCAN;
  if (visiblePages.size === 0) {
    const end = Math.min(numPages, Math.min(overscan * 2 + 1, maxCanvas));
    return new Set(Array.from({ length: end }, (_, i) => i + 1));
  }
  const result = new Set<number>();
  for (const page of visiblePages) {
    for (let d = -overscan; d <= overscan; d += 1) {
      const n = page + d;
      if (n >= 1 && n <= numPages) result.add(n);
    }
  }
  return capPagesAroundAnchor(result, resolveAnchorPage(visiblePages, numPages), maxCanvas);
}

/** 纯函数：计算允许挂载文本层的活跃页集合，受 windowedSet 与 MAX_ACTIVE_TEXT_PAGES 硬上限约束 */
export function computeActiveTextPages(options: {
  visible: boolean;
  canObserve: boolean;
  windowedPages: ReadonlySet<number>;
  textPages: ReadonlySet<number>;
  visiblePages?: ReadonlySet<number>;
}): Set<number> {
  const { visible, canObserve, windowedPages, textPages, visiblePages = textPages } = options;
  if (!visible || windowedPages.size === 0) {
    return new Set<number>();
  }
  const candidates = new Set<number>();
  if (!canObserve) {
    for (const p of windowedPages) candidates.add(p);
  } else {
    for (const p of textPages) {
      if (windowedPages.has(p)) candidates.add(p);
    }
  }
  const anchor = resolveAnchorPage(visiblePages.size > 0 ? visiblePages : candidates, Math.max(1, ...windowedPages));
  return capPagesAroundAnchor(candidates, anchor, MAX_ACTIVE_TEXT_PAGES);
}

/**
 * 页宽按「shell 全宽 × zoom%」计算，与当前栏宽无关。
 * pageWidthOverride 在此语义下应传 shell 全宽（不是半宽）。
 */

function readerDevicePixelRatio(): number {
  const dpr = typeof window !== "undefined" ? window.devicePixelRatio || 1 : 1;
  return Math.max(1, Math.min(dpr, 2));
}

import type { ReaderPaneLoadState } from "../hooks/use-reader-session.js";

export type PdfDocumentPaneProps = {
  pane: ReaderPaneId;
  url?: string;
  preloadedFile?: ProtectedPdfFile | null;
  paneState?: ReaderPaneLoadState;
  onRetry?: () => void;
  userZoom?: number;
  visible?: boolean;
  emptyLabel?: string;
  scrollRoot?: HTMLElement | null;
  /**
   * 阅读区全宽（shell clientWidth）。
   * 页绘制宽 = pageWidthFromShell(此值, userZoom)，不随单栏/半栏变化。
   */
  pageWidthOverride?: number | null;
  /** 对照行高同步 */
  rowHeights?: PageRowHeights;
  onMetrics?: () => void;
  onLoadSuccess?: (info: { numPages: number; pane: ReaderPaneId }) => void;
  onLoadError?: (error: Error, pane: ReaderPaneId) => void;
  onNumPagesChange?: (numPages: number, pane: ReaderPaneId) => void;
};

const PdfDocumentPaneInner = forwardRef<HTMLElement, PdfDocumentPaneProps>(
  function PdfDocumentPaneInner(
    {
      pane,
      url = "",
      preloadedFile = null,
      paneState,
      onRetry,
      userZoom = 1,
      visible = true,
      emptyLabel = "暂无 PDF",
      scrollRoot = null,
      pageWidthOverride = null,
      rowHeights,
      onMetrics,
      onLoadSuccess,
      onLoadError,
      onNumPagesChange,
    },
    ref,
  ) {
    // 渲染期配置 worker，而不是模块顶层：workerSrc 取自宿主注入的 adapters，
    // 模块求值时机由打包器的 chunk 顺序决定，不保证晚于 adapters 注入。
    setupReactPdf();
    const managedBySession = Boolean(paneState);
    const fallbackFetch = useProtectedPdfFile(managedBySession ? "" : url, preloadedFile);
    const file = managedBySession ? preloadedFile : fallbackFetch.file;
    const loading = managedBySession ? paneState!.status === "loading" : fallbackFetch.loading;
    const fetchError = managedBySession
      ? (paneState!.status === "error" ? paneState!.error || "PDF 加载失败" : "")
      : fallbackFetch.error;
    const [numPages, setNumPages] = useState(0);
    const [docError, setDocError] = useState("");
    const [paneEl, setPaneEl] = useState<HTMLElement | null>(null);
    const [paneWidth, setPaneWidth] = useState(480);
    const widthTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
    const lastWidthRef = useRef(0);
    const dpr = useMemo(() => readerDevicePixelRatio(), []);

    useImperativeHandle(ref, () => paneEl as HTMLElement, [paneEl]);

    // 页宽只跟 shell 全宽 + zoom 走，禁止用本栏 clientWidth（对照会变成 25%）
    useEffect(() => {
      const w = pageWidthOverride && pageWidthOverride >= 80
        ? pageWidthOverride
        : (scrollRoot?.clientWidth || 0);
      if (!Number.isFinite(w) || w < 80) return;
      if (Math.abs(w - lastWidthRef.current) < 8) return;
      lastWidthRef.current = w;
      setPaneWidth(w);
    }, [pageWidthOverride, scrollRoot, visible]);

    // shell 尺寸变化时同步
    useEffect(() => {
      if (!scrollRoot || typeof ResizeObserver === "undefined") return;
      if (pageWidthOverride && pageWidthOverride >= 80) return;
      const ro = new ResizeObserver((entries) => {
        const w = entries[0]?.contentRect?.width ?? scrollRoot.clientWidth;
        if (!Number.isFinite(w) || w < 80) return;
        if (widthTimerRef.current) clearTimeout(widthTimerRef.current);
        widthTimerRef.current = setTimeout(() => {
          if (Math.abs(w - lastWidthRef.current) < 8) return;
          lastWidthRef.current = w;
          setPaneWidth(w);
        }, 80);
      });
      ro.observe(scrollRoot);
      return () => {
        ro.disconnect();
        if (widthTimerRef.current) clearTimeout(widthTimerRef.current);
      };
    }, [scrollRoot, pageWidthOverride]);

    const pageWidth = useMemo(
      () => pageWidthFromShell(paneWidth, userZoom),
      [paneWidth, userZoom],
    );

    // --- virtualization: aspect cache keeps placeholder heights correct when windowed out ---
    const [aspectCache, setAspectCache] = useState<Map<number, number>>(() => new Map());
    const [visiblePages, setVisiblePages] = useState<Set<number>>(() => new Set());
    const sentinelRefs = useRef<Map<number, HTMLDivElement>>(new Map());
    const sentinelCallbackCache = useRef<Map<number, (el: HTMLDivElement | null) => void>>(new Map());
    const windowingObserverRef = useRef<IntersectionObserver | null>(null);
    const textObserverRef = useRef<IntersectionObserver | null>(null);
    const [textPages, setTextPages] = useState<Set<number>>(() => new Set());

    const handleAspectChange = useCallback((pn: number, aspect: number) => {
      setAspectCache((prev) => {
        if (prev.get(pn) === aspect) return prev;
        const next = new Map(prev);
        next.set(pn, aspect);
        return next;
      });
    }, []);

    const registerSentinel = useCallback((pn: number, el: HTMLDivElement | null) => {
      const map = sentinelRefs.current;
      const prev = map.get(pn);
      if (prev) {
        for (const observer of [windowingObserverRef.current, textObserverRef.current]) {
          try {
            observer?.unobserve(prev);
          } catch {
            // ignore
          }
        }
      }
      if (el) {
        map.set(pn, el);
        if (windowingObserverRef.current) {
          try {
            windowingObserverRef.current.observe(el);
          } catch {
            // ignore
          }
        }
        if (textObserverRef.current) {
          try {
            textObserverRef.current.observe(el);
          } catch {
            // ignore
          }
        }
      } else {
        map.delete(pn);
      }
    }, []);

    const getSentinelRef = useCallback((pn: number) => {
      let cb = sentinelCallbackCache.current.get(pn);
      if (!cb) {
        cb = (el: HTMLDivElement | null) => {
          registerSentinel(pn, el);
        };
        sentinelCallbackCache.current.set(pn, cb);
      }
      return cb;
    }, [registerSentinel]);
    // expands to +/- OVERSCAN to form windowed set.
    useEffect(() => {
      if (!scrollRoot || typeof IntersectionObserver === "undefined") return;
      const obs = new IntersectionObserver(
        (entries) => {
          setVisiblePages((prev) => {
            const next = new Set(prev);
            let changed = false;
            for (const ent of entries) {
              const target = ent.target as HTMLElement;
              const pn = Number(target.getAttribute("data-reader-page"));
              if (!Number.isFinite(pn)) continue;
              if (ent.isIntersecting) {
                if (!next.has(pn)) {
                  next.add(pn);
                  changed = true;
                }
              } else {
                if (next.has(pn)) {
                  next.delete(pn);
                  changed = true;
                }
              }
            }
            return changed ? next : prev;
          });
        },
        { root: scrollRoot, rootMargin: "0px", threshold: 0 },
      );
      windowingObserverRef.current = obs;
      for (const el of sentinelRefs.current.values()) {
        try {
          obs.observe(el);
        } catch {
          // ignore
        }
      }
      return () => {
        obs.disconnect();
        if (windowingObserverRef.current === obs) windowingObserverRef.current = null;
      };
    }, [scrollRoot]);

    useEffect(() => {
      if (!scrollRoot || typeof IntersectionObserver === "undefined") return;
      const observer = new IntersectionObserver(
        (entries) => {
          setTextPages((previous) => {
            let next: Set<number> | null = null;
            for (const entry of entries) {
              const pageNumber = Number(
                (entry.target as HTMLElement).getAttribute("data-reader-page"),
              );
              if (!Number.isFinite(pageNumber) || entry.isIntersecting === previous.has(pageNumber)) {
                continue;
              }
              next ||= new Set(previous);
              if (entry.isIntersecting) next.add(pageNumber);
              else next.delete(pageNumber);
            }
            return next || previous;
          });
        },
        { root: scrollRoot, rootMargin: TEXT_ROOT_MARGIN, threshold: 0 },
      );
      textObserverRef.current = observer;
      for (const element of sentinelRefs.current.values()) observer.observe(element);
      return () => {
        observer.disconnect();
        if (textObserverRef.current === observer) textObserverRef.current = null;
      };
    }, [scrollRoot]);

    // reset observed sets / cache when document url changes
    useEffect(() => {
      setVisiblePages(new Set());
      setTextPages(new Set());
      setAspectCache(new Map());
      sentinelRefs.current.clear();
      sentinelCallbackCache.current.clear();
    }, [url]);

    const handleLoadSuccess = useCallback(
      ({ numPages: pages }: { numPages: number }) => {
        setNumPages(pages);
        setDocError("");
        onNumPagesChange?.(pages, pane);
        onLoadSuccess?.({ numPages: pages, pane });
      },
      [onLoadSuccess, onNumPagesChange, pane],
    );

    const handleLoadError = useCallback(
      (err: Error) => {
        const message = err?.message || "PDF 解析失败";
        setDocError(message);
        setNumPages(0);
        onNumPagesChange?.(0, pane);
        onLoadError?.(err, pane);
      },
      [onLoadError, onNumPagesChange, pane],
    );

    const pageNumbers = useMemo(
      () => (numPages > 0 ? Array.from({ length: numPages }, (_, i) => i + 1) : []),
      [numPages],
    );

    const canObserve = Boolean(scrollRoot) && typeof IntersectionObserver !== "undefined";
    const windowedSet = useMemo(
      () => computeWindowedPages({ numPages, visible, canObserve, visiblePages, userZoom }),
      [numPages, visible, canObserve, visiblePages, userZoom],
    );
    const activeTextSet = useMemo(
      () => computeActiveTextPages({ visible, canObserve, windowedPages: windowedSet, textPages, visiblePages }),
      [visible, canObserve, windowedSet, textPages, visiblePages],
    );

    const showEmpty = !url || Boolean(fetchError) || Boolean(docError);
    const emptyText = !url
      ? emptyLabel
      : fetchError || docError || emptyLabel;

    return (
      <section
        ref={setPaneEl}
        className={`reader-panel reader-react-pdf-pane${visible ? "" : " is-hidden"}`}
        data-reader-pane={pane}
        data-reader-engine="react-pdf"
        data-reader-visible={visible ? "true" : "false"}
        aria-hidden={visible ? undefined : true}
        aria-label={pane === "source" ? "原文 PDF" : "译文 PDF"}
      >
        {showEmpty && !loading ? (
          <div className="reader-empty reader-react-pdf-empty" data-reader-pdf-empty={pane} role={fetchError || docError ? "alert" : undefined}>
            <span>{emptyText}</span>
            {(fetchError || docError) && onRetry ? (
              <button
                type="button"
                className="app-button secondary reader-pane-retry-btn"
                data-reader-pane-retry={pane}
                onClick={onRetry}
              >
                重试
              </button>
            ) : null}
          </div>
        ) : null}
        {loading ? (
          <div className="reader-empty reader-react-pdf-loading" data-reader-pdf-loading={pane}>
            {pane === "source" ? "正在加载原文 PDF…" : "正在加载译文 PDF…"}
          </div>
        ) : null}
        {file && !fetchError ? (
          <div className="reader-viewer-wrap reader-react-pdf-wrap">
            <Document
              file={file}
              loading={null}
              error={null}
              onLoadSuccess={handleLoadSuccess}
              onLoadError={handleLoadError}
              className="reader-react-pdf-document"
            >
              {pageNumbers.map((pageNumber) => {
                const isWindowed = windowedSet.has(pageNumber);
                const stableSentinelRef = getSentinelRef(pageNumber);
                if (isWindowed) {
                  return (
                    <PdfPageSlot
                      key={`${pane}-${pageNumber}`}
                      pane={pane}
                      pageNumber={pageNumber}
                      width={pageWidth}
                      devicePixelRatio={dpr}
                      scrollRoot={scrollRoot}
                      windowControlled={canObserve}
                      textLayer={
                        activeTextSet.has(pageNumber)
                        && (!canObserve || textPages.has(pageNumber))
                      }
                      syncedMinHeight={rowHeights?.get(pageNumber) || 0}
                      onMetrics={onMetrics}
                      cachedAspect={aspectCache.get(pageNumber)}
                      onAspectChange={handleAspectChange}
                      sentinelRef={stableSentinelRef}
                    />
                  );
                }
                // off-screen: keep placeholder div with correct height to preserve scroll height,
                // unmount Page canvas to free GPU memory (windowed rendering)
                const aspect = aspectCache.get(pageNumber) ?? DEFAULT_ASPECT;
                const naturalHeight = Math.max(120, Math.floor(pageWidth * aspect));
                const boxHeight = Math.max(naturalHeight, Math.ceil(rowHeights?.get(pageNumber) || 0));
                return (
                  <div
                    key={`${pane}-${pageNumber}`}
                    ref={stableSentinelRef}
                    data-reader-page={pageNumber}
                    data-reader-pane={pane}
                    data-natural-height={naturalHeight}
                    className={`${READER_PAGE_SLOT_CLASS} is-placeholder`}
                    style={{
                      width: pageWidth,
                      height: boxHeight,
                      minHeight: boxHeight,
                    }}
                  >
                    <div
                      className="reader-react-pdf-page-placeholder"
                      style={{ width: pageWidth, height: naturalHeight }}
                      aria-hidden
                    />
                  </div>
                );
              })}
            </Document>
          </div>
        ) : null}
      </section>
    );
  },
);

export const PdfDocumentPane = memo(PdfDocumentPaneInner);
