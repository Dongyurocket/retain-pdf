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
import { useEffect, useRef, useState } from "react";
import { OCR_PROVIDER_DEFINITIONS, fetchOcrProviders,
  PADDLE_ADVANCED_OPTIONS, PADDLE_VL18_OPTIONS, PADDLE_THRESHOLD_OPTIONS, MINERU_ADVANCED_OPTIONS } from "../../composition/external.js";
import { SettingAlert, SettingDisclosure } from "../settings/OptionFields.jsx";
import { useCapabilities } from "../settings/use-capabilities.js";
import { useRuntimeAssets } from "../settings/use-runtime-assets.js";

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

export function OcrProviderPanels() {
  const { credentials, view, handlers, tokenInputRef, optionInputRef, elementsRef } = useCredentialsController();
  const activeProvider = credentials.ocrProvider;
  const [discovered, setDiscovered] = useState<any[]>([]);
  const [draft, setDraft] = useState<Record<string, any>>({});
  const capability = useCapabilities();
  // The optional asset only matters while scan_ocr is not ready; a Python ABI
  // mismatch cannot be repaired by downloading the bundle for another ABI.
  const scanInstallEligible = capability.capabilities !== null && !capability.scanOcrInstalled
    && capability.scanOcrReason !== "python_abi_mismatch";
  const runtime = useRuntimeAssets(scanInstallEligible);
  const scanReady = capability.capabilities ? capability.scanOcrInstalled : null;
  const scanOcrReason = capability.scanOcrReason;
  const scanOcrAsset = runtime.data?.assets.find((asset) => asset.id === "scan_ocr") ?? capability.scanOcrAsset;
  const [installStatus, setInstallStatus] = useState("");
  const installationRequested = useRef(false);
  useEffect(() => {
    if (installationRequested.current && ["ready", "bundled"].includes(scanOcrAsset?.state ?? "")) {
      installationRequested.current = false;
      setInstallStatus("扫描件公式编号识别已就绪，可开启使用");
      capability.refresh();
    }
  }, [scanOcrAsset?.state, capability.refresh]);
  useEffect(() => {
    let cancelled = false;
    fetchOcrProviders().then((items) => { if (!cancelled) setDiscovered(items); }).catch(() => {});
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

  const disableCrossPageOptions = (providerId) => {
    const nodes = elementsRef.optionInputs[providerId] || {};
    const patch = {};
    for (const key of CROSS_PAGE_KEYS) {
      const node = nodes[key] as HTMLInputElement | undefined;
      if (node) {
        node.checked = false;
        node.dataset.optionPresent = "true";
      }
      patch[key] = false;
    }
    setDraft((previous) => ({ ...previous, [providerId]: { ...previous[providerId], ...patch } }));
    handlers?.resetOcrValidation?.(providerId);
  };

  const scanDownloading = scanOcrAsset?.state === "downloading";
  const otherDownloading = Boolean(runtime.data?.assets.some((asset) => asset.id !== "scan_ocr" && asset.state === "downloading"));
  const canInstallScanOcr = !scanReady && scanOcrReason !== "python_abi_mismatch"
    && scanOcrAsset?.downloadable === true && ["missing", "failed"].includes(scanOcrAsset.state);
  const scanProgress = scanOcrAsset && scanOcrAsset.bytes_total > 0
    ? Math.min(100, Math.round(scanOcrAsset.bytes_done / scanOcrAsset.bytes_total * 100)) : null;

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
            && CROSS_PAGE_KEYS.includes(option.key),
        }, current[option.key], optionInputRef, changed, true));
        const recognitionOptions = [
          ...(vl18 ? PADDLE_VL18_OPTIONS : []),
          ...PADDLE_ADVANCED_OPTIONS.filter((option) => option.key === "use_seal_recognition"),
        ];
        const crossPageOptions = PADDLE_ADVANCED_OPTIONS.filter((option) => CROSS_PAGE_KEYS.includes(option.key));
        const crossPageWarning = vl18 && CROSS_PAGE_KEYS.some((key) => current[key] === true);
        const badgeClasses = [
          "token-inline-status",
          content ? "" : "hidden",
          validation.tone === "valid" ? "is-valid" : "",
          validation.tone === "error" ? "is-error" : "",
          content && !validation.tone ? "is-pending" : "",
        ].filter(Boolean).join(" ");
        const validationBadge = <span id={credentialValidationId(provider.id)} className={badgeClasses} title={content || provider.validationIdleMessage}>
          <span className="token-inline-icon" aria-hidden="true">{validationIcon(validation.tone, content)}</span>
          {content ? <span className="token-inline-text">{content}</span> : null}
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
                  <span>Access Token</span>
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
              <div className="credential-card-actions credential-validation-row">
                {validationAction}
                {validationBadge}
              </div>
              {provider.id === "paddle" ? <>
                {structure ? <p className="credential-dialog-note">PP-StructureV3 使用固定识别参数；版面与后处理参数适用于 PaddleOCR-VL 模型。</p> : <SettingDisclosure
                  title="高级参数"
                  badge={vl18 ? "DocLayoutV4" : "识别与后处理"}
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
                      {vl18 ? <span className="setting-option-group-note">VL-1.8 建议关闭</span> : null}
                    </p>
                    {advanced(crossPageOptions)}
                    {crossPageWarning ? <SettingAlert tone="warning" action={
                      <button type="button" className="setting-alert-action" onClick={() => disableCrossPageOptions(provider.id)}>
                        一键关闭跨页项
                      </button>
                    }>
                      警告：PaddleOCR-VL-1.8 在 ≥2 页时开启跨页后处理，可能触发约 100× 耗时的 CPU 后处理模型，并有跨页合表风险。
                    </SettingAlert> : null}
                  </div>
                  <p className="credential-dialog-note scan-ocr-status">扫描件公式编号增强：<span className={`runtime-asset-state ${scanReady ? "is-ready" : scanReady === false ? "is-missing" : ""}`}>{scanReady === null ? "状态未确认" : scanReady ? "已就绪" : "未启用（可选，不影响常规翻译）"}</span></p>
                  <div className="scan-ocr-install">
                    {!scanReady && scanOcrReason === "python_abi_mismatch" ? <p className="credential-dialog-note scan-ocr-install-note" role="status">当前 Python 运行环境版本与扫描公式识别离线包不匹配，暂不可用</p> : null}
                    {canInstallScanOcr ? <div className="rpr-install-row scan-ocr-install-row">
                      <span className="credential-dialog-note">{scanOcrAsset?.state === "failed" ? "上次安装失败，可重试。" : "扫描件公式编号识别组件尚未安装，可按需下载。"}</span>
                      <button type="button" className="app-button secondary" data-scan-ocr-install
                        disabled={runtime.busy || otherDownloading}
                        onClick={() => {
                          installationRequested.current = true;
                          setInstallStatus("");
                          void runtime.install(["scan_ocr"]);
                        }}>
                        {scanOcrAsset?.state === "failed" ? "重试安装" : "快速安装"}
                      </button>
                    </div> : null}
                    {scanDownloading ? <div className="rpr-install-progress scan-ocr-install-progress" role="status">
                      <span>正在安装扫描件公式编号识别{scanProgress === null ? ` · ${scanOcrAsset?.bytes_done ?? 0} 字节` : ` · ${scanProgress}%`}</span>
                      <progress aria-label="扫描件公式编号识别安装进度" value={scanOcrAsset?.bytes_total ? scanOcrAsset.bytes_done : undefined} max={scanOcrAsset?.bytes_total || undefined} />
                    </div> : null}
                    {otherDownloading ? <p className="credential-dialog-note">其他运行时资产正在下载，完成后可安装扫描公式识别组件。</p> : null}
                    {!scanReady && scanOcrAsset && scanOcrAsset.downloadable === false && scanOcrReason !== "python_abi_mismatch"
                      ? <p className="credential-dialog-note">当前服务未启用该可选资产的在线下载，请联系管理员安装。</p> : null}
                    {runtime.error ? <SettingAlert tone="error">{runtime.error}</SettingAlert> : null}
                    {installStatus ? <SettingAlert tone="success">{installStatus}</SettingAlert> : null}
                  </div>
                </SettingDisclosure>}
              </> : <SettingDisclosure title="MinerU 高级参数" badge="可选">
                {advanced(MINERU_ADVANCED_OPTIONS)}
              </SettingDisclosure>}
            </>}
          </section>
        );
      })}
    </div>
  );
}
