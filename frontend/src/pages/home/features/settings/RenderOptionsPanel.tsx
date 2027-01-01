import { SettingsPaneFooter } from "./SettingsPaneFooter.jsx";
import { useEffect, useState } from "react";
import { useHomeServices } from "../../home-services-context.js";
import { normalizeRenderConfig, RENDER_DEFAULTS } from "../../composition/external.js";
import { NumberField, SelectField, SettingAlert, SettingDisclosure, SettingSection, ToggleField } from "./OptionFields.jsx";
import { OptionalAssetInstallControl } from "./OptionalAssetInstallControl.jsx";
import { useCapabilities } from "./use-capabilities.js";

type CapabilityState = ReturnType<typeof useCapabilities>;

export const RENDER_MODES = [
  ["auto", "自动（推荐）"],
  ["dual", "双语对照"],
  ["overlay", "仅译文覆盖"],
] as const;

const ADVANCED_RENDER_MODES = [
  ["", "跟随主渲染模式（默认）"],
  ["typst", "强制背景重排"],
  ["typst_visual", "强制视觉重排（扫描件）"],
] as const;

const RPR_SUPPORTED_FONTS = new Set(["Source Han Serif SC", "Noto Serif CJK SC"]);

/** Shared by settings and in-place retry. Only the layout form owns these values. */
export function RenderOptionFields({ value, onChange, active = true, compact = false, capability }: {
  value: Record<string, any>; onChange: (patch: Record<string, unknown>) => void;
  active?: boolean; compact?: boolean; capability?: CapabilityState;
}) {
  const ownedCapability = useCapabilities(active && !capability);
  const { rprAvailable, rprStatus, rprReason, refresh } = capability ?? ownedCapability;
  const isRprEngine = value.engine === "rpr_fit";
  const isRprFontSupported = RPR_SUPPORTED_FONTS.has(`${value.typstFontFamily || ""}`.trim());
  const isAdvancedRenderMode = value.renderMode === "typst" || value.renderMode === "typst_visual";
  const select = (
    key: string,
    label: string,
    choices: readonly (readonly [string | number, string])[],
    extra?: { disabled?: boolean; hint?: string },
  ) => (
    <SelectField
      label={label}
      value={value[key]}
      choices={choices}
      disabled={extra?.disabled}
      hint={extra?.hint}
      onChange={(next) => onChange({ [key]: next })}
    />
  );
  const bodyFactors = <div className="render-body-factors">
    <NumberField label="正文字号系数" value={value.bodyFontSizeFactor} min={0.01} hint="默认 0.95" placeholder="默认 0.95" onChange={(bodyFontSizeFactor) => onChange({ bodyFontSizeFactor })} />
    <NumberField label="正文行距系数" value={value.bodyLeadingFactor} min={0.01} hint="默认 1.08" placeholder="默认 1.08" onChange={(bodyLeadingFactor) => onChange({ bodyLeadingFactor })} />
  </div>;
  return <div className={compact ? "credential-card-grid credential-card-grid-compact render-option-fields is-compact" : "credential-card-grid credential-card-grid-compact render-option-fields"}>
    <SettingSection title={compact ? "排版参数" : "核心排版"}>
      <SelectField label="排版引擎" value={value.engine} onChange={(engine) => onChange({ engine })}>
        <option value="typst">Typst（默认，稳定推荐）</option>
        <option value="rpr_fit" disabled={!rprAvailable}>
          {rprStatus === "available"
            ? "精准排版引擎（实验性）"
            : rprStatus === "loading"
              ? "精准排版引擎（检测中…）"
              : rprStatus === "error"
                ? "精准排版引擎（探测失败）"
                : "精准排版引擎（实验性，不可用）"}
        </option>
      </SelectField>
      {rprStatus === "loading" ? (
        <p className="credential-dialog-note" role="status" data-rpr-status="loading">{rprReason}</p>
      ) : rprStatus === "error" ? (
        <div data-rpr-status="error">
          <SettingAlert
            tone="error"
            action={
              <button
                type="button"
                className="app-button secondary setting-alert-action"
                onClick={refresh}
              >
                重试检测
              </button>
            }
          >
            能力探测失败：{rprReason}
          </SettingAlert>
        </div>
      ) : rprStatus === "unavailable" ? (
        <SettingDisclosure
          title="精准排版引擎未就绪"
          badge="查看原因"
          className="render-probe-details"
        >
          <p className="credential-dialog-note" role="status" data-rpr-status="unavailable">当前使用 Typst。{rprReason}</p>
        </SettingDisclosure>
      ) : (
        <p className="credential-dialog-note" role="status" data-rpr-status="available">{rprReason}</p>
      )}
      {isRprEngine && rprStatus === "unavailable"
        ? <SettingAlert tone="error">当前选择的精准排版引擎尚未就绪，请安装运行环境或切换为 Typst。</SettingAlert> : null}
      {isRprEngine && rprStatus === "available"
        ? <SettingAlert tone="warning">精准排版引擎仅支持思源宋体（非思源宋体将自动回退 Typst）；不支持双语对照与指定页码范围（选页将自动回退 Typst）；底本清理策略与高级文本框收缩参数将被忽略。</SettingAlert> : null}
      <SelectField label="渲染模式" value={value.renderMode} onChange={(renderMode) => onChange({ renderMode })}>
        {RENDER_MODES.map(([mode, label]) => (
          <option key={mode} value={mode} disabled={isRprEngine && mode === "dual"}>
            {isRprEngine && mode === "dual" ? `${label}（精准排版不支持）` : label}
          </option>
        ))}
        {isAdvancedRenderMode ? (
          <option value={value.renderMode}>
            {value.renderMode === "typst" ? "高级指定：背景重排" : "高级指定：视觉重排"}
          </option>
        ) : null}
      </SelectField>
      {isRprEngine && value.renderMode === "dual"
        ? <SettingAlert tone="warning">精准排版引擎不支持双语对照模式，渲染时将自动回退为 Typst 引擎。</SettingAlert> : null}
      {select(
        "sourceCleanupStrategy",
        "底本清理策略",
        [["pikepdf_text_strip", "移除底本文字，保留图形"], ["typst_fill", "按文本区域填充底色"]],
        {
          disabled: isRprEngine,
          hint: isRprEngine ? "精准排版引擎使用独立遮盖层，此项将被忽略。" : undefined,
        },
      )}
      {compact ? bodyFactors : null}
      {select("tocMode", "目录处理", [["reflow", "随正文重排目录"], ["replace", "目录原位矢量替换"]])}
      <ToggleField label="符号表原位替换" value={value.symbolReplace} onChange={(symbolReplace) => onChange({ symbolReplace })} />
    </SettingSection>
    {!compact ? <SettingSection title="字体与版面微调">
      <label className="credential-option-field"><span>正文中文字体</span>
        <input aria-label="正文中文字体" placeholder="选择预设或输入系统字体名" list="render-font-presets" required value={value.typstFontFamily}
          onChange={(event) => onChange({ typstFontFamily: event.target.value })} />
        <datalist id="render-font-presets">
          <option value="Source Han Serif SC" /><option value="Noto Serif CJK SC" /><option value="Source Han Sans SC" />
        </datalist>
      </label>
      {isRprEngine && !isRprFontSupported
        ? <SettingAlert tone="warning">当前字体非思源宋体 / Noto 宋体，精准排版引擎不支持自定义字体，渲染时将自动回退为 Typst。</SettingAlert>
        : <p className="credential-dialog-note">精准排版引擎仅支持思源宋体 / Noto 宋体；自定义字体需已安装到本机。</p>}
      {select("fontUnifyMode", "字号统一策略", [["role_min", "同级正文统一字号（推荐）"], ["off", "保留各段独立字号"]])}
      {bodyFactors}
      <SelectField label="PDF 压缩 DPI" value={value.pdfCompressDpi} choices={[[0, "无损原图（推荐）"], [150, "150 DPI"], [200, "200 DPI"], [300, "300 DPI"]]}
        onChange={(dpi) => onChange({ pdfCompressDpi: Number(dpi) })} />
      <SettingDisclosure title="高级参数" badge="进阶">
        <SelectField
          label="指定重排模式"
          value={isAdvancedRenderMode ? value.renderMode : ""}
          choices={ADVANCED_RENDER_MODES}
          disabled={isRprEngine}
          hint={isRprEngine ? "精准排版引擎不使用 Typst 重排模式。" : "仅在自动模式判断不理想时手动指定重排方式。"}
          onChange={(next) => onChange({ renderMode: next || "auto" })}
        />
        <p className="credential-dialog-note">
          {isRprEngine
            ? "精准排版引擎不使用文本框收缩参数，以下 4 项将被忽略。"
            : "微调译文框相对原框的内边距收缩；留默认即可，数值越大框越紧。"}
        </p>
        <div className="render-shrink-grid">
          {([
            ["innerBboxShrinkX", "文本框水平收缩"], ["innerBboxShrinkY", "文本框垂直收缩"],
            ["innerBboxDenseShrinkX", "密集文本框水平收缩"], ["innerBboxDenseShrinkY", "密集文本框垂直收缩"],
          ] as const).map(([key, label]) => (
            <NumberField
              key={key}
              label={label}
              disabled={isRprEngine}
              value={value[key]}
              onChange={(next) => onChange({ [key]: next })}
            />
          ))}
        </div>
        {isRprEngine ? <SelectField label="精准排版正文字重" value={value.rprFontWeight}
          choices={[[300, "300 细体"], [400, "400 常规"]]} onChange={(weight) => onChange({ rprFontWeight: Number(weight) })} /> : null}
      </SettingDisclosure>
    </SettingSection> : null}
  </div>;
}

