import { useRef, useState } from "react";
import { Dialog as DialogPrimitive } from "radix-ui";
import { APP_EVENTS, API_PREFIX, buildRenderPayload, fetchJobPayload, normalizeRenderConfig } from "../../composition/external.js";
import { useHomeServices } from "../../home-services-context.js";
import { RenderOptionFields } from "../settings/RenderOptionsPanel.jsx";
import { SettingAlert } from "../settings/OptionFields.jsx";
import { useCapabilities } from "../settings/use-capabilities.js";
import { ConfirmActionDialog } from "../../../../shared/react/ConfirmActionDialog.jsx";

export const NORMAL_OCR_RETRY_TITLE = "继续或重试 OCR 识别（如存在已完成的分片缓存将自动复用）";
export const NO_CACHE_OCR_RETRY_TITLE = "重新执行 OCR 识别（上次为忽略缓存重跑，本次重试将正常启用分片缓存）";

export function isJobOcrNoCache(job?: Record<string, any> | null): boolean {
  if (!job || typeof job !== "object") return false;
  return (
    job?.request_payload?.ocr?.no_cache === true
    || job?.raw_response?.request_payload?.ocr?.no_cache === true
    || job?.ocr?.no_cache === true
  );
}

export function resolveNormalOcrRetryTitle(job?: Record<string, any> | null): string {
  return isJobOcrNoCache(job) ? NO_CACHE_OCR_RETRY_TITLE : NORMAL_OCR_RETRY_TITLE;
}

export function dispatchStageRetry(stage: string, options: Record<string, unknown> = {}) {
  globalThis.document?.dispatchEvent(new globalThis.CustomEvent(APP_EVENTS.retryStage, {
    bubbles: true, composed: true,
    detail: { stage, ...(stage === "render" ? { createNewJob: false } : {}), ...options },
  }));
}

