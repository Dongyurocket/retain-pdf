import { useEffect, useMemo, useState } from "react";
import {
  API_PREFIX, fetchJobStageActions, retryJobStage, TranslationDebugTab,
  createTranslationState, createStatusDetailTranslationDataPort, createStatusDetailTranslationTabCoordinator,
  fetchTranslationDiagnostics, fetchTranslationItems, fetchTranslationItem, replayTranslationItem,
} from "../external.js";

export function DetailStageRetry({ jobId, apiPrefix = API_PREFIX }: { jobId: string; apiPrefix?: string }) {
  const [actions, setActions] = useState<any[]>([]);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  useEffect(() => {
    let cancelled = false;
    setActions([]); setMessage("");
    fetchJobStageActions(jobId, apiPrefix).then((result: any) => {
      if (!cancelled) setActions(result?.stages || []);
    }).catch((err) => { if (!cancelled) setMessage(err.message); });
    return () => { cancelled = true; };
  }, [jobId, apiPrefix]);
  async function retry(stage: string) {
    setBusy(true); setMessage("");
    try {
      const result = await retryJobStage(jobId, apiPrefix, stage,
        stage === "render" ? { create_new_job: false } : {});
      const nextId = result.job_id || jobId;
      setMessage(`已提交阶段重试：${nextId}`);
      const target = new URL(window.location.href);
      target.searchParams.set("job_id", nextId);
      window.location.assign(target.href);
    } catch (err) { setMessage(err.message || "阶段重试失败"); }
    finally { setBusy(false); }
  }
  return <section className="detail-card">
    <h3 className="mb-3 font-medium text-foreground">阶段重试</h3>
    <p className="mb-2 text-sm text-muted-foreground">复用已完成阶段的产物；重试渲染按原参数原地重跑。</p>
    <div className="flex flex-wrap gap-2">{actions.map((action) =>
      <button key={action.stage} type="button" data-detail-retry-stage={action.stage}
        title={action.disabled_reason || ""}
        className="rounded-md border border-border px-3 py-2 text-sm text-foreground disabled:opacity-50"
        disabled={busy || !action.can_retry} onClick={() => void retry(action.stage)}>
        {action.label || action.stage}
      </button>)}</div>
    {message ? <p role="status" className="mt-2 text-sm text-muted-foreground">{message}</p> : null}
  </section>;
}

export function DetailTranslationDebug({ jobId, apiPrefix = API_PREFIX }: { jobId: string; apiPrefix?: string }) {
  const [translation, setTranslation] = useState<any>({ ...createTranslationState(), emptyMessage: "按需加载翻译调试数据" });
  const coordinator = useMemo(() => {
    const state = createTranslationState();
    const dataPort = createStatusDetailTranslationDataPort({
      translationState: state, currentJobId: () => jobId, apiPrefix,
      fetchTranslationDiagnostics, fetchTranslationItems, fetchTranslationItem, replayTranslationItem,
    });
    const sync = (extra = {}) => setTranslation((previous) => ({ ...previous, ...state, ...extra }));
    const tab = createStatusDetailTranslationTabCoordinator({ dataPort,
      renderEmpty: (emptyMessage) => sync({ emptyMessage, itemsLoading: false, itemDetailLoading: false }),
      renderSummary: () => sync({ emptyMessage: "" }),
      renderItems: (options: any = {}) => sync({ itemsLoading: Boolean(options.loading), itemsErrorText: options.emptyText || "" }),
      renderItemDetail: (options: any = {}) => sync({ itemDetailLoading: Boolean(options.loading), itemErrorText: "" }),
      renderReplay: () => sync({ replayLoading: false, replayErrorText: "" }),
      setReplayLoading: () => sync({ replayLoading: true }),
    });
    const guard = (operation, field) => async (...args) => {
      try { await operation(...args); }
      catch (err) { sync({ [field]: err.message, itemDetailLoading: false, replayLoading: false }); }
    };
    return {
      load: tab.ensureLoaded,
      controller: {
        applyTranslationFilter: tab.applyFilter, changeTranslationPage: tab.changePage,
        selectTranslationItem: guard((id) => tab.loadItem(jobId, id), "itemErrorText"),
        replayCurrentItem: guard(tab.replaySelected, "replayErrorText"),
      },
    };
  }, [jobId, apiPrefix]);
  return <details className="detail-card detail-card-wide"
    onToggle={(event) => { if (event.currentTarget.open) void coordinator.load(); }}>
    <summary className="cursor-pointer font-medium text-foreground">翻译调试与单条重放</summary>
    <TranslationDebugTab translation={translation} controller={coordinator.controller} />
  </details>;
}
