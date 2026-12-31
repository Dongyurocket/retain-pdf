// RetainPDF Lite 已退役阅读器 AI 问答与本地 Markdown 检索回退。
// 本 hook 仅保留无害的禁用态壳，不自动恢复历史会话、不发起远端问答、不回退本地 Markdown 检索。

import { useCallback, useRef, useState } from "react";

export const READER_AI_RETIRED_MESSAGE =
  "RetainPDF Lite 已移除内置阅读器 AI 问答，如需跨文献问答请使用 PaperQuay。";

export function useReaderAiChat(_ports?: unknown) {
  const [input, setInput] = useState("");
  const threadRef = useRef(null);

  const submit = useCallback(async (_question?: string) => null, []);
  const newConversation = useCallback(async () => {}, []);
  const switchConversation = useCallback(async (_id?: string) => {}, []);
  const deleteConversation = useCallback(async (_id?: string) => {}, []);

  return {
    activeSessionId: "",
    composer: { phase: "disabled", text: READER_AI_RETIRED_MESSAGE },
    deleteConversation,
    input,
    messages: [],
    newConversation,
    sessions: [],
    setInput,
    submit,
    switchConversation,
    threadRef,
  };
}
