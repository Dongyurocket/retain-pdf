// 阶段流程条(蓝图 §2 features/status/;镜像 job-status-card-stage-flow.js
// 的 syncStageFlow 语义,DOM 契约逐 id/class 保留——smoke 依赖
// .status-stage-step[data-stage-key][aria-selected])。
//
// 重试操作不放在阶段 pill 上（拥挤、易顶歪布局），由 StatusCardEmbedded
// 在进度文案行右侧按「当前选中阶段」单独渲染。

import { useStatusCardIds } from "./status-card-ids-context.js";
import {
  isSelectableStatusStage,
  STATUS_STAGE_FLOW,
  STATUS_STAGE_LABELS,
  statusStageIndex,
} from "../../composition/external.js";

/** @deprecated 重试已迁出 StageFlow；保留类型以免旧 import 断裂 */
export type StageFlowRetryAction = {
  label: string;
  enabled: boolean;
  title?: string;
  onRetry: () => void;
};

type StageFlowProps = {
  currentStageKey?: string;
  selectedStageKey?: string;
  onSelectStage?: (stageKey: string) => void;
  /** 当前任务处于失败态时高亮失败阶段胶囊 */
  failed?: boolean;
  /** 覆盖上下文 id；默认走 StatusCardIdsContext */
  id?: string;
  /** @deprecated 忽略；重试由外层进度区渲染 */
  stageRetries?: Partial<Record<string, StageFlowRetryAction | null | undefined>>;
};

export function StageFlow({
  currentStageKey = "",
  selectedStageKey = "",
  onSelectStage,
  failed = false,
  id,
}: StageFlowProps) {
  const ids = useStatusCardIds();
  const flowId = id !== undefined ? id : ids.stageFlow;
  const normalized = `${currentStageKey || ""}`.trim();
  const selected = `${selectedStageKey || ""}`.trim();
  const activeIndex = statusStageIndex(normalized);

  return (
    <div id={flowId || undefined} className="status-stage-flow" role="tablist" aria-label="任务流程">
      {STATUS_STAGE_FLOW.map((stageKey) => {
        const stepIndex = statusStageIndex(stageKey);
        const isDone = activeIndex >= 0 && stepIndex >= 0 && stepIndex < activeIndex;
        const isActive = activeIndex >= 0 && stepIndex === activeIndex;
        const isFailedStep = Boolean(failed) && isActive;
        const isSelected = Boolean(selected) && stageKey === selected;
        const selectable = isSelectableStatusStage(stageKey, normalized) || isFailedStep;
        const classNames = ["status-stage-step"];
        if (isDone) classNames.push("is-done");
        if (isActive) classNames.push("is-active");
        if (isFailedStep) classNames.push("is-failed");
        if (isSelected) classNames.push("is-selected");
        if (!selectable) classNames.push("is-disabled");
        return (
          <button
            key={stageKey}
            type="button"
            className={classNames.join(" ")}
            role="tab"
            data-stage-key={stageKey}
            data-failed={isFailedStep ? "true" : undefined}
            disabled={!selectable}
            aria-selected={isSelected ? "true" : "false"}
            onClick={() => {
              if (selectable) {
                onSelectStage?.(stageKey);
              }
            }}
          >
            <span className="status-stage-step-name">{STATUS_STAGE_LABELS[stageKey]}</span>
          </button>
        );
      })}
    </div>
  );
}
