// OCR provider 卡片(对照旧 components/dialogs/browser-credentials-dialog.js
// 的 ocrProviderPanels 拼接 + features/credentials/validation-view.js 的
// 校验徽标语义,死文件不 import,这里用 JSX 结构化重写)。
//
// 面板按 OCR_PROVIDER_DEFINITIONS 配置数组渲染,不硬编码 provider id——
// 新增 provider 只需扩数组(config/providers.js)。token/选项输入都是非受控
// ref(见 credentials-view-store.js elementsRef),dialog-values.js/
// dialog-sync.js(kept)直接读写 .value/.checked。
//
// 顶部是引擎选择器(browser-ocr-provider-select):切换即写入
// credentialsStatePort(patchCredentials),面板随 store 重渲染;选项字段
// (API 地址/模型/语言/公式表格开关)随保存按钮一起落盘,默认值见
// OCR_PROVIDER_OPTION_DEFAULTS(适配本项目扫描 PDF + 行内公式场景)。

import {
  credentialTokenInputId,
  credentialValidateButtonId,
  credentialValidationId,
  CREDENTIAL_DOM_IDS,
} from "./credentials-dom-ids.js";
import { useCredentialsController } from "./useCredentialsController.js";
import { useEffect, useState } from "react";
import { OCR_PROVIDER_DEFINITIONS, fetchOcrProviders, fetchCapabilities,
  PADDLE_ADVANCED_OPTIONS, PADDLE_VL18_OPTIONS, PADDLE_THRESHOLD_OPTIONS, MINERU_ADVANCED_OPTIONS } from "../../composition/external.js";

function validationIcon(tone = "", content = "") {
  if (!content) {
    return "";
  }
  if (tone === "valid") {
    return "✓";
  }
  if (tone === "error") {
    return "!";
  }
  return "…";
}

function renderOptionField(provider, option, savedValue, optionInputRef, onResetValidation, optional = false) {
  const fieldId = `browser-${provider.id}-option-${option.key}`;
  const change = (event) => {
    if (optional) event.currentTarget.dataset.optionPresent = "true";
    onResetValidation?.(provider.id, option.key, event.currentTarget.type === "checkbox" ? event.currentTarget.checked : event.currentTarget.value);
  };
  const optionalAttrs = optional ? { "data-option-present": savedValue === undefined ? "false" : "true" } : {};
  if (option.type === "checkbox") {
    return (
      <label key={option.reactKey || option.key} className="credential-option-field credential-option-checkbox">
        <span className="credential-input-row">
          <input
            id={fieldId}
            type="checkbox"
            defaultChecked={savedValue === undefined ? Boolean(option.defaultChecked) : Boolean(savedValue)}
            {...optionalAttrs}
            ref={optionInputRef(provider.id, option.key)}
            onChange={change}
          />
          <span>{option.label}</span>
        </span>
        {option.hint ? <span className="muted credential-option-hint">{option.hint}</span> : null}
      </label>
    );
  }
  if (option.type === "select") {
    return (
      <label key={option.key} className="credential-option-field">
        <span className="developer-label">
          <span>{option.label}</span>
        </span>
        <select
          id={fieldId}
          defaultValue={`${savedValue ?? ""}`}
          ref={optionInputRef(provider.id, option.key)}
          onChange={change}
        >
          {(option.choices || []).map((choice) => (
            <option key={choice.value} value={choice.value}>
              {choice.label}
            </option>
          ))}
        </select>
      </label>
    );
  }
  return (
    <label key={option.key} className="credential-option-field">
      <span className="developer-label">
        <span>{option.label}</span>
      </span>
      <input
        id={fieldId}
        type={option.type === "number" ? "number" : "text"}
        min={option.min}
        max={option.max}
        step={option.type === "number" ? (option.integer ? "1" : "any") : undefined}
        {...optionalAttrs}
        autoComplete="off"
        placeholder={option.placeholder || ""}
        defaultValue={`${savedValue ?? ""}`}
        ref={optionInputRef(provider.id, option.key)}
        onInput={change}
      />
      {option.hint ? <span className="muted credential-option-hint">{option.hint}</span> : null}
    </label>
  );
}