export function RenderOptionsPanel({ active = true, onDirtyChange, resetToken = 0 }: {
  active?: boolean;
  onDirtyChange?: (dirty: boolean) => void;
  resetToken?: number;
}) {
  const services = useHomeServices();
  const feature = services.features.workflowFeature;
  const read = () => normalizeRenderConfig(feature?.developerConfigWithDefaults?.().renderConfig, true);
  const [value, setValue] = useState(read);
  const [baseline, setBaseline] = useState(read);
  const [status, setStatus] = useState("");
  const [statusTone, setStatusTone] = useState<"status" | "success" | "warning" | "error">("status");
  const [pending, setPending] = useState(false);
  const capability = useCapabilities(active);
  const { rprAvailable, rprStatus, rprReason, rprCode, nodeOk, rprAsset, refresh } = capability;
  const nodeNeedsUpgrade = nodeOk === false || ["node_too_old", "node_not_found", "node_not_runnable"].includes(rprCode ?? "");
  useEffect(() => {
    if (active || resetToken > 0) {
      const next = read();
      setValue(next);
      setBaseline(next);
      setStatus("");
      setStatusTone("status");
      onDirtyChange?.(false);
    }
  }, [active, resetToken]);
  useEffect(() => {
    const dirty = JSON.stringify(value) !== JSON.stringify(baseline);
    onDirtyChange?.(dirty);
  }, [value, baseline, onDirtyChange]);
  const nonDefault = Object.entries(RENDER_DEFAULTS).filter(([key, defaultValue]) => value[key] !== defaultValue).length;
  async function save(event) {
    event.preventDefault();
    if (value.engine === "rpr_fit" && !rprAvailable) {
      setStatus(rprReason);
      setStatusTone("error");
      return;
    }
    setPending(true);
    try {
      const normalized = normalizeRenderConfig(value, true);
      await feature?.saveConfiguration({ renderConfig: normalized });
      setValue(normalized);
      setBaseline(normalized);
      setStatus("渲染设置已保存，后续任务立即使用。");
      setStatusTone("success");
      onDirtyChange?.(false);
    } catch (error) {
      setStatus(error.message || "保存渲染设置失败");
      setStatusTone("error");
    } finally {
      setPending(false);
    }
  }
  return <form id="settings-render-form" onSubmit={save} className="capability-options-form settings-pane-form" data-render-options-panel>
    <div className="app-settings-pane-body">
    <RenderOptionFields value={value} onChange={(patch) => setValue((previous) => ({ ...previous, ...patch }))} active={active} capability={capability} />
    <OptionalAssetInstallControl
      assetId="rpr_fit"
      active={active && rprStatus !== "loading"}
      installed={rprAvailable}
      blocked={nodeNeedsUpgrade || rprStatus === "loading" || rprStatus === "error"}
      blockedNotice={nodeNeedsUpgrade ? <SettingAlert>安装精准排版引擎需要 Node 22.8 及以上版本，请升级运行环境后再试。</SettingAlert> : null}
      fallbackAsset={rprAsset}
      onReady={refresh}
    />
    </div>
    <SettingsPaneFooter active={active}>
    <div className="capability-actions-bar">
      <span className="setting-section-badge" data-render-nondefault>{nonDefault ? `自定义 ${nonDefault} 项` : "默认参数"}</span>
      <button type="button" className="app-button secondary" onClick={() => { setValue({ ...RENDER_DEFAULTS }); setStatus("已恢复默认值，保存后生效。"); setStatusTone("status"); }}>恢复默认</button>
      <button type="submit" form="settings-render-form" className="app-button" disabled={pending}>{pending ? "保存中…" : "保存渲染设置"}</button>
    </div>
    {status ? <SettingAlert tone={statusTone}>{status}</SettingAlert> : null}
    </SettingsPaneFooter>
  </form>;
}
