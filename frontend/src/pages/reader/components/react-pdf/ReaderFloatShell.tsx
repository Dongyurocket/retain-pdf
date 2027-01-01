// 通用悬浮窗壳：拖标题、Esc 关闭、位置持久化

import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from "react";
import { GripHorizontal, X } from "lucide-react";

export type ReaderFloatShellProps = {
  id: string;
  open: boolean;
  title: string;
  subtitle?: string;
  titleIcon?: ReactNode;
  storageKey: string;
  ariaLabel: string;
  className?: string;
  /** 默认宽（px），会 min 到视口 */
  width?: number;
  onClose: () => void;
  toolbar?: ReactNode;
  children: ReactNode;
};

type PanelPos = { x: number; y: number };

const EDGE = 12;
const TOP_SAFE = 60;
const DRAG_THRESHOLD = 4;

export function clampFloatPanelPos(
  x: number,
  y: number,
  panelWidth: number,
  panelHeight: number,
  viewportWidth = typeof window !== "undefined" ? window.innerWidth : 1280,
  viewportHeight = typeof window !== "undefined" ? window.innerHeight : 800,
): PanelPos {
  const effectiveW = Math.min(panelWidth, Math.max(120, viewportWidth - EDGE * 2));
  const effectiveH = Math.min(panelHeight, Math.max(120, viewportHeight - TOP_SAFE - EDGE));
  const maxX = Math.max(EDGE, viewportWidth - effectiveW - EDGE);
  const maxY = Math.max(TOP_SAFE, viewportHeight - effectiveH - EDGE);
  return {
    x: Math.min(maxX, Math.max(EDGE, x)),
    y: Math.min(maxY, Math.max(TOP_SAFE, y)),
  };
}

function clampPos(x: number, y: number, width: number, measuredHeight?: number): PanelPos {
  if (typeof window === "undefined") return { x, y: Math.max(TOP_SAFE, y) };
  const h = measuredHeight && measuredHeight > 0
    ? measuredHeight
    : Math.min(window.innerHeight * 0.72, 560);
  return clampFloatPanelPos(x, y, width, h, window.innerWidth, window.innerHeight);
}

function defaultPos(width: number): PanelPos {
  if (typeof window === "undefined") return { x: 24, y: TOP_SAFE + 12 };
  const w = Math.min(width, window.innerWidth - EDGE * 2);
  return clampPos(window.innerWidth - w - 20, TOP_SAFE + 12, width);
}

function loadPos(key: string, width: number): PanelPos {
  try {
    const raw = localStorage.getItem(key);
    if (!raw) return defaultPos(width);
    const parsed = JSON.parse(raw) as Partial<PanelPos>;
    if (typeof parsed.x === "number" && typeof parsed.y === "number") {
      return clampPos(parsed.x, parsed.y, width);
    }
  } catch {
    /* ignore */
  }
  return defaultPos(width);
}

function savePos(key: string, pos: PanelPos) {
  try {
    localStorage.setItem(key, JSON.stringify(pos));
  } catch {
    /* ignore */
  }
}

export function ReaderFloatShell({
  id,
  open,
  title,
  subtitle = "拖动标题可移动",
  titleIcon,
  storageKey,
  ariaLabel,
  className = "",
  width = 360,
  onClose,
  toolbar,
  children,
}: ReaderFloatShellProps) {
  const [pos, setPos] = useState<PanelPos>(() => loadPos(storageKey, width));
  const [dragging, setDragging] = useState(false);
  const panelRef = useRef<HTMLElement | null>(null);
  const dragRef = useRef<{
    pointerId: number;
    startX: number;
    startY: number;
    originX: number;
    originY: number;
    moved: boolean;
  } | null>(null);

  const measurePanelSize = useCallback(() => {
    const rect = panelRef.current?.getBoundingClientRect();
    const measuredW = rect?.width || panelRef.current?.offsetWidth || width;
    const measuredH = rect?.height || panelRef.current?.offsetHeight || 0;
    return { measuredW, measuredH };
  }, [width]);

  const clampWithMeasured = useCallback(
    (x: number, y: number) => {
      const { measuredW, measuredH } = measurePanelSize();
      return clampPos(x, y, measuredW, measuredH);
    },
    [measurePanelSize],
  );

  useLayoutEffect(() => {
    if (!open) return;
    setPos((p) => clampWithMeasured(p.x, p.y));
  }, [open, width, clampWithMeasured]);

  useEffect(() => {
    if (!open) return;
    const onResize = () => setPos((p) => clampWithMeasured(p.x, p.y));
    window.addEventListener("resize", onResize);
    let ro: ResizeObserver | null = null;
    if (panelRef.current && typeof ResizeObserver !== "undefined") {
      ro = new ResizeObserver(onResize);
      ro.observe(panelRef.current);
    }
    return () => {
      window.removeEventListener("resize", onResize);
      ro?.disconnect();
    };
  }, [open, clampWithMeasured]);

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      const target = event.target as HTMLElement | null;
      if (target?.closest?.("textarea, input, select, [contenteditable='true']")) return;
      event.preventDefault();
      onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  const onPointerDown = useCallback((event: ReactPointerEvent<HTMLElement>) => {
    if (event.button !== 0) return;
    if ((event.target as HTMLElement)?.closest?.("button")) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    dragRef.current = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      originX: pos.x,
      originY: pos.y,
      moved: false,
    };
    setDragging(true);
  }, [pos.x, pos.y]);

  const onPointerMove = useCallback((event: ReactPointerEvent<HTMLElement>) => {
    const drag = dragRef.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    const dx = event.clientX - drag.startX;
    const dy = event.clientY - drag.startY;
    if (!drag.moved && Math.hypot(dx, dy) < DRAG_THRESHOLD) return;
    drag.moved = true;
    setPos(clampWithMeasured(drag.originX + dx, drag.originY + dy));
  }, [clampWithMeasured]);

  const endDrag = useCallback((event: ReactPointerEvent<HTMLElement>) => {
    const drag = dragRef.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    dragRef.current = null;
    setDragging(false);
    try {
      event.currentTarget.releasePointerCapture(event.pointerId);
    } catch {
      /* ignore */
    }
    if (drag.moved) {
      setPos((p) => {
        const next = clampWithMeasured(p.x, p.y);
        savePos(storageKey, next);
        return next;
      });
    }
  }, [storageKey, clampWithMeasured]);

  if (!open) return null;

  return (
    <aside
      ref={panelRef}
      id={id}
      className={`reader-notes-panel reader-notes-panel--float${dragging ? " is-dragging" : ""} ${className}`.trim()}
      style={{ left: pos.x, top: pos.y, width: Math.min(width, typeof window !== "undefined" ? window.innerWidth - 24 : width) }}
      aria-label={ariaLabel}
      role="dialog"
      aria-modal="false"
    >
      <header
        className="reader-notes-panel-head"
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={endDrag}
        onPointerCancel={endDrag}
      >
        <div className="reader-notes-panel-drag" aria-hidden="true">
          <GripHorizontal size={14} strokeWidth={2.25} />
        </div>
        <div className="reader-notes-panel-head-text">
          <strong>
            {titleIcon}
            {title}
          </strong>
          {subtitle ? <span>{subtitle}</span> : null}
        </div>
        <button type="button" className="reader-notes-close" aria-label={`关闭${title}`} onClick={onClose}>
          <X size={14} strokeWidth={2.5} aria-hidden />
        </button>
      </header>
      {toolbar ? <div className="reader-notes-panel-toolbar">{toolbar}</div> : null}
      <div className="reader-notes-panel-body">{children}</div>
    </aside>
  );
}
