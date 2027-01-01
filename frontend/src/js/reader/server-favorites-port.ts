import { API_PREFIX } from "../config/api-constants.js";
import { fetchDocumentByJobId } from "../api/documents.js";
import type {
  CreateServerFavoritesPortOptions,
  FavoriteItem,
  SelectionQuote,
  ServerFavorite,
  ServerFavoriteRaw,
} from "./types.js";

const LOCAL_FAVORITES_PREFIX = "retainpdf.reader.local-favorites.v1:";

function localStorageKey(jobId: string): string {
  return `${LOCAL_FAVORITES_PREFIX}${`${jobId || "default"}`.trim() || "default"}`;
}

function readLocalFavorites(jobId: string): ServerFavoriteRaw[] {
  try {
    const raw = globalThis.localStorage?.getItem(localStorageKey(jobId));
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

function writeLocalFavorites(jobId: string, items: ServerFavoriteRaw[]): void {
  try {
    globalThis.localStorage?.setItem(localStorageKey(jobId), JSON.stringify(items));
  } catch {
    // ignore private mode / quota errors
  }
}

// 服务端收藏 → 阅读器视图记录:snake_case 转 camelCase,
// page_idx 与 jumpToReaderAnchor 的 pageIdx 同为 0 基。
// 缺 favorite_id 或 quote_text 的脏数据直接丢弃(返回 null)。
export function normalizeServerFavorite(raw: ServerFavoriteRaw = {}): ServerFavorite | null {
  const favoriteId = `${raw?.favorite_id || ""}`.trim();
  const quoteText = `${raw?.quote_text || ""}`.trim();
  if (!favoriteId || !quoteText) {
    return null;
  }
  const pageIdx = Number(raw.page_idx);
  return {
    favoriteId,
    documentId: `${raw.document_id || ""}`.trim(),
    jobId: `${raw.job_id || ""}`.trim(),
    pageIdx: Number.isFinite(pageIdx) && pageIdx >= 0 ? pageIdx : 0,
    blockId: `${raw.block_id || ""}`.trim(),
    kind: `${raw.kind || ""}`.trim() || "sentence",
    quoteText,
    translatedQuoteText: `${raw.translated_quote_text || ""}`.trim(),
    note: `${raw.note || ""}`.trim(),
    createdAt: `${raw.created_at || ""}`.trim(),
  };
}

// 本地记录同步成功后带 serverFavoriteId;云端区不重复展示这些收藏。
export function dedupeServerFavorites(
  serverFavorites: ServerFavorite[] = [],
  localItems: FavoriteItem[] = [],
): ServerFavorite[] {
  const syncedIds = new Set(
    (Array.isArray(localItems) ? localItems : [])
      .map((item) => `${item?.serverFavoriteId || ""}`.trim())
      .filter(Boolean),
  );
  return (Array.isArray(serverFavorites) ? serverFavorites : [])
    .filter((favorite) => favorite?.favoriteId && !syncedIds.has(favorite.favoriteId));
}

// RetainPDF Lite 已退役后端 /api/v1/favorites（410 Gone）；默认走纯本地存储，
// 仅当单测显式注入 submitFavorite / loadFavorites / removeFavorite 时才调用注入函数。
export function createReaderServerFavoritesPort({
  jobId = "",
  apiPrefix = API_PREFIX,
  documentByJobId = fetchDocumentByJobId,
  submitFavorite,
  loadFavorites,
  removeFavorite,
}: CreateServerFavoritesPortOptions = {}) {
  let documentIdPromise: Promise<string> | null = null;
  const useLocalOnly = !submitFavorite && !loadFavorites && !removeFavorite;

  function resolveDocumentId() {
    if (!documentIdPromise) {
      documentIdPromise = (async () => {
        try {
          const document = await documentByJobId(apiPrefix, jobId);
          return `${document?.document_id || ""}`.trim();
        } catch (_err) {
          return "";
        }
      })();
    }
    return documentIdPromise;
  }

  async function syncFavorite(quote: SelectionQuote = {}) {
    const blockId = `${quote.blockId || ""}`.trim();
    const quoteText = `${quote.quoteText || ""}`.trim();
    if (!blockId || !quoteText) {
      return null;
    }
    if (useLocalOnly || !submitFavorite) {
      const record: ServerFavoriteRaw = {
        favorite_id: `local-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`,
        job_id: jobId,
        page_idx: Number(quote.pageIdx) || 0,
        block_id: blockId,
        quote_text: quoteText,
        translated_quote_text: `${quote.translatedQuoteText || ""}`,
        kind: "sentence",
        note: "",
        created_at: new Date().toISOString(),
      };
      const items = readLocalFavorites(jobId);
      items.push(record);
      writeLocalFavorites(jobId, items);
      return record;
    }
    try {
      const favorite = await submitFavorite(apiPrefix, {
        job_id: jobId,
        page_idx: Number(quote.pageIdx) || 0,
        block_id: blockId,
        quote_text: quoteText,
        translated_quote_text: `${quote.translatedQuoteText || ""}`,
        kind: "sentence",
      });
      return favorite;
    } catch (error) {
      console.error("同步收藏到服务端失败", error);
      return null;
    }
  }

  async function loadServerFavorites(): Promise<ServerFavorite[]> {
    if (useLocalOnly || !loadFavorites) {
      return readLocalFavorites(jobId)
        .map(normalizeServerFavorite)
        .filter((item): item is ServerFavorite => Boolean(item));
    }
    const documentId = await resolveDocumentId();
    if (!documentId) {
      return [];
    }
    try {
      const { favorites = [] } = await loadFavorites(apiPrefix, { documentId });
      return (Array.isArray(favorites) ? favorites : [])
        .map(normalizeServerFavorite)
        .filter((item): item is ServerFavorite => Boolean(item));
    } catch (error) {
      console.warn("读取服务端收藏失败", error);
      return [];
    }
  }

  async function removeServerFavorite(favoriteId: string) {
    const normalized = `${favoriteId || ""}`.trim();
    if (!normalized) {
      return false;
    }
    if (useLocalOnly || !removeFavorite) {
      const items = readLocalFavorites(jobId);
      const next = items.filter((item) => `${item?.favorite_id || ""}`.trim() !== normalized);
      writeLocalFavorites(jobId, next);
      return next.length !== items.length;
    }
    try {
      await removeFavorite(apiPrefix, normalized);
      return true;
    } catch (error) {
      console.error("删除服务端收藏失败", error);
      return false;
    }
  }

  async function recreateFavoriteNote(annotation: Partial<ServerFavorite> = {}, note = "") {
    if (!annotation?.favoriteId) {
      return null;
    }
    if (useLocalOnly || !submitFavorite) {
      const items = readLocalFavorites(jobId);
      let updated: ServerFavoriteRaw | null = null;
      const next = items.map((item) => {
        if (`${item?.favorite_id || ""}`.trim() !== annotation.favoriteId) {
          return item;
        }
        updated = { ...item, note: `${note || ""}` };
        return updated;
      });
      if (updated) {
        writeLocalFavorites(jobId, next);
        return normalizeServerFavorite(updated);
      }
      return null;
    }
    try {
      const created = await submitFavorite(apiPrefix, {
        job_id: `${annotation.jobId || jobId || ""}`.trim() || undefined,
        page_idx: Number(annotation.pageIdx) || 0,
        block_id: `${annotation.blockId || ""}`.trim(),
        quote_text: `${annotation.quoteText || ""}`,
        translated_quote_text: `${annotation.translatedQuoteText || ""}`,
        kind: `${annotation.kind || "sentence"}`,
        note: `${note || ""}`,
      });
      await removeServerFavorite(annotation.favoriteId);
      return normalizeServerFavorite(created);
    } catch (error) {
      console.error("更新批注笔记失败", error);
      return null;
    }
  }

  return Object.freeze({
    loadServerFavorites,
    recreateFavoriteNote,
    removeServerFavorite,
    resolveDocumentId,
    syncFavorite,
  });
}
