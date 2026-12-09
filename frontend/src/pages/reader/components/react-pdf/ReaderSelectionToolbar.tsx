// 选文浮条：添加批注（新阅读器专用）

import { StickyNote, X } from "lucide-react";
import { useLayoutEffect, useRef, useState } from "react";
import type { ReaderTextSelection } from "../../hooks/use-reader-text-selection.js";
import { useServerExcerpt } from "../../hooks/use-server-excerpt.js";

export type ReaderSelectionToolbarProps = {
  selection: ReaderTextSelection | null;
  onAddNote: (selection: ReaderTextSelection) => void;
  onDismiss: () => void;
};

function clipQuote(text: string, max = 42) {
  const t = `${text || ""}`.replace(/\s+/g, " ").trim();
  if (t.length <= max) return t;
  return `${t.slice(0, max).trim()}…`;
}

export function ReaderSelectionToolbar({
  selection,
  onAddNote,
  onDismiss,
}: ReaderSelectionToolbarProps) {
  const excerpt = useServerExcerpt(selection);
  const toolbarRef = useRef<HTMLDivElement | null>(null);
  const [height, setHeight] = useState(160);
  useLayoutEffect(() => {
    const measured = toolbarRef.current?.getBoundingClientRect().height;
    if (measured && measured !== height) setHeight(measured);
  }, [selection, excerpt.status, height]);
  if (!selection) {
    return null;
  }

  const vw = typeof window !== "undefined" ? window.innerWidth : 800;
  const vh = typeof window !== "undefined" ? window.innerHeight : 600;
  const midX = selection.rect.left + selection.rect.width / 2;
  const halfWidth = Math.min(320, vw - 24) / 2;
  const left = Math.min(Math.max(12 + halfWidth, midX), vw - halfWidth - 12);

  // 优先选区上方；空间不够则翻到下方
  const preferAbove = selection.rect.top > height + 16;
  const top = preferAbove
    ? Math.max(12, selection.rect.top - 8)
    : Math.max(12, Math.min(vh - height - 12, selection.rect.top + selection.rect.height + 8));
  const place = preferAbove ? "above" : "below";

  const paneLabel = selection.pane === "translated" ? "译文" : "原文";
  const quote = clipQuote(selection.quote);

  return (
    <div
      ref={toolbarRef}
      className={`reader-sel-pop reader-sel-pop--${place}`}
      style={{ left, top }}
      role="toolbar"
      aria-label="选区操作"
    >
      <div className="reader-sel-pop-card">
        <div className="reader-sel-pop-quote" title={selection.quote}>
          <span className="reader-sel-pop-mark" aria-hidden="true">“</span>
          <span className="reader-sel-pop-quote-text">{quote}</span>
        </div>

        <div className="reader-sel-pop-meta">
          <span className="reader-sel-pop-chip">第 {selection.page} 页</span>
          <span className={`reader-sel-pop-chip reader-sel-pop-chip--${selection.pane}`}>
            {paneLabel}
          </span>
        </div>

        <div className="reader-sel-pop-actions">
          <button type="button" className="reader-sel-pop-btn reader-sel-pop-btn--primary" disabled={excerpt.busy}
            onClick={() => excerpt.save(selection)}>{excerpt.busy ? "收藏中…" : "加入收藏 / 摘录"}</button>
          <button
            type="button"
            className="reader-sel-pop-btn reader-sel-pop-btn--primary"
            onClick={() => onAddNote(selection)}
          >
            <StickyNote size={15} strokeWidth={2.25} aria-hidden />
            <span>添加批注</span>
          </button>
          <button
            type="button"
            className="reader-sel-pop-btn reader-sel-pop-btn--ghost"
            onClick={onDismiss}
            aria-label="取消选区"
            title="取消"
          >
            <X size={15} strokeWidth={2.5} aria-hidden />
          </button>
        </div>
        {excerpt.status ? <p role="status">{excerpt.status}</p> : null}
      </div>
      <span className="reader-sel-pop-caret" aria-hidden="true" />
    </div>
  );
}
