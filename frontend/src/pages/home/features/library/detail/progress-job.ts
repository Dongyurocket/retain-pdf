// 详情进度卡跟哪一个 job，以及全局 statusCard 与当前书籍的身份守卫。
//
// 断点恢复 / 阶段重试会换成新 job，详情 payload 往往还停在超时失败的旧 job。
// 新任务一旦终态，不能再把进度卡挂回旧失败任务——否则详情显示失败，
// 图书馆按 active_job_id 刷新后却显示完成。
// 同时，后台运行书 A 时打开书 B/C 详情，必须通过 statusCardMatchesBook
// 阻止书 A 的全局 statusCard 串台到书 B/C。

export type ProgressJobMemory = {
  itemJobId: string;
  successorJobId: string;
  cardWasThisItem: boolean;
};

export function resolveItemJobId(item: Record<string, unknown> | null | undefined = {}): string {
  if (!item || typeof item !== "object") {
    return "";
  }
  const raw = `${item.job_id || item.active_job_id || ""}`.trim();
  if (!raw || raw.startsWith("doc:")) {
    return "";
  }
  return raw;
}

export function isTerminalBookStatus(status: unknown): boolean {
  const normalized = `${status || ""}`.trim().toLowerCase();
  return normalized === "succeeded"
    || normalized === "failed"
    || normalized === "canceled"
    || normalized === "cancelled";
}

export function statusCardMatchesBook(
  snapshot: Record<string, any> | null | undefined,
  item: Record<string, any> | null | undefined = {},
  successorJobId = "",
): boolean {
  const cardJobId = `${snapshot?.jobId || snapshot?.job?.job_id || ""}`.trim();
  if (!cardJobId || cardJobId.startsWith("doc:")) {
    return false;
  }
  const itemJobId = resolveItemJobId(item);
  const successor = `${successorJobId || ""}`.trim();
  if (itemJobId && cardJobId === itemJobId) {
    return true;
  }
  if (successor && cardJobId === successor) {
    return true;
  }
  const itemDocId = `${item?.document_id || ""}`.trim();
  const cardDocId = `${
    snapshot?.job?.document_id
    || snapshot?.job?.raw_response?.document_id
    || snapshot?.document_id
    || ""
  }`.trim();
  if (itemDocId && cardDocId && itemDocId === cardDocId) {
    return true;
  }
  return false;
}

export function emptyProgressJobMemory(): ProgressJobMemory {
  return { itemJobId: "", successorJobId: "", cardWasThisItem: false };
}

export function rememberProgressSuccessor(
  previous: ProgressJobMemory,
  next: { itemJobId?: string; cardJobId?: string; cardMatchesBook?: boolean } = {},
): ProgressJobMemory {
  const itemJobId = `${next.itemJobId || ""}`.trim();
  const cardJobId = `${next.cardJobId || ""}`.trim();
  const cardMatchesBook = next.cardMatchesBook ?? true;
  if (itemJobId !== previous.itemJobId) {
    return {
      itemJobId,
      successorJobId: "",
      cardWasThisItem: Boolean(cardJobId) && cardJobId === itemJobId,
    };
  }
  const cardWasThisItem = previous.cardWasThisItem || (Boolean(cardJobId) && cardJobId === itemJobId);
  const successorJobId = cardMatchesBook && cardWasThisItem && cardJobId && cardJobId !== itemJobId
    ? cardJobId
    : previous.successorJobId;
  return { itemJobId, successorJobId, cardWasThisItem };
}

/** 返回应 attach 的 job；空字符串表示保持进度卡现状。 */
export function progressAttachTarget(
  itemJobId = "",
  cardJobId = "",
  successorJobId = "",
): string {
  const item = `${itemJobId || ""}`.trim();
  const card = `${cardJobId || ""}`.trim();
  const successor = `${successorJobId || ""}`.trim();
  if (!item) return "";
  if (card === item) return "";
  if (successor && card === successor) return "";
  if (!card) return successor || item;
  if (card !== item && card !== successor) return item;
  return "";
}
