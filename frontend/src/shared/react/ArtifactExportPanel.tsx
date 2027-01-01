import { downloadJobArtifact } from "../../js/features/artifact-downloads/job-export.js";
import { useEffect, useState } from "react";
import { API_PREFIX } from "../../js/config/api-constants.js";
import { JOB_EXPORTS, fetchJobArtifactsManifest } from "../../js/api/jobs-artifacts.js";

export function ArtifactExportPanel({ jobId = "", manifest, apiPrefix = API_PREFIX, updatedAt = "" }: {
  jobId?: string; manifest?: any; apiPrefix?: string; updatedAt?: string;
}) {
  const [loaded, setLoaded] = useState<any>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [notice, setNotice] = useState("");
  useEffect(() => {
    let cancelled = false;
    setLoaded(null); setError("");
    if (jobId && !manifest) fetchJobArtifactsManifest(jobId, apiPrefix)
      .then((value) => { if (!cancelled) setLoaded(value); })
      .catch((err) => { if (!cancelled) setError(err.message); });
    return () => { cancelled = true; };
  }, [jobId, manifest, apiPrefix, updatedAt]);
  const items = (manifest || loaded)?.items || [];
  const ready = new Set(items.filter((item) => item.ready).map((item) => item.artifact_key));
  async function download(kind: string) {
    setBusy(kind); setError(""); setNotice("");
    try { setNotice(await downloadJobArtifact(jobId, kind, apiPrefix) || ""); }
    catch (err) { setError(err.message || "下载失败"); }
    finally { setBusy(""); }
  }
  return <section className="rounded-lg border border-border bg-popover p-4" aria-label="导出与产物">
    <h3 className="mb-3 font-medium text-foreground">导出与产物</h3>
    <div className="flex flex-wrap gap-2">
      {JOB_EXPORTS.map((item) => <button key={item.kind} type="button"
        className="rounded-md border border-border px-3 py-2 text-sm text-foreground disabled:opacity-50"
        data-export-kind={item.kind}
        disabled={!jobId || Boolean(busy) || !item.keys.some((key) => ready.has(key))}
        onClick={() => void download(item.kind)}>
        {busy === item.kind ? "下载中…" : item.label}
      </button>)}
    </div>
    {error ? <p role="alert" className="mt-2 text-sm text-destructive">{error}</p> : null}
    {notice ? <p role="status" className="mt-2 text-sm text-muted-foreground">{notice}</p> : null}
    <details className="mt-3 text-sm text-muted-foreground">
      <summary>产物清单（{items.length} 项）</summary>
      {items.length ? <ul className="mt-2 space-y-1">{items.map((item) =>
        <li key={item.artifact_key} className="break-all">{item.artifact_key} · {item.ready ? "已就绪" : "未就绪"}
          {item.size_bytes != null ? ` · ${item.size_bytes} B` : ""}</li>)}</ul>
        : <p>{jobId ? "暂无已登记产物，产物就绪后可导出。" : "完成翻译后可导出产物。"}</p>}
    </details>
  </section>;
}
