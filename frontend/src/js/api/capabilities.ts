import { API_PREFIX } from "../config/api-constants.js";
import { buildApiEndpoint, fetchProtected } from "./http.js";
import { unwrapEnvelope } from "../job/core.js";
import { isMockMode } from "../config/runtime.js";
import type { RuntimeAsset } from "./runtime-assets.js";

export interface OcrAutoChunkingCapabilities {
  version: number;
  local_upload_only: boolean;
  official_endpoint_only: boolean;
  workflows: string[];
  supports_page_ranges: boolean;
  bypasses_max_bytes: boolean;
  bypasses_max_pages: boolean;
  chunk_pages: number;
  chunk_max_bytes: number;
  supports_resume: boolean;
}

export interface Capabilities {
  render_engines: { rpr_fit: {
    available: boolean; reason?: string;
    code?: string; node_ok?: boolean; node_version?: string | null; node_error_code?: string | null;
  } };
  ocr: { scan_ocr_installed: boolean; providers: Record<string, {
    max_bytes: number;
    max_pages: number;
    supports_auto_chunking: boolean;
    auto_chunking?: OcrAutoChunkingCapabilities;
  }> };
  runtime_assets: { downloads_enabled: boolean; assets: RuntimeAsset[] };
}

export async function ensureRenderEngineAvailable(render: any) {
  if (isMockMode() || !["rpr", "rpr_fit"].includes(render?.engine)) return;
  const capability = (await fetchCapabilities())?.render_engines?.rpr_fit;
  if (!capability) throw new Error("能力探测响应无效，请稍后重试。");
  if (!capability.available) throw new Error(capability.reason || "精准排版引擎尚未就绪，请选择 Typst 或安装本地运行环境。");
}

let pendingProbe: Promise<Capabilities> | undefined;

export function fetchCapabilities(): Promise<Capabilities> {
  // Settings and retry forms share one in-flight probe, but the next opening
  // checks again so installing Node/dependencies takes effect immediately.
  if (!pendingProbe) {
    pendingProbe = (async () => {
      const response = await fetchProtected(buildApiEndpoint(API_PREFIX, "capabilities"), {
        signal: AbortSignal.timeout(8000),
      });
      if (!response.ok) throw new Error(`能力探测失败 (${response.status})`);
      const value = unwrapEnvelope(await response.json()) as Capabilities;
      if (typeof value?.render_engines?.rpr_fit?.available !== "boolean") {
        throw new Error("能力探测响应无效，请稍后重试。");
      }
      return value;
    })().finally(() => { pendingProbe = undefined; });
  }
  return pendingProbe;
}
