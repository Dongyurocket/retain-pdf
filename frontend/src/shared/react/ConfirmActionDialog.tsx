// 轻量化应用内确认弹窗：替代裸 window.confirm，用于高代价/破坏性操作护栏
// （如 bypass_cache 重翻、重启本地后端、取消运行中任务、未保存设置离开确认）。
// 采用无外部 DOM 依赖的自包含对话层，关闭时不挂载且兼容精简测试环境。

import { useEffect, useId } from "react";

export type ConfirmActionDialogProps = {
  open: boolean;
  title: string;
  description: string;
  warning?: string;
  confirmLabel?: string;
  cancelLabel?: string;
  danger?: boolean;
  busy?: boolean;
  onConfirm: () => void | Promise<void>;
  onCancel: () => void;
};

export function ConfirmActionDialog({
  open,
  title,
  description,
  warning = "",
  confirmLabel = "确认执行",
  cancelLabel = "取消",
  danger = false,
  busy = false,
  onConfirm,
  onCancel,
}: ConfirmActionDialogProps) {
  const titleId = useId();
  const descId = useId();

  useEffect(() => {
    if (!open) return undefined;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !busy) {
        event.preventDefault();
        event.stopPropagation();
        onCancel();
      }
    };
    globalThis.document?.addEventListener("keydown", onKeyDown, true);
    return () => {
      globalThis.document?.removeEventListener("keydown", onKeyDown, true);
    };
  }, [open, busy, onCancel]);

  if (!open) return null;

  return (
    <>
      <div
        className="status-detail-dialog-overlay"
        aria-hidden="true"
        onClick={() => {
          if (!busy) onCancel();
        }}
      />
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={descId}
        className="desktop-dialog max-w-[440px] z-[115]"
        data-confirm-action-dialog=""
      >
        <div className="desktop-shell">
          <div className="desktop-head">
            <h2 id={titleId} className="text-base font-semibold text-foreground">{title}</h2>
            <button
              type="button"
              className="dialog-close-btn"
              aria-label="关闭确认弹窗"
              disabled={busy}
              onClick={onCancel}
            >
              ×
            </button>
          </div>
          <div className="desktop-body">
            <p id={descId} className="m-0 whitespace-pre-line text-sm leading-relaxed text-foreground">
              {description}
            </p>
            {warning ? (
              <p
                role="alert"
                className="m-0 rounded-xl border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs leading-relaxed text-destructive"
              >
                {warning}
              </p>
            ) : null}
            <div className="mt-2 flex flex-wrap items-center justify-end gap-2">
              <button
                type="button"
                className="app-button secondary min-h-9 px-4 text-xs"
                data-confirm-action-cancel=""
                disabled={busy}
                onClick={onCancel}
              >
                {cancelLabel}
              </button>
              <button
                type="button"
                className={`app-button min-h-9 px-4 text-xs${danger ? " danger" : ""}`}
                data-confirm-action-accept=""
                disabled={busy}
                onClick={() => void onConfirm()}
              >
                {busy ? "执行中…" : confirmLabel}
              </button>
            </div>
          </div>
        </div>
      </div>
    </>
  );
}
