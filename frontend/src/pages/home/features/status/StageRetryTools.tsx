import { useRef, useState } from "react";
import { Dialog as DialogPrimitive } from "radix-ui";
import { APP_EVENTS, API_PREFIX, buildRenderPayload, fetchJobPayload, normalizeRenderConfig } from "../../composition/external.js";
import { useHomeServices } from "../../home-services-context.js";
import { RenderOptionFields } from "../settings/RenderOptionsPanel.jsx";
import { SettingAlert } from "../settings/OptionFields.jsx";
import { useCapabilities } from "../settings/use-capabilities.js";

export function dispatchStageRetry(stage: string, options: Record<string, unknown> = {}) {
  globalThis.document?.dispatchEvent(new globalThis.CustomEvent(APP_EVENTS.retryStage, {
    bubbles: true, composed: true,
    detail: { stage, ...(stage === "render" ? { createNewJob: false } : {}), ...options },
  }));
}

/** Additional stage actions, shared by the main status and library detail cards. */
export function StageRetryTools({ stage, jobId = "", enabled = true }: {
  stage: string; jobId?: string; enabled?: boolean;
}) {
  const services = useHomeServices();
  const [open, setOpen] = useState(false);
  const [value, setValue] = useState(() => normalizeRenderConfig({}, true));
  const [patch, setPatch] = useState<Record<string, unknown>>({});
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [loaded, setLoaded] = useState(false);
  const requestSequence = useRef(0);
  const { rprAvailable, rprReason } = useCapabilities(open);
  if (!["render", "translation", "translate"].includes(stage)) return null;

  async function openRender() {
    const sequence = ++requestSequence.current;
    setOpen(true); setLoading(true); setLoaded(false); setError(""); setPatch({});
    try {
      const sourceId = jobId || services.features.jobRuntimeFeature?.currentJobId();
      if (!sourceId) throw new Error("当前没有可重新渲染的任务");
      const job = await fetchJobPayload(sourceId, API_PREFIX) as Record<string, any>;
      if (sequence !== requestSequence.current) return;
      const render = job?.request_payload?.render;
      if (!render) throw new Error("未能读取原任务的排版参数，请稍后重试。");
      setValue(normalizeRenderConfig(render, true));
      setLoaded(true);
    } catch (err) { if (sequence === requestSequence.current) setError(err.message); }
    finally { if (sequence === requestSequence.current) setLoading(false); }
  }

  function retryWithCurrentTranslation() {
    const config = services.features.workflowFeature?.buildTranslateJobConfig?.() as Record<string, unknown>;
    if (config?.translation) {
      const translation = config.translation as Record<string, unknown>;
      // Retry overrides merge with the original section. Explicitly clear optional
      // endpoint/reasoning values when the latest settings use their defaults.
      dispatchStageRetry("translation", { jobId, overrides: { translation: {
        ...translation, url: translation.url || "", reasoning_effort: translation.reasoning_effort ?? null,
        glossary_inline_entries: [],
      } } });
    }
  }

  function submit(event) {
    event.preventDefault();
    if (value.engine === "rpr_fit" && !rprAvailable) { setError(rprReason); return; }
    const render = buildRenderPayload({ developerConfig: { renderConfig: patch }, constants: {} });
    dispatchStageRetry("render", { jobId, createNewJob: false, overrides: { render } });
    setOpen(false);
  }

  return <>
    <button type="button" className="status-stage-retry-btn" disabled={!enabled}
      onClick={stage === "render" ? openRender : retryWithCurrentTranslation}>
      {stage === "render" ? "调整排版" : "使用最新设置重翻"}
    </button>
    <DialogPrimitive.Root open={open} onOpenChange={(next) => {
      if (!next) ++requestSequence.current;
      setOpen(next);
    }}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="desktop-dialog-overlay" />
        <DialogPrimitive.Content className="desktop-dialog render-retry-dialog" aria-describedby="render-retry-description">
          <div className="desktop-shell">
            <div className="desktop-head">
              <DialogPrimitive.Title asChild><h2>调整排版参数并原地重渲染</h2></DialogPrimitive.Title>
              <DialogPrimitive.Close className="dialog-close-btn" aria-label="关闭">×</DialogPrimitive.Close>
            </div>
            <div className="desktop-body">
              <p id="render-retry-description" className="credential-dialog-note">复用已有译文，保留上一版 PDF 备份。只覆盖本次修改的排版参数。</p>
              {loading ? <p role="status">正在读取原任务参数…</p> : null}
              <form onSubmit={submit} className="capability-options-form">
                {!loading && loaded ? <RenderOptionFields value={value} compact active={open} onChange={(next) => {
                  setError("");
                  setValue((previous) => ({ ...previous, ...next }));
                  setPatch((previous) => ({ ...previous, ...next }));
                }} /> : null}
                {error ? <SettingAlert tone="error">{error}</SettingAlert> : null}
                <button type="submit" className="app-button render-retry-submit" disabled={loading || !loaded}>原地重渲染</button>
              </form>
            </div>
          </div>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  </>;
}
