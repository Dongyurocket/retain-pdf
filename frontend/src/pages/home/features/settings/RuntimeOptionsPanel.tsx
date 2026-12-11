import { useEffect, useState } from "react";
import {
  isDesktopRuntime, loadPersistedConfig,
  normalizeDesktopRuntimeSettings, persistedDesktopSnapshot, restartDesktopBackend,
  savePersistedDesktopConfig,
} from "../../composition/external.js";
import { NumberField, SelectField, SettingAlert, SettingSection, ToggleField } from "./OptionFields.jsx";
import { useRuntimeAssets } from "./use-runtime-assets.js";

const STATE_LABELS = { bundled: "应用内置", ready: "已就绪", missing: "未安装", downloading: "下载中", failed: "下载失败" };
const STATE_CLASSES = { bundled: "is-ready", ready: "is-ready", missing: "is-missing", downloading: "is-downloading", failed: "is-error" };

export function formatAssetTitle(asset: { id: string; title: string }) {
  if (asset.id === "rpr_fit" && asset.title.includes("rpr_fit")) return "精准排版引擎";
  if (asset.id === "scan_ocr" && asset.title.includes("scan_ocr")) return "扫描件公式编号识别（RapidOCR）";
  return (asset.title || asset.id).replaceAll("_", " ");
}

export function DesktopRuntimeOptions() {
  const [value, setValue] = useState(() => normalizeDesktopRuntimeSettings(persistedDesktopSnapshot()?.desktopRuntimeConfig));
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");
  useEffect(() => {
    let disposed = false;
    loadPersistedConfig().then((config) => {
      if (!disposed) setValue(normalizeDesktopRuntimeSettings(config.desktopRuntimeConfig));
    }).catch((error) => { if (!disposed) setStatus(error.message); });
    return () => { disposed = true; };
  }, []);
  const change = (patch) => setValue((previous) => ({ ...previous, ...patch }));
  async function save(restart = false) {
    if (!Number.isInteger(value.maxRunningJobs) || value.maxRunningJobs < 1 || value.maxRunningJobs > 8) {
      setStatus("最大并发任务数必须为 1–8 的整数。");
      return;
    }
    setBusy(true);
    try {
      await savePersistedDesktopConfig({ desktopRuntimeConfig: normalizeDesktopRuntimeSettings(value) });
      setStatus("已保存，重启本地服务生效。");
      if (restart) {
        setStatus("正在重启本地服务…");
        await restartDesktopBackend();
        setStatus("本地后端服务已重启，设置已生效。");
      }
    } catch (error) { setStatus(error.message); }
    finally { setBusy(false); }
  }
  return <SettingSection title="桌面本地运行环境" className="runtime-settings-section" data-desktop-runtime-options="">
    <p className="credential-dialog-note">仅作用于桌面本地服务。重启会中断当前正在执行的任务，请等待任务完成后操作。</p>
    <ToggleField
      label="使用系统代理"
      description="跟随系统代理访问外部服务；直连正常时可关闭。"
      value={value.trustEnvProxy}
      onChange={(trustEnvProxy) => change({ trustEnvProxy })}
    />
    <ToggleField
      label="翻译流式传输"
      description="边生成边返回，长段落翻译更稳定，推荐开启。"
      value={value.deepseekStream}
      onChange={(deepseekStream) => change({ deepseekStream })}
    />
    <ToggleField
      label="允许连接本地或局域网服务"
      description="仅连接本机或局域网 Ollama、自建 OCR 服务时开启；开启后本地接口自动使用 4 并发。"
      value={value.allowPrivateProviderUrls}
      onChange={(allowPrivateProviderUrls) => change({ allowPrivateProviderUrls })}
    />
    <div className="runtime-settings-grid">
      <NumberField label="最大并发任务数（1–8）" value={value.maxRunningJobs} min={1} max={8} step="1" onChange={(maxRunningJobs) => change({ maxRunningJobs })} />
      <SelectField label="渲染中间缓存保留" value={value.derivedCacheRetentionDays}
      choices={[[0, "永久"], [7, "7 天"], [14, "14 天"], [30, "30 天"]]}
      onChange={(next) => change({ derivedCacheRetentionDays: Number(next) })} />
      <SelectField label="翻译与 Agent 缓存保留" value={value.translationCacheTtlDays}
      choices={[[30, "30 天"], [90, "90 天"], [365, "365 天"]]}
      onChange={(next) => change({ translationCacheTtlDays: Number(next) })} />
    </div>
    <div className="capability-actions-bar runtime-actions">
      <button type="button" className="app-button secondary" disabled={busy} onClick={() => save()}>保存运行设置</button>
      <button type="button" className="app-button" disabled={busy} onClick={() => save(true)}>保存并重启本地后端服务</button>
    </div>
    {status ? <SettingAlert tone={status.includes("已保存") || status.includes("已生效") ? "success" : "status"}>{status}</SettingAlert> : null}
  </SettingSection>;
}

