import { useEffect, useRef, useState } from "react";
import { useHomeServices } from "../../home-services-context.js";
import { normalizeRenderConfig, RENDER_DEFAULTS } from "../../composition/external.js";
import { NumberField, SelectField, SettingAlert, SettingDisclosure, SettingSection, ToggleField } from "./OptionFields.jsx";
import { useCapabilities } from "./use-capabilities.js";
import { useRuntimeAssets } from "./use-runtime-assets.js";

type CapabilityState = ReturnType<typeof useCapabilities>;

export const RENDER_MODES = [
  ["auto", "自动：按 PDF 类型选择"], ["overlay", "覆盖：保留底本，覆盖译文"],
  ["typst", "背景排版：重排正文"], ["typst_visual", "视觉排版：适合扫描件"],
  ["dual", "双栏：原文与译文并排"],
] as const;

/** Shared by settings and in-place retry. Only the layout form owns these values. */
export function RenderOptionFields({ value, onChange, active = true, compact = false, capability }: {
  value: Record<string, any>; onChange: (patch: Record<string, unknown>) => void;
  active?: boolean; compact?: boolean; capability?: CapabilityState;
}) {
  const ownedCapability = useCapabilities(active && !capability);
  const { rprAvailable, rprReason } = capability ?? ownedCapability;
  const select = (key: string, label: string, choices: readonly (readonly [string | number, string])[]) =>
    <SelectField label={label} value={value[key]} choices={choices} onChange={(next) => onChange({ [key]: next })} />;
  const bodyFactors = <div className="render-body-factors">
    <NumberField label="正文字号系数" value={value.bodyFontSizeFactor} min={0.01} hint="默认 0.95" placeholder="默认 0.95" onChange={(bodyFontSizeFactor) => onChange({ bodyFontSizeFactor })} />
    <NumberField label="正文行距系数" value={value.bodyLeadingFactor} min={0.01} hint="默认 1.08" placeholder="默认 1.08" onChange={(bodyLeadingFactor) => onChange({ bodyLeadingFactor })} />
  </div>;
  return <div className={compact ? "credential-card-grid credential-card-grid-compact render-option-fields is-compact" : "credential-card-grid credential-card-grid-compact render-option-fields"}>
    <SettingSection title={compact ? "排版参数" : "核心排版"}>
      <SelectField label="排版引擎" value={value.engine} onChange={(engine) => onChange({ engine })}>
        <option value="typst">Typst（默认，稳定推荐）</option>
        <option value="rpr_fit" disabled={!rprAvailable}>{`rpr_fit（实验性精准版面引擎${rprAvailable ? "" : "，不可用"}）`}</option>
      </SelectField>
      {!rprAvailable ? <SettingDisclosure
        title="rpr_fit 暂未就绪（当前使用 Typst）"
        badge="查看探测原因"
        className="render-probe-details"
      >
        <p className="credential-dialog-note" role="status">{rprReason}</p>
      </SettingDisclosure> : <p className="credential-dialog-note" role="status">{rprReason}</p>}
      {value.engine === "rpr_fit" && !rprAvailable
        ? <SettingAlert tone="error">当前选择的 rpr_fit 尚未就绪。请修复运行环境或主动选择 Typst 后提交。</SettingAlert> : null}
      {select("renderMode", "渲染模式", RENDER_MODES)}
      {select("sourceCleanupStrategy", "底本清理策略", [["pikepdf_text_strip", "移除底本文字，保留图形"], ["typst_fill", "按文本区域填充底色"]])}
      {compact ? bodyFactors : null}
      {select("tocMode", "目录处理", [["reflow", "随正文重排目录"], ["replace", "目录原位矢量替换"]])}
      <ToggleField label="符号表原位替换" value={value.symbolReplace} onChange={(symbolReplace) => onChange({ symbolReplace })} />
    </SettingSection>
    {!compact ? <SettingSection title="字体与版面微调">
      <label className="credential-option-field"><span>中文字体族（预设或自定义）</span>
        <input aria-label="中文字体族" list="render-font-presets" required value={value.typstFontFamily}
          onChange={(event) => onChange({ typstFontFamily: event.target.value })} />
        <datalist id="render-font-presets">
          <option value="Source Han Serif SC" /><option value="Noto Serif CJK SC" /><option value="Source Han Sans SC" />
        </datalist>
      </label>
      <p className="credential-dialog-note">rpr_fit 仅支持思源宋体 / Noto 宋体；自定义字体需在运行环境中安装。</p>
      {select("fontUnifyMode", "字号统一策略", [["role_min", "同角色统一最小字号"], ["off", "保留各文本字号"]])}
      {bodyFactors}
      <SelectField label="PDF 压缩 DPI" value={value.pdfCompressDpi} choices={[[0, "0 = 无损原图（推荐）"], [150, "150 DPI"], [200, "200 DPI"], [300, "300 DPI"]]}
        onChange={(dpi) => onChange({ pdfCompressDpi: Number(dpi) })} />
      <SettingDisclosure title="高级排版参数" badge="进阶">
        <NumberField label="编译并发（0 自动）" value={value.compileWorkers} step="1" onChange={(compileWorkers) => onChange({ compileWorkers })} />
        <p className="credential-dialog-note">微调译文框相对原框的内边距收缩；留默认即可，数值越大框越紧。</p>
        <div className="render-shrink-grid">
          {([
            ["innerBboxShrinkX", "文本框水平收缩"], ["innerBboxShrinkY", "文本框垂直收缩"],
            ["innerBboxDenseShrinkX", "密集文本框水平收缩"], ["innerBboxDenseShrinkY", "密集文本框垂直收缩"],
          ] as const).map(([key, label]) => <NumberField key={key} label={label} value={value[key]} onChange={(next) => onChange({ [key]: next })} />)}
        </div>
        {value.engine === "rpr_fit" ? <SelectField label="rpr_fit 正文字重" value={value.rprFontWeight}
          choices={[[300, "300 细体"], [400, "400 常规"]]} onChange={(weight) => onChange({ rprFontWeight: Number(weight) })} /> : null}
      </SettingDisclosure>
    </SettingSection> : null}
  </div>;
}

