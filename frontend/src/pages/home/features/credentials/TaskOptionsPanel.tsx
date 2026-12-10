// 任务选项 tab（对照并扩展原有的任务选项——增加自定义翻译模型参数，包括温度、核采样、
// 超时、重试、思考链、翻译模式、并发线程、上下文模式、术语表模式及自定义系统提示词，
// 每项均带有清晰的默认选项和默认值，并提供一键恢复默认按钮）。

import { useEffect, useState } from "react";
import { useCredentialsController } from "./useCredentialsController.js";
import { CREDENTIAL_DOM_IDS } from "./credentials-dom-ids.js";
import { SettingAlert, SettingDisclosure } from "../settings/OptionFields.jsx";
import {
  CONTEXT_MODE_OPTIONS,
  DEFAULT_CONTEXT_MODE,
  DEFAULT_GLOSSARY_MODE,
  DEFAULT_MATH_MODE,
  DEFAULT_MAX_RETRIES,
  DEFAULT_REASONING_EFFORT,
  DEFAULT_TEMPERATURE,
  DEFAULT_TIMEOUT_SECONDS,
  DEFAULT_TOP_P,
  DEFAULT_TRANSLATION_MODE,
  DEFAULT_WORKERS,
  GLOSSARY_MODE_OPTIONS,
  MATH_MODE_OPTIONS,
  REASONING_EFFORT_OPTIONS,
  RETRY_OPTIONS,
  TEMPERATURE_OPTIONS,
  TIMEOUT_OPTIONS,
  TOP_P_OPTIONS,
  TRANSLATION_MODE_OPTIONS,
  WORKERS_OPTIONS,
} from "../../composition/external.js";

const { browser: BROWSER_IDS } = CREDENTIAL_DOM_IDS;

