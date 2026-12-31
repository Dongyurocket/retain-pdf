// RetainPDF Lite 已退役阅读器 AI 问答、会话自动恢复与本地 Markdown 检索回退。
// 保留无副作用的禁用态接口，避免历史调用触发网络请求或本地回退。

import { useMemo } from "react";
import {
  useExternalStoreRuntime,
  type ThreadMessageLike,
} from "@assistant-ui/react";
import type { AiCitationLike, ThreadBranchMessage } from "../../../external.js";

export type ReaderAskStoreMessage = ThreadBranchMessage & {
  citations?: AiCitationLike[];
  status?: ThreadMessageLike["status"];
};

export type ReaderAskSessionSummary = {
  id: string;
  title: string;
  updatedAt: string;
  messageCount: number;
  active: boolean;
};

export const READER_ASK_RETIRED_REASON =
  "RetainPDF Lite 已移除内置阅读器 AI 问答与本地检索回退。";

export function useReaderAskRuntime(_options: {
  jobId: string;
  enabled: boolean;
}) {
  const emptyMessages = useMemo<ReaderAskStoreMessage[]>(() => [], []);
  const runtime = useExternalStoreRuntime({
    isRunning: false,
    isDisabled: true,
    messages: [],
    onNew: async () => {},
    suggestions: [],
  });

  return {
    runtime,
    retired: true as const,
    citationsByMessageId: {} as Record<string, AiCitationLike[]>,
    progressByMessageId: {} as Record<string, string>,
    contentByMessageId: {} as Record<string, string>,
    streamingAssistantId: "",
    isRunning: false,
    messages: emptyMessages,
    sessions: [] as ReaderAskSessionSummary[],
    activeConversationId: "",
    sessionBusy: false,
    sessionError: READER_ASK_RETIRED_REASON,
    newSession: async () => {},
    switchSession: async (_conversationId: string) => {},
    removeSession: async (_conversationId: string) => {},
    renameSession: async (_conversationId: string, _title: string) => {},
    branchFromAnswer: async (_messageId: string) => false,
    compressHistory: () => undefined,
  };
}
