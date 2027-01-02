// 书籍详情「翻译」Tab 进度：
// - StageFlow：纯阶段导航
// - 进度文案行右侧：仅当前选中阶段的「重新 OCR / 翻译 / 渲染」
//   （动作与导航分离，不挤 pill、不顶乱布局）

import { useState } from "react";
import { StageFlow } from "./StageFlow.jsx";
import { buildProgressRenderModel, type ProgressRenderModelInput } from "./progress-model.js";
import { StatusCardIdsContext } from "./status-card-ids-context.js";
import { useStatusCardModel } from "./use-status-card-model.js";
import type { StatusCardFallbackItem } from "./merge-snapshot-with-fallback.js";
import type {
  StatusCardSnapshot,
  StatusCardStageRetryAction,
} from "./status-card-store.js";
import { APP_EVENTS } from "../../composition/external.js";
import { FullRetry, resolveNormalOcrRetryTitle, StageRetryTools } from "./StageRetryTools.jsx";
import { ArtifactExportPanel } from "../../../../shared/react/ArtifactExportPanel.jsx";
import { ConfirmActionDialog } from "../../../../shared/react/ConfirmActionDialog.jsx";

function resolvePercent(
  renderOptions: ProgressRenderModelInput | null | undefined,
  snapshot: StatusCardSnapshot | null | undefined,
) {
  const status = `${snapshot?.status || ""}`.trim().toLowerCase();
  const stageKey = `${snapshot?.stageKey || ""}`.trim();
  if (status === "succeeded" || stageKey === "done") return 100;

  const model = buildProgressRenderModel(renderOptions || {});
  if (Number.isFinite(Number(model?.percent)) && (model.visible || Number(model.percent) > 0)) {
    return Math.max(0, Math.min(100, Number(model.percent)));
  }
  const fromSnap = Number(snapshot?.displayPercent ?? snapshot?.progressPercent);
  if (Number.isFinite(fromSnap)) return Math.max(0, Math.min(100, fromSnap));
  const cur = Number(snapshot?.progressCurrent);
  const tot = Number(snapshot?.progressTotal);
  if (Number.isFinite(cur) && Number.isFinite(tot) && tot > 0) {
    return Math.max(0, Math.min(100, (cur / tot) * 100));
  }
  if (status === "running" || status === "queued") return 8;
  return 0;
}

function dispatchRetryStage(stage: string, jobId = "", forceFullReprocess = false) {
  if (globalThis.document?.dispatchEvent && typeof globalThis.CustomEvent === "function") {
    globalThis.document.dispatchEvent(
      new globalThis.CustomEvent(APP_EVENTS.retryStage, {
        bubbles: true,
        composed: true,
        detail: {
          stage,
          jobId: `${jobId || ""}`.trim() || undefined,
          forceFullReprocess,
          ...(stage === "render" ? { createNewJob: false } : {}),
        },
      }),
    );
  }
}

const STAGE_RETRY_META = {
  ocr: {
    label: "重新 OCR",
    dispatchStage: "ocr",
    actionKeys: ["ocr"] as const,
  },
  translate: {
    label: "重新翻译",
    dispatchStage: "translation",
    actionKeys: ["translate", "translation"] as const,
  },
  render: {
    label: "重新渲染",
    dispatchStage: "render",
    actionKeys: ["render"] as const,
  },
} as const;

type RetryFlowKey = keyof typeof STAGE_RETRY_META;

function normalizeFlowKey(key = ""): string {
  const value = `${key || ""}`.trim().toLowerCase();
  if (value === "translation" || value === "translate" || value === "translating") {
    return "translate";
  }
  if (value === "ocr" || value === "ocr_processing") return "ocr";
  if (value === "render" || value === "rendering") return "render";
  if (value === "done" || value === "finished") return "done";
  return value;
}

function resolveStageAction(
  actions: Record<string, StatusCardStageRetryAction> | null | undefined,
  keys: readonly string[],
): StatusCardStageRetryAction | null {
  if (!actions || typeof actions !== "object") return null;
  for (const key of keys) {
    const hit = actions[key];
    if (hit) return hit;
  }
  return null;
}

function normalizeCompactCopy(text: string): string {
  return `${text || ""}`.trim().replace(/\s+/g, "").replace(/[。！!…\.]+$/g, "");
}

function isDuplicateCopy(candidate: string, peers: string[]): boolean {
  const compact = normalizeCompactCopy(candidate);
  if (!compact) return true;
  return peers.some((peer) => {
    const p = normalizeCompactCopy(peer);
    return Boolean(p) && p === compact;
  });
}

function isRedundantDoneDetail(detail: string, value: string, title: string) {
  const d = `${detail || ""}`.trim();
  if (!d) return true;
  const compact = d.replace(/\s+/g, "");
  const redundant = new Set([
    "渲染完成",
    "任务完成",
    "处理完成",
    "已完成",
    "完成",
    "翻译PDF已生成",
    "可以对照阅读",
    "处理完成，可以对照阅读",
  ]);
  if (redundant.has(compact)) return true;
  if (compact === `${value || ""}`.trim().replace(/\s+/g, "")) return true;
  if (compact === `${title || ""}`.trim().replace(/\s+/g, "")) return true;
  if (/^(渲染|任务|处理)?完成/.test(compact) && compact.length <= 12) return true;
  return false;
}

