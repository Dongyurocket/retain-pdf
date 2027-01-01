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
import { OCR_PROVIDER_DEFINITIONS, fetchOcrProviders,
  PADDLE_ADVANCED_OPTIONS, PADDLE_VL18_OPTIONS, PADDLE_THRESHOLD_OPTIONS, MINERU_ADVANCED_OPTIONS } from "../../composition/external.js";
import { SettingDisclosure } from "../settings/OptionFields.jsx";
import { OptionalAssetInstallControl } from "../settings/OptionalAssetInstallControl.jsx";
import { useCapabilities } from "../settings/use-capabilities.js";

const CROSS_PAGE_KEYS = ["restructure_pages", "merge_tables", "relevel_titles"];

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
      <label key={option.reactKey || option.key} className="credential-option-field setting-toggle-field setting-toggle-field-compact">
        <span className="setting-toggle-copy">
          <span className="setting-toggle-label">{option.label}</span>
          {option.hint ? <span className="setting-toggle-description">{option.hint}</span> : null}
        </span>
        <span className="setting-pill-switch">
          <input
            id={fieldId}
            type="checkbox"
            defaultChecked={savedValue === undefined ? Boolean(option.defaultChecked) : Boolean(savedValue)}
            {...optionalAttrs}
            ref={optionInputRef(provider.id, option.key)}
            onChange={change}
          />
          <span className="setting-pill-track" aria-hidden="true"><span /></span>
        </span>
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

