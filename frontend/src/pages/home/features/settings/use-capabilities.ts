import { useCallback, useEffect, useState } from "react";
import { fetchCapabilities, type Capabilities } from "../../composition/external.js";

export function useCapabilities(active = true) {
  const [capabilities, setCapabilities] = useState<Capabilities | null>(null);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    if (!active) return;
    let disposed = false;
    if (!revision) {
      setError("");
      setCapabilities(null);
    }
    fetchCapabilities().then((value) => {
      if (!disposed) { setCapabilities(value); setError(""); }
    }).catch((err) => {
      if (!disposed) setError(err.message || "能力探测失败，请稍后重试。");
    });
    return () => { disposed = true; };
  }, [active, revision]);
  const refresh = useCallback(() => {
    setRevision((current) => current + 1);
  }, []);
  const rpr = capabilities?.render_engines?.rpr_fit;
  // scan_ocr_reason is part of the capabilities contract; keep the local
  // intersection until the shared response type carries the optional field.
  const scanOcr = capabilities?.ocr as (Capabilities["ocr"] & { scan_ocr_reason?: string }) | undefined;
  return {
    capabilities,
    refresh,
    rprAvailable: !error && rpr?.available === true,
    rprCode: rpr?.code,
    nodeOk: rpr?.node_ok,
    nodeVersion: rpr?.node_version,
    nodeErrorCode: rpr?.node_error_code,
    rprAsset: capabilities?.runtime_assets?.assets?.find((asset) => asset.id === "rpr_fit"),
    rprReason: error || rpr?.reason || (rpr?.available ? `Node ${rpr.node_version || "≥22.8"}，引擎已就绪。` : "正在检测本地 Node ≥22.8 与 rendering-engine…"),
    scanOcrInstalled: !error && scanOcr?.scan_ocr_installed === true,
    scanOcrReason: scanOcr?.scan_ocr_reason ?? "",
    scanOcrAsset: capabilities?.runtime_assets?.assets?.find((asset) => asset.id === "scan_ocr"),
  };
}