/**
 * 仅针对「当前选中阶段」返回一颗重试按钮配置。
 * 对齐终态（succeeded / failed / canceled）与后端 canRetry 守卫：
 * 当后端显式返回了 stageActions[stage] 时严格以 action.canRetry 为准。
 */
function resolveSelectedRetry(options: {
  hasJob: boolean;
  terminal: boolean;
  selectedFlow: string;
  stageActions: Record<string, StatusCardStageRetryAction>;
  job?: Record<string, any> | null;
}): { label: string; dispatchStage: string; title: string; disabled: boolean } | null {
  const { hasJob, terminal, selectedFlow, stageActions, job } = options;
  if (!hasJob || !terminal) return null;
  if (selectedFlow !== "ocr" && selectedFlow !== "translate" && selectedFlow !== "render") {
    return null;
  }
  const flowKey = selectedFlow as RetryFlowKey;
  const meta = STAGE_RETRY_META[flowKey];
  const action = resolveStageAction(stageActions, meta.actionKeys);

  if (action) {
    if (!action.canRetry) return null;
    return {
      label: action.label || meta.label,
      dispatchStage: meta.dispatchStage,
      title: action.disabledReason || (flowKey === "ocr" ? resolveNormalOcrRetryTitle(job) : meta.label),
      disabled: false,
    };
  }
  return {
    label: meta.label,
    dispatchStage: meta.dispatchStage,
    title: flowKey === "ocr" ? resolveNormalOcrRetryTitle(job) : meta.label,
    disabled: false,
  };
}

type StatusCardEmbeddedProps = {
  visible?: boolean;
  idPrefix?: string;
  rootId?: string;
  className?: string;
  fallbackItem?: StatusCardFallbackItem | null;
  showResultActions?: boolean;
};

