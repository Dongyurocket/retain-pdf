import { useRef, useState } from "react";
import {
  API_PREFIX, createFavorite, fetchReaderRegions, resolveReaderDocumentId, resolveReaderJobId,
} from "../external.js";
import type { ReaderTextSelection } from "./use-reader-text-selection.js";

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
      const pageIdx = Math.max(0, selection.page - 1);
      const regions = (jobId ? await fetchReaderRegions(jobId, API_PREFIX).catch(() => ({ items: [] })) : { items: [] }) as { items?: any[] };
      const compact = (text) => `${text || ""}`.replace(/\s+/g, "");
      const text = compact(selection.quote);
      const region = (regions.items ?? []).find((item) => Number(item.page_idx ?? (item.source?.page - 1)) === pageIdx
        && [item.text, item.source_text, item.translated_text, item.source?.text, item.translated?.text].some((value) => {
          const candidate = compact(value);
          return candidate && (candidate.includes(text) || text.includes(candidate));
        }));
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
