import { useEffect, useState } from "react";
import { fetchCapabilities, type Capabilities } from "../../composition/external.js";

export function useCapabilities(active = true) {
  const [capabilities, setCapabilities] = useState<Capabilities | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!active) return;
    let disposed = false;
    setError("");
    setCapabilities(null);
    fetchCapabilities().then((value) => {
      if (!disposed) setCapabilities(value);
    }).catch((err) => {
      if (!disposed) setError(err.message || "能力探测失败，请稍后重试。");
    });
    return () => { disposed = true; };
  }, [active]);
  const rpr = capabilities?.render_engines?.rpr_fit;
  return {
    capabilities,
    rprAvailable: !error && rpr?.available === true,
    rprReason: error || rpr?.reason || (rpr?.available ? `Node ${rpr.node_version || "≥22.8"}，引擎已就绪。` : "正在检测本地 Node ≥22.8 与 rendering-engine…"),
  };
}
