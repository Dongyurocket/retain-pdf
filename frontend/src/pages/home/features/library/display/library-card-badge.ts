// 书架卡片状态徽标与处理中状态解析。
// - 终态/馆藏：高对比语义胶囊（白纸封面与暗色皮肤均清晰可读）
// - 进行中：区分「排队中 (queued)」与「翻译中/OCR/渲染 (running)」，由 BookCardProcessingOverlay 承载。

import type { LibraryCardBadge, LibraryCardItem } from "../types.js";
import {
  isRecentJobActive,
  recentJobProgressPercent,
  recentJobStageLabel,
  stageKeyForRecentJobLabel,
  isLibraryOnlyItem,
} from "../../../composition/external.js";

/**
 * @returns 终态/馆藏徽标；进行中返回 null（由 BookCardProcessingOverlay 区分排队与运行中）
 */
export function libraryCardBadge(item: LibraryCardItem = {}): LibraryCardBadge | null {
  if (isLibraryOnlyItem(item)) {
    return {
      label: "馆藏",
      icon: "archive",
      cls: "border border-border bg-paper/95 text-foreground/85 shadow-xs backdrop-blur-[4px]",
    };
  }

  const status = `${item.status || ""}`.trim().toLowerCase();
  const stageKey = stageKeyForRecentJobLabel(item);

  if (status === "failed" || stageKey === "failed") {
    return {
      label: "失败",
      icon: "alert",
      cls: "bg-destructive text-primary-foreground shadow-sm",
    };
  }
  if (status === "canceled" || status === "cancelled" || stageKey === "canceled") {
    return {
      label: "已取消",
      icon: "clock",
      cls: "border border-border bg-paper/95 text-muted-foreground shadow-xs backdrop-blur-[4px]",
    };
  }

  // 进行中（含排队/重试）：由 BookCardProcessingOverlay 渲染
  if (isLibraryCardProcessing(item)) {
    return null;
  }

  // 已完成
  if (status === "succeeded" || stageKey === "done") {
    return {
      label: "已翻译",
      icon: "languages",
      cls: "bg-primary text-primary-foreground shadow-sm",
    };
  }

  // 排队 / 运行中（兜底）
  if (isRecentJobActive(item) || status === "queued" || status === "running") {
    return null;
  }

  return null;
}

/** 是否处于进行中状态（含排队中与运行中） */
export function isLibraryCardProcessing(item: LibraryCardItem = {}): boolean {
  if (isLibraryOnlyItem(item)) return false;
  const status = `${item.status || ""}`.trim().toLowerCase();
  if (status === "failed" || status === "canceled" || status === "cancelled") {
    return false;
  }
  if (status === "queued" || status === "running" || status === "pending") {
    return true;
  }
  // 重试后偶发 status 未及时变、但 stage 已回到 ocr/翻译/渲染
  const stage = stageKeyForRecentJobLabel(item);
  if (["ocr", "translate", "render", "queued"].includes(stage)) {
    if (status === "succeeded" && stage === "done") return false;
    if (status === "succeeded" || status === "") return true;
  }
  if (status === "succeeded" || stage === "done") return false;
  return isRecentJobActive(item);
}

/** 是否为「排队中」（区别于正在执行 OCR/翻译/渲染） */
export function isLibraryCardQueued(item: LibraryCardItem = {}): boolean {
  if (!isLibraryCardProcessing(item)) return false;
  const status = `${item.status || ""}`.trim().toLowerCase();
  const stage = stageKeyForRecentJobLabel(item);
  if (stage === "ocr" || stage === "translate" || stage === "render") {
    return false;
  }
  return status === "queued" || status === "pending" || stage === "queued";
}

/** 运行中阶段的紧凑展示文案（如「OCR 识别中 45%」「翻译中 62%」「排版渲染中」） */
export function libraryCardProcessingLabel(item: LibraryCardItem = {}): string {
  if (isLibraryCardQueued(item)) {
    return "排队中";
  }
  const stage = stageKeyForRecentJobLabel(item);
  let base = "";
  if (stage === "ocr") {
    base = "OCR 识别中";
  } else if (stage === "translate") {
    base = "翻译中";
  } else if (stage === "render") {
    base = "排版渲染中";
  } else {
    const raw = `${recentJobStageLabel(item) || ""}`.trim();
    base = raw && raw !== "-" ? raw : "翻译中";
  }
  const percent = recentJobProgressPercent(item);
  if (Number.isFinite(percent) && percent > 0 && percent < 100) {
    return `${base} ${Math.round(percent)}%`;
  }
  return base;
}