export function TaskOptionsPanel({ hidden = false, onOpenTranslationTab }: {
  hidden?: boolean;
  onOpenTranslationTab?: () => void;
} = {}) {
  const { elementsRef, credentials } = useCredentialsController();
  const [resetNotice, setResetNotice] = useState(false);
  const [advancedCustomized, setAdvancedCustomized] = useState(false);

  function readAdvancedCustomized() {
    return [
      elementsRef.temperatureSelect?.value !== `${DEFAULT_TEMPERATURE}`,
      elementsRef.topPSelect?.value !== `${DEFAULT_TOP_P}`,
      elementsRef.timeoutSelect?.value !== `${DEFAULT_TIMEOUT_SECONDS}`,
      elementsRef.maxRetriesSelect?.value !== `${DEFAULT_MAX_RETRIES}`,
    ].some(Boolean);
  }

  useEffect(() => {
    // 凭据面板在打开后的 rAF 里回填非受控 select；hidden/credentials 变化时
    // 再补一帧，确保角标读取的是回填后的真实 DOM 值。
    const sync = () => setAdvancedCustomized(readAdvancedCustomized());
    sync();
    const raf = requestAnimationFrame(sync);
    return () => cancelAnimationFrame(raf);
  }, [hidden, credentials]);

  useEffect(() => {
    if (hidden) setResetNotice(false);
  }, [hidden]);

  function handleResetDefaults() {
    if (elementsRef.mathModeSelect) {
      elementsRef.mathModeSelect.value = DEFAULT_MATH_MODE;
    }
    if (elementsRef.temperatureSelect) {
      elementsRef.temperatureSelect.value = `${DEFAULT_TEMPERATURE}`;
    }
    if (elementsRef.topPSelect) {
      elementsRef.topPSelect.value = `${DEFAULT_TOP_P}`;
    }
    if (elementsRef.timeoutSelect) {
      elementsRef.timeoutSelect.value = `${DEFAULT_TIMEOUT_SECONDS}`;
    }
    if (elementsRef.maxRetriesSelect) {
      elementsRef.maxRetriesSelect.value = `${DEFAULT_MAX_RETRIES}`;
    }
    if (elementsRef.reasoningEffortSelect) {
      elementsRef.reasoningEffortSelect.value = DEFAULT_REASONING_EFFORT;
    }
    if (elementsRef.translationModeSelect) {
      elementsRef.translationModeSelect.value = DEFAULT_TRANSLATION_MODE;
    }
    if (elementsRef.workersSelect) {
      elementsRef.workersSelect.value = `${DEFAULT_WORKERS}`;
    }
    if (elementsRef.contextModeSelect) {
      elementsRef.contextModeSelect.value = DEFAULT_CONTEXT_MODE;
    }
    if (elementsRef.glossaryModeSelect) {
      elementsRef.glossaryModeSelect.value = DEFAULT_GLOSSARY_MODE;
    }
    if (elementsRef.customRulesInput) {
      elementsRef.customRulesInput.value = "";
    }
    setAdvancedCustomized(false);
    setResetNotice(true);
  }

  function markAdvancedCustomized() {
    setResetNotice(false);
    setAdvancedCustomized(readAdvancedCustomized());
  }

  function clearResetNotice() {
    setResetNotice(false);
  }

  return (
    <section
      className={`credential-card credential-panel${hidden ? "" : " is-active"}`}
      data-credential-panel="task"
      role="tabpanel"
      hidden={hidden}
    >
      <div className="credential-card-grid credential-card-grid-compact">
        {/* 常用任务参数 */}
        <section className="credential-card">
          <div className="credential-card-head">
            <h3>常用任务参数</h3>
            <p className="credential-dialog-note">日常翻译最常调整的选项；低频采样与网络容错收在下方折叠区。</p>
          </div>

          <div className="task-option-grid">
            <label className="credential-option-field">
              <span className="developer-label"><span>翻译专业模式</span></span>
              <select
                id={BROWSER_IDS.translationMode}
                aria-label="翻译专业模式"
                defaultValue={DEFAULT_TRANSLATION_MODE}
                ref={(node) => { elementsRef.translationModeSelect = node || null; }}
                onChange={clearResetNotice}
              >
                {TRANSLATION_MODE_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>{opt.label}</option>
                ))}
              </select>
            </label>

            <label className="credential-option-field">
              <span className="developer-label"><span>公式模式</span></span>
              <select
                id={BROWSER_IDS.mathMode}
                aria-label="公式模式"
                defaultValue={DEFAULT_MATH_MODE}
                ref={(node) => { elementsRef.mathModeSelect = node || null; }}
                onChange={clearResetNotice}
              >
                {MATH_MODE_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>{opt.label}</option>
                ))}
              </select>
            </label>

            <label className="credential-option-field">
              <span className="developer-label"><span>思考强度</span></span>
              <select
                id={BROWSER_IDS.reasoningEffort}
                aria-label="思考强度"
                defaultValue={DEFAULT_REASONING_EFFORT}
                ref={(node) => { elementsRef.reasoningEffortSelect = node || null; }}
                onChange={clearResetNotice}
              >
                {REASONING_EFFORT_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>{opt.label}</option>
                ))}
              </select>
            </label>

            <label className="credential-option-field">
              <span className="developer-label"><span>并发请求数</span></span>
              <select
                id={BROWSER_IDS.workers}
                aria-label="并发请求数"
                defaultValue={`${DEFAULT_WORKERS}`}
                ref={(node) => { elementsRef.workersSelect = node || null; }}
                onChange={clearResetNotice}
              >
                {WORKERS_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>{opt.label}</option>
                ))}
              </select>
              <span className="credential-dialog-note">
                自动并发：本地/私网端点使用 4；公网 DeepSeek 使用服务端默认值。显式选择优先。
              </span>
            </label>

            <label className="credential-option-field">
              <span className="developer-label"><span>前文上下文策略</span></span>
              <select
                id={BROWSER_IDS.contextMode}
                aria-label="前文上下文策略"
                defaultValue={DEFAULT_CONTEXT_MODE}
                ref={(node) => { elementsRef.contextModeSelect = node || null; }}
                onChange={clearResetNotice}
              >
                {CONTEXT_MODE_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>{opt.label}</option>
                ))}
              </select>
            </label>

            <label className="credential-option-field">
              <span className="developer-label"><span>术语表注入策略</span></span>
              <select
                id={BROWSER_IDS.glossaryMode}
                aria-label="术语表注入策略"
                defaultValue={DEFAULT_GLOSSARY_MODE}
                ref={(node) => { elementsRef.glossaryModeSelect = node || null; }}
                onChange={clearResetNotice}
              >
                {GLOSSARY_MODE_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>{opt.label}</option>
                ))}
              </select>
            </label>
          </div>

          <SettingDisclosure title="采样与网络容错" badge={advancedCustomized ? "已自定义" : "默认推荐"}>
            <div className="task-option-grid task-option-grid-advanced">
              <label className="credential-option-field">
                <span className="developer-label"><span>采样温度</span></span>
                <select
                  id={BROWSER_IDS.temperature}
                  aria-label="采样温度"
                  defaultValue={`${DEFAULT_TEMPERATURE}`}
                  ref={(node) => { elementsRef.temperatureSelect = node || null; }}
                  onChange={markAdvancedCustomized}
                >
                  {TEMPERATURE_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>{opt.label}</option>
                  ))}
                </select>
              </label>

              <label className="credential-option-field">
                <span className="developer-label"><span>核采样</span></span>
                <select
                  id={BROWSER_IDS.topP}
                  aria-label="核采样"
                  defaultValue={`${DEFAULT_TOP_P}`}
                  ref={(node) => { elementsRef.topPSelect = node || null; }}
                  onChange={markAdvancedCustomized}
                >
                  {TOP_P_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>{opt.label}</option>
                  ))}
                </select>
              </label>

              <label className="credential-option-field">
                <span className="developer-label"><span>单次请求超时</span></span>
                <select
                  id={BROWSER_IDS.timeoutSeconds}
                  aria-label="单次请求超时"
                  defaultValue={`${DEFAULT_TIMEOUT_SECONDS}`}
                  ref={(node) => { elementsRef.timeoutSelect = node || null; }}
                  onChange={markAdvancedCustomized}
                >
                  {TIMEOUT_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>{opt.label}</option>
                  ))}
                </select>
              </label>

              <label className="credential-option-field">
                <span className="developer-label"><span>网络错误重试次数</span></span>
                <select
                  id={BROWSER_IDS.maxRetries}
                  aria-label="网络错误重试次数"
                  defaultValue={`${DEFAULT_MAX_RETRIES}`}
                  ref={(node) => { elementsRef.maxRetriesSelect = node || null; }}
                  onChange={markAdvancedCustomized}
                >
                  {RETRY_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>{opt.label}</option>
                  ))}
                </select>
              </label>
            </div>
          </SettingDisclosure>

          <div className="credential-card-actions">
            <button
              id={BROWSER_IDS.resetOptionsBtn}
              type="button"
              className="app-button secondary"
              onClick={handleResetDefaults}
            >
              重置翻译参数为默认值
            </button>
          </div>
          {resetNotice ? <SettingAlert tone="success">已恢复推荐默认值，点击下方「保存」生效。</SettingAlert> : null}
        </section>

        {/* 自定义翻译规则 */}
        <section className="credential-card">
          <div className="credential-card-head">
            <h3>自定义翻译规则</h3>
            <p className="credential-dialog-note">
              与「翻译与 Agent」中的自定义翻译规则同步共用；保存后对后续任务生效。
            </p>
          </div>

          <label className="credential-option-field">
            <textarea
              id={BROWSER_IDS.customRulesText}
              aria-label="自定义翻译规则"
              placeholder="例如：专有名词保持英文原词；严谨直译科技定义，避免口语化过度意译。"
              rows={3}
              defaultValue=""
              ref={(node) => { elementsRef.customRulesInput = node || null; }}
              onChange={clearResetNotice}
            />
          </label>
        </section>

        <p className="setting-guidance setting-guidance-with-action">
          <span>翻译记忆、专业规则与多轮 Agent 配置可在「翻译与 Agent」中继续调整。</span>
          {onOpenTranslationTab ? <button
            type="button"
            className="setting-guidance-action"
            onClick={onOpenTranslationTab}
          >
            前往「翻译与 Agent」
          </button> : null}
        </p>
      </div>
    </section>
  );
}
