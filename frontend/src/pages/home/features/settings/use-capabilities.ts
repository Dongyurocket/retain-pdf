import { useCallback, useEffect, useState } from "react";
import { fetchCapabilities, type Capabilities } from "../../composition/external.js";

export type CapabilityProbeStatus = "loading" | "available" | "unavailable" | "error";

export function deriveRprCapabilityStatus(input: {
  loading: boolean;
  error: string;
  capabilities: Capabilities | null;
}): CapabilityProbeStatus {
  if (input.error) {
    return "error";
  }
  if (input.loading || input.capabilities === null) {
    return "loading";
  }
  return input.capabilities.render_engines?.rpr_fit?.available === true
    ? "available"
    : "unavailable";
}

export function useCapabilities(active = true) {
  const [capabilities, setCapabilities] = useState<Capabilities | null>(null);
  const [loading, setLoading] = useState<boolean>(() => Boolean(active));
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    if (!active) return;
    let disposed = false;
    setLoading(true);
    setError("");
    if (!revision) {
      setCapabilities(null);
    }
    fetchCapabilities().then((value) => {
      if (!disposed) {
        setCapabilities(value);
        setError("");
        setLoading(false);
      }
    }).catch((err) => {
      if (!disposed) {
        setError(err?.message || "能力探测失败，请稍后重试。");
        setLoading(false);
      }
    });
    return () => { disposed = true; };
  }, [active, revision]);
  const refresh = useCallback(() => {
    setRevision((current) => current + 1);
  }, []);
  const rpr = capabilities?.render_engines?.rpr_fit;
  const rprStatus = deriveRprCapabilityStatus({ loading, error, capabilities });
  // scan_ocr_reason is part of the capabilities contract; keep the local
  // intersection until the shared response type carries the optional field.
  const scanOcr = capabilities?.ocr as (Capabilities["ocr"] & { scan_ocr_reason?: string }) | undefined;
  const rprReason = rprStatus === "error"
    ? error
    : rprStatus === "loading"
      ? "正在检测本地排版运行环境…"
      : rprStatus === "available"
        ? (rpr?.reason || `Node ${rpr?.node_version || "≥22.8"}，引擎已就绪。`)
        : (rpr?.reason || "当前环境尚未安装精准排版引擎。");
  return {
    capabilities,
    loading,
    error,
    refresh,
    rprStatus,
    rprAvailable: rprStatus === "available",
    rprCode: rpr?.code,
    nodeOk: rpr?.node_ok,
    nodeVersion: rpr?.node_version,
    nodeErrorCode: rpr?.node_error_code,
    rprAsset: capabilities?.runtime_assets?.assets?.find((asset) => asset.id === "rpr_fit"),
    rprReason,
    scanOcrInstalled: !error && !loading && scanOcr?.scan_ocr_installed === true,
    scanOcrReason: scanOcr?.scan_ocr_reason ?? "",
    scanOcrAsset: capabilities?.runtime_assets?.assets?.find((asset) => asset.id === "scan_ocr"),
  };
}
