import { API_PREFIX } from "../config/api-constants.js";
import { isMockMode } from "../config/runtime.js";
import { buildApiEndpoint, fetchProtected } from "./http.js";
import { unwrapEnvelope } from "../job/core.js";

export interface RuntimeAsset {
  id: string; title: string; version: string;
  state: "bundled" | "ready" | "missing" | "downloading" | "failed";
  bytes_done: number; bytes_total: number; source: string; error: string;
}
export interface RuntimeAssets { downloads_enabled: boolean; assets: RuntimeAsset[] }

async function requestRuntimeAssets(download: boolean, signal?: AbortSignal): Promise<RuntimeAssets> {
  if (isMockMode()) return { downloads_enabled: true, assets: [
    { id: "source-han-serif", title: "思源宋体", version: "2.003", state: "bundled", bytes_done: 0, bytes_total: 0, source: "随应用内置", error: "" },
    { id: "typst", title: "Typst", version: "0.14.0", state: "ready", bytes_done: 0, bytes_total: 0, source: "本地安装", error: "" },
  ] };
  const response = await fetchProtected(buildApiEndpoint(API_PREFIX,
    download ? "runtime-assets/download" : "runtime-assets"), {
    method: download ? "POST" : "GET",
    signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(10000)]) : AbortSignal.timeout(10000),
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
export function downloadRuntimeAssets(signal?: AbortSignal) { return requestRuntimeAssets(true, signal); }
