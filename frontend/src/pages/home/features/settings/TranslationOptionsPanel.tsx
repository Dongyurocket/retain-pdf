import { SettingsPaneFooter } from "./SettingsPaneFooter.jsx";
import { useEffect, useLayoutEffect, useState } from "react";
import { useHomeServices } from "../../home-services-context.js";
import {
  CONTEXT_MODE_OPTIONS,
  DEFAULT_BATCH_SIZE,
  DEFAULT_CONTEXT_MODE,
  DEFAULT_GLOSSARY_MODE,
  DEFAULT_MATH_MODE,
  DEFAULT_RULE_PROFILE,
  DEFAULT_TRANSLATION_MODE,
  GLOSSARY_MODE_OPTIONS,
  MATH_MODE_OPTIONS,
  normalizeTranslationOptions,
  TRANSLATION_MODE_OPTIONS,
  TRANSLATION_OPTIONS_DEFAULTS,
} from "../../composition/external.js";
import { NumberField, SelectField, SettingAlert, SettingDisclosure, SettingSection, ToggleField } from "./OptionFields.jsx";

const MEMORY_MODE_CHOICES = [
  ["matched", "自动匹配（推荐）"],
  ["off", "关闭"],
] as const;

const RULE_PROFILE_CHOICES = [
  ["general_sci", "通用科技"],
  ["computational_chemistry", "计算化学"],
  ["software_manual", "软件手册"],
] as const;

const REPAIR_PROFILE_CHOICES = [
  ["fast", "标准快速（推荐）"],
  ["quality", "深度修复（实验性 · 显著增加耗时与 Token）"],
] as const;

const TRANSLATION_MODE_CHOICES = TRANSLATION_MODE_OPTIONS.map((opt) => [opt.value, opt.label] as const);
const MATH_MODE_CHOICES = MATH_MODE_OPTIONS.map((opt) => [opt.value, opt.label] as const);
const CONTEXT_MODE_CHOICES = CONTEXT_MODE_OPTIONS.map((opt) => [opt.value, opt.label] as const);
const GLOSSARY_MODE_CHOICES = GLOSSARY_MODE_OPTIONS.map((opt) => [opt.value, opt.label] as const);