export function FullRetry({ jobId, embedded = false, disabled = false, title = "" }: {
  jobId: string; embedded?: boolean; disabled?: boolean; title?: string;
}) {
  const services = useHomeServices();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [pendingConfirm, setPendingConfirm] = useState<{
    current: boolean;
    summary: string;
    overrides?: Record<string, unknown>;
  } | null>(null);
  const className = embedded ? "bd-job-status-retry-action" : "status-stage-retry-btn";

  async function prepare(current: boolean) {
    setLoading(true);
    setError("");
    try {
      const job = await fetchJobPayload(jobId, API_PREFIX) as Record<string, any>;
      const source = job.request_payload;
      if (!source?.ocr) throw new Error("无法读取原任务的页码范围");
      const config = current
        ? services.features.workflowFeature.buildTranslateJobConfig(source.ocr.page_ranges || "")
        : source;
      const { ocr, translation, render } = config;
      if (!ocr || !translation || !render) throw new Error("任务参数不完整");
      const summary = [current ? "按当前保存设置重跑" : "按原任务快照重跑",
        "页码：" + (source.ocr.page_ranges || "全部"), "OCR：" + ocr.provider];
      if (ocr.provider === "paddle") {
        summary.push("模型：" + ocr.paddle_model);
        const legacy = !current && source.ocr_defaults_version === 0;
        if (legacy) summary.push("历史快照缺项按旧版默认值推断");
        if (!current && ![0, 1].includes(source.ocr_defaults_version)) summary.push("版本未知，缺项按现行默认值推断");
        if (ocr.paddle_model !== "PP-StructureV3") {
          const fallback = legacy || ocr.paddle_model !== "PaddleOCR-VL-1.8";
          for (const [key, label] of Object.entries({
            restructure_pages: "跨页重组", relevel_titles: "标题层级重建", merge_tables: "跨页合表",
          })) {
            summary.push(label + "：" + ((ocr.options?.[key] ?? fallback) ? "开" : "关"));
          }
        }
      }
      summary.push("并发：" + (translation.workers || "自动"),
        "术语表：" + (translation.glossary_id || (translation.glossary_inline_entry_count ? "内联" : "关闭")),
        "排版：" + (render.engine || "默认"));
      setPendingConfirm({
        current,
        summary: summary.join("\n"),
        ...(current ? { overrides: { ocr, translation, render } } : {}),
      });
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  async function executeConfirmed() {
    if (!pendingConfirm) return;
    const { overrides } = pendingConfirm;
    setLoading(true);
    setError("");
    try {
      const result = await services.features.jobRuntimeFeature.retryStage("ocr", {
        jobId,
        forceFullReprocess: true,
        ...(overrides ? { overrides } : {}),
      }) as { ok?: boolean; error?: string } | undefined;
      if (result && result.ok === false) {
        setError(result.error || "重跑请求失败");
        return;
      }
      setPendingConfirm(null);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  return <>
    <button type="button" className={className} disabled={disabled || loading}
      title={disabled ? (title || undefined) : (title || "忽略已有分片与 OCR/翻译缓存，从头彻底重跑（按当前设置）")}
      data-retry-stage="ocr" data-force-full-reprocess="true" onClick={() => void prepare(true)}>按当前设置重跑</button>
    <button type="button" className={className} disabled={disabled || loading}
      title={disabled ? (title || undefined) : "忽略已有分片与 OCR/翻译缓存，从头彻底重跑（按原任务快照）"}
      onClick={() => void prepare(false)}>按原快照重跑</button>
    {error && <span role="alert">{error}</span>}
    <ConfirmActionDialog
      open={Boolean(pendingConfirm)}
      title={pendingConfirm?.current ? "确认按当前设置彻底重跑？" : "确认按原快照彻底重跑？"}
      description={pendingConfirm?.summary || ""}
      warning="忽略已有分片与 OCR/翻译缓存，从头彻底重跑，并重新消耗 API 额度。如仅需常规重试（存在已完成分片缓存时自动复用），请使用普通「重新 OCR」。"
      confirmLabel="确认重跑"
      danger
      busy={loading}
      onCancel={() => setPendingConfirm(null)}
      onConfirm={executeConfirmed}
    />
  </>;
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
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const [loaded, setLoaded] = useState(false);
  const [confirmRetranslateOpen, setConfirmRetranslateOpen] = useState(false);
  const requestSequence = useRef(0);
  const capability = useCapabilities(open);
  const { rprAvailable, rprReason } = capability;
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

  async function executeRetryWithCurrentTranslation() {
    const config = services.features.workflowFeature?.buildTranslateJobConfig?.() as Record<string, unknown>;
    if (!config?.translation) {
      setConfirmRetranslateOpen(false);
      return;
    }
    const translation = config.translation as Record<string, unknown>;
    const existingOptions = translation.options && typeof translation.options === "object" && !Array.isArray(translation.options)
      ? (translation.options as Record<string, unknown>)
      : {};
    // Retry overrides merge with the original section. Explicitly clear optional
    // endpoint/reasoning values when the latest settings use their defaults, and
    // bypass translation cache so latest settings actually re-translate.
    const retryOptions = {
      jobId,
      overrides: {
        translation: {
          ...translation,
          url: translation.url || "",
          reasoning_effort: translation.reasoning_effort ?? null,
          glossary_inline_entries: [],
          options: { ...existingOptions, bypass_cache: true },
        },
      },
    };
    setSubmitting(true);
    setError("");
    try {
      const retryFn = services.features.jobRuntimeFeature?.retryStage;
      if (typeof retryFn === "function") {
        const result = await retryFn("translation", retryOptions) as { ok?: boolean; error?: string } | undefined;
        if (result && result.ok === false) {
          setError(result.error || "重新翻译提交失败，请检查设置后重试。");
          return;
        }
        setConfirmRetranslateOpen(false);
        return;
      }
      dispatchStageRetry("translation", retryOptions);
      setConfirmRetranslateOpen(false);
    } catch (err) {
      setError(err?.message || "重新翻译提交失败，请检查设置后重试。");
    } finally {
      setSubmitting(false);
    }
  }

  async function submit(event) {
    event.preventDefault();
    if (submitting) return;
    if (value.engine === "rpr_fit" && !rprAvailable) { setError(rprReason); return; }
    const render = buildRenderPayload({ developerConfig: { renderConfig: patch }, constants: {} });
    const retryOptions = { jobId, createNewJob: false, overrides: { render } };
    setSubmitting(true);
    setError("");
    try {
      const retryFn = services.features.jobRuntimeFeature?.retryStage;
      if (typeof retryFn === "function") {
        const result = await retryFn("render", retryOptions) as { ok?: boolean; error?: string } | undefined;
        if (result && result.ok === false) {
          setError(result.error || "原地重渲染失败，请检查参数后重试。");
          return;
        }
        setOpen(false);
        return;
      }
      dispatchStageRetry("render", retryOptions);
      setOpen(false);
    } catch (err) {
      setError(err?.message || "原地重渲染失败，请检查参数后重试。");
    } finally {
      setSubmitting(false);
    }
  }

  return <>
    <button type="button" className="status-stage-retry-btn" disabled={!enabled || submitting}
      onClick={stage === "render" ? openRender : () => setConfirmRetranslateOpen(true)}>
      {stage === "render" ? "调整排版" : "使用最新设置重翻"}
    </button>
    <ConfirmActionDialog
      open={confirmRetranslateOpen}
      title="确认使用最新设置重新翻译？"
      description="将按当前保存的翻译模型、提示词与术语表重新翻译全篇内容。"
      warning="此操作会忽略已有翻译缓存，重新翻译并消耗新的模型 API 额度。"
      confirmLabel="确认重翻"
      danger
      busy={submitting}
      onCancel={() => setConfirmRetranslateOpen(false)}
      onConfirm={executeRetryWithCurrentTranslation}
    />
    <DialogPrimitive.Root open={open} onOpenChange={(next) => {
      if (!next && submitting) return;
      if (!next) ++requestSequence.current;
      setOpen(next);
    }}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="desktop-dialog-overlay" />
        <DialogPrimitive.Content className="desktop-dialog render-retry-dialog" aria-describedby="render-retry-description">
          <div className="desktop-shell">
            <div className="desktop-head">
              <DialogPrimitive.Title asChild><h2>调整排版参数并原地重渲染</h2></DialogPrimitive.Title>
              <DialogPrimitive.Close className="dialog-close-btn" aria-label="关闭" disabled={submitting}>×</DialogPrimitive.Close>
            </div>
            <div className="desktop-body">
              <p id="render-retry-description" className="credential-dialog-note">复用已有译文，保留上一版 PDF 备份。只覆盖本次修改的排版参数。</p>
              {loading ? <p role="status">正在读取原任务参数…</p> : null}
              <form id="render-retry-form" onSubmit={submit} className="capability-options-form">
                {!loading && loaded ? <RenderOptionFields value={value} compact active={open} capability={capability} onChange={(next) => {
                  setError("");
                  setValue((previous) => ({ ...previous, ...next }));
                  setPatch((previous) => ({ ...previous, ...next }));
                }} /> : null}
                {error ? <SettingAlert tone="error">{error}</SettingAlert> : null}

              </form>
            </div>
            <div className="desktop-footer">
                <button type="submit" form="render-retry-form" className="app-button render-retry-submit" disabled={loading || !loaded || submitting}>
                  {submitting ? "提交中…" : "原地重渲染"}
                </button>
            </div>
          </div>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  </>;
}
