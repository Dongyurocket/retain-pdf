// URL 锚点 → react-pdf 跳页。
// 支持 ?page_idx=0（0 基 → 第 1 页）、?block_id=p003-b0002（无 page_idx 时从 block_id
// 解析页码）以及非 pNNN 命名的 block_id（经 /reader/regions + normalizeBlockKey 定位页码）。

import { useEffect, useRef } from "react";
import {
  API_PREFIX,
  fetchReaderRegions,
  normalizeBlockKey,
  resolveReaderAnchor,
} from "../external.js";

export type UrlReaderAnchor = {
  pageIdx: number | null;
  blockId: string;
};

export type RegionAnchorItem = {
  item_id?: string;
  block_id?: string;
  page_idx?: number;
  source?: { page?: number };
  translated?: { page?: number };
};

/** 从 block_id（如 p003-b0002 / p3_b1）提取 1 基页码，失败返回 null */
export function pageNumberFromBlockId(blockId = ""): number | null {
  const match = `${blockId || ""}`.trim().match(/(?:^|[^0-9a-z])p0*([1-9]\d*)(?:[-_]|$)/i);
  if (!match) return null;
  const page = Number(match[1]);
  return Number.isFinite(page) && page >= 1 ? page : null;
}

/** 结合 regions 列表解析 (pageIdx, blockId) 目标页码（1 基） */
export function resolveAnchorTargetPage(
  anchor: UrlReaderAnchor | null | undefined,
  regions?: readonly RegionAnchorItem[] | null,
): number | null {
  if (!anchor) return null;

  const blockKey = anchor.blockId ? normalizeBlockKey(anchor.blockId) : "";
  if (blockKey && Array.isArray(regions) && regions.length > 0) {
    const matched = regions.find((item) => {
      const candidate = normalizeBlockKey(item?.block_id || item?.item_id || "");
      return Boolean(candidate) && candidate === blockKey;
    });
    if (matched) {
      const srcPage = Number(matched.source?.page);
      if (Number.isFinite(srcPage) && srcPage >= 1) {
        return Math.floor(srcPage);
      }
      const pIdx = Number(matched.page_idx);
      if (Number.isFinite(pIdx) && pIdx >= 0) {
        return Math.floor(pIdx) + 1;
      }
      const trPage = Number(matched.translated?.page);
      if (Number.isFinite(trPage) && trPage >= 1) {
        return Math.floor(trPage);
      }
    }
  }

  // 显式 page_idx（含 page_idx=0 → 第 1 页）
  if (
    anchor.pageIdx !== null
    && anchor.pageIdx !== undefined
    && `${anchor.pageIdx}`.trim() !== ""
  ) {
    const raw = Number(anchor.pageIdx);
    if (Number.isFinite(raw) && raw >= 0) {
      return Math.floor(raw) + 1;
    }
  }

  // 仅带 block_id 的深链：从 pNNN 规则回退
  if (anchor.blockId) {
    return pageNumberFromBlockId(anchor.blockId);
  }
  return null;
}

/** page_idx (0-based) 或 block_id → 阅读器页码 (1-based)；无效返回 null */
export function pageNumberFromUrlAnchor(
  anchor: UrlReaderAnchor | null | undefined,
): number | null {
  return resolveAnchorTargetPage(anchor, null);
}

const JUMP_DELAYS_MS = [0, 80, 200, 400, 800];

/**
 * 在 enabled 且 numPages 可用时，按 URL 锚点跳一次（每会话一次）。
 * 支持 page_idx=0 与仅 block_id 深链（必要时查询 regions 映射）。
 */
export function useUrlAnchorJump(options: {
  /** boot 完成、可滚动 */
  enabled: boolean;
  numPages: number;
  jobId?: string;
  goToPage: (page: number) => void;
}) {
  const { enabled, numPages, jobId = "", goToPage } = options;
  const appliedKeyRef = useRef("");
  const goToPageRef = useRef(goToPage);
  goToPageRef.current = goToPage;

  useEffect(() => {
    if (!enabled || !Number.isFinite(numPages) || numPages < 1) {
      return;
    }

    const anchor = resolveReaderAnchor() as UrlReaderAnchor | null;
    if (!anchor) {
      return;
    }

    let cancelled = false;
    const timers: ReturnType<typeof setTimeout>[] = [];

    const applyPage = (page: number | null, keySuffix: string) => {
      if (cancelled) return;
      const key = page == null ? `none:${keySuffix}` : `p:${page}:${keySuffix}`;
      if (appliedKeyRef.current === key) {
        return;
      }
      appliedKeyRef.current = key;
      if (page == null) {
        return;
      }
      for (const delay of JUMP_DELAYS_MS) {
        timers.push(
          setTimeout(() => {
            if (!cancelled) {
              goToPageRef.current(page);
            }
          }, delay),
        );
      }
    };

    const directPage = pageNumberFromUrlAnchor(anchor);
    if (directPage != null) {
      applyPage(directPage, anchor.blockId || "");
    } else if (anchor.blockId && jobId) {
      void fetchReaderRegions(jobId, API_PREFIX)
        .then((payload: any) => {
          const items = Array.isArray(payload?.items) ? payload.items : [];
          const resolved = resolveAnchorTargetPage(anchor, items);
          applyPage(resolved, anchor.blockId);
        })
        .catch(() => {
          applyPage(null, anchor.blockId);
        });
    } else {
      applyPage(null, anchor.blockId || "");
    }

    return () => {
      cancelled = true;
      for (const t of timers) clearTimeout(t);
    };
  }, [enabled, numPages, jobId]);
}