export function RenderOptionsPanel({ active = true }) {
  const services = useHomeServices();
  const feature = services.features.workflowFeature;
  const read = () => normalizeRenderConfig(feature?.developerConfigWithDefaults?.().renderConfig, true);
  const [value, setValue] = useState(read);
  const [status, setStatus] = useState("");
  const [pending, setPending] = useState(false);
  const capability = useCapabilities(active);
  const { rprAvailable, rprReason, rprCode, nodeOk, rprAsset, refresh } = capability;
  const runtime = useRuntimeAssets(active);
  const [installStatus, setInstallStatus] = useState("");
  const installationRequested = useRef(false);
  const latestRprAsset = runtime.data?.assets.find((asset) => asset.id === "rpr_fit") ?? rprAsset;
  const nodeNeedsUpgrade = nodeOk === false || ["node_too_old", "node_not_found", "node_not_runnable"].includes(rprCode ?? "");
  const canInstallRpr = !rprAvailable && !nodeNeedsUpgrade && latestRprAsset?.downloadable === true
    && ["missing", "failed"].includes(latestRprAsset.state);
  const rprDownloading = latestRprAsset?.state === "downloading";
  const anyDownloading = runtime.hasDownloading;
  const progress = latestRprAsset && latestRprAsset.bytes_total > 0
    ? Math.min(100, Math.round(latestRprAsset.bytes_done / latestRprAsset.bytes_total * 100)) : null;
  useEffect(() => {
    if (installationRequested.current && ["ready", "bundled"].includes(latestRprAsset?.state ?? "")) {
      installationRequested.current = false;
      setInstallStatus("rpr_fit 已就绪，可切换使用");
      refresh();
    }
  }, [latestRprAsset?.state, refresh]);
  useEffect(() => { if (active) { setValue(read()); setStatus(""); } }, [active]);
  const nonDefault = Object.entries(RENDER_DEFAULTS).filter(([key, defaultValue]) => value[key] !== defaultValue).length;
  async function save(event) {
    event.preventDefault();
    if (value.engine === "rpr_fit" && !rprAvailable) { setStatus(rprReason); return; }
    setPending(true);
    try {
      await feature?.saveConfiguration({ renderConfig: normalizeRenderConfig(value, true) });
      setStatus("渲染设置已保存，后续任务立即使用。");
    } catch (error) { setStatus(error.message); }
    finally { setPending(false); }
  }
  return <form onSubmit={save} className="capability-options-form" data-render-options-panel>
    <RenderOptionFields value={value} onChange={(patch) => setValue((previous) => ({ ...previous, ...patch }))} active={active} capability={capability} />
    {nodeNeedsUpgrade ? <SettingAlert>安装 rpr_fit 需要 Node ≥ 22.8。请升级服务运行时后再使用。</SettingAlert> : null}
    {canInstallRpr ? <div className="rpr-install-row">
      <span className="credential-dialog-note">{latestRprAsset?.state === "failed" ? "上次安装失败，可重试。" : "rpr_fit 尚未安装，可按需下载。"}</span>
      <button type="button" className="app-button secondary" disabled={runtime.busy || anyDownloading}
        onClick={() => { installationRequested.current = true; setInstallStatus(""); void runtime.install(["rpr_fit"]); }}>
        {latestRprAsset?.state === "failed" ? "重试安装 rpr_fit" : "快速安装 rpr_fit"}
      </button>
    </div> : null}
    {rprDownloading ? <div className="rpr-install-progress" role="status">
      <span>正在安装 rpr_fit{progress === null ? ` · ${latestRprAsset?.bytes_done ?? 0} 字节` : ` · ${progress}%`}</span>
      <progress aria-label="rpr_fit 安装进度" value={latestRprAsset?.bytes_total ? latestRprAsset.bytes_done : undefined} max={latestRprAsset?.bytes_total || undefined} />
    </div> : null}
    {runtime.error ? <SettingAlert tone="error">{runtime.error}</SettingAlert> : null}
    {installStatus ? <SettingAlert tone="success">{installStatus}</SettingAlert> : null}
    {runtime.data?.assets.some((asset) => asset.state === "downloading" && asset.id !== "rpr_fit")
      ? <p className="credential-dialog-note">其他运行时资产正在下载，完成后可安装 rpr_fit。</p> : null}
    <div className="capability-actions-bar">
      <span className="setting-section-badge" data-render-nondefault>{nonDefault ? `自定义 ${nonDefault} 项` : "默认参数"}</span>
      <button type="button" className="app-button secondary" onClick={() => { setValue({ ...RENDER_DEFAULTS }); setStatus("已恢复默认值，保存后生效。"); }}>恢复默认</button>
      <button type="submit" className="app-button" disabled={pending}>{pending ? "保存中…" : "保存渲染设置"}</button>
    </div>
    {status ? <SettingAlert tone={status.includes("已保存") ? "success" : "status"}>{status}</SettingAlert> : null}
  </form>;
}