export function OcrProviderPanels() {
  const { credentials, view, handlers, tokenInputRef, optionInputRef } = useCredentialsController();
  const activeProvider = credentials.ocrProvider;
  const [discovered, setDiscovered] = useState<any[]>([]);
  const [scanReady, setScanReady] = useState<boolean | null>(null);
  const [draft, setDraft] = useState<Record<string, any>>({});
  useEffect(() => {
    let cancelled = false;
    fetchOcrProviders().then((items) => { if (!cancelled) setDiscovered(items); }).catch(() => {});
    fetchCapabilities().then((caps) => { if (!cancelled) setScanReady(caps.ocr?.scan_ocr_installed ?? false); }).catch(() => {});
    return () => { cancelled = true; };
  }, []);
  // The immutable store deep-copies snapshots even for validation-only updates.
  // Compare saved content so editing a model/option does not erase its own draft.
  const savedOptionsKey = JSON.stringify(credentials.ocrOptions);
  useEffect(() => setDraft({}), [savedOptionsKey]);
  const providers: any[] = [...OCR_PROVIDER_DEFINITIONS];
  for (const item of discovered) {
    const id = `${item.key || ""}`;
    if (/^[a-z][a-z0-9_-]*$/.test(id) && !providers.some((entry) => entry.id === id)) {
      providers.push({ id, label: item.display_name || id, options: [], serverConfigured: true });
    }
  }
  if (!providers.some((entry) => entry.id === activeProvider)) providers.push({ id: activeProvider, label: activeProvider, serverConfigured: true });
  const changed = (id, key, value) => {
    handlers?.resetOcrValidation?.(id);
    setDraft((previous) => ({ ...previous, [id]: { ...previous[id], [key]: value } }));
  };

  return (
    <div className="credential-provider-panels">
      <label className="credential-option-field">
        <span className="developer-label">
          <span>OCR 引擎</span>
        </span>
        <select
          id={CREDENTIAL_DOM_IDS.browser.ocrProviderSelect}
          value={activeProvider}
          onChange={(event) => handlers?.changeProvider?.(event)}
        >
          {providers.map((provider) => (
            <option key={provider.id} value={provider.id}>
              {provider.id === "paddle" ? `${provider.label}（默认）` : provider.label}
            </option>
          ))}
        </select>
      </label>
      {providers.map((provider) => {
        const active = provider.id === activeProvider;
        const validation = view.validations[provider.id] || { message: "", tone: "" };
        const content = `${validation.message || ""}`.trim();
        const savedOptions = credentials.ocrOptions?.[provider.id] || {};
        const current = { ...savedOptions, ...draft[provider.id] };
        const vl18 = (current.paddleModel || "PaddleOCR-VL-1.6") === "PaddleOCR-VL-1.8";
        const structure = current.paddleModel === "PP-StructureV3";
        const advanced = (fields) => fields.map((option) => renderOptionField(provider, {
          ...option,
          reactKey: `${option.key}:${vl18}`,
          defaultChecked: provider.id === "paddle" && !vl18
            && ["restructure_pages", "merge_tables", "relevel_titles"].includes(option.key),
        }, current[option.key], optionInputRef, changed, true));
        const badgeClasses = [
          "token-inline-status",
          content ? "" : "hidden",
          validation.tone === "valid" ? "is-valid" : "",
          validation.tone === "error" ? "is-error" : "",
          content && !validation.tone ? "is-pending" : "",
        ].filter(Boolean).join(" ");

        return (
          <section
            key={provider.id}
            className={`credential-panel credential-provider-panel${active ? " is-active" : ""}`}
            data-ocr-provider-panel={provider.id}
            role="tabpanel"
            hidden={!active}
          >
            {provider.serverConfigured ? <p className="credential-dialog-note">由服务端环境变量配置。此处不接收命令或原始 Provider 参数。</p> : <><label>
              <span className="credential-input-row">
                <span className="credential-secret-field">
                  <input
                    id={credentialTokenInputId(provider.id)}
                    type="password"
                    autoComplete="off"
                    placeholder={provider.tokenPlaceholder}
                    defaultValue=""
                    ref={tokenInputRef(provider.id)}
                    onInput={() => handlers?.resetOcrValidation?.(provider.id)}
                  />
                </span>
                <a className="credential-card-link" href={provider.docsUrl} target="_blank" rel="noopener noreferrer">
                  {provider.docsLabel}
                </a>
              </span>
            </label>
            {(provider.options || []).map((option) =>
              renderOptionField(
                provider,
                option,
                savedOptions[option.key],
                optionInputRef,
                changed,
              ))}
            {provider.id === "paddle" ? <>
            {structure ? <p className="credential-dialog-note">PP-StructureV3 使用固定识别参数；版面与后处理参数适用于 PaddleOCR-VL 模型。</p> : <details className="setting-disclosure">
              <summary>{vl18 ? "PaddleOCR 版面（DocLayoutV4）与后处理参数" : "PaddleOCR 识别与后处理参数"}</summary>
              <p className="credential-dialog-note">use_layout_deform 与 layout_split_formula 仅在 PaddleOCR-VL-1.8（DocLayoutV4）生效。</p>
              {advanced(PADDLE_ADVANCED_OPTIONS)}
              {vl18 && ["restructure_pages", "merge_tables", "relevel_titles"].some((key) => current[key] === true)
                ? <p role="alert" className="setting-alert setting-alert-warning">警告：PaddleOCR-VL-1.8 在 ≥2 页时开启跨页后处理，可能触发约 100× 耗时的 CPU 后处理模型，并有跨页合表风险。</p> : null}
              {vl18 ? <>{advanced(PADDLE_VL18_OPTIONS)}<details className="setting-disclosure"><summary>版面变形阈值</summary>{advanced(PADDLE_THRESHOLD_OPTIONS)}</details></> : null}
            </details>}
              <p className="credential-dialog-note scan-ocr-status">扫描件公式编号识别（ocr_crop）：<span className={`runtime-asset-state ${scanReady ? "is-ready" : scanReady === false ? "is-missing" : ""}`}>{scanReady === null ? "状态未确认" : scanReady ? "已就绪" : "未安装可选组件"}</span></p>
            </> : <details><summary>MinerU 高级参数</summary>{advanced(MINERU_ADVANCED_OPTIONS)}
              <p className="credential-dialog-note">no_cache / cache_tolerance 仅远程 URL 生效，本地文件上传不使用这两个参数。</p>
            </details>}
            <div className="credential-card-actions">
              {provider.supportsValidation ? (
                <button
                  id={credentialValidateButtonId(provider.id)}
                  type="button"
                  className="app-button secondary"
                  onClick={() => handlers?.validateOcr?.()}
                >
                  {provider.validationButtonLabel}
                </button>
              ) : null}
              <span id={credentialValidationId(provider.id)} className={badgeClasses} title={content || provider.validationIdleMessage}>
                {validationIcon(validation.tone, content)}
              </span>
            </div></>}
          </section>
        );
      })}
    </div>
  );
}
