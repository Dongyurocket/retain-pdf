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
      <fieldset className="ai-ask-fields">
        {([["model", "模型名称", "例如 deepseek-chat"], ["apiKey", "API 密钥", "填写独立 API 密钥"],
          ["baseUrl", "基础 API 地址", "留空使用默认地址"], ["url", "完整请求地址（可选）", "填写后优先使用此地址"]] as const).map(([key, label, placeholder]) =>
          <label key={key} className="credential-option-field"><span>{label}</span>
            <input aria-label={label} type={key === "apiKey" ? "password" : "text"} autoComplete="off"
              placeholder={placeholder} value={value[key]} onChange={(event) => change({ [key]: event.target.value })} />
          </label>)}
      </fieldset>
    </> : null}
    <p className="credential-dialog-note">留空项使用默认值；可单独保存，也可随上方「保存」同步生效。</p>
    <div className="capability-actions-bar">
      <button type="button" className="app-button secondary" onClick={save} disabled={busy}>保存 AI 问答设置</button>
    </div>
    {status ? <SettingAlert tone={status.tone}>{status.message}</SettingAlert> : null}
  </details>;
}
