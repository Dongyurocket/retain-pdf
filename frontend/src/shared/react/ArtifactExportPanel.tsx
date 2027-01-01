import { downloadJobArtifact } from "../../js/features/artifact-downloads/job-export.js";
import { useCallback, useEffect, useState } from "react";
import { API_PREFIX } from "../../js/config/api-constants.js";
import { JOB_EXPORTS, fetchJobArtifactsManifest } from "../../js/api/jobs-artifacts.js";

export function ArtifactExportPanel({ jobId = "", manifest, apiPrefix = API_PREFIX, updatedAt = "" }: {
  jobId?: string; manifest?: any; apiPrefix?: string; updatedAt?: string;
}) {
  const [loaded, setLoaded] = useState<any>(null);
  const [loadingManifest, setLoadingManifest] = useState(false);
  const [manifestError, setManifestError] = useState("");
  const [downloadError, setDownloadError] = useState("");
  const [busy, setBusy] = useState("");
  const [notice, setNotice] = useState("");
  const [reloadTick, setReloadTick] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setLoaded(null);
    setManifestError("");
    setDownloadError("");
    if (!jobId || manifest) {
      setLoadingManifest(false);
      return () => { cancelled = true; };
    }
    setLoadingManifest(true);
    fetchJobArtifactsManifest(jobId, apiPrefix)
      .then((value) => {
        if (!cancelled) {
          setLoaded(value);
          setManifestError("");
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setManifestError(err?.message || "读取产物清单失败，请稍后重试。");
        }
      })
      .finally(() => {
        if (!cancelled) {
          setLoadingManifest(false);
        }
      });
    return () => { cancelled = true; };
  }, [jobId, manifest, apiPrefix, updatedAt, reloadTick]);

  const retryManifest = useCallback(() => {
    if (!jobId || loadingManifest) return;
    setManifestError("");
    setReloadTick((tick) => tick + 1);
  }, [jobId, loadingManifest]);

  const items = (manifest || loaded)?.items || [];
  const ready = new Set(items.filter((item: any) => item.ready).map((item: any) => item.artifact_key));

  async function download(kind: string) {
    setBusy(kind);
    setDownloadError("");
    setNotice("");
    try {
      setNotice(await downloadJobArtifact(jobId, kind, apiPrefix) || "");
    } catch (err: any) {
      setDownloadError(err?.message || "下载失败");
    } finally {
      setBusy("");
    }
  }

  return (
    <section className="rounded-lg border border-border bg-popover p-4 text-left" aria-label="导出与产物">
      <div className="mb-3 flex items-center justify-between gap-2">
        <h3 className="font-medium text-foreground">导出与产物</h3>
        {loadingManifest ? (
          <span className="text-xs text-muted-foreground">正在读取产物清单…</span>
        ) : null}
      </div>

      {manifestError ? (
        <div
          role="alert"
          className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-sm text-destructive"
        >
          <span className="min-w-0 flex-1 break-words">{manifestError}</span>
          <button
            type="button"
            className="shrink-0 rounded-md border border-destructive/40 bg-paper px-2.5 py-1 text-xs font-medium text-destructive hover:bg-destructive/10 disabled:opacity-50"
            disabled={loadingManifest}
            onClick={retryManifest}
          >
            {loadingManifest ? "重试中…" : "重试"}
          </button>
        </div>
      ) : null}

      <div className="flex flex-wrap gap-2">
        {JOB_EXPORTS.map((item) => (
          <button
            key={item.kind}
            type="button"
            className="rounded-md border border-border px-3 py-2 text-sm text-foreground disabled:opacity-50"
            data-export-kind={item.kind}
            disabled={!jobId || loadingManifest || Boolean(manifestError) || Boolean(busy) || !item.keys.some((key) => ready.has(key))}
            onClick={() => void download(item.kind)}
          >
            {busy === item.kind ? "下载中…" : item.label}
          </button>
        ))}
      </div>

      {downloadError ? <p role="alert" className="mt-2 text-sm text-destructive">{downloadError}</p> : null}
      {notice ? <p role="status" className="mt-2 text-sm text-muted-foreground">{notice}</p> : null}

      <details className="mt-3 text-sm text-muted-foreground">
        <summary>产物清单（{items.length} 项）</summary>
        {manifestError ? (
          <p className="mt-2 text-destructive">读取产物清单失败，请点击上方「重试」。</p>
        ) : items.length ? (
          <ul className="mt-2 space-y-1">
            {items.map((item: any) => (
              <li key={item.artifact_key} className="break-all">
                {item.artifact_key} · {item.ready ? "已就绪" : "未就绪"}
                {item.size_bytes != null ? ` · ${item.size_bytes} B` : ""}
              </li>
            ))}
          </ul>
        ) : (
          <p className="mt-2">{jobId ? "暂无已登记产物，产物就绪后可导出。" : "完成翻译后可导出产物。"}</p>
        )}
      </details>
    </section>
  );
}
