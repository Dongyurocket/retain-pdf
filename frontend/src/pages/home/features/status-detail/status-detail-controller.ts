// StatusDetailDialog 的组合逻辑(蓝图 §1 判决表的落地点)。
//
// 与旧世界 features/status-detail/controller.js 的关系(关键偏离,写进汇报):
// controller.js 的公开返回值只有 { activateDetailTab, bindEvents,
// openStatusDetailDialog, buildDetailPageUrl, ensureTranslationData,
// syncRerunAction, ensureOverviewData } —— applyFilter/changePage/loadItem/
// replay/rerunCurrentJob 全部是内部闭包,只能通过 bindEvents() 接的
// event-commands.js 触达(document 委托点击,DOM 事件驱动设计)。JSX 组件需要
// 直接调用这些动作(受控 select/input、按钮 onClick),这个"回调只认 DOM
// 事件"的窄公开面在 React 世界不可行。
//
// 因此本文件不 import controller.js/translation-tab-port.js/
// event-commands.js/navigation-view-port.js/dialog-view-port.js/
// resume-view-port.js/translation-renderer.js/view.js(蓝图判死清单 + 均属
// architecture-boundaries 防回弹禁区),改为直接组合蓝图判"保留"的纯逻辑层:
// overview-coordinator.js / resume-actions.js / translation-data-port.js /
// translation-tab-coordinator.js / translation-state.js / status-detail/
// snapshot.js —— 用自己的 viewPort/render* 回调把它们的输出写进
// status-detail-store.js,而不是拼 DOM markup。逐个方法在 pages 层重新
// 暴露,JSX 直接调用。

import type { StatusDetailRuntimePort } from "./status-detail-runtime-port.js";
import type { StatusDetailStore, StatusDetailTranslation } from "./status-detail-store.js";
import type { StatusDetailDialogStore } from "./status-detail-dialog-store.js";
import {
  buildStatusDetailSnapshot,
  resolveJobActions,
  createStatusDetailOverviewCoordinator,
  rerunCurrentJob as rerunCurrentJobAction,
  syncRerunAction as syncRerunActionState,
  createStatusDetailTranslationDataPort,
  createStatusDetailTranslationTabCoordinator,
  createTranslationState,
  defaultStatusDetailConfigPort,
} from "../../composition/external.js";
import type {
  JobLike,
  JobPayload,
  EventsPayload,
} from "../../composition/external.js";

export type JobActionResolver = typeof resolveJobActions;

export interface StatusDetailResumeViewPort {
  closeDialog: () => void;
  setRerunAction: (options?: { enabled?: boolean; status?: string }) => void;
  setRerunDisabled: (disabled: boolean) => void;
}

export interface StatusDetailOverviewRenderContext {
  job?: JobLike | JobPayload | null;
  events?: EventsPayload | null;
  jobId?: string;
  [key: string]: unknown;
}

export interface StatusDetailControllerDeps {
  runtimePort: StatusDetailRuntimePort;
  apiPrefix?: string;
  fetchJobPayload?: (jobId: string, apiPrefix?: string) => Promise<unknown>;
  fetchJobEvents?: (
    jobId: string,
    apiPrefix?: string,
    limit?: number,
    offset?: number,
  ) => Promise<unknown>;
  fetchJobDiagnostics?: (jobId: string, apiPrefix?: string) => Promise<unknown>;
  fetchResumePlan?: (jobId: string, apiPrefix?: string) => Promise<unknown>;
  fetchTranslationDiagnostics: (jobId: string, apiPrefix?: string) => Promise<unknown>;
  fetchTranslationItems: (
    jobId: string,
    apiPrefix?: string,
    query?: StatusDetailTranslation["query"] | Record<string, unknown>,
  ) => Promise<unknown>;
  fetchTranslationItem: (jobId: string, itemId: string, apiPrefix?: string) => Promise<unknown>;
  replayTranslationItem: (jobId: string, itemId: string, apiPrefix?: string) => Promise<unknown>;
  rerunJob: (actionUrl: string) => Promise<unknown>;
  renderJob?: (context?: StatusDetailOverviewRenderContext | null) => void;
  startPolling?: (jobId: string) => void;
  setText?: (id: string, message: string) => void;
  store: StatusDetailStore;
  dialogStore: StatusDetailDialogStore;
  jobActionResolver?: JobActionResolver;
}

export interface OpenStatusDetailOptions {
  jobId?: string;
  fallbackJob?: Record<string, unknown> | null;
}

