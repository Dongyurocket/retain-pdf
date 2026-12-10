import { useState } from "react";
import {
  loadBrowserStoredConfig, normalizeAiAskConfig, notifyCredentialsChanged,
  savePersistedBrowserStoredConfig,
} from "../../composition/external.js";
import { ToggleField } from "./OptionFields.jsx";

export function AiAskOptionsPanel() {
  const [value, setValue] = useState(() => normalizeAiAskConfig(loadBrowserStoredConfig().aiAskConfig));
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");
  const change = (patch) => setValue((previous) => ({ ...previous, ...patch }));
  async function save() {
    setBusy(true);
    try {
      await savePersistedBrowserStoredConfig({ ...loadBrowserStoredConfig(), aiAskConfig: normalizeAiAskConfig(value) });
      notifyCredentialsChanged();
      setStatus("AI 问答模型设置已保存。");
    } catch (error) { setStatus(error.message); }
    finally { setBusy(false); }
  }
  return <details className="credential-card setting-disclosure ai-ask-disclosure" data-ai-ask-options>
    <summary><span>阅读 AI 问答独立模型</span><span className="setting-disclosure-badge">默认复用翻译模型</span></summary>
    <p className="credential-dialog-note">此处单独保存 AI 问答配置，不会覆盖上方 API 设置的主保存内容。</p>
    <ToggleField label="AI 问答使用独立模型" value={value.useSeparateModel} onChange={(useSeparateModel) => change({ useSeparateModel })} />
    <p className="credential-dialog-note">关闭时复用翻译模型。启用后使用下列独立凭据；模型名与 Base URL 留空时使用应用默认值。Full URL 优先于 Base URL。</p>
    <fieldset disabled={!value.useSeparateModel}>
      {([["model", "AI 模型名称"], ["baseUrl", "AI Base URL"], ["url", "AI Full URL"], ["apiKey", "AI API Key"]] as const).map(([key, label]) =>
        <label key={key} className="credential-option-field"><span>{label}</span>
          <input aria-label={label} type={key === "apiKey" ? "password" : "text"} autoComplete="off"
            value={value[key]} onChange={(event) => change({ [key]: event.target.value })} />
        </label>)}
    </fieldset>
    <button type="button" className="app-button secondary" onClick={save} disabled={busy}>保存 AI 问答设置</button>
    <p role="status">{status}</p>
  </details>;
}
