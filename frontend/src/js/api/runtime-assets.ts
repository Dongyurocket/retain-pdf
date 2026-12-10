import { API_PREFIX } from "../config/api-constants.js";
import { isMockMode } from "../config/runtime.js";
import { buildApiEndpoint, fetchProtected } from "./http.js";
import { unwrapEnvelope } from "../job/core.js";

export interface RuntimeAsset {
  id: string; title: string; version: string;
  state: "bundled" | "ready" | "missing" | "downloading" | "failed";
  bytes_done: number; bytes_total: number; source: string; error: string;
  optional?: boolean;
  downloadable?: boolean;
}
export interface RuntimeAssets { downloads_enabled: boolean; assets: RuntimeAsset[] }

export interface DownloadRuntimeAssetsOptions { assetIds?: string[]; signal?: AbortSignal }

async function requestRuntimeAssets(download: boolean, options?: DownloadRuntimeAssetsOptions | AbortSignal): Promise<RuntimeAssets> {
  const normalized: DownloadRuntimeAssetsOptions = options && typeof (options as AbortSignal).aborted === "boolean"
    ? { signal: options as AbortSignal }
    : (options as DownloadRuntimeAssetsOptions | undefined) ?? {};
  const assetIds = normalized?.assetIds;
  const body = download && assetIds?.length ? JSON.stringify({ asset_ids: assetIds }) : undefined;
  if (isMockMode()) return { downloads_enabled: true, assets: [
    { id: "source-han-serif", title: "思源宋体", version: "2.003", state: "bundled", bytes_done: 0, bytes_total: 0, source: "随应用内置", error: "" },
    { id: "typst", title: "Typst", version: "0.14.0", state: "ready", bytes_done: 0, bytes_total: 0, source: "本地安装", error: "" },
  ] };
  const response = await fetchProtected(buildApiEndpoint(API_PREFIX,
    download ? "runtime-assets/download" : "runtime-assets"), {
    method: download ? "POST" : "GET",
    ...(body ? { headers: { "Content-Type": "application/json" }, body } : {}),
    signal: normalized?.signal ? AbortSignal.any([normalized.signal, AbortSignal.timeout(10000)]) : AbortSignal.timeout(10000),
  });
  if (!response.ok) throw new Error(`运行资产${download ? "下载" : "查询"}失败 (${response.status})`);
  const value = unwrapEnvelope(await response.json()) as RuntimeAssets;
  if (!Array.isArray(value?.assets) || typeof value.downloads_enabled !== "boolean") {
    throw new Error("运行资产响应格式无效");
  }
  return value;
}

export function fetchRuntimeAssets(signal?: AbortSignal) { return requestRuntimeAssets(false, signal); }
/** Server chooses its allowlisted missing assets; no URL or filesystem input. */
export function downloadRuntimeAssets(options?: DownloadRuntimeAssetsOptions | AbortSignal) { return requestRuntimeAssets(true, options); }
