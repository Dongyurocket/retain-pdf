import { normalizeOcrProvider } from "./providers.js";

export function resolveOcrUploadLimits(provider: string, capabilities?: any) {
  const id = normalizeOcrProvider(provider);
  const fallback = id === "paddle"
    ? { max_bytes: 100 * 1024 * 1024, max_pages: 999, supports_auto_chunking: true }
    : id === "mineru" ? { max_bytes: 200 * 1024 * 1024, max_pages: 600, supports_auto_chunking: false }
    : { max_bytes: 0, max_pages: 0, supports_auto_chunking: false };
  const supplied = capabilities?.ocr?.providers?.[id];
  const limits = { ...fallback };
  if (supplied && typeof supplied === "object") {
    for (const key of ["max_bytes", "max_pages"]) {
      if (Number.isFinite(supplied[key]) && supplied[key] >= 0) limits[key] = supplied[key];
    }
    if (typeof supplied.supports_auto_chunking === "boolean") limits.supports_auto_chunking = supplied.supports_auto_chunking;
  }
  const maxBytes = limits.supports_auto_chunking ? 0 : limits.max_bytes;
  return { ...limits, maxBytes, maxPages: limits.max_pages,
    byteLabel: limits.supports_auto_chunking ? "大文件自动分片" : maxBytes ? `最大 ${Math.round(maxBytes / 1024 / 1024)}MB` : "大小由服务端校验",
    pageLabel: limits.max_pages ? `最多 ${limits.max_pages} 页` : "页数由服务端校验" };
}
