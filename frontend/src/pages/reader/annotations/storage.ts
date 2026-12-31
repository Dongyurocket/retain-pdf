// 本地持久化批注（localStorage）。区分空/损坏/写入失败，绝不静默覆盖损坏数据。

import {
  notesStorageKey,
  type ReaderNote,
  type ReaderNotesDocKey,
} from "./types.js";

export type LoadNotesStatus = "ok" | "empty" | "corrupted" | "error";

export type LoadNotesResult = {
  status: LoadNotesStatus;
  notes: ReaderNote[];
  raw: string | null;
  error: string;
};

export type SaveNotesResult = {
  ok: boolean;
  error: string;
};

function parseNotesArray(data: unknown[]): ReaderNote[] {
  return data
    .map((item: any) => ({
      id: `${item?.id || ""}`.trim(),
      page: Math.max(1, Math.floor(Number(item?.page) || 1)),
      pane: item?.pane === "translated" ? "translated" as const : "source" as const,
      quote: `${item?.quote || ""}`.trim(),
      note: `${item?.note || ""}`.trim(),
      createdAt: `${item?.createdAt || ""}`.trim() || new Date().toISOString(),
    }))
    .filter((item) => item.id && item.quote);
}

export function loadNotesDetailed(doc: ReaderNotesDocKey): LoadNotesResult {
  if (typeof localStorage === "undefined") {
    return { status: "empty", notes: [], raw: null, error: "" };
  }
  const key = notesStorageKey(doc);
  let raw: string | null = null;
  try {
    raw = localStorage.getItem(key);
  } catch (err) {
    return {
      status: "error",
      notes: [],
      raw: null,
      error: err instanceof Error ? err.message : "读取本地批注存储失败。",
    };
  }
  if (raw === null) {
    return { status: "empty", notes: [], raw: null, error: "" };
  }
  try {
    const data = JSON.parse(raw);
    if (!Array.isArray(data)) {
      return {
        status: "corrupted",
        notes: [],
        raw,
        error: "本地批注数据格式已损坏，已保留原始存储内容未覆盖。",
      };
    }
    return {
      status: "ok",
      notes: parseNotesArray(data),
      raw,
      error: "",
    };
  } catch {
    return {
      status: "corrupted",
      notes: [],
      raw,
      error: "本地批注数据解析失败（JSON 已损坏），已保留原始存储内容未覆盖。",
    };
  }
}

export function loadNotes(doc: ReaderNotesDocKey): ReaderNote[] {
  return loadNotesDetailed(doc).notes;
}

export function saveNotes(doc: ReaderNotesDocKey, list: ReaderNote[]): SaveNotesResult {
  if (typeof localStorage === "undefined") {
    return { ok: false, error: "当前环境不支持本地存储，批注仅保存在当前页面内存。" };
  }
  try {
    localStorage.setItem(notesStorageKey(doc), JSON.stringify(list));
    return { ok: true, error: "" };
  } catch (error) {
    console.warn("[reader-notes] persist failed", error);
    return {
      ok: false,
      error: error instanceof Error && error.message
        ? `保存批注到本地存储失败：${error.message}`
        : "保存批注到本地存储失败（可能存储空间不足），请及时导出文本。",
    };
  }
}
