import { useRef, useState } from "react";
import {
  API_PREFIX, createFavorite, fetchReaderRegions, resolveReaderDocumentId, resolveReaderJobId,
} from "../external.js";
import type { ReaderTextSelection } from "./use-reader-text-selection.js";

function compactText(text: unknown): string {
  return `${text || ""}`.replace(/\s+/g, "");
}

function resolveRegionPageForPane(item: any, pane: "source" | "translated"): number | null {
  if (pane === "translated") {
    const translatedPage = Number(item?.translated?.page ?? item?.translated_page);
    if (Number.isFinite(translatedPage) && translatedPage >= 1) {
      return Math.floor(translatedPage);
    }
    const translatedPageIdx = Number(item?.translated?.page_idx ?? item?.translated_page_idx);
    if (Number.isFinite(translatedPageIdx) && translatedPageIdx >= 0) {
      return Math.floor(translatedPageIdx) + 1;
    }
  } else {
    const sourcePage = Number(item?.source?.page ?? item?.source_page);
    if (Number.isFinite(sourcePage) && sourcePage >= 1) {
      return Math.floor(sourcePage);
    }
  }
  const pageIdx = Number(item?.page_idx);
  if (Number.isFinite(pageIdx) && pageIdx >= 0) {
    return Math.floor(pageIdx) + 1;
  }
  const fallbackSourcePage = Number(item?.source?.page);
  if (Number.isFinite(fallbackSourcePage) && fallbackSourcePage >= 1) {
    return Math.floor(fallbackSourcePage);
  }
  return null;
}

function resolveCanonicalSourcePageIdx(item: any, fallbackPageIdx: number): number {
  const pageIdx = Number(item?.page_idx);
  if (Number.isFinite(pageIdx) && pageIdx >= 0) {
    return Math.floor(pageIdx);
  }
  const sourcePage = Number(item?.source?.page ?? item?.source_page);
  if (Number.isFinite(sourcePage) && sourcePage >= 1) {
    return Math.floor(sourcePage) - 1;
  }
  return fallbackPageIdx;
}

/**
 * 按选区侧别（source / translated）匹配对应侧页码与对应侧文本，避免译文栏误用源页号或原文匹配。
 */
export function matchExcerptRegion(
  items: any[],
  selection: Pick<ReaderTextSelection, "page" | "pane" | "quote">,
): any | undefined {
  const text = compactText(selection.quote);
  if (!text || !Array.isArray(items) || items.length === 0) {
    return undefined;
  }
  const targetPage = Math.max(1, Math.floor(Number(selection.page) || 1));
  const pane = selection.pane === "translated" ? "translated" : "source";

  const sideCandidates = (item: any) => (
    pane === "translated"
      ? [item?.translated?.text, item?.translated_text, item?.text]
      : [item?.source?.text, item?.source_text, item?.text]
  );

  return items.find((item) => {
    const itemPage = resolveRegionPageForPane(item, pane);
    if (itemPage !== targetPage) {
      return false;
    }
    return sideCandidates(item).some((value) => {
      const candidate = compactText(value);
      return candidate && (candidate.includes(text) || text.includes(candidate));
    });
  });
}

export function useServerExcerpt(selection: ReaderTextSelection | null) {
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState({ key: "", message: "" });
  const selectionKey = selection ? `${selection.page}:${selection.pane}:${selection.quote}` : "";
  const pending = useRef(false);
  async function save(selection: ReaderTextSelection) {
    if (pending.current) return;
    pending.current = true; setBusy(true); setResult({ key: selectionKey, message: "" });
    try {
      const jobId = resolveReaderJobId();
      const documentId = resolveReaderDocumentId();
      if (!jobId && !documentId) throw new Error("当前没有可关联的服务端文档");
      const fallbackPageIdx = Math.max(0, selection.page - 1);
      const regions = (jobId ? await fetchReaderRegions(jobId, API_PREFIX).catch(() => ({ items: [] })) : { items: [] }) as { items?: any[] };
      const region = matchExcerptRegion(regions.items ?? [], selection);
      const pageIdx = region ? resolveCanonicalSourcePageIdx(region, fallbackPageIdx) : fallbackPageIdx;
      // A PDF selection may span normalized blocks or come from a source-only
      // document. Retain a page anchor plus the exact quote in that case.
      await createFavorite(API_PREFIX, {
        ...(jobId ? { job_id: jobId } : { document_id: documentId }),
        page_idx: pageIdx, block_id: region?.block_id || region?.item_id || `page-${pageIdx}`,
        quote_text: selection.quote, kind: "sentence",
        ...(selection.pane === "translated" ? { translated_quote_text: selection.quote } : {}),
      });
      setResult({ key: selectionKey, message: "已加入服务端收藏" });
      document.dispatchEvent(new CustomEvent("retainpdf:favorites-changed"));
    } catch (error) { setResult({ key: selectionKey, message: error instanceof Error ? error.message : "收藏失败，请重试" }); }
    finally { pending.current = false; setBusy(false); }
  }
  return { save, busy, status: result.key === selectionKey ? result.message : "" };
}