export function StatusCardEmbedded({
  visible = true,
  idPrefix = "book-detail-",
  rootId = "book-detail-job-status-card",
  className = "",
  fallbackItem = null,
  showResultActions = true,
}: StatusCardEmbeddedProps) {
  const model = useStatusCardModel({
    embedded: true,
    idPrefix,
    fallbackItem,
  });
  const [confirmCancelOpen, setConfirmCancelOpen] = useState(false);

  const {
    ids,
    snapshot,
    display,
    selection,
    elapsed,
    lottie,
    renderOptions,
    ringLabel,
    stageKeyForFlow,
    selectedForFlow,
    cancelDisabled,
    cancelCurrentJob,
    openDetail,
    visualStageKey,
  } = model;

  const status = `${snapshot?.status || ""}`.trim().toLowerCase();
  const percent = resolvePercent(renderOptions, snapshot);
  const failed = status === "failed";
  const succeeded = status === "succeeded";
  const canceled = status === "canceled" || status === "cancelled";
  const terminal = succeeded || failed || canceled;
  const fallbackValueText = succeeded
    ? "翻译 PDF 已生成"
    : failed
      ? "任务失败"
      : canceled
        ? "任务已取消"
        : status === "queued"
          ? "排队等待中"
          : "准备中";
  const valueText = `${snapshot?.value || ""}`.trim() || fallbackValueText;
  const rawDetail = `${display?.detailText || snapshot?.detail || ""}`.trim();
  const doneStage = normalizeFlowKey(selectedForFlow) === "done"
    || normalizeFlowKey(stageKeyForFlow) === "done"
    || succeeded;
  const detailText = (
    (doneStage && isRedundantDoneDetail(rawDetail, valueText, ringLabel))
    || isDuplicateCopy(rawDetail, [valueText, ringLabel])
  )
    ? ""
    : rawDetail;
  const showError = Boolean(display?.errorState?.showError && display?.errorState?.errorText);
  const cancelEnabled = Boolean(snapshot?.cancelEnabled) && !terminal;
  const rounded = Math.round(percent);
  const rawProgressText = renderOptions
    ? (buildProgressRenderModel(renderOptions).text || "")
    : "";
  const progressText = (
    (doneStage && isRedundantDoneDetail(rawProgressText, valueText, ringLabel))
    || isDuplicateCopy(rawProgressText, [valueText, detailText, ringLabel])
  )
    ? ""
    : rawProgressText;
  const stageActions = snapshot?.stageRetryActions || {};
  const jobId = `${snapshot?.jobId || ""}`.trim();
  const hasJob = Boolean(jobId) && !jobId.startsWith("doc:");
  const selectedFlow = normalizeFlowKey(selectedForFlow || stageKeyForFlow);

  const retry = resolveSelectedRetry({
    hasJob,
    terminal,
    selectedFlow,
    stageActions,
    job: snapshot?.job as Record<string, any> | null | undefined,
  });
  const ocrAction = resolveStageAction(stageActions, ["ocr"]);
  const canForceRetry = Boolean(ocrAction ? ocrAction.canRetry : terminal);
  const forceRetry = selectedFlow === "ocr" && hasJob && terminal ? {
    label: "彻底重跑",
    dispatchStage: "ocr",
    disabled: !canForceRetry,
    title: ocrAction?.disabledReason || "",
  } : null;
  const exportUpdatedAt = `${
    (snapshot?.job as any)?.updated_at
    || fallbackItem?.updated_at
    || snapshot?.summary?.fields?.finishedAt
    || ""
  }`.trim();

  const rootClass = [
    "bd-job-status-card",
    "bd-job-status-card--bar",
    !visible ? "hidden" : "",
    className,
  ].filter(Boolean).join(" ");

  return (
    <StatusCardIdsContext.Provider value={ids}>
      <div
        id={rootId}
        className={rootClass}
        data-status={`${snapshot.status || ""}`.trim()}
        data-visual-stage-key={lottie.visualStageKey || visualStageKey}
        data-embedded="true"
        data-layout="bar-action"
        data-selected-stage={selectedFlow}
      >
        <div className="bd-job-status-inner">
          <div className="bd-job-status-head">
            <button
              id={ids.cancelButton}
              type="button"
              className="bd-job-status-btn"
              aria-label="取消任务"
              disabled={!cancelEnabled || cancelDisabled}
              onClick={() => setConfirmCancelOpen(true)}
            >
              取消
            </button>
            <div className="bd-job-status-head-center">
              <div id={ids.ringLabel} className="bd-job-status-title">{ringLabel}</div>
              <div id={ids.ringElapsed} className="bd-job-status-elapsed">
                {elapsed.totalElapsedText}
              </div>
            </div>
            <button
              id={ids.detailButton}
              type="button"
              className="bd-job-status-btn bd-job-status-btn-primary"
              aria-label="任务详情"
              onClick={openDetail}
            >
              详情
            </button>
          </div>

          <div className="bd-job-status-flow">
            <StageFlow
              currentStageKey={stageKeyForFlow}
              selectedStageKey={selectedForFlow}
              failed={failed}
              onSelectStage={selection.selectStage}
            />
          </div>

          <div className="bd-job-status-main">
            <div className="bd-job-status-copy">
              {/* 标题行：左侧状态文案，右侧「重新 xxx」（仅当前阶段） */}
              <div className="bd-job-status-value-row">
                <div id={ids.ringValue} className="bd-job-status-value">
                  {valueText}
                </div>
                {retry ? (
                  <button
                    type="button"
                    id={ids.stageRetry}
                    className="bd-job-status-retry-action"
                    data-retry-stage={retry.dispatchStage}
                    title={retry.title}
                    onClick={() => dispatchRetryStage(retry.dispatchStage, jobId)}
                  >
                    {retry.label}
                  </button>
                ) : (
                  <div id={ids.stageRetry} className="hidden" aria-hidden="true" />
                )}
                {retry ? <StageRetryTools stage={retry.dispatchStage} jobId={jobId} /> : null}
                {forceRetry ? (
                  <FullRetry jobId={jobId} embedded disabled={forceRetry.disabled} title={forceRetry.title} />
                ) : null}
              </div>
              <div
                id={ids.stageDetail}
                className={`bd-job-status-detail${detailText ? "" : " is-empty"}`}
                title={detailText || undefined}
              >
                {detailText || "\u00a0"}
              </div>
              <div className="bd-job-status-bar-row">
                <div
                  id={ids.progressBar}
                  className={`bd-job-status-bar${succeeded ? " is-done" : ""}${failed ? " is-failed" : ""}`}
                  role="progressbar"
                  aria-label="翻译进度"
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={rounded}
                >
                  <div className="bd-job-status-bar-fill" style={{ width: `${rounded}%` }} />
                </div>
                <span
                  id={ids.progressPercent}
                  className="bd-job-status-percent"
                  aria-hidden="true"
                >
                  {rounded}%
                </span>
              </div>
              <div id={ids.progressRing} className="hidden" aria-hidden="true" />
              <div
                id={ids.progressText}
                className={`bd-job-status-bar-meta${progressText ? "" : " is-empty"}`}
              >
                {progressText || "\u00a0"}
              </div>
            </div>
          </div>

          <div
            id={ids.stageErrorSummary}
            className={`bd-job-status-error${showError ? "" : " is-empty"}`}
          >
            {showError ? display.errorState.errorText : "\u00a0"}
          </div>
          {showResultActions && hasJob && succeeded ? (
            <ArtifactExportPanel jobId={jobId} updatedAt={exportUpdatedAt} />
          ) : null}
        </div>
        <ConfirmActionDialog
          open={confirmCancelOpen}
          title="确认取消当前任务？"
          description="取消后会立即终止正在运行的 OCR、翻译或渲染阶段。"
          warning="已消耗的模型调用额度不会退回，后续可重新发起翻译。"
          confirmLabel="确认取消"
          cancelLabel="继续运行"
          danger
          busy={cancelDisabled}
          onCancel={() => setConfirmCancelOpen(false)}
          onConfirm={async () => {
            setConfirmCancelOpen(false);
            await cancelCurrentJob?.();
          }}
        />
      </div>
    </StatusCardIdsContext.Provider>
  );
}
