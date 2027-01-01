// statusCard 快照 + 书架 live item 合并。
//
// 问题：
// 1) attachJobProgress → startPolling 首帧会推 placeholder
//    （status=queued, stage_detail=正在读取…），已完成书会被盖成排队。
// 2) 后台轮询书 A 时打开书 B 详情，全局 statusCard 存的是书 A；
//    当 snapJob !== itemJob 时严禁泄露书 A 的快照与产物按钮，必须按书 B 自身构建隔离快照。

import type { StatusCardJobRecord, StatusCardSnapshot } from "./status-card-store.js";

/** 书架 live 行（library item）上与进度合并相关的字段 */
export type StatusCardFallbackItem = {
  job_id?: string;
  active_job_id?: string;
  status?: string;
  stage?: string;
  stage_detail?: string;
  detail?: string;
  output_pdf_ready?: boolean;
  created_at?: string;
  updated_at?: string;
  progress?: {
    percent?: number;
    current?: number;
    total?: number;
    unit?: string;
  } | null;
  [key: string]: unknown;
};

function buildIsolatedFallbackSnapshot(
  fallbackItem: StatusCardFallbackItem,
  itemJob: string,
): StatusCardSnapshot {
  const itemStatus = `${fallbackItem.status || ""}`.trim().toLowerCase();
  const progress = fallbackItem.progress && typeof fallbackItem.progress === "object"
    ? fallbackItem.progress
    : {};
  const itemPercent = Number(progress.percent);
  const itemCurrent = Number(progress.current);
  const itemTotal = Number(progress.total);

  const cleanBase: StatusCardSnapshot = {
    jobId: itemJob,
    status: itemStatus || "idle",
    stageKey: "",
    visualStageKey: "",
    substageKey: "",
    label: "",
    value: "",
    detail: `${fallbackItem.stage_detail || fallbackItem.detail || ""}`.trim(),
    errorText: "",
    displayPercent: Number.isFinite(itemPercent) ? itemPercent : null,
    progressPercent: Number.isFinite(itemPercent) ? itemPercent : NaN,
    progressCurrent: Number.isFinite(itemCurrent) ? itemCurrent : NaN,
    progressTotal: Number.isFinite(itemTotal) ? itemTotal : NaN,
    progressFallbackText: "",
    progressText: "",
    progressUnit: `${progress.unit || ""}`.trim(),
    progressIndeterminate: false,
    cancelEnabled: false,
    readerReady: false,
    readerUrl: "",
    pdfReady: false,
    pdfUrl: "",
    markdownBundleReady: false,
    markdownBundleUrl: "",
    sourcePdfReady: false,
    sourcePdfUrl: "",
    stageProgressByKey: {},
    stageRetryActions: {},
    backgroundStages: [],
    summary: null,
    stagePresentation: null,
    job: {
      job_id: itemJob,
      status: itemStatus || "idle",
      stage: `${fallbackItem.stage || ""}`.trim(),
      stage_detail: `${fallbackItem.stage_detail || fallbackItem.detail || ""}`.trim(),
      timestamps: {
        started_at: (fallbackItem.created_at as string) || "",
        finished_at: (fallbackItem.updated_at as string) || "",
      },
    },
  };

  if (itemStatus === "succeeded") {
    return {
      ...cleanBase,
      status: "succeeded",
      stageKey: "done",
      visualStageKey: "done",
      label: "完成",
      value: "翻译 PDF 已生成",
      detail: `${fallbackItem.stage_detail || "任务完成"}`.trim(),
      displayPercent: 100,
      progressPercent: 100,
      progressCurrent: Number.isFinite(itemCurrent) ? itemCurrent : 100,
      progressTotal: Number.isFinite(itemTotal) && itemTotal > 0 ? itemTotal : 100,
      progressFallbackText: "完成",
      progressText: "渲染完成",
      progressUnit: "percent",
      progressIndeterminate: false,
      cancelEnabled: false,
      readerReady: true,
      pdfReady: Boolean(fallbackItem.output_pdf_ready ?? true),
      job: {
        job_id: itemJob,
        status: "succeeded",
        stage: "finished",
        stage_detail: (fallbackItem.stage_detail as string) || "任务完成",
        progress: {
          percent: 100,
          current: Number.isFinite(itemCurrent) ? itemCurrent : 100,
          total: Number.isFinite(itemTotal) && itemTotal > 0 ? itemTotal : 100,
          unit: "percent",
        },
        timestamps: {
          started_at: (fallbackItem.created_at as string) || "",
          finished_at: (fallbackItem.updated_at as string) || "",
        },
      },
    };
  }

  if (itemStatus === "failed") {
    return {
      ...cleanBase,
      status: "failed",
      label: "失败",
      value: "任务失败",
      cancelEnabled: false,
    };
  }

  if (itemStatus === "canceled" || itemStatus === "cancelled") {
    return {
      ...cleanBase,
      status: "canceled",
      label: "已取消",
      value: "任务已取消",
      cancelEnabled: false,
    };
  }

  if (itemStatus === "running" || itemStatus === "queued" || itemStatus === "pending") {
    return {
      ...cleanBase,
      status: itemStatus,
      stageKey: `${fallbackItem.stage || "ocr"}`.trim() || "ocr",
      label: itemStatus === "queued" ? "排队中" : "处理中",
      value: itemStatus === "queued" ? "排队中" : "处理中",
    };
  }

  return cleanBase;
}

