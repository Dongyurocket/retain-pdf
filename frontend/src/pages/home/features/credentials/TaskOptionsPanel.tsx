// 请求控制子页（隶属 API 设置：仅保留并发、思考强度、超时、重试，以及折叠的高级采样参数；
// 翻译策略、公式模式、上下文、术语表注入与自定义翻译规则已统一收口至「翻译与 Agent」Tab）。

import { useEffect, useState } from "react";
import { useCredentialsController } from "./useCredentialsController.js";
import { CREDENTIAL_DOM_IDS } from "./credentials-dom-ids.js";
import { SettingAlert, SettingDisclosure } from "../settings/OptionFields.jsx";
import {
  DEFAULT_MAX_RETRIES,
  DEFAULT_REASONING_EFFORT,
  DEFAULT_TEMPERATURE,
  DEFAULT_TIMEOUT_SECONDS,
  DEFAULT_TOP_P,
  DEFAULT_WORKERS,
  REASONING_EFFORT_OPTIONS,
  RETRY_OPTIONS,
  TEMPERATURE_OPTIONS,
  TIMEOUT_OPTIONS,
  TOP_P_OPTIONS,
  WORKERS_OPTIONS,
} from "../../composition/external.js";

import { formatTopPValue } from "../../composition/external.js";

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
      elementsRef.topPSelect?.value !== formatTopPValue(DEFAULT_TOP_P),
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
    if (elementsRef.temperatureSelect) {
      elementsRef.temperatureSelect.value = `${DEFAULT_TEMPERATURE}`;
    }
    if (elementsRef.topPSelect) {
      elementsRef.topPSelect.value = formatTopPValue(DEFAULT_TOP_P);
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
    if (elementsRef.workersSelect) {
      elementsRef.workersSelect.value = `${DEFAULT_WORKERS}`;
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
        {/* 请求控制与并发 */}
        <section className="credential-card">
          <div className="credential-card-head">
            <h3>请求控制与并发</h3>
            <p className="credential-dialog-note">配置模型调用的并发、超时、重试与思考强度；采样参数收在下方「高级参数」内。</p>
          </div>

          <div className="task-option-grid">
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
                自动并发：本地/私网端点使用 4；公网接口按服务商策略自动适配。显式选择优先。
              </span>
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
              <span className="developer-label"><span>单次请求超时</span></span>
              <select
                id={BROWSER_IDS.timeoutSeconds}
                aria-label="单次请求超时"
                defaultValue={`${DEFAULT_TIMEOUT_SECONDS}`}
                ref={(node) => { elementsRef.timeoutSelect = node || null; }}
                onChange={clearResetNotice}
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
                onChange={clearResetNotice}
              >
                {RETRY_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>{opt.label}</option>
                ))}
              </select>
            </label>
          </div>

          <SettingDisclosure title="高级参数" badge={advancedCustomized ? "已自定义" : "默认推荐"}>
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
                  defaultValue={formatTopPValue(DEFAULT_TOP_P)}
                  ref={(node) => { elementsRef.topPSelect = node || null; }}
                  onChange={markAdvancedCustomized}
                >
                  {TOP_P_OPTIONS.map((opt) => (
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
              重置请求参数为默认值
            </button>
          </div>
          {resetNotice ? <SettingAlert tone="success">已恢复推荐默认值，点击下方「保存」生效。</SettingAlert> : null}
        </section>

        <p className="setting-guidance setting-guidance-with-action">
          <span>翻译模式、公式模式、上下文、术语表注入、自定义翻译规则与多轮 Agent 请前往「翻译与 Agent」配置。</span>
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
