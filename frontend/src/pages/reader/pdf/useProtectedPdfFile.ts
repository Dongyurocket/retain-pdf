// 把需鉴权 / mock:// 的 PDF URL 拉成 react-pdf 可用的 { data: Uint8Array }。
// 会话层会先整文件下载完成再展示；本 hook 也可独立使用。
//
// 安全红线（P1-F0）：
// pdf.js 会把收到的 Uint8Array.buffer 通过 postMessage transfer 给 Web Worker，
// 导致原 ArrayBuffer 被 detach（byteLength 归零）。
// 1) fileCache 仅持有独立主副本，每次返回前必须 slice() 拷贝新 buffer 移交 Worker；
// 2) 严禁对已 detach 的 0 字节 buffer 做 new Uint8Array(...)；
// 3) 支持 bypassCache 供单栏重试强制重新拉取。

import { useEffect, useState } from "react";
import { fetchProtected } from "../external.js";

export type ProtectedPdfFile = { data: Uint8Array };

export type ProtectedPdfState = {
  file: ProtectedPdfFile | null;
  loading: boolean;
  error: string;
};

export type LoadProtectedPdfOptions = {
  bypassCache?: boolean;
};

const fileCache = new Map<string, ProtectedPdfFile>();

function isLivePdfBytes(data: Uint8Array | null | undefined): data is Uint8Array {
  if (!(data instanceof Uint8Array)) {
    return false;
  }
  try {
    return data.byteLength > 0 && data.buffer.byteLength > 0;
  } catch {
    return false;
  }
}

function cloneLivePdfFile(file: ProtectedPdfFile | null | undefined): ProtectedPdfFile | null {
  if (!file || !isLivePdfBytes(file.data)) {
    return null;
  }
  return { data: file.data.slice() };
}

export function getCachedProtectedPdf(url: string): ProtectedPdfFile | null {
  const key = `${url || ""}`.trim();
  if (!key) {
    return null;
  }
  const cached = fileCache.get(key);
  const cloned = cloneLivePdfFile(cached);
  if (!cloned) {
    if (cached) {
      fileCache.delete(key);
    }
    return null;
  }
  return cloned;
}

export function setCachedProtectedPdf(url: string, file: ProtectedPdfFile) {
  const key = `${url || ""}`.trim();
  if (!key) {
    return;
  }
  const cloned = cloneLivePdfFile(file);
  if (!cloned) {
    fileCache.delete(key);
    return;
  }
  fileCache.set(key, cloned);
}

export function invalidateProtectedPdfCache(url?: string) {
  if (url === undefined) {
    fileCache.clear();
    return;
  }
  const key = `${url || ""}`.trim();
  if (key) {
    fileCache.delete(key);
  }
}

export async function loadProtectedPdfFile(
  url: string,
  fetchResource: typeof fetchProtected = fetchProtected,
  options: LoadProtectedPdfOptions = {},
): Promise<ProtectedPdfFile | null> {
  const normalized = `${url || ""}`.trim();
  if (!normalized) {
    return null;
  }
  if (options.bypassCache) {
    fileCache.delete(normalized);
  } else {
    const cached = getCachedProtectedPdf(normalized);
    if (cached) {
      return cached;
    }
  }
  const response = await fetchResource(normalized);
  if (!response.ok) {
    const err = new Error(`读取 PDF 失败 (${response.status})`) as Error & { status?: number };
    err.status = response.status;
    throw err;
  }
  const buffer = await response.arrayBuffer();
  const master = new Uint8Array(buffer);
  if (!isLivePdfBytes(master)) {
    throw new Error("读取 PDF 失败 (文件内容为空)");
  }
  fileCache.set(normalized, { data: master });
  return { data: master.slice() };
}

/** 并行下载多份 PDF，全部完成才 resolve；onItem 用于进度文案 */
export async function loadProtectedPdfFiles(
  urls: string[],
  {
    fetchResource = fetchProtected,
    onItem,
    bypassCache = false,
  }: {
    fetchResource?: typeof fetchProtected;
    onItem?: (info: { index: number; total: number; url: string }) => void;
    bypassCache?: boolean;
  } = {},
): Promise<(ProtectedPdfFile | null)[]> {
  const list = urls.map((u) => `${u || ""}`.trim());
  const total = list.filter(Boolean).length || 1;
  let done = 0;
  return Promise.all(
    list.map(async (url, index) => {
      if (!url) {
        return null;
      }
      onItem?.({ index, total, url });
      const file = await loadProtectedPdfFile(url, fetchResource, { bypassCache });
      done += 1;
      onItem?.({ index: done - 1, total, url });
      return file;
    }),
  );
}

export function useProtectedPdfFile(
  url = "",
  /** 会话已预下载时直接注入，跳过二次请求 */
  preloaded: ProtectedPdfFile | null = null,
): ProtectedPdfState {
  const [file, setFile] = useState<ProtectedPdfFile | null>(
    () => preloaded || getCachedProtectedPdf(url),
  );
  const [loading, setLoading] = useState(
    () => Boolean(`${url || ""}`.trim()) && !preloaded && !getCachedProtectedPdf(url),
  );
  const [error, setError] = useState("");

  useEffect(() => {
    if (preloaded) {
      setFile(preloaded);
      setLoading(false);
      setError("");
      return;
    }
    const normalized = `${url || ""}`.trim();
    if (!normalized) {
      setFile(null);
      setLoading(false);
      setError("");
      return;
    }
    const cached = getCachedProtectedPdf(normalized);
    if (cached) {
      setFile(cached);
      setLoading(false);
      setError("");
      return;
    }

    let cancelled = false;
    setLoading(true);
    setError("");
    setFile(null);

    loadProtectedPdfFile(normalized)
      .then((next) => {
        if (!cancelled) {
          setFile(next);
          setLoading(false);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setFile(null);
          setLoading(false);
          setError(err?.message || String(err));
        }
      });

    return () => {
      cancelled = true;
    };
  }, [url, preloaded]);

  return { file, loading, error };
}
