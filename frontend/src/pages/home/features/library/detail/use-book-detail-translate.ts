// 详情「翻译」Tab：页码范围 + 发起翻译 + 静默 attachJobProgress。
// 进度只在 bd-job-status-inner，不打开工作流弹窗。

import { useEffect, useRef, useState } from "react";
import { fetchGlossariesApi, API_PREFIX } from "../../../composition/external.js";

/**
 * @param {object} options
 * @param {boolean} options.open
 * @param {string} options.documentId
 * @param {number} options.pageCount
 * @param {object} options.actions library.actions（含 attachJobProgress / translateDocument）
 * @param {(key: string, fn: Function, fail: string) => Promise<void>} options.withBusy
 * @param {(msg: string) => void} options.setError
 * @param {() => void} [options.onTranslateStarted] 成功提交后切到翻译 Tab 等
 */
export function useBookDetailTranslate({
  open,
  documentId,
  pageCount,
  actions,
  withBusy,
  setError,
  onTranslateStarted,
}: any) {
  const [glossaries, setGlossaries] = useState<any[]>([]);
  const [glossaryId, setGlossaryId] = useState("");
  useEffect(() => {
    if (!open) return;
    let active = true;
    setGlossaryId("");
    fetchGlossariesApi(API_PREFIX).then((result: any) => { if (active) setGlossaries(result.items || []); }).catch(() => { if (active) setGlossaries([]); });
    return () => { active = false; };
  }, [open, documentId]);
  const [rangeOn, setRangeOn] = useState(false);
  const [startPage, setStartPage] = useState("1");
  const [endPage, setEndPage] = useState("");
  const endPageInitializedRef = useRef(false);

  useEffect(() => {
    endPageInitializedRef.current = false;
    if (!open) {
      setRangeOn(false);
      setStartPage("1");
      setEndPage("");
    }
  }, [open, documentId]);

  useEffect(() => {
    if (open && pageCount && !endPageInitializedRef.current) {
      endPageInitializedRef.current = true;
      setEndPage(`${pageCount}`);
    }
  }, [open, pageCount]);

  async function handleTranslate() {
    const payload: any = {};
    if (rangeOn) {
      const s = Number(startPage);
      const e = Number(endPage);
      if (
        !Number.isInteger(s)
        || !Number.isInteger(e)
        || s < 1
        || e < s
        || (pageCount && e > pageCount)
      ) {
        setError(`页码范围不合法（1–${pageCount || "总页数"}）`);
        return;
      }
      payload.ocr = { page_ranges: `${s}-${e}` };
      payload.translation = { start_page: s, end_page: e };
    }
    if (glossaryId) payload.translation = { ...payload.translation, glossary_id: glossaryId === "__off__" ? "" : glossaryId };
    // 先切到翻译 Tab，保证 bd-job-status-inner 在视口内再接进度
    onTranslateStarted?.();
    await withBusy(
      "translate",
      async () => {
        // promoteDocumentToJob：改详情 payload + silent attachJobProgress
        // 不 openTranslationWorkflow
        await actions.translateDocument(documentId, payload);
        onTranslateStarted?.();
      },
      "发起翻译失败",
    );
  }

  return {
    glossaries, glossaryId, setGlossaryId,
    rangeOn,
    startPage,
    endPage,
    setRangeOn,
    setStartPage,
    setEndPage,
    handleTranslate,
  };
}