export function RuntimeOptionsPanel({ active = true }) {
  const runtime = useRuntimeAssets(active);
  const { data, busy } = runtime;
  const hasMissing = Boolean(data?.assets.some((asset) => ["missing", "failed"].includes(asset.state)));
  const hasDownloadable = Boolean(data?.assets.some((asset) => asset.downloadable === true));
  const adminInstallRequired = hasMissing && !hasDownloadable;
  return <div className="capability-options-form" data-runtime-options-panel>
    <SettingSection title="运行时资产" className="runtime-assets-section" actions={<button type="button" className="app-button secondary runtime-refresh" disabled={busy} onClick={runtime.refresh}>刷新资产状态</button>}>
      {!data && !runtime.error ? <p role="status">正在查询运行资产…</p> : null}
      <div className="runtime-assets-grid">
      {data?.assets.map((asset) => {
        const displayTitle = formatAssetTitle(asset);
        return <article key={asset.id} className="runtime-asset-item">
        <header className="runtime-asset-head"><h5>{displayTitle} {asset.optional ? <span className="runtime-asset-optional">可选引擎</span> : null}</h5><span className={["runtime-asset-state", STATE_CLASSES[asset.state]].filter(Boolean).join(" ")}>{STATE_LABELS[asset.state] ?? asset.state}</span></header>
        <p>版本：{asset.version || "未知"} · 来源：{asset.source || (asset.state === "bundled" ? "随应用内置" : "本机或服务端管理")}</p>
        {asset.state === "downloading" ? <div>
          <progress aria-label={`${displayTitle}下载进度`} value={asset.bytes_total > 0 ? asset.bytes_done : undefined} max={asset.bytes_total || undefined} />
          <span>{asset.bytes_total > 0 ? `${Math.min(100, Math.round(asset.bytes_done / asset.bytes_total * 100))}%` : `${asset.bytes_done} 字节`}</span>
        </div> : null}
        {asset.error ? <SettingAlert tone="error">{asset.error}</SettingAlert> : null}
        {asset.downloadable === true && ["missing", "failed"].includes(asset.state) ? <button type="button" className="app-button secondary"
          aria-label={asset.state === "failed" ? `重试安装 ${displayTitle}` : `安装 ${displayTitle}`}
          disabled={busy || runtime.hasDownloading} onClick={() => void runtime.install([asset.id])}>
          {asset.state === "failed" ? "重试安装" : "安装"}
        </button> : null}
      </article>; })}
      </div>
      {data?.downloads_enabled && data.assets.some((asset) => ["missing", "failed"].includes(asset.state))
        ? <div className="capability-actions-bar"><button type="button" className="app-button" disabled={busy || runtime.hasDownloading}
          onClick={() => void runtime.install()}>{busy ? "请求中…" : "下载 / 重试缺失资产"}</button></div> : null}
      {adminInstallRequired ? <p className="credential-dialog-note">当前服务未启用在线下载，请由服务端管理员安装缺失资产。</p> : null}
      {runtime.error ? <SettingAlert tone="error">{runtime.error}</SettingAlert> : null}
    </SettingSection>
    {isDesktopRuntime() ? <DesktopRuntimeOptions /> : null}
  </div>;
}
