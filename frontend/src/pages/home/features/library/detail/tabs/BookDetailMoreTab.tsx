// Tab「更多」——聚焦阅读状态切换、彻底重新翻译与删除文档。
// 导出与产物已收敛到「翻译」Tab 单一入口，不再重复挂载 ArtifactExportPanel。

import { useState } from "react";
import { ReadingStatusPanel } from "../panels/ReadingStatusPanel.jsx";
import { DeleteFooterPanel } from "../panels/DeleteFooterPanel.jsx";
import { btn } from "../panels/ui.jsx";
import { APP_EVENTS } from "../../../../composition/external.js";
import { ConfirmActionDialog } from "../../../../../../shared/react/ConfirmActionDialog.jsx";

export type BookDetailMoreTabProps = {
  jobId?: string;
  isActive?: boolean;
  readingStatus: string;
  busy: string;
  onReadingStatusChange: (value: string) => void;
  onForceRetranslate?: () => void;
  error?: string;
  confirmingDelete: boolean;
  onDelete: () => void;
};

function dispatchForceRetranslate(jobId: string) {
  if (!jobId) return;
  if (globalThis.document?.dispatchEvent && typeof globalThis.CustomEvent === "function") {
    globalThis.document.dispatchEvent(
      new globalThis.CustomEvent(APP_EVENTS.retryStage, {
        bubbles: true,
        composed: true,
        detail: {
          stage: "ocr",
          jobId,
          forceFullReprocess: true,
        },
      }),
    );
  }
}

export function BookDetailMoreTab({
  jobId = "",
  isActive = false,
  readingStatus,
  busy,
  onReadingStatusChange,
  onForceRetranslate,
  error,
  confirmingDelete,
  onDelete,
}: BookDetailMoreTabProps) {
  const [confirmRetranslateOpen, setConfirmRetranslateOpen] = useState(false);
  const cleanJobId = `${jobId || ""}`.trim();
  const canForceRetranslate = Boolean(cleanJobId) && !cleanJobId.startsWith("doc:") && !isActive && !busy;

  return (
    <div
      className="book-detail-tab-more space-y-5 text-left"
      data-book-detail-tab="more"
    >
      <ReadingStatusPanel
        value={readingStatus}
        busy={busy}
        onChange={onReadingStatusChange}
      />

      {cleanJobId && !cleanJobId.startsWith("doc:") ? (
        <section
          className="rounded-xl border border-border/60 bg-muted/15 p-4 text-left"
          aria-label="彻底重新翻译"
        >
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0 flex-1 space-y-1">
              <p className="text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
                彻底重新翻译
              </p>
              <p className="text-xs leading-relaxed text-muted-foreground">
                忽略已有分片与 OCR/翻译缓存，从头彻底重跑（重新解析与翻译）。
              </p>
            </div>
            <button
              id="book-detail-force-retranslate-btn"
              type="button"
              className={btn("outline")}
              disabled={!canForceRetranslate}
              onClick={() => setConfirmRetranslateOpen(true)}
            >
              重新解析并翻译
            </button>
          </div>
        </section>
      ) : null}

      <DeleteFooterPanel
        error={error}
        confirmingDelete={confirmingDelete}
        busy={busy}
        onDelete={onDelete}
      />

      <ConfirmActionDialog
        open={confirmRetranslateOpen}
        title="确认彻底重新翻译？"
        description="忽略已有分片与 OCR/翻译缓存，从头彻底重跑整份文档。如仅需常规重试（存在已完成分片缓存时自动复用），请在「翻译」标签页点击普通「重新 OCR」。"
        warning="此操作会忽略缓存并重新调用 OCR 与翻译服务，消耗相应 API 额度。"
        confirmLabel="确认重新翻译"
        cancelLabel="取消"
        danger
        onCancel={() => setConfirmRetranslateOpen(false)}
        onConfirm={() => {
          setConfirmRetranslateOpen(false);
          if (onForceRetranslate) {
            onForceRetranslate();
          } else {
            dispatchForceRetranslate(cleanJobId);
          }
        }}
      />
    </div>
  );
}
