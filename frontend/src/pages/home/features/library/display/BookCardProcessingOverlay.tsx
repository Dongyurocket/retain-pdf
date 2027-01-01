// 封面进行中浮层：区分「排队中 (queued)」与「运行中 (running)」。
// - 排队中：保持封面清晰不糊灰，仅在左上角渲染柔和时钟胶囊「排队中」。
// - 运行中：不再用整面灰糊转圈遮盖封面，改为封面底部的紧凑阶段胶囊 + 3.5px 细进度条。

import { cn } from "@/lib/utils";
import { BadgeIcon } from "./library-card-badge-icon.jsx";

export type BookCardProcessingOverlayProps = {
  /** 列表缩略图用更小尺寸 */
  compact?: boolean;
  /** 区分排队中 vs 运行中（默认 running 以兼容旧调用） */
  state?: "queued" | "running";
  /** 运行中阶段文案（如 OCR 识别中 45% / 翻译中 62% / 排版渲染中） */
  stageLabel?: string;
  /** 进度百分比 0–100（非有限数时显示柔和脉冲条） */
  percent?: number;
  /** 批量模式下隐藏左上角排队胶囊，避免与勾选框碰撞 */
  hideTopBadge?: boolean;
  className?: string;
};

export function BookCardProcessingOverlay({
  compact = false,
  state = "running",
  stageLabel = "翻译中",
  percent,
  hideTopBadge = false,
  className = "",
}: BookCardProcessingOverlayProps) {
  const hasPercent = typeof percent === "number" && Number.isFinite(percent);
  const clampedPercent = hasPercent ? Math.max(4, Math.min(100, percent)) : 0;

  if (compact) {
    return (
      <div
        className={cn(
          "book-card-processing-overlay pointer-events-none absolute inset-0 z-[5]",
          className,
        )}
        data-processing="true"
        data-processing-state={state}
        aria-hidden="true"
      >
        {state === "queued" ? (
          <span className="absolute bottom-1 right-1 flex h-4 w-4 items-center justify-center rounded-full border border-border bg-paper/95 text-muted-foreground shadow-xs">
            <BadgeIcon name="clock" className="h-2.5 w-2.5" />
          </span>
        ) : (
          <div className="absolute inset-x-0 bottom-0 h-[3px] overflow-hidden bg-scrim/15">
            <div
              className={cn(
                "h-full bg-primary transition-[width] duration-500",
                !hasPercent && "w-1/2 animate-pulse",
              )}
              style={hasPercent ? { width: `${clampedPercent}%` } : undefined}
            />
          </div>
        )}
      </div>
    );
  }

  if (state === "queued") {
    return (
      <div
        className={cn(
          "book-card-processing-overlay pointer-events-none absolute inset-0 z-[5]",
          className,
        )}
        data-processing="true"
        data-processing-state="queued"
        aria-hidden="true"
      >
        {!hideTopBadge ? (
          <div className="absolute left-2 top-2 z-10 max-w-[calc(100%-3rem)]">
            <span
              className="book-card-status-badge inline-flex h-5 shrink-0 items-center gap-1 whitespace-nowrap rounded-full border border-border bg-paper/95 pl-1.5 pr-2 text-[10px] font-medium leading-none text-foreground/85 shadow-sm backdrop-blur-[4px]"
              data-badge-label="排队中"
              data-badge-icon="clock"
            >
              <BadgeIcon name="clock" />
              <span className="shrink-0 whitespace-nowrap">排队中</span>
            </span>
          </div>
        ) : null}
      </div>
    );
  }

  return (
    <div
      className={cn(
        "book-card-processing-overlay pointer-events-none absolute inset-x-0 bottom-0 z-[5] flex flex-col justify-end",
        className,
      )}
      data-processing="true"
      data-processing-state="running"
      aria-hidden="true"
    >
      <div className="px-2 pb-2 transition-opacity duration-150 group-hover:opacity-0 group-focus-within:opacity-0">
        <span
          className="inline-flex max-w-full items-center gap-1.5 rounded-full border border-border/80 bg-paper/95 px-2.5 py-1 text-[10px] font-medium leading-none text-foreground shadow-sm backdrop-blur-[6px]"
          data-stage-pill="true"
        >
          <BadgeIcon name="loader" className="text-primary" />
          <span className="truncate tabular-nums">{stageLabel || "翻译中"}</span>
        </span>
      </div>
      <div className="h-[3.5px] w-full overflow-hidden bg-scrim/15">
        <div
          className={cn(
            "h-full bg-primary transition-[width] duration-500 ease-out",
            !hasPercent && "w-2/5 animate-pulse",
          )}
          style={hasPercent ? { width: `${clampedPercent}%` } : undefined}
        />
      </div>
    </div>
  );
}
