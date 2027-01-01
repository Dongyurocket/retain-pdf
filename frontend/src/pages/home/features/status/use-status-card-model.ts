// StatusCard 共享模型：store → snapshot → display / lottie / progress。
// Main 与 Embedded 只消费本 hook 的返回值，不各自再拼一遍。

import { useCallback, useMemo, useRef } from "react";
import { useStoreSnapshot } from "../../../../shared/react/use-store.js";
import { useHomeServices } from "../../home-services-context.js";
import { useStageSelection } from "./useStageSelection.js";
import { useElapsedTicker } from "./useElapsedTicker.js";
import { useStagedProgressAnimation } from "./useStagedProgressAnimation.js";
import { useLottieStageAnimation } from "./useLottieStageAnimation.js";
import { STATUS_CARD_IDS } from "./status-card-dom-ids.js";
import { createPrefixedStatusCardIds, type StatusCardIds } from "./status-card-ids-context.js";
import { mergeSnapshotWithFallback, type StatusCardFallbackItem } from "./merge-snapshot-with-fallback.js";
import type {
  StatusCardSnapshot,
  StatusCardStageProgress,
  StatusCardStageRetryAction,
  StatusCardState,
  StatusCardStore,
} from "./status-card-store.js";
import type { ProgressRenderModelInput } from "./progress-model.js";
import {
  statusStageLabel,
  buildSelectedStageDisplay,
} from "../../composition/external.js";

export type StatusCardPrimaryActions = {
  pdfReady: boolean;
  pdfUrl: string;
  markdownBundleReady: boolean;
  markdownBundleUrl: string;
  readerReady: boolean;
  readerUrl: string;
  sourcePdfReady: boolean;
  sourcePdfUrl: string;
};

export type StatusCardErrorState = {
  errorText: string;
  isErrorStage: boolean;
  showError: boolean;
  bodyHasError: boolean;
};

export type StatusCardStageDisplay = {
  flowStageKey: string;
  selected: string;
  selectedHistoricalProgress: StatusCardStageProgress | null;
  selectedIsCurrent: boolean;
  selectedProgress: StatusCardStageProgress;
  visualStageKey: string;
  detailText: string;
  showDetail: boolean;
  errorState: StatusCardErrorState;
  primaryActions: StatusCardPrimaryActions;
  retryAction: StatusCardStageRetryAction | undefined;
};

export type StatusCardElapsed = {
  hasSnapshot: boolean;
  stageElapsedText: string;
  totalElapsedText: string;
};

export type StatusCardLottie = {
  containerRef: { current: HTMLDivElement | null };
  hasStageAnimation: boolean;
  isTranslationStage: boolean;
  isFallback: boolean;
  visualStageKey?: string;
};

export type StatusCardSelection = {
  selectedStageKey: string;
  currentStageKey: string;
  selectStage: (stageKey: string) => void;
  manualStageSelection?: boolean;
};

export type UseStatusCardModelOptions = {
  embedded?: boolean;
  idPrefix?: string;
  fallbackItem?: StatusCardFallbackItem | null;
};

export type StatusCardModel = {
  services: ReturnType<typeof useHomeServices>;
  ids: StatusCardIds;
  snapshot: StatusCardSnapshot;
  display: StatusCardStageDisplay;
  selection: StatusCardSelection;
  elapsed: StatusCardElapsed;
  lottie: StatusCardLottie;
  renderOptions: ProgressRenderModelInput | null;
  ringLabel: string;
  flowStageKey: string;
  stageKeyForFlow: string;
  selectedForFlow: string;
  cancelDisabled: boolean;
  cancelCurrentJob: (() => unknown) | undefined;
  openDetail: () => void;
  visualStageKey: string;
};

function resolveVisualStageKeyForSnapshot(
  snapshot: StatusCardSnapshot | null = null,
  selectedStageKey = "",
): string {
  const stageKey = `${snapshot?.stageKey || ""}`.trim();
  const visualStageKey = `${snapshot?.visualStageKey || ""}`.trim();
  const selected = `${selectedStageKey || ""}`.trim();
  if (!selected || selected === stageKey) {
    return visualStageKey || stageKey;
  }
  return selected;
}

function stableSnapshotKey(snapshot: StatusCardSnapshot | null | undefined): string {
  if (!snapshot) return "";
  const job = snapshot.job as Record<string, any> | null | undefined;
  return JSON.stringify([
    snapshot.jobId || "",
    snapshot.status || "",
    snapshot.stageKey || "",
    snapshot.visualStageKey || "",
    snapshot.substageKey || "",
    snapshot.label || "",
    snapshot.value || "",
    snapshot.detail || "",
    snapshot.errorText || "",
    snapshot.displayPercent ?? null,
    Number.isFinite(snapshot.progressPercent) ? snapshot.progressPercent : null,
    Number.isFinite(snapshot.progressCurrent) ? snapshot.progressCurrent : null,
    Number.isFinite(snapshot.progressTotal) ? snapshot.progressTotal : null,
    snapshot.progressFallbackText || "",
    snapshot.progressText || "",
    snapshot.progressUnit || "",
    Boolean(snapshot.progressIndeterminate),
    Boolean(snapshot.cancelEnabled),
    Boolean(snapshot.readerReady),
    snapshot.readerUrl || "",
    Boolean(snapshot.pdfReady),
    snapshot.pdfUrl || "",
    Boolean(snapshot.markdownBundleReady),
    snapshot.markdownBundleUrl || "",
    Boolean(snapshot.sourcePdfReady),
    snapshot.sourcePdfUrl || "",
    job?.job_id || "",
    job?.status || "",
    job?.stage || "",
    job?.stage_detail || "",
    job?.updated_at || "",
    job?.timestamps?.started_at || "",
    job?.timestamps?.finished_at || "",
    Object.keys(snapshot.stageRetryActions || {}),
    Object.keys(snapshot.stageProgressByKey || {}),
  ]);
}

