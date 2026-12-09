// 阶段重试按钮(蓝图 §2 features/status/;镜像 job-status-card-retry.js 的
// renderStageRetryAction/bindStageRetryEvents——点击 dispatch
// APP_EVENTS.retryStage,job-runtime 引擎消费,事件契约原样保留,蓝图 §5)。

import { useStatusCardIds } from "./status-card-ids-context.js";
import { dispatchStageRetry, StageRetryTools } from "./StageRetryTools.jsx";

export function StageRetry({ selectedStageKey = "", action = null }) {
  const ids = useStatusCardIds();
  const eligible = ["ocr", "translate", "render"].includes(selectedStageKey) && action;
  if (!eligible) {
    return <div id={ids.stageRetry} className="status-stage-retry is-empty" aria-hidden="true" />;
  }
  const stage = action.stage || (selectedStageKey === "translate" ? "translation" : selectedStageKey);
  return (
    <div id={ids.stageRetry} className="status-stage-retry" aria-hidden="false">
      <button
        type="button"
        className="status-stage-retry-btn"
        data-retry-stage={stage}
        disabled={!action.canRetry}
        title={action.disabledReason || undefined}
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
