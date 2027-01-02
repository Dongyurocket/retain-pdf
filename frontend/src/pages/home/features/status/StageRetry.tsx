// 阶段重试按钮(蓝图 §2 features/status/;镜像 job-status-card-retry.js 的
// renderStageRetryAction/bindStageRetryEvents——点击 dispatch
// APP_EVENTS.retryStage,job-runtime 引擎消费,事件契约原样保留,蓝图 §5)。

import { useContext } from "react";
import { HomeServicesContext } from "../../home-services-context.js";
import { useStatusCardIds } from "./status-card-ids-context.js";
import { dispatchStageRetry, resolveNormalOcrRetryTitle, StageRetryTools } from "./StageRetryTools.jsx";

export function StageRetry({ selectedStageKey = "", action = null, job = null }: {
  selectedStageKey?: string;
  action?: any;
  job?: Record<string, any> | null;
}) {
  const ids = useStatusCardIds();
  const services = useContext(HomeServicesContext);
  const eligible = ["ocr", "translate", "render"].includes(selectedStageKey) && action;
  if (!eligible) {
    return <div id={ids.stageRetry} className="status-stage-retry is-empty" aria-hidden="true" />;
  }
  const stage = action.stage || (selectedStageKey === "translate" ? "translation" : selectedStageKey);
  const effectiveJob = job ?? (services?.statusCard?.store?.getSnapshot?.()?.snapshot?.job ?? null);
  return (
    <div id={ids.stageRetry} className="status-stage-retry" aria-hidden="false">
      <button
        type="button"
        className="status-stage-retry-btn"
        data-retry-stage={stage}
        disabled={!action.canRetry}
        title={action.disabledReason || (stage === "ocr" ? resolveNormalOcrRetryTitle(effectiveJob) : undefined)}
        onClick={() => {
          if (action.canRetry) {
            dispatchStageRetry(stage);
          }
        }}
      >
        {action.label || "重新执行"}
      </button>
      <StageRetryTools stage={stage} enabled={action.canRetry} />
    </div>
  );
}