export function OcrProviderPanels({ active = true }: { active?: boolean } = {}) {
  const { credentials, view, handlers, tokenInputRef, optionInputRef } = useCredentialsController();
  const activeProvider = credentials.ocrProvider;
  const [discovered, setDiscovered] = useState<any[]>([]);
  const [draft, setDraft] = useState<Record<string, any>>({});
  const capability = useCapabilities(active);
  // The optional asset only matters while scan_ocr is not ready; a Python ABI
  // mismatch cannot be repaired by downloading the bundle for another ABI.
  const scanInstallEligible = active && capability.capabilities !== null && !capability.scanOcrInstalled
    && capability.scanOcrReason !== "python_abi_mismatch";
  const scanReady = capability.capabilities ? capability.scanOcrInstalled : null;
  const scanOcrReason = capability.scanOcrReason;
  useEffect(() => {
    if (!active) return undefined;
    let cancelled = false;
    fetchOcrProviders().then((items) => { if (!cancelled) setDiscovered(items); }).catch(() => {});
    return () => { cancelled = true; };
  }, [active]);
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
          defaultChecked: provider.id === "paddle" && (
            (!vl18 && CROSS_PAGE_KEYS.includes(option.key))
            || (vl18 && option.key === "layout_split_formula")
          ),
        }, current[option.key], optionInputRef, changed, true));
        const recognitionOptions = [
          ...(vl18 ? PADDLE_VL18_OPTIONS : []),
          ...PADDLE_ADVANCED_OPTIONS.filter((option) => option.key === "use_seal_recognition"),
        ];
        const crossPageOptions = PADDLE_ADVANCED_OPTIONS.filter((option) => CROSS_PAGE_KEYS.includes(option.key));
        const hasSavedToken = Boolean(
          provider.id === "paddle"
            ? `${credentials.paddleToken || ""}`.trim()
            : provider.id === "mineru"
              ? `${credentials.mineruToken || ""}`.trim()
              : provider.serverConfigured,
        );
        const idleStatusText = hasSavedToken ? "已配置" : "未配置";
        const idleStatusTitle = hasSavedToken
          ? "已保存凭据；点击检测可验证连通性"
          : provider.validationIdleMessage;
        const badgeClasses = [
          "token-inline-status",
          validation.tone === "valid" ? "is-valid" : "",
          validation.tone === "error" ? "is-error" : "",
          !content && hasSavedToken ? "is-configured" : "",
          content && !validation.tone ? "is-pending" : "",
        ].filter(Boolean).join(" ");
        const validationBadge = <span id={credentialValidationId(provider.id)} className={badgeClasses} title={content || idleStatusTitle}>
          <span className="token-inline-icon" aria-hidden="true">{validationIcon(validation.tone, content) || (hasSavedToken ? "✓" : "")}</span>
          <span className="token-inline-text">{content || idleStatusText}</span>
        </span>;
        const validationAction = provider.supportsValidation ? <button
          id={credentialValidateButtonId(provider.id)}
          type="button"
          className="app-button secondary"
          onClick={() => handlers?.validateOcr?.()}
        >
          {provider.validationButtonLabel}
        </button> : null;

        return (
          <section
            key={provider.id}
            className={`credential-panel credential-provider-panel${active ? " is-active" : ""}`}
            data-ocr-provider-panel={provider.id}
            role="tabpanel"
            hidden={!active}
          >
            {provider.serverConfigured ? <p className="credential-dialog-note">由服务端环境变量配置。此处不接收命令或原始 Provider 参数。</p> : <>
              <label className="credential-option-field">
                <span className="developer-label">
                  <span>API 令牌</span>
                </span>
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
                  {provider.runtimeConfigKey ? (
                    <button
                      id={`browser-${provider.id}-token-clear-btn`}
                      type="button"
                      className="app-button secondary"
                      data-clear-credential={provider.runtimeConfigKey}
                      title="显式清空已保存令牌（含无法解密的旧密文）"
                      onClick={() => void handlers?.clearCredential?.(provider.runtimeConfigKey)}
                    >
                      清空
                    </button>
                  ) : null}
                  <a className="credential-card-link" href={provider.docsUrl} target="_blank" rel="noopener noreferrer">
                    {provider.docsLabel}
                  </a>
                </span>
              </label>
              <div className="credential-card-actions credential-validation-row">
                {validationAction}
                {validationBadge}
              </div>
              {(() => {
                const providerOptionNodes = (
                  <>
                    {(provider.options || []).map((option) =>
                      renderOptionField(
                        provider,
                        option,
                        savedOptions[option.key],
                        optionInputRef,
                        changed,
                      ))}
                    {provider.id === "paddle" ? <>
                      {structure ? <p className="credential-dialog-note">PP-StructureV3 使用固定识别参数；版面与后处理参数适用于 PaddleOCR-VL 模型。</p> : <SettingDisclosure
                        title="高级参数"
                        badge={vl18 ? "新版版面增强" : "识别与后处理"}
                      >
                        <div className="setting-option-group">
                          <p className="setting-option-group-title">版面与识别增强</p>
                          {advanced(recognitionOptions)}
                          {vl18 && current.use_layout_deform === true ? <div className="setting-threshold-group">
                            <p className="setting-threshold-note">留空均使用模型默认阈值</p>
                            <div className="setting-threshold-grid">{advanced(PADDLE_THRESHOLD_OPTIONS)}</div>
                          </div> : null}
                        </div>
                        <div className="setting-option-group setting-option-group-divided">
                          <p className="setting-option-group-title">
                            <span>跨页后处理</span>
                          </p>
                          {advanced(crossPageOptions)}
                          <p className="credential-dialog-note">{vl18 ? "VL-1.8 默认关闭跨页处理，可按需开启。" : "跨页处理默认开启，可按需关闭。"}</p>
                        </div>
                        <p className="credential-dialog-note scan-ocr-status"><span>扫描件公式编号增强</span><span className={`runtime-asset-state ${scanReady ? "is-ready" : scanReady === false ? "is-missing" : ""}`}>{scanReady === null ? "状态未确认" : scanReady ? "已就绪" : "未启用（可选）"}</span></p>
                        <OptionalAssetInstallControl
                          assetId="scan_ocr"
                          active={scanInstallEligible}
                          installed={Boolean(scanReady)}
                          blocked={scanOcrReason === "python_abi_mismatch"}
                          blockedNotice={!scanReady && scanOcrReason === "python_abi_mismatch"
                            ? <p className="credential-dialog-note scan-ocr-install-note" role="status">当前 Python 运行环境版本与扫描公式识别离线包不匹配，暂不可用</p>
                            : null}
                          fallbackAsset={capability.scanOcrAsset}
                          onReady={capability.refresh}
                        />
                      </SettingDisclosure>}
                    </> : <SettingDisclosure title="高级参数" badge="可选">
                      {advanced(MINERU_ADVANCED_OPTIONS.filter((option) => option.type === "checkbox"))}
                      <div className="setting-threshold-grid">
                        {advanced(MINERU_ADVANCED_OPTIONS.filter((option) => option.type !== "checkbox"))}
                      </div>
                    </SettingDisclosure>}
                  </>
                );
                return view.setupMode ? (
                  <SettingDisclosure title="高级 OCR 参数（可选）">
                    {providerOptionNodes}
                  </SettingDisclosure>
                ) : providerOptionNodes;
              })()}
            </>}
          </section>
        );
      })}
    </div>
  );
}
