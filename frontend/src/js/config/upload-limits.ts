import { normalizeOcrProvider } from "./providers.js";
import type { OcrAutoChunkingCapabilities } from "../api/capabilities.js";

const OFFICIAL_PADDLE_API_URL = "https://paddleocr.aistudio-app.com";
const DEFAULT_CHUNK_PAGES = 20;
const DEFAULT_CHUNK_MAX_BYTES = 50 * 1024 * 1024;

export interface OcrUploadLimitsContext {
  workflow?: string;
  paddleApiUrl?: string;
  isRemoteUrl?: boolean;
  hasPageRanges?: boolean;
  transport?: string;
}

export interface ResolvedOcrUploadLimits {
  max_bytes: number;
  max_pages: number;
  supports_auto_chunking: boolean;
  providerMaxBytes: number;
  providerMaxPages: number;
  bypassesMaxBytes: boolean;
  bypassesMaxPages: boolean;
  capabilitiesReachable: boolean;
  maxBytes: number;
  maxPages: number;
  chunkPages: number;
  chunkMaxBytes: number;
  supportsResume: boolean;
  byteLabel: string;
  pageLabel: string;
}

export function isOfficialOrEmptyPaddleUrl(url?: unknown): boolean {
  const normalized = `${url ?? ""}`.trim().replace(/\/+$/, "");
  return !normalized || normalized.toLowerCase() === OFFICIAL_PADDLE_API_URL;
}

export function resolveOcrUploadLimits(
  provider: string,
  capabilities?: any,
  context?: OcrUploadLimitsContext,
): ResolvedOcrUploadLimits {
  const id = normalizeOcrProvider(provider);
  const fallback = id === "paddle"
    ? { max_bytes: 100 * 1024 * 1024, max_pages: 999, supports_auto_chunking: true }
    : id === "mineru" ? { max_bytes: 200 * 1024 * 1024, max_pages: 600, supports_auto_chunking: false }
    : { max_bytes: 0, max_pages: 0, supports_auto_chunking: false };
  const supplied = capabilities?.ocr?.providers?.[id];
  const limits = { ...fallback };
  if (supplied && typeof supplied === "object") {
    for (const key of ["max_bytes", "max_pages"] as const) {
      if (Number.isFinite(supplied[key]) && supplied[key] >= 0) limits[key] = supplied[key];
    }
    if (typeof supplied.supports_auto_chunking === "boolean") {
      limits.supports_auto_chunking = supplied.supports_auto_chunking;
    }
  }
  const ac: Partial<OcrAutoChunkingCapabilities> | null =
    supplied?.auto_chunking && typeof supplied.auto_chunking === "object"
      ? supplied.auto_chunking
      : null;

  const providerMaxBytes = limits.max_bytes;
  const providerMaxPages = limits.max_pages;
  const normalizedWorkflow = `${context?.workflow || ""}`.trim().toLowerCase();
  const workflowOk = normalizedWorkflow && Array.isArray(ac?.workflows)
    ? ac.workflows.some((item) => `${item || ""}`.trim().toLowerCase() === normalizedWorkflow)
    : true;
  const endpointOk = id === "paddle" ? isOfficialOrEmptyPaddleUrl(context?.paddleApiUrl) : true;
  const localOk = !context?.isRemoteUrl;
  const transportOk = `${context?.transport || ""}`.trim().toLowerCase() !== "official_cli";
  const pageRangesOk = !context?.hasPageRanges || !ac || ac.supports_page_ranges !== false;

  const bypassesMaxBytes = Boolean(
    localOk
    && endpointOk
    && transportOk
    && pageRangesOk
    && (ac ? Boolean(ac.bypasses_max_bytes) && workflowOk : limits.supports_auto_chunking),
  );
  // Only bypass max_pages when the backend explicitly advertises auto_chunking.bypasses_max_pages === true.
  // Talking to an older backend without `auto_chunking` must stay conservative even if supports_auto_chunking is true.
  const bypassesMaxPages = Boolean(
    ac
    && ac.bypasses_max_pages === true
    && localOk
    && (!ac.official_endpoint_only || endpointOk)
    && transportOk
    && pageRangesOk
    && workflowOk,
  );
  const capabilitiesReachable = Boolean(capabilities && typeof capabilities === "object");

  const maxBytes = bypassesMaxBytes ? 0 : limits.max_bytes;
  const maxPages = bypassesMaxPages ? 0 : limits.max_pages;
  const chunkPages = Number.isFinite(ac?.chunk_pages) && Number(ac?.chunk_pages) > 0
    ? Number(ac?.chunk_pages)
    : DEFAULT_CHUNK_PAGES;
  const chunkMaxBytes = Number.isFinite(ac?.chunk_max_bytes) && Number(ac?.chunk_max_bytes) > 0
    ? Number(ac?.chunk_max_bytes)
    : DEFAULT_CHUNK_MAX_BYTES;
  const supportsResume = Boolean(bypassesMaxPages && ac?.supports_resume);

  return {
    ...limits,
    providerMaxBytes,
    providerMaxPages,
    bypassesMaxBytes,
    bypassesMaxPages,
    capabilitiesReachable,
    maxBytes,
    maxPages,
    chunkPages,
    chunkMaxBytes,
    supportsResume,
    byteLabel: bypassesMaxBytes
      ? "大文件自动分片"
      : maxBytes
        ? `最大 ${Math.round(maxBytes / 1024 / 1024)}MB`
        : "大小由服务端校验",
    pageLabel: bypassesMaxPages
      ? "超长文档自动分片"
      : maxPages
        ? `最多 ${maxPages} 页`
        : "页数由服务端校验",
  };
}