export function createStatusDetailController({
  runtimePort,
  apiPrefix,
  fetchJobPayload,
  fetchJobEvents,
  fetchJobDiagnostics,
  fetchResumePlan,
  fetchTranslationDiagnostics,
  fetchTranslationItems,
  fetchTranslationItem,
  replayTranslationItem,
  rerunJob,
  renderJob,
  startPolling,
  setText,
  store,
  dialogStore,
  jobActionResolver = resolveJobActions,
}: StatusDetailControllerDeps) {
  // 显式目标任务隔离态：打开历史书/非全局运行书 B 的二级详情时，
  // 绝不读取或覆盖全局正在运行的书 A 的 runtimePort / statusCard。
  let explicitTargetJobId = "";
  let isolatedJobId = "";
  let isolatedJobSnapshot: Record<string, unknown> | null = null;
  let isolatedEventsPayload: EventsPayload | null = null;
  let isolatedResumePlan: unknown = null;
  let isolatedFinishedAtFallback = "";

  function normalizeTargetJobId(raw: unknown): string {
    const id = `${raw || ""}`.trim();
    return id && !id.startsWith("doc:") ? id : "";
  }

  function getCurrentJobId() {
    return explicitTargetJobId || `${runtimePort.currentJobId() || ""}`.trim();
  }

  function isGlobalRuntimeJob(jobId = getCurrentJobId()) {
    const normalized = normalizeTargetJobId(jobId);
    if (!normalized) return false;
    return runtimePort.isCurrentJob(normalized);
  }

  function setIsolatedFallback(jobId: string, fallbackJob?: Record<string, unknown> | null) {
    const normalized = normalizeTargetJobId(jobId);
    const sameIsolated = normalized && isolatedJobId === normalized;
    if (!sameIsolated) {
      isolatedJobId = normalized;
      isolatedEventsPayload = null;
      isolatedResumePlan = null;
    }
    if (fallbackJob && typeof fallbackJob === "object") {
      const candidate: Record<string, unknown> = {
        ...fallbackJob,
        job_id: normalizeTargetJobId((fallbackJob as Record<string, unknown>).job_id) || normalized,
      };
      if (!sameIsolated || !isolatedJobSnapshot) {
        isolatedJobSnapshot = candidate;
      }
      const timestamps = (candidate.timestamps as Record<string, unknown> | undefined) || {};
      isolatedFinishedAtFallback = `${
        candidate.finished_at
        || candidate.updated_at
        || timestamps.finished_at
        || ""
      }`.trim();
    } else if (!sameIsolated) {
      isolatedJobSnapshot = normalized ? { job_id: normalized } : null;
      isolatedFinishedAtFallback = "";
    }
  }

  function resetIsolatedState() {
    isolatedJobId = "";
    isolatedJobSnapshot = null;
    isolatedEventsPayload = null;
    isolatedResumePlan = null;
    isolatedFinishedAtFallback = "";
  }

  const scopedRuntimePort = {
    currentJobId() {
      return getCurrentJobId();
    },
    isCurrentJob(jobId: string) {
      return getCurrentJobId() === normalizeTargetJobId(jobId);
    },
    isGlobalJob(jobId: string) {
      return isGlobalRuntimeJob(jobId);
    },
    currentJobSnapshot() {
      const jobId = getCurrentJobId();
      if (!jobId) return null;
      if (isGlobalRuntimeJob(jobId)) {
        return runtimePort.currentJobSnapshot();
      }
      return isolatedJobId === jobId ? isolatedJobSnapshot : { job_id: jobId };
    },
    currentRenderContext(jobId: string) {
      const normalized = normalizeTargetJobId(jobId);
      if (normalized && isGlobalRuntimeJob(normalized)) {
        return runtimePort.currentRenderContext(normalized);
      }
      return {
        jobId: normalized,
        job: isolatedJobId === normalized ? (isolatedJobSnapshot || { job_id: normalized }) : { job_id: normalized },
        events: isolatedJobId === normalized ? isolatedEventsPayload : null,
      };
    },
    currentJobFinishedAt() {
      const jobId = getCurrentJobId();
      if (jobId && isGlobalRuntimeJob(jobId)) {
        return runtimePort.currentJobFinishedAt();
      }
      return isolatedJobId === jobId ? isolatedFinishedAtFallback : "";
    },
    rerunContext() {
      const jobId = getCurrentJobId();
      if (jobId && isGlobalRuntimeJob(jobId)) {
        return runtimePort.rerunContext();
      }
      return {
        job: isolatedJobId === jobId ? isolatedJobSnapshot : (jobId ? { job_id: jobId } : null),
        resumePlan: isolatedJobId === jobId ? isolatedResumePlan : null,
      };
    },
    applyOverviewPayload({
      payload,
      eventsPayload = null,
      diagnosticsPayload = null,
      resumePlan = null,
      fallbackJobId = "",
    }: {
      payload?: JobLike | JobPayload | Record<string, unknown> | null;
      eventsPayload?: EventsPayload | null;
      diagnosticsPayload?: unknown;
      resumePlan?: unknown;
      fallbackJobId?: string;
    } = {}) {
      const resolvedId = normalizeTargetJobId((payload as Record<string, unknown> | null)?.job_id)
        || normalizeTargetJobId(fallbackJobId)
        || getCurrentJobId();
      if (resolvedId && isGlobalRuntimeJob(resolvedId)) {
        return runtimePort.applyOverviewPayload({
          payload,
          eventsPayload,
          diagnosticsPayload,
          resumePlan,
          fallbackJobId: resolvedId,
        });
      }
      // 历史书/非全局任务：构建独立只读快照，绝不写入全局 currentJobPort / secondaryResourcePort。
      const baseJob = payload && typeof payload === "object"
        ? { ...(payload as Record<string, unknown>) }
        : { ...(isolatedJobSnapshot || {}) };
      const mergedJob: Record<string, unknown> = {
        ...baseJob,
        job_id: resolvedId,
        ...(diagnosticsPayload ? { diagnostics: diagnosticsPayload } : {}),
      };
      isolatedJobId = resolvedId;
      isolatedJobSnapshot = mergedJob;
      isolatedEventsPayload = eventsPayload;
      isolatedResumePlan = resumePlan;
      const timestamps = (mergedJob.timestamps as Record<string, unknown> | undefined) || {};
      isolatedFinishedAtFallback = `${
        mergedJob.finished_at
        || mergedJob.updated_at
        || timestamps.finished_at
        || isolatedFinishedAtFallback
        || ""
      }`.trim();
      return {
        jobId: resolvedId,
        job: mergedJob,
        events: eventsPayload,
        diagnostics: diagnosticsPayload,
        resumePlan,
      };
    },
  };

  // ---- resume/rerun(resume-actions.js 保留;resumeViewPort 换 store 驱动,
  //      不再走 view.js 的 dialogComponent() DOM 查询) ----
  const resumeViewPort: StatusDetailResumeViewPort = {
    closeDialog: () => dialogStore.close(),
    setRerunAction: ({ enabled, status }: { enabled?: boolean; status?: string } = {}) => {
      store.actions.setOverview({ rerun: { enabled: Boolean(enabled), status: status || "" } });
    },
    setRerunDisabled: (disabled: boolean) => store.actions.setRerunPending(disabled),
  };

  function syncRerunAction(statusText = "") {
    return syncRerunActionState({
      ...scopedRuntimePort.rerunContext(),
      statusText,
      viewPort: resumeViewPort,
      resolveActions: jobActionResolver,
    });
  }

  async function rerunCurrentJob() {
    await rerunCurrentJobAction({
      rerunContext: scopedRuntimePort.rerunContext(),
      rerunJob,
      setText,
      startPolling,
      viewPort: resumeViewPort,
      resolveActions: jobActionResolver,
    });
  }

  // ---- overview(overview-coordinator.js 保留;renderOverviewSnapshot 落到
  //      store,job/eventsPayload 存原始值——蓝图 §1 判决表:history.js/
  //      events.js 的 markup 拼接部分不用,StageHistoryList/EventsList 从这
  //      两个原始字段用纯函数各自计算结构化数组) ----
  function renderOverviewSnapshot(context: StatusDetailOverviewRenderContext | null | undefined) {
    const job = context?.job || null;
    const eventsPayload = context?.events || null;
    if (!job) {
      return;
    }
    const finishedAtFallback = scopedRuntimePort.currentJobFinishedAt();
    const snapshot = buildStatusDetailSnapshot(job, eventsPayload, {
      durationOptions: { finishedAtFallback },
    });
    store.actions.setOverview({
      headline: snapshot.headline,
      runtime: snapshot.runtime,
      failure: snapshot.failure,
      rerun: snapshot.rerun,
      job: job as Record<string, unknown>,
      eventsPayload: eventsPayload as { items?: unknown[]; [key: string]: unknown } | null,
      finishedAtFallback,
    });
    syncRerunAction();
  }

  const overviewTab = createStatusDetailOverviewCoordinator({
    runtimePort: scopedRuntimePort,
    apiPrefix,
    fetchJobPayload,
    fetchJobEvents,
    fetchJobDiagnostics,
    fetchResumePlan,
    renderJob,
    renderOverviewSnapshot,
    setErrorText: (message: string) => setText?.("error-box", message),
  });

  async function ensureOverviewData({ force = false }: { force?: boolean } = {}) {
    await overviewTab.ensureLoaded({ force });
  }

  // ---- translation(translation-data-port.js + translation-tab-coordinator.js
  //      保留;render* 回调改成"浅拷贝 translationState 写 store"——store 的
  //      translation 段就是这份状态袋的镜像,加少量纯 UI 态(*Loading/
  //      *ErrorText)) ----
  const translationState = createTranslationState();
  const dataPort = createStatusDetailTranslationDataPort({
    translationState,
    apiPrefix,
    currentJobId: getCurrentJobId,
    fetchTranslationDiagnostics,
    fetchTranslationItems,
    fetchTranslationItem,
    replayTranslationItem,
  });

  function syncTranslation(extra: Partial<StatusDetailTranslation> = {}) {
    store.actions.setTranslation({ ...translationState, ...extra });
  }

  const translationTab = createStatusDetailTranslationTabCoordinator({
    dataPort,
    renderEmpty: (message: string) => syncTranslation({
      emptyMessage: message,
      itemsLoading: false,
      itemDetailLoading: false,
    }),
    renderSummary: () => syncTranslation({ emptyMessage: "" }),
    renderItems: (options: { loading?: boolean; emptyText?: string } = {}) => syncTranslation({
      itemsLoading: Boolean(options.loading),
      itemsErrorText: options.loading ? "" : (options.emptyText || ""),
    }),
    renderItemDetail: (options: { loading?: boolean } = {}) => syncTranslation({
      itemDetailLoading: Boolean(options.loading),
    }),
    renderReplay: () => syncTranslation({ replayLoading: false }),
    setReplayLoading: (payload: { hasResult?: boolean } | null) => syncTranslation({
      replayLoading: Boolean(payload && !payload.hasResult),
    }),
  });

  async function ensureTranslationData({ force = false }: { force?: boolean } = {}) {
    await translationTab.ensureLoaded({ force });
  }

  async function applyTranslationFilter(query: { finalStatus?: string; q?: string }) {
    await translationTab.applyFilter(query);
  }

  async function changeTranslationPage(direction: string) {
    await translationTab.changePage(direction);
  }

  async function selectTranslationItem(itemId: string) {
    const normalizedItemId = `${itemId || ""}`.trim();
    if (!normalizedItemId) {
      return;
    }
    try {
      await translationTab.loadItem(getCurrentJobId(), normalizedItemId);
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      syncTranslation({ itemErrorText: message, itemDetailLoading: false });
    }
  }

  async function replayCurrentItem() {
    try {
      await translationTab.replaySelected();
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      syncTranslation({ replayErrorText: message, replayLoading: false });
    }
  }

  function applyTargetJob(options?: OpenStatusDetailOptions | string) {
    if (options === undefined) {
      return false;
    }
    const requestedJobId = typeof options === "string"
      ? normalizeTargetJobId(options)
      : normalizeTargetJobId(options.jobId);
    const fallbackJob = typeof options === "object" && options !== null
      ? options.fallbackJob || null
      : null;
    const previousJobId = getCurrentJobId();
    explicitTargetJobId = requestedJobId;
    const nextJobId = getCurrentJobId();
    const changed = previousJobId !== nextJobId;

    if (nextJobId && !isGlobalRuntimeJob(nextJobId)) {
      setIsolatedFallback(nextJobId, fallbackJob);
    } else if (!nextJobId || isGlobalRuntimeJob(nextJobId)) {
      resetIsolatedState();
    }

    if (changed) {
      store.actions.resetOverview();
      store.actions.resetTranslation();
      dataPort.reset(nextJobId);
    }
    return changed;
  }

  // ---- 对外统一入口(蓝图 §1:ResultActions.jsx 的 #status-detail-btn 直调
  //      openStatusDetailDialog("overview"),嵌入卡传 { jobId, fallbackJob }) ----
  function activateDetailTab(name = "overview", options?: OpenStatusDetailOptions | string) {
    const jobChanged = applyTargetJob(options);
    dialogStore.open({ activeTab: name });
    if (name === "translation") {
      void ensureTranslationData({ force: jobChanged });
      return;
    }
    void ensureOverviewData({ force: jobChanged });
  }

  function openStatusDetailDialog(tabName = "overview", options?: OpenStatusDetailOptions | string) {
    const normalizedOptions = options === undefined ? { jobId: "" } : options;
    activateDetailTab(tabName, normalizedOptions);
  }

  function buildDetailPageUrl(jobId: string) {
    return defaultStatusDetailConfigPort.buildDetailPageUrl(jobId);
  }

  return {
    activateDetailTab,
    openStatusDetailDialog,
    buildDetailPageUrl,
    ensureOverviewData,
    ensureTranslationData,
    applyTranslationFilter,
    changeTranslationPage,
    selectTranslationItem,
    replayCurrentItem,
    rerunCurrentJob,
    syncRerunAction,
    getCurrentJobId,
  };
}

export type StatusDetailController = ReturnType<typeof createStatusDetailController>;
