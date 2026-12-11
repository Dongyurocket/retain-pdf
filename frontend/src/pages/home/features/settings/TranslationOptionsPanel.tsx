import { useLayoutEffect, useState } from "react";
import { useHomeServices } from "../../home-services-context.js";
import {
  DEFAULT_BATCH_SIZE, DEFAULT_CLASSIFY_BATCH_SIZE, DEFAULT_RULE_PROFILE,
  normalizeTranslationOptions, TRANSLATION_OPTIONS_DEFAULTS,
} from "../../composition/external.js";
import { NumberField, SelectField, SettingAlert, SettingDisclosure, SettingSection, ToggleField } from "./OptionFields.jsx";

export function TranslationOptionsPanel({ active = true, onOpenApiTab }: {
  active?: boolean;
  onOpenApiTab?: () => void;
} = {}) {
  const feature = useHomeServices().features.workflowFeature;
  const read = () => {
    const config = feature?.developerConfigWithDefaults?.() || {};
    return { ...config, translationOptions: { ...TRANSLATION_OPTIONS_DEFAULTS, ...normalizeTranslationOptions(config.translationOptions) } } as Record<string, any>;
  };
  const [value, setValue] = useState(read);
  const [status, setStatus] = useState("");
  const [pending, setPending] = useState(false);
  useLayoutEffect(() => { if (active) { setValue(read()); setStatus(""); } }, [active]);
  const update = (patch) => setValue((current) => ({ ...current, ...patch }));
  const options = value.translationOptions;
  const effectiveOptions = { ...TRANSLATION_OPTIONS_DEFAULTS, ...normalizeTranslationOptions(options) };
  const option = (patch) => setValue((current) => ({
    ...current, translationOptions: { ...current.translationOptions, ...patch },
  }));
  const nonDefault = [
    value.memoryMode !== "matched",
    value.ruleProfileName !== DEFAULT_RULE_PROFILE,
    value.translateTitles === false,
    Number(value.batchSize || DEFAULT_BATCH_SIZE) !== DEFAULT_BATCH_SIZE,
    Number(value.classifyBatchSize || DEFAULT_CLASSIFY_BATCH_SIZE) !== DEFAULT_CLASSIFY_BATCH_SIZE,
    Boolean(`${value.customRulesText || ""}`.trim()),
    ...Object.entries(TRANSLATION_OPTIONS_DEFAULTS).map(([key, fallback]) => effectiveOptions[key] !== fallback),
  ].filter(Boolean).length;
  const statusTone = status.includes("已保存") ? "success" : status.includes("已恢复") ? "status" : "error";

  function restoreDefaults() {
    setValue((current) => ({
      ...current,
      memoryMode: "matched",
      ruleProfileName: DEFAULT_RULE_PROFILE,
      translateTitles: true,
      batchSize: DEFAULT_BATCH_SIZE,
      classifyBatchSize: DEFAULT_CLASSIFY_BATCH_SIZE,
      customRulesText: "",
      translationOptions: { ...TRANSLATION_OPTIONS_DEFAULTS },
    }));
    setStatus("已恢复默认值，保存后生效。");
  }

  async function save(event) {
    event.preventDefault(); setPending(true);
    try {
      // Only edit fields owned by this panel; model/key and render settings can
      // change independently while this form is mounted.
      const { memoryMode, ruleProfileName, translateTitles, batchSize, classifyBatchSize, customRulesText } = value;
      await feature?.saveConfiguration({ memoryMode, ruleProfileName, translateTitles, batchSize, classifyBatchSize,
        customRulesText, translationOptions: normalizeTranslationOptions(options) });
      setStatus("翻译与 Agent 设置已保存。");
    } catch (error) { setStatus(error.message); }
    finally { setPending(false); }
  }
  return <form onSubmit={save} className="capability-options-form" data-translation-options-panel>
    <p className="setting-guidance setting-guidance-with-action">
      <span>模型 Key、API 地址、温度与并发请前往「API 设置」配置。</span>
      {onOpenApiTab ? <button type="button" className="setting-guidance-action" onClick={onOpenApiTab}>
        前往「API 设置」
      </button> : null}
    </p>
    <SettingSection title="翻译策略与规则">
      <div className="translation-policy-grid translation-policy-grid-three">
        <SelectField label="翻译记忆" value={value.memoryMode || "matched"} choices={[["matched", "仅匹配内容"], ["broad", "广泛参考"], ["off", "关闭"]]} onChange={(memoryMode) => update({ memoryMode })} />
        <SelectField label="专业规则模板" value={value.ruleProfileName || DEFAULT_RULE_PROFILE} choices={[["general_sci", "通用科技"], ["computational_chemistry", "计算化学"], ["software_manual", "软件手册"]]} onChange={(ruleProfileName) => update({ ruleProfileName })} />
        <SelectField label="译后修复" value={options.repair_profile} choices={[["fast", "标准快速"], ["quality", "深度修复"]]} onChange={(repair_profile) => option({ repair_profile })} />
      </div>
      <ToggleField label="保留原文章节/文档标题不译" description="开启后章节与文档标题保持原文，不进行翻译。" value={value.translateTitles === false} onChange={(skip) => update({ translateTitles: !skip })} />
      <label className="credential-option-field">
        <span>自定义翻译规则</span>
        <textarea aria-label="自定义翻译规则" placeholder="例如：专有名词保留英文；公式变量与单位按原文输出。" value={value.customRulesText || ""} onChange={(event) => update({ customRulesText: event.target.value })} />
      </label>
    </SettingSection>
    <SettingSection title="多轮 Agent 精翻" badge="实验性">
      <p className="credential-dialog-note">编辑、审校按章节/页串行执行，Token 与耗时约为普通翻译的 2–4 倍，适合长书精译，支持断点续跑。</p>
      <div className={options.engine === "agent" ? "translation-policy-grid" : undefined}>
      <SelectField label="翻译引擎" value={options.engine} choices={[["classic", "经典翻译"], ["agent", "多轮 Agent"]]} onChange={(engine) => option({ engine })} />
      {options.engine === "agent" ? <SelectField label="Agent 组织方式" value={options.agent_structure} choices={[["section", "按章节"], ["page", "按页面"]]} onChange={(agent_structure) => option({ agent_structure })} /> : null}
      </div>
      {options.engine === "agent" ? <>
        <ToggleField
          label="先通读后翻译"
          description="先通读整章再逐段翻译，理解更完整，耗时略增。"
          value={Boolean(options.read_first)}
          onChange={(read_first) => option({ read_first })}
        />
        <ToggleField
          label="启用翻译审校"
          description="对译文做二次审校，质量更高，Token 与耗时增加。"
          value={options.review !== false && options.review !== "off"}
          onChange={(review) => option({ review })}
        />
      </> : null}
      <ToggleField
        label="启用表格专项精翻 Agent"
        description="逐表串行精翻，复杂表格更稳，耗时随表格数量增加。"
        value={options.tables === "agent"}
        onChange={(enabled) => option({ tables: enabled ? "agent" : "off" })}
      />
      <ToggleField
        label="启用目录与符号表专项 Agent"
        description="独立处理目录和符号表，适合长书，额外消耗少量 Token。"
        value={options.toc === "agent"}
        onChange={(enabled) => option({ toc: enabled ? "agent" : "off" })}
      />
      {options.toc === "agent" ? <>
        <SelectField label="目录上下文辅助" value={options.toc_context} choices={[["off", "关闭"], ["rules", "规则辅助"], ["model", "多模态模型辅助"]]} onChange={(toc_context) => option({ toc_context })} />
        {options.toc_context === "model" ? <SettingAlert tone="warning">
          多模态模型辅助需要支持视觉输入的模型；请先在「API 设置」中配置，否则目录识别会失败。
        </SettingAlert> : <p className="credential-dialog-note">规则辅助无需视觉模型；需要识别扫描目录时再切换多模态模型辅助。</p>}
      </> : null}
    </SettingSection>
    <SettingDisclosure title="高级翻译参数" badge="进阶">
      <p className="credential-dialog-note">每批打包的段落数（默认 8 / 12）。调大可提速，但可能增加上下文错位与格式风险。</p>
      <div className="translation-advanced-grid">
        <NumberField label="翻译批大小" min={1} step="1" hint="默认 8 句/批" value={value.batchSize || DEFAULT_BATCH_SIZE} onChange={(batchSize) => update({ batchSize })} />
        <NumberField label="分类批大小" min={1} step="1" hint="默认 12 段/批" value={value.classifyBatchSize || DEFAULT_CLASSIFY_BATCH_SIZE} onChange={(classifyBatchSize) => update({ classifyBatchSize })} />
      </div>
    </SettingDisclosure>
    <div className="capability-actions-bar">
      <span className="setting-section-badge" data-translation-nondefault>{nonDefault ? `自定义 ${nonDefault} 项` : "默认参数"}</span>
      <button type="button" className="app-button secondary" onClick={restoreDefaults}>恢复默认</button>
      <button type="submit" className="app-button" disabled={pending}>{pending ? "保存中…" : "保存翻译设置"}</button>
    </div>
    {status ? <SettingAlert tone={statusTone}>{status}</SettingAlert> : null}
  </form>;
}
