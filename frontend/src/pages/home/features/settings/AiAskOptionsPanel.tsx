import { useCallback, useEffect, useRef, useState } from "react";
import {
  loadBrowserStoredConfig, normalizeAiAskConfig, notifyCredentialsChanged,
  savePersistedBrowserStoredConfig,
} from "../../composition/external.js";
import { SettingAlert, ToggleField } from "./OptionFields.jsx";

type AiAskFlushRef = { current: (() => Promise<boolean>) | null };

export function AiAskOptionsPanel({ flushRef }: { flushRef?: AiAskFlushRef } = {}) {
  const [value, setValue] = useState(() => normalizeAiAskConfig(loadBrowserStoredConfig().aiAskConfig));
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<{ message: string; tone: "success" | "error" } | null>(null);
  const valueRef = useRef(value);
  const dirtyRef = useRef(false);
  valueRef.current = value;

  const persist = useCallback(async (candidate, announce: boolean) => {
    setBusy(true);
    try {
      await savePersistedBrowserStoredConfig({
        ...loadBrowserStoredConfig(),
        aiAskConfig: normalizeAiAskConfig(candidate),
      });
      notifyCredentialsChanged();
      dirtyRef.current = false;
      if (announce) setStatus({ message: "AI 问答模型设置已保存。", tone: "success" });
      return true;
    } catch (error) {
      if (announce) setStatus({ message: error?.message || String(error), tone: "error" });
      return false;
    } finally {
      setBusy(false);
    }
  }, []);

  const flushDraft = useCallback(async () => {
    if (!dirtyRef.current) {
      return false;
    }
    const saved = await persist(valueRef.current, false);
    if (saved) {
      setStatus({ message: "AI 问答设置已随主保存同步。", tone: "success" });
    }
    return saved;
  }, [persist]);

  useEffect(() => {
    if (!flushRef) {
      return;
    }
    flushRef.current = flushDraft;
    return () => {
      if (flushRef.current === flushDraft) {
        flushRef.current = null;
      }
    };
  }, [flushRef, flushDraft]);

  const change = (patch) => {
    dirtyRef.current = true;
    setStatus(null);
    setValue((previous) => ({ ...previous, ...patch }));
  };

  async function save() {
    await persist(value, true);
  }

  return <details className="credential-card setting-disclosure ai-ask-disclosure" data-ai-ask-options>
    <summary>
      <span>阅读 AI 问答独立模型</span>
      <span className={value.useSeparateModel ? "setting-disclosure-badge is-enabled" : "setting-disclosure-badge"}>
        {value.useSeparateModel ? "已启用独立模型" : "复用翻译模型"}
      </span>
    </summary>
    <ToggleField
      label="AI 问答使用独立模型"
      description="关闭时复用翻译模型；开启后使用下列独立凭据。"
      value={value.useSeparateModel}
      onChange={(useSeparateModel) => change({ useSeparateModel })}
    />
    {value.useSeparateModel ? <>
      <p className="credential-dialog-note">
        留空项使用应用默认值；点击此处可单独保存，点击上方「保存」也会同步保存本区改动。
      </p>
      <fieldset className="ai-ask-fields">
        {([["model", "AI 模型名称", "例如 deepseek-chat"], ["baseUrl", "AI Base URL", "留空使用默认地址"],
          ["url", "AI Full URL", "可选，优先于 Base URL"], ["apiKey", "AI API Key", "填写独立 API Key"]] as const).map(([key, label, placeholder]) =>
          <label key={key} className="credential-option-field"><span>{label}</span>
            <input aria-label={label} type={key === "apiKey" ? "password" : "text"} autoComplete="off"
              placeholder={placeholder} value={value[key]} onChange={(event) => change({ [key]: event.target.value })} />
          </label>)}
      </fieldset>
    </> : <p className="credential-dialog-note">
      当前复用翻译模型；点击此处可单独保存，点击上方「保存」也会同步保存本区改动。
    </p>}
    <div className="capability-actions-bar">
      <button type="button" className="app-button secondary" onClick={save} disabled={busy}>保存 AI 问答设置</button>
    </div>
    {status ? <SettingAlert tone={status.tone}>{status.message}</SettingAlert> : null}
  </details>;
}
