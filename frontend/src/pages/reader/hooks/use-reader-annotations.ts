// 新阅读器批注状态：本地列表 + CRUD，保留损坏数据不静默覆写，诚实反馈存储/剪贴板失败。

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  buildNotesMarkdown,
  createNoteId,
  groupNotesByPage,
  sortNotes,
  type ReaderNote,
  type ReaderNotePane,
  type ReaderNotesDocKey,
} from "../annotations/types.js";
import {
  loadNotesDetailed,
  saveNotes,
  type LoadNotesStatus,
} from "../annotations/storage.js";

export type ReaderAnnotationsApi = {
  notes: ReaderNote[];
  groups: Array<{ page: number; items: ReaderNote[] }>;
  addFromQuote: (input: {
    page: number;
    pane: ReaderNotePane;
    quote: string;
    note?: string;
  }) => ReaderNote | null;
  updateNote: (id: string, note: string) => void;
  remove: (id: string) => void;
  exportMarkdown: (title?: string) => Promise<boolean>;
  buildMarkdown: (title?: string) => string;
  storageStatus: LoadNotesStatus;
  storageError: string;
  corruptedRaw: string | null;
  exportError: string;
  count: number;
};

export function useReaderAnnotations(
  doc: ReaderNotesDocKey,
  options: { onAfterAdd?: () => void } = {},
): ReaderAnnotationsApi {
  const docKey = useMemo(
    () => ({
      jobId: `${doc.jobId || ""}`.trim(),
      documentId: `${doc.documentId || ""}`.trim(),
    }),
    [doc.jobId, doc.documentId],
  );

  const initialLoad = useMemo(() => loadNotesDetailed(docKey), [docKey.jobId, docKey.documentId]);
  const [notes, setNotes] = useState<ReaderNote[]>(() => initialLoad.notes);
  const [storageStatus, setStorageStatus] = useState<LoadNotesStatus>(() => initialLoad.status);
  const [storageError, setStorageError] = useState<string>(() => initialLoad.error);
  const [corruptedRaw, setCorruptedRaw] = useState<string | null>(() => (
    initialLoad.status === "corrupted" ? initialLoad.raw : null
  ));
  const [exportError, setExportError] = useState<string>("");
  const storageStatusRef = useRef<LoadNotesStatus>(storageStatus);
  storageStatusRef.current = storageStatus;
  const onAfterAdd = options.onAfterAdd;

  // 文档切换时重载（绝不在挂载时回写 localStorage，防止覆盖损坏原值）
  useEffect(() => {
    const loaded = loadNotesDetailed(docKey);
    setNotes(loaded.notes);
    setStorageStatus(loaded.status);
    setStorageError(loaded.error);
    setCorruptedRaw(loaded.status === "corrupted" ? loaded.raw : null);
    setExportError("");
  }, [docKey.jobId, docKey.documentId]);

  const persistIfSafe = useCallback((nextList: ReaderNote[]) => {
    if (storageStatusRef.current === "corrupted") {
      // 损坏状态下保护原始字节不被自动覆盖，仅在内存中保留新批注并提示用户导出
      setStorageError("本地批注原始数据已损坏，已保留原内容未覆盖；请导出当前文本备份。");
      return;
    }
    const result = saveNotes(docKey, nextList);
    if (!result.ok) {
      setStorageStatus("error");
      setStorageError(result.error);
    } else {
      setStorageStatus("ok");
      setStorageError("");
    }
  }, [docKey]);

  const addFromQuote = useCallback((input: {
    page: number;
    pane: ReaderNotePane;
    quote: string;
    note?: string;
  }) => {
    const quote = `${input.quote || ""}`.trim();
    if (!quote) {
      return null;
    }
    const item: ReaderNote = {
      id: createNoteId(),
      page: Math.max(1, Math.floor(Number(input.page) || 1)),
      pane: input.pane === "translated" ? "translated" : "source",
      quote,
      note: `${input.note || ""}`.trim(),
      createdAt: new Date().toISOString(),
    };
    setNotes((prev) => {
      const next = sortNotes([item, ...prev]);
      persistIfSafe(next);
      return next;
    });
    onAfterAdd?.();
    return item;
  }, [onAfterAdd, persistIfSafe]);

  const updateNote = useCallback((id: string, note: string) => {
    const nextNote = `${note || ""}`.trim();
    setNotes((prev) => {
      const next = prev.map((item) => (
        item.id === id ? { ...item, note: nextNote } : item
      ));
      persistIfSafe(next);
      return next;
    });
  }, [persistIfSafe]);

  const remove = useCallback((id: string) => {
    setNotes((prev) => {
      const next = prev.filter((item) => item.id !== id);
      persistIfSafe(next);
      return next;
    });
  }, [persistIfSafe]);

  const buildMarkdown = useCallback((title = "") => buildNotesMarkdown(title, notes), [notes]);

  const exportMarkdown = useCallback(async (title = "") => {
    const md = buildNotesMarkdown(title, notes);
    const clipboard = globalThis.navigator?.clipboard;
    if (!clipboard || typeof clipboard.writeText !== "function") {
      setExportError("当前环境不支持剪贴板写入，无法自动复制批注 Markdown。");
      return false;
    }
    try {
      await clipboard.writeText(md);
      setExportError("");
      return true;
    } catch (error) {
      console.error("[reader-notes] copy failed", error);
      setExportError(
        error instanceof Error && error.message
          ? `复制到剪贴板失败：${error.message}`
          : "复制到剪贴板失败，请检查剪贴板权限后重试。",
      );
      return false;
    }
  }, [notes]);

  const groups = useMemo(() => groupNotesByPage(notes), [notes]);

  return {
    notes,
    groups,
    addFromQuote,
    updateNote,
    remove,
    exportMarkdown,
    buildMarkdown,
    storageStatus,
    storageError,
    corruptedRaw,
    exportError,
    count: notes.length,
  };
}
