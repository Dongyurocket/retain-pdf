// 翻译模型与接口设置卡片（支持自定义模型名称、API 密钥、Base URL 与完整 URL，
// 对照旧 components/dialogs/browser-credentials-dialog.js 的 DeepSeek 区块并扩展）。

import { SettingDisclosure } from "../settings/OptionFields.jsx";
import { CREDENTIAL_DOM_IDS } from "./credentials-dom-ids.js";
import { useCredentialsController } from "./useCredentialsController.js";
import {
  DEFAULT_BASE_URL,
  DEFAULT_MODEL,
  TRANSLATION_PROVIDER_DEFINITION,
} from "../../composition/external.js";

const { browser: BROWSER_IDS } = CREDENTIAL_DOM_IDS;
const MODEL_PRESETS = ["deepseek-chat", "deepseek-reasoner", "deepseek-flash"];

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

export function DeepSeekPanel() {
  const { credentials, view, handlers, elementsRef } = useCredentialsController();
  const validation = view.deepSeek || { message: "", tone: "" };
  const content = `${validation.message || ""}`.trim();
  const hasSavedKey = Boolean(`${credentials.modelApiKey || ""}`.trim());
  const idleStatusText = hasSavedKey ? "已配置" : "未配置";
  const idleStatusTitle = hasSavedKey
    ? "已保存密钥；点击检测可验证连通性"
    : TRANSLATION_PROVIDER_DEFINITION.validationIdleMessage;
  const badgeClasses = [
    "token-inline-status",
    validation.tone === "valid" ? "is-valid" : "",
    validation.tone === "error" ? "is-error" : "",
    !content && hasSavedKey ? "is-configured" : "",
    content && !validation.tone ? "is-pending" : "",
  ].filter(Boolean).join(" ");

  return (
    <section className="credential-card">
      <div className="credential-card-head">
        <h3>{view.setupMode ? "Step 2 · AI 翻译模型" : "翻译模型与接口"}</h3>
        <p className="credential-dialog-note">
          可自定义翻译模型、请求地址与密钥；默认使用 DeepSeek 官方接口。
        </p>
      </div>

      {/* API 密钥 */}
      <label className="credential-option-field">
        <span className="developer-label">
          <span>API 密钥</span>
        </span>
        <span className="credential-input-row">
          <span className="credential-secret-field">
            <input
              id={BROWSER_IDS.apiKey}
              type="password"
              autoComplete="off"
              placeholder={TRANSLATION_PROVIDER_DEFINITION.keyPlaceholder}
              defaultValue=""
              ref={(node) => { elementsRef.apiKeyInput = node || null; }}
              onInput={() => handlers?.resetDeepSeekValidation?.()}
            />
          </span>
          <button
            id="browser-api-key-clear-btn"
            type="button"
            className="app-button secondary"
            data-clear-credential="modelApiKey"
            title="显式清空已保存密钥（含无法解密的旧密文）"
            onClick={() => void handlers?.clearCredential?.("modelApiKey")}
          >
            清空
          </button>
          <a
            className="credential-card-link"
            href={TRANSLATION_PROVIDER_DEFINITION.docsUrl}
            target="_blank"
            rel="noopener noreferrer"
          >
            {TRANSLATION_PROVIDER_DEFINITION.docsLabel}
          </a>
        </span>
      </label>

      <div className="credential-card-actions credential-validation-row">
        <button
          id={BROWSER_IDS.deepSeekValidateButton}
          type="button"
          className="app-button secondary"
          onClick={() => handlers?.validateDeepSeek?.()}
        >
          {TRANSLATION_PROVIDER_DEFINITION.validationButtonLabel}
        </button>
        <span
          id={BROWSER_IDS.deepSeekValidation}
          className={badgeClasses}
          title={content || idleStatusTitle}
        >
          <span className="token-inline-icon" aria-hidden="true">{validationIcon(validation.tone, content) || (hasSavedKey ? "✓" : "")}</span>
          <span className="token-inline-text">{content || idleStatusText}</span>
        </span>
        <a
          id={BROWSER_IDS.deepSeekTopUpLink}
          className={`credential-top-up-link${view.deepSeekTopUpVisible ? "" : " hidden"}`}
          href="https://platform.deepseek.com/top_up"
          target="_blank"
          rel="noopener noreferrer"
        >
          充值
        </a>
      </div>
      <SettingDisclosure title="自定义模型或兼容接口（可选）">
      {/* 模型名称 */}
      <label className="credential-option-field">
        <span className="developer-label">
          <span>模型名称</span>
        </span>
        <input
          id={BROWSER_IDS.modelName}
          name="model_name"
          type="text"
          list="browser-deepseek-model-presets"
          autoComplete="off"
          placeholder={`例如 ${DEFAULT_MODEL}、deepseek-chat`}
          defaultValue=""
          ref={(node) => { elementsRef.modelNameInput = node || null; }}
          onInput={() => handlers?.resetDeepSeekValidation?.()}
        />
        <datalist id="browser-deepseek-model-presets">
          {MODEL_PRESETS.map((model) => <option key={model} value={model} />)}
        </datalist>
      </label>

      {/* Base URL */}
      <label className="credential-option-field">
        <span className="developer-label">
          <span>基础 API 地址</span>
        </span>
        <input
          id={BROWSER_IDS.modelBaseUrl}
          name="model_base_url"
          type="text"
          autoComplete="off"
          placeholder={`例如 ${DEFAULT_BASE_URL}`}
          defaultValue=""
          ref={(node) => { elementsRef.modelBaseUrlInput = node || null; }}
          onInput={() => handlers?.resetDeepSeekValidation?.()}
        />
        <span className="credential-option-hint muted">
          自动拼接 /chat/completions；自定义地址不查官方余额
        </span>
      </label>

      {/* 完整 URL (可选) */}
      <label className="credential-option-field">
        <span className="developer-label">
          <span>完整请求地址（可选）</span>
        </span>
        <input
          id={BROWSER_IDS.modelUrl}
          name="model_url"
          type="text"
          autoComplete="off"
          placeholder="留空则使用基础地址"
          defaultValue=""
          ref={(node) => { elementsRef.modelUrlInput = node || null; }}
          onInput={() => handlers?.resetDeepSeekValidation?.()}
        />
        <span className="credential-option-hint muted">
          填写后优先请求该完整端点
        </span>
      </label>

      </SettingDisclosure>
    </section>
  );
}
