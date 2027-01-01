// 翻译 Tab 进度区：attachJobProgress（library domain）+ StatusCardEmbedded。
//
// 只要有真实 job_id 就挂载 #book-detail-job-status-card；
// 已完成书用 fallbackItem 补全完成态（见 status/merge-snapshot-with-fallback）。
// 跨书守卫：后台运行书 A 时查看已完成/历史书 B，不中断书 A 轮询、不串台书 A 快照。

import { useEffect, useMemo, useRef } from "react";
import { useHomeServices } from "../../../../home-services-context.js";
import { useStoreSnapshot } from "../../../../../../shared/react/use-store.js";
import { StatusCard } from "../../../status/StatusCard.jsx";
import { StageFlow } from "../../../status/StageFlow.jsx";
import type { LibraryCardItem } from "../../types.js";
import { isLibraryOnlyItem } from "../../../../composition/external.js";
import {
  emptyProgressJobMemory,
  isTerminalBookStatus,
  progressAttachTarget,
  rememberProgressSuccessor,
  resolveItemJobId,
  statusCardMatchesBook,
} from "../progress-job.js";

/**
 * 是否应展示任务进度卡。
 * 只要有真实 job_id 就展示——不要用 library_only 挡掉已完成书
 * （个别投影 library_only 可能不准，但 job_id 在）。
 */
function shouldShowJobProgress(item: LibraryCardItem = {}) {
  const jobId = resolveItemJobId(item);
  if (!jobId) return false;
  return true;
}

export interface BookTranslateProgressPanelProps {
  item?: LibraryCardItem;
  active?: boolean;
  dialogOpen?: boolean;
}

export function BookTranslateProgressPanel({
  item = {},
  active = true,
  dialogOpen = true,
}: BookTranslateProgressPanelProps) {
  const services = useHomeServices();
  const actions = services.library?.actions;
  const statusCardState = useStoreSnapshot(services.statusCard.store);
  const cardSnapshot = statusCardState?.snapshot;
  const cardJobId = `${cardSnapshot?.jobId || ""}`.trim();

  const jobId = resolveItemJobId(item);
  const showProgress = shouldShowJobProgress(item);
  const libraryOnly = isLibraryOnlyItem(item);
  const itemStatus = `${item.status || ""}`.trim().toLowerCase();
  const itemIsTerminal = isTerminalBookStatus(itemStatus);

  const cardStatus = `${cardSnapshot?.status || ""}`.trim().toLowerCase();
  const cardPollingActive = cardStatus === "running"
    || cardStatus === "queued"
    || cardStatus === "pending";

  // 断点恢复 / 重新翻译会把进度卡切到新 job，详情 payload 仍可能是旧的失败 job。
  // 新任务终态后不能再 attach 旧 id，否则详情显示失败、图书馆却显示完成。
  const progressJobMemory = useRef(emptyProgressJobMemory());
  const cardMatchesBook = statusCardMatchesBook(
    cardSnapshot,
    item,
    progressJobMemory.current.successorJobId,
  );
  const matchedCardJobId = cardMatchesBook ? cardJobId : "";
  const matchedCardPollingActive = cardMatchesBook && cardPollingActive;

  useEffect(() => {
    if (!dialogOpen || !showProgress) return undefined;
    progressJobMemory.current = rememberProgressSuccessor(progressJobMemory.current, {
      itemJobId: jobId,
      cardJobId,
      cardMatchesBook,
    });
    // 后台有另一本书正在运行/排队时，打开当前已完成/历史书不抢占后台轮询。
    if (cardPollingActive && !cardMatchesBook && itemIsTerminal) {
      return undefined;
    }
    const target = progressAttachTarget(
      jobId,
      cardMatchesBook ? cardJobId : "",
      progressJobMemory.current.successorJobId,
    );
    if (!target || target === matchedCardJobId) return undefined;
    actions?.attachJobProgress?.(target, { isTerminal: itemIsTerminal });
    return undefined;
    // 刻意不把 actions 放进 deps（services 引用稳定，避免无意义重跑）
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dialogOpen, showProgress, jobId, cardJobId, cardPollingActive, cardMatchesBook, itemIsTerminal]);

  // 进度主场在详情：仅当主状态区当前可见时才关掉（避免 setVisible 每帧通知死循环）
  useEffect(() => {
    if (!dialogOpen || !showProgress) return undefined;
    if (services.statusArea?.isVisible?.()) {
      services.statusArea.setVisible(false);
    }
    return undefined;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dialogOpen, showProgress]);

  // fallback：仅当 statusCard 属于当前书（含重试产生的新 id）时沿用 cardJobId，
  // 绝不把后台运行的其他书 job_id / status 串台到当前书。
  // 必须放在任何 early return 之前，遵守 React Hooks 顺序铁律。
  const liveFallback = useMemo(() => (
    cardMatchesBook && cardJobId && cardJobId !== jobId
      ? {
          ...item,
          job_id: cardJobId,
          active_job_id: cardJobId,
          library_only: false,
          status: cardStatus || item.status,
        }
      : item
  ), [cardMatchesBook, cardJobId, jobId, cardStatus, item]);

  // 未翻译馆藏：空态
  if (!showProgress) {
    return (
      <div
        id="book-detail-translate-progress"
        className="book-translate-progress space-y-3 rounded-xl border border-border/60 px-4 py-3.5"
        data-state="idle"
        data-library-only={libraryOnly ? "true" : "false"}
        data-item-status={itemStatus || ""}
        data-job-id=""
      >
        <p className="text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
          翻译流程
        </p>
        {/* 空态只保留"路线图预览"（测试契约锁定），不再渲染假进度条/0%——
            禁用态的死机器堆在一起是灰上灰观感的主因 */}
        <div className="pointer-events-none">
          <StageFlow
            id="book-detail-stage-flow"
            currentStageKey=""
            selectedStageKey=""
            onSelectStage={() => {}}
          />
        </div>
        <p className="text-xs leading-relaxed text-muted-foreground">
          尚未开始翻译。选择下方整本或页码范围后发起，进度会实时出现在这里。
        </p>
      </div>
    );
  }

  // 有 job：始终挂载完整 StatusCard。
  // 父级 Tabs.Content 用 data-[state=inactive]:hidden 藏面板，节点仍在 DOM
  // （开发者工具可搜 #book-detail-job-status-card）。
  return (
    <div
      id="book-detail-translate-progress"
      className="book-translate-progress"
      data-job-id={matchedCardJobId || jobId}
      data-state={itemStatus === "succeeded" && !matchedCardPollingActive ? "succeeded" : "ready"}
      data-item-status={itemStatus || ""}
      data-library-only={libraryOnly ? "true" : "false"}
      data-tab-active={active ? "true" : "false"}
    >
      <div className="book-detail-status-card-host">
        <StatusCard
          visible
          embedded
          idPrefix="book-detail-"
          rootId="book-detail-job-status-card"
          fallbackItem={liveFallback}
          showHiddenContract={false}
          showResultActions={Boolean(dialogOpen && active)}
        />
      </div>
    </div>
  );
}