/**
 * @param snapshot statusCardStore.snapshot
 * @param fallbackItem 书架 item
 */
export function mergeSnapshotWithFallback(
  snapshot: StatusCardSnapshot | null | undefined,
  fallbackItem: StatusCardFallbackItem | null = null,
): StatusCardSnapshot | null | undefined {
  if (!fallbackItem || typeof fallbackItem !== "object") {
    return snapshot;
  }
  const snapJob = `${snapshot?.jobId || ""}`.trim();
  const itemJob = `${fallbackItem.job_id || fallbackItem.active_job_id || ""}`.trim().replace(/^doc:/, "");
  if (!itemJob) {
    return snapshot;
  }
  // 跨书隔离：全局 statusCard 正显示其他书籍任务时，绝不泄露他书快照，改为使用本书 fallbackItem。
  if (snapJob && snapJob !== itemJob && !snapJob.startsWith("doc:")) {
    return buildIsolatedFallbackSnapshot(fallbackItem, itemJob);
  }

  const itemStatus = `${fallbackItem.status || ""}`.trim().toLowerCase();
  const snapStatus = `${snapshot?.status || ""}`.trim().toLowerCase();
  const snapIsWeak =
    !snapStatus
    || snapStatus === "queued"
    || !snapJob
    || `${snapshot?.detail || ""}`.includes("正在读取")
    || `${snapshot?.value || ""}`.includes("准备");

  const progress = fallbackItem.progress && typeof fallbackItem.progress === "object"
    ? fallbackItem.progress
    : {};
  const itemPercent = Number(progress.percent);
  const itemCurrent = Number(progress.current);
  const itemTotal = Number(progress.total);

  if (itemStatus === "succeeded" && (snapIsWeak || snapStatus !== "succeeded")) {
    const snapJobRecord = snapshot?.job as StatusCardJobRecord | null | undefined;
    const jobMatches = snapJobRecord
      && `${snapJobRecord.job_id || snapshot?.jobId || ""}`.trim() === itemJob;
    const succeededJob: StatusCardJobRecord = jobMatches && snapJobRecord
      ? snapJobRecord
      : {
          job_id: itemJob,
          status: "succeeded",
          stage: "finished",
          stage_detail: (fallbackItem.stage_detail as string) || "任务完成",
          progress: {
            percent: 100,
            current: itemCurrent || 100,
            total: itemTotal || 100,
            unit: "percent",
          },
          timestamps: {
            started_at: (fallbackItem.created_at as string) || "",
            finished_at: (fallbackItem.updated_at as string) || "",
          },
        };
    return {
      ...snapshot!,
      jobId: itemJob,
      status: "succeeded",
      stageKey: "done",
      label: "完成",
      value: "翻译 PDF 已生成",
      detail: `${fallbackItem.stage_detail || "任务完成"}`.trim(),
      displayPercent: 100,
      progressPercent: 100,
      progressCurrent: Number.isFinite(itemCurrent) ? itemCurrent : 100,
      progressTotal: Number.isFinite(itemTotal) && itemTotal > 0 ? itemTotal : 100,
      progressFallbackText: "完成",
      progressText: "渲染完成",
      progressUnit: "percent",
      progressIndeterminate: false,
      visualStageKey: "done",
      cancelEnabled: false,
      readerReady: true,
      pdfReady: Boolean(fallbackItem.output_pdf_ready ?? true),
      job: succeededJob,
    };
  }

  if (itemStatus === "failed" && snapIsWeak) {
    return {
      ...snapshot!,
      jobId: itemJob,
      status: "failed",
      label: "失败",
      value: "任务失败",
      detail: `${fallbackItem.stage_detail || ""}`.trim(),
      cancelEnabled: false,
    };
  }

  if ((itemStatus === "running" || itemStatus === "queued") && snapIsWeak) {
    return {
      ...snapshot!,
      jobId: itemJob,
      status: itemStatus,
      stageKey: snapshot?.stageKey || "ocr",
      label: snapshot?.label || (itemStatus === "queued" ? "排队中" : "处理中"),
      detail: `${fallbackItem.stage_detail || snapshot?.detail || ""}`.trim(),
      displayPercent: Number.isFinite(itemPercent) ? itemPercent : snapshot?.displayPercent ?? null,
      progressPercent: Number.isFinite(itemPercent) ? itemPercent : (snapshot?.progressPercent ?? NaN),
      progressCurrent: Number.isFinite(itemCurrent) ? itemCurrent : (snapshot?.progressCurrent ?? NaN),
      progressTotal: Number.isFinite(itemTotal) ? itemTotal : (snapshot?.progressTotal ?? NaN),
    };
  }

  return snapshot;
}

/** 书架 live 行是否为 startPolling 首帧占位（Dialog 层与 snapshot 层共用） */
export function isPollingBootstrapPlaceholder(item: StatusCardFallbackItem = {}): boolean {
  const status = `${item.status || ""}`.trim();
  const detail = `${item.stage_detail || item.detail || ""}`;
  return status === "queued" && detail.includes("正在读取任务状态");
}