export function useStatusCardModel({
  embedded = false,
  idPrefix = "book-detail-",
  fallbackItem = null,
}: UseStatusCardModelOptions = {}): StatusCardModel {
  const services = useHomeServices();
  const { store, cancelCurrentJob } = services.statusCard as {
    store: StatusCardStore;
    cancelCurrentJob?: () => unknown;
  };
  const stateSnapshot = useStoreSnapshot(store) as StatusCardState;
  const rawSnapshot = stateSnapshot.snapshot;
  const derivedSnapshot = useMemo(
    () => (embedded ? mergeSnapshotWithFallback(rawSnapshot, fallbackItem) : rawSnapshot) as StatusCardSnapshot,
    [embedded, rawSnapshot, fallbackItem],
  );
  // 跨书隔离时后台任务轮询每秒推送新 rawSnapshot；当本书派生快照语义未变化时
  // 复用上一次对象引用，彻底阻断下游 effect/动画 hook 的无效重渲与更新循环。
  const stableSnapshotRef = useRef<{ key: string; value: StatusCardSnapshot } | null>(null);
  const derivedKey = embedded ? stableSnapshotKey(derivedSnapshot) : "";
  const snapshot = useMemo(() => {
    if (!embedded) {
      return derivedSnapshot;
    }
    if (
      stableSnapshotRef.current
      && stableSnapshotRef.current.key === derivedKey
      && stableSnapshotRef.current.value.stageProgressByKey === derivedSnapshot?.stageProgressByKey
      && stableSnapshotRef.current.value.stageRetryActions === derivedSnapshot?.stageRetryActions
    ) {
      return stableSnapshotRef.current.value;
    }
    if (
      stableSnapshotRef.current
      && stableSnapshotRef.current.key === derivedKey
      && Object.keys(derivedSnapshot?.stageProgressByKey || {}).length === 0
      && Object.keys(derivedSnapshot?.stageRetryActions || {}).length === 0
    ) {
      return stableSnapshotRef.current.value;
    }
    stableSnapshotRef.current = { key: derivedKey, value: derivedSnapshot };
    return derivedSnapshot;
  }, [embedded, derivedSnapshot, derivedKey]);
  const cancelDisabled = stateSnapshot.cancelDisabled;

  const ids = useMemo(
    () => (embedded ? createPrefixedStatusCardIds(idPrefix) : STATUS_CARD_IDS),
    [embedded, idPrefix],
  );

  const flowStageKey = `${snapshot.status || ""}`.trim() === "succeeded"
    ? "done"
    : `${snapshot.stageKey || ""}`.trim();

  const selection = useStageSelection({
    jobId: snapshot.jobId,
    currentStageKey: flowStageKey || snapshot.stageKey,
  }) as StatusCardSelection;

  const displaySnapshot = useMemo(() => (
    flowStageKey === "done" && snapshot.stageKey !== "done"
      ? { ...snapshot, stageKey: "done" }
      : snapshot
  ), [snapshot, flowStageKey]);

  const display = useMemo(
    () => buildSelectedStageDisplay({
      snapshot: displaySnapshot,
      selectedStageKey: selection.selectedStageKey,
    }) as StatusCardStageDisplay,
    [displaySnapshot, selection.selectedStageKey],
  );

  const elapsed = useElapsedTicker(snapshot.job, { finishedAtFallback: "" }) as StatusCardElapsed;

  const visualStageKey = display.visualStageKey
    || resolveVisualStageKeyForSnapshot(snapshot, display.selected)
    || (flowStageKey === "done" ? "done" : "");

  const lottie = useLottieStageAnimation(visualStageKey, {
    stageKey: display.selected || flowStageKey,
    current: display.selectedProgress?.current,
    total: display.selectedProgress?.total,
    progressUnit: display.selectedProgress?.progressUnit,
  }) as StatusCardLottie;

  const renderOptions = useStagedProgressAnimation({
    selected: display.selected || flowStageKey,
    selectedIsCurrent: display.selectedIsCurrent,
    snapshot: displaySnapshot,
    selectedProgress: display.selectedProgress,
    jobId: snapshot.jobId,
  }) as ProgressRenderModelInput | null;

  const ringLabel = display.selectedIsCurrent
    ? statusStageLabel(selection.currentStageKey || flowStageKey, snapshot.label)
    : statusStageLabel(selection.selectedStageKey, "阶段");

  const stageKeyForFlow = flowStageKey || snapshot.stageKey;
  const selectedForFlow = display.selected || stageKeyForFlow;

  const openDetail = useCallback(() => {
    const targetJobId = `${snapshot?.jobId || ""}`.trim();
    const cleanJobId = targetJobId && !targetJobId.startsWith("doc:") ? targetJobId : "";
    services.statusDetail.controller.openStatusDetailDialog("overview", {
      jobId: cleanJobId,
      fallbackJob: (snapshot?.job as Record<string, unknown> | null) || null,
    });
  }, [services.statusDetail.controller, snapshot?.jobId, snapshot?.job]);

  return {
    services,
    ids,
    snapshot,
    display,
    selection,
    elapsed,
    lottie,
    renderOptions,
    ringLabel,
    flowStageKey,
    stageKeyForFlow,
    selectedForFlow,
    cancelDisabled,
    cancelCurrentJob,
    openDetail,
    visualStageKey,
  };
}
