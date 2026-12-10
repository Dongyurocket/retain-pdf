import { useCallback, useEffect, useRef, useState } from "react";
import { downloadRuntimeAssets, fetchRuntimeAssets, type RuntimeAssets } from "../../composition/external.js";

export function useRuntimeAssets(active = true) {
  const [assets, setAssets] = useState<RuntimeAssets | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [pollUntil, setPollUntil] = useState(0);
  const [revision, setRevision] = useState(0);
  const targetIds = useRef<string[] | undefined>(undefined);

  const refresh = useCallback(() => setRevision((value) => value + 1), []);
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let disposed = false;
    async function poll() {
      try {
        const result = await fetchRuntimeAssets(controller.signal);
        if (disposed) return;
        setAssets(result);
        setError("");
        const targets = targetIds.current
          ? result.assets.filter((asset) => targetIds.current?.includes(asset.id))
          : [];
        const targetsReady = targets.length > 0 && targets.every((asset) => ["ready", "bundled"].includes(asset.state));
        if (targetsReady) setPollUntil(0);
        if (result.assets.some((asset) => asset.state === "downloading") || (Date.now() < pollUntil && !targetsReady)) {
          timer = setTimeout(poll, 1200);
        }
      } catch (cause) {
        if (!disposed) setError(cause instanceof Error ? cause.message : "运行资产查询失败");
      }
    }
    void poll();
    return () => { disposed = true; controller.abort(); if (timer) clearTimeout(timer); };
  }, [active, pollUntil, revision]);

  const install = useCallback(async (assetIds?: string[]) => {
    setBusy(true);
    setError("");
    targetIds.current = assetIds ?? assets?.assets
      .filter((asset) => asset.downloadable === true && ["missing", "failed"].includes(asset.state))
      .map((asset) => asset.id);
    try {
      setAssets(await downloadRuntimeAssets(assetIds?.length ? { assetIds } : undefined));
      setPollUntil(Date.now() + 30000);
      refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "运行资产下载失败");
    } finally {
      setBusy(false);
    }
  }, [assets, refresh]);

  return {
    data: assets,
    error,
    busy,
    install,
    refresh,
    hasDownloading: Boolean(assets?.assets.some((asset) => asset.state === "downloading")),
  };
}