export function TranslationOptionsPanel({ active = true, onOpenApiTab, onDirtyChange, resetToken = 0 }: {
  active?: boolean;
  onOpenApiTab?: () => void;
  onDirtyChange?: (dirty: boolean) => void;
  resetToken?: number;
} = {}) {
  const feature = useHomeServices().features.workflowFeature;
  const read = () => {
    const config = feature?.developerConfigWithDefaults?.() || {};
    const normalizedMemory = config.memoryMode === "off" ? "off" : "matched";
    const normalizedMode = config.translationMode === "fast" ? "fast" : DEFAULT_TRANSLATION_MODE;
    return {
      ...config,
      translationMode: normalizedMode,
      memoryMode: normalizedMemory,
      translationOptions: {
        ...TRANSLATION_OPTIONS_DEFAULTS,
        ...normalizeTranslationOptions(config.translationOptions),
      },
    } as Record<string, any>;
  };
  const [value, setValue] = useState(read);
  const [baseline, setBaseline] = useState(read);
  const [status, setStatus] = useState("");
  const [pending, setPending] = useState(false);
  useLayoutEffect(() => {
    if (active || resetToken > 0) {
      const next = read();
      setValue(next);
      setBaseline(next);
      setStatus("");
      onDirtyChange?.(false);
    }
  }, [active, resetToken]);
  useEffect(() => {
    onDirtyChange?.(JSON.stringify(value) !== JSON.stringify(baseline));
  }, [value, baseline, onDirtyChange]);
  const update = (patch: Record<string, unknown>) => setValue((current) => ({ ...current, ...patch }));
  const options = value.translationOptions;
  const effectiveOptions: Record<string, any> = { ...TRANSLATION_OPTIONS_DEFAULTS, ...normalizeTranslationOptions(options) };
  const isAgentEngine = effectiveOptions.engine === "agent";
  const option = (patch: Record<string, unknown>) => setValue((current) => ({
    ...current, translationOptions: { ...current.translationOptions, ...patch },
  }));
  const nonDefault = [
    (value.translationMode || DEFAULT_TRANSLATION_MODE) !== DEFAULT_TRANSLATION_MODE,
    (value.mathMode || DEFAULT_MATH_MODE) !== DEFAULT_MATH_MODE,
    (value.contextMode || DEFAULT_CONTEXT_MODE) !== DEFAULT_CONTEXT_MODE,
    (value.glossaryMode || DEFAULT_GLOSSARY_MODE) !== DEFAULT_GLOSSARY_MODE,
    (value.memoryMode || "matched") !== "matched",
    (value.ruleProfileName || DEFAULT_RULE_PROFILE) !== DEFAULT_RULE_PROFILE,
    value.translateTitles === false,
    Number(value.batchSize || DEFAULT_BATCH_SIZE) !== DEFAULT_BATCH_SIZE,
    Boolean(`${value.customRulesText || ""}`.trim()),
    ...Object.entries(TRANSLATION_OPTIONS_DEFAULTS).map(([key, fallback]) => effectiveOptions[key] !== fallback),
  ].filter(Boolean).length;
  const statusTone = status.includes("已保存") ? "success" : status.includes("已恢复") ? "status" : "error";

  function restoreDefaults() {
    setValue((current) => ({
      ...current,
      translationMode: DEFAULT_TRANSLATION_MODE,
      mathMode: DEFAULT_MATH_MODE,
      contextMode: DEFAULT_CONTEXT_MODE,
      glossaryMode: DEFAULT_GLOSSARY_MODE,
      memoryMode: "matched",
      ruleProfileName: DEFAULT_RULE_PROFILE,
      translateTitles: true,
      batchSize: DEFAULT_BATCH_SIZE,
      customRulesText: "",
      translationOptions: { ...TRANSLATION_OPTIONS_DEFAULTS },
    }));
    setStatus("已恢复默认值，保存后生效。");
  }

  async function save(event) {
    event.preventDefault(); setPending(true);
    try {
      // Only edit fields owned by this panel; API credentials, request controls
      // and render settings can change independently while this form is mounted.
      const {
        translationMode,
        mathMode,
        contextMode,
        glossaryMode,
        memoryMode,
        ruleProfileName,
        translateTitles,
        batchSize,
        customRulesText,
      } = value;
      await feature?.saveConfiguration({
        translationMode: translationMode === "fast" ? "fast" : DEFAULT_TRANSLATION_MODE,
        mathMode: mathMode === "placeholder" ? "placeholder" : DEFAULT_MATH_MODE,
        contextMode: contextMode || DEFAULT_CONTEXT_MODE,
        glossaryMode: glossaryMode || DEFAULT_GLOSSARY_MODE,
        memoryMode: memoryMode === "off" ? "off" : "matched",
        ruleProfileName,
        translateTitles,
        batchSize,
        customRulesText: typeof customRulesText === "string" ? customRulesText : "",
        translationOptions: normalizeTranslationOptions(options),
      });
      setBaseline(value);
      onDirtyChange?.(false);
      setStatus("翻译与 Agent 设置已保存。");
    } catch (error) { setStatus(error.message); }
    finally { setPending(false); }
  }

  return <form id="settings-translation-form" onSubmit={save} className="capability-options-form settings-pane-form" data-translation-options-panel>
    <div className="app-settings-pane-body">
    <p className="setting-guidance setting-guidance-with-action">
      <span>模型密钥、API 地址、并发、超时、重试与思考强度请前往「API 设置」配置。</span>
      {onOpenApiTab ? <button type="button" className="setting-guidance-action" onClick={onOpenApiTab}>
        前往「API 设置」
      </button> : null}
    </p>
    <SettingSection title="翻译策略与规则">
      <div className="translation-policy-grid">
        <SelectField
          label="翻译模式"
          value={value.translationMode || DEFAULT_TRANSLATION_MODE}
          choices={TRANSLATION_MODE_CHOICES}
          onChange={(translationMode) => update({ translationMode })}
        />
        <SelectField
          label="公式模式"
          value={value.mathMode || DEFAULT_MATH_MODE}
          choices={MATH_MODE_CHOICES}
          onChange={(mathMode) => update({ mathMode })}
        />
        <SelectField
          label="专业规则模板"
          value={value.ruleProfileName || DEFAULT_RULE_PROFILE}
          choices={RULE_PROFILE_CHOICES}
          onChange={(ruleProfileName) => update({ ruleProfileName })}
        />
        <SelectField
          label="术语表注入策略"
          value={value.glossaryMode || DEFAULT_GLOSSARY_MODE}
          choices={GLOSSARY_MODE_CHOICES}
          onChange={(glossaryMode) => update({ glossaryMode })}
        />
        <SelectField
          label="前文上下文策略"
          value={value.contextMode || DEFAULT_CONTEXT_MODE}
          choices={CONTEXT_MODE_CHOICES}
          disabled={isAgentEngine}
          hint={isAgentEngine ? "多轮 Agent 模式下此项将被忽略。" : undefined}
          onChange={(contextMode) => update({ contextMode })}
        />
        <SelectField
          label="翻译记忆"
          value={value.memoryMode === "off" ? "off" : "matched"}
          choices={MEMORY_MODE_CHOICES}
          disabled={isAgentEngine}
          hint={isAgentEngine ? "多轮 Agent 模式下此项将被忽略。" : undefined}
          onChange={(memoryMode) => update({ memoryMode })}
        />
      </div>
      <SelectField
        label="译后修复"
        value={effectiveOptions.repair_profile}
        choices={REPAIR_PROFILE_CHOICES}
        disabled={isAgentEngine}
        hint={isAgentEngine ? "多轮 Agent 模式下由审校阶段接管，此项将被忽略。" : undefined}
        onChange={(repair_profile) => option({ repair_profile })}
      />
      <ToggleField
        label="保留原文章节/文档标题不译"
        description="开启后章节与文档标题保持原文，不进行翻译。"
        value={value.translateTitles === false}
        onChange={(skip) => update({ translateTitles: !skip })}
      />
      <label className="credential-option-field">
        <span>自定义翻译规则</span>
        <textarea
          aria-label="自定义翻译规则"
          placeholder="例如：专有名词保留英文；公式变量与单位按原文输出。"
          value={value.customRulesText ?? ""}
          onChange={(event) => update({ customRulesText: event.target.value })}
        />
      </label>
    </SettingSection>
    <SettingSection title="多轮 Agent 精翻" badge="实验性 · 高消耗">
      <p className="credential-dialog-note">
        实验性 · 显著增加耗时与 Token：按章节或页面串行执行编辑与审校，耗时与 Token 约为经典模式的 2–4 倍，适合长书精译，支持断点续跑。
      </p>
      <div className={isAgentEngine ? "translation-policy-grid" : undefined}>
        <SelectField
          label="翻译引擎"
          value={effectiveOptions.engine}
          choices={[
            ["classic", "经典翻译（推荐）"],
            ["agent", "多轮 Agent（实验性 · 显著增加耗时与 Token）"],
          ]}
          onChange={(engine) => option({ engine })}
        />
        {isAgentEngine ? <SelectField
          label="Agent 组织方式"
          value={effectiveOptions.agent_structure}
          choices={[["section", "按章节"], ["page", "按页面"]]}
          onChange={(agent_structure) => option({ agent_structure })}
        /> : null}
      </div>
      {isAgentEngine ? <>
        <SettingAlert tone="warning">
          多轮 Agent 为实验性高消耗模式（全串行，耗时与 Token 约 2–4 倍）；启用后将忽略「前文上下文策略」「翻译记忆」「译后修复」「翻译批大小」及并发设置。
        </SettingAlert>
        <ToggleField
          label="先通读后翻译"
          description="先通读整章再逐段翻译，理解更完整，耗时略增。"
          value={Boolean(effectiveOptions.read_first)}
          onChange={(read_first) => option({ read_first })}
        />
        <ToggleField
          label="启用翻译审校"
          description="对译文做二次审校，质量更高，Token 与耗时增加。"
          value={effectiveOptions.review !== false && effectiveOptions.review !== "off"}
          onChange={(review) => option({ review })}
        />
      </> : null}
      <ToggleField
        label="启用表格专项精翻 Agent（实验性）"
        description="实验性 · 仅生成诊断产物：逐表串行精翻并输出 tables.v1.json 诊断产物，当前尚未写入最终译文 PDF。"
        value={effectiveOptions.tables === "agent"}
        onChange={(enabled) => option({ tables: enabled ? "agent" : "off" })}
      />
      <ToggleField
        label="启用目录与符号表专项 Agent（实验性）"
        description="实验性 · 显著增加耗时与 Token：独立处理目录和符号表，适合长书。"
        value={effectiveOptions.toc === "agent"}
        onChange={(enabled) => option({ toc: enabled ? "agent" : "off" })}
      />
      {effectiveOptions.toc === "agent" ? <>
        <SelectField
          label="目录上下文辅助"
          value={effectiveOptions.toc_context === "model" ? "model" : "off"}
          choices={[
            ["off", "关闭"],
            ["model", "多模态模型辅助（实验性 · 显著增加耗时与 Token）"],
          ]}
          onChange={(toc_context) => option({ toc_context })}
        />
        {effectiveOptions.toc_context === "model" ? <SettingAlert tone="warning">
          实验性 · 显著增加耗时与 Token：多模态模型辅助需要支持视觉输入的模型；纯文本模型会直接报错，请先在「API 设置」中配置视觉模型。
        </SettingAlert> : <p className="credential-dialog-note">默认关闭；仅在需要视觉模型识别扫描目录时再开启多模态模型辅助。</p>}
      </> : null}
    </SettingSection>
    <SettingDisclosure title="高级参数" badge="进阶">
      <p className="credential-dialog-note">每批打包的段落数（默认 1，逐块直发最稳且前缀缓存命中最高）。调大可能增加格式错位与重试风险。</p>
      <div className="translation-advanced-grid">
        <NumberField
          label="翻译批大小"
          min={1}
          step="1"
          disabled={isAgentEngine}
          hint={isAgentEngine ? "多轮 Agent 模式下此项将被忽略" : "默认 1 块/批"}
          value={value.batchSize || DEFAULT_BATCH_SIZE}
          onChange={(batchSize) => update({ batchSize })}
        />
      </div>
    </SettingDisclosure>
    </div>
    <SettingsPaneFooter active={active}>
    <div className="capability-actions-bar">
      <span className="setting-section-badge" data-translation-nondefault>{nonDefault ? `自定义 ${nonDefault} 项` : "默认参数"}</span>
      <button type="button" className="app-button secondary" onClick={restoreDefaults}>恢复默认</button>
      <button type="submit" form="settings-translation-form" className="app-button" disabled={pending}>{pending ? "保存中…" : "保存翻译设置"}</button>
    </div>
    {status ? <SettingAlert tone={statusTone}>{status}</SettingAlert> : null}
    </SettingsPaneFooter>
  </form>;
}
