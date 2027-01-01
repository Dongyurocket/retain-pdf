import { SettingsPaneFooter } from "./SettingsPaneFooter.jsx";
import { useEffect, useState } from "react";
import {
  isDesktopRuntime, loadPersistedConfig,
  normalizeDesktopRuntimeSettings, persistedDesktopSnapshot, restartDesktopBackend,
  savePersistedDesktopConfig,
} from "../../composition/external.js";
import { NumberField, SelectField, SettingAlert, SettingSection, ToggleField } from "./OptionFields.jsx";
import { useRuntimeAssets } from "./use-runtime-assets.js";
import { ConfirmActionDialog } from "../../../../shared/react/ConfirmActionDialog.jsx";
import { useHomeServices } from "../../home-services-context.js";

const STATE_LABELS = { bundled: "应用内置", ready: "已就绪", missing: "未安装", downloading: "下载中", failed: "下载失败" };
const STATE_CLASSES = { bundled: "is-ready", ready: "is-ready", missing: "is-missing", downloading: "is-downloading", failed: "is-error" };

export function formatAssetTitle(asset: { id: string; title: string }) {
  if (asset.id === "rpr_fit" && asset.title.includes("rpr_fit")) return "精准排版引擎";
  if (asset.id === "scan_ocr" && asset.title.includes("scan_ocr")) return "扫描件公式编号识别（RapidOCR）";
  return (asset.title || asset.id).replaceAll("_", " ");
}

export function DesktopRuntimeOptions({
  active = true,
  onDirtyChange,
  resetToken = 0,
}: {
  onDirtyChange?: (dirty: boolean) => void;
  resetToken?: number;
  active?: boolean;
} = {}) {
  let hasRunningJob = false;
  try {
    const services = useHomeServices();
    hasRunningJob = Boolean(services?.features?.jobRuntimeFeature?.isActivePolling?.());
  } catch {
    hasRunningJob = false;
  }
  const initialSnapshot = normalizeDesktopRuntimeSettings(persistedDesktopSnapshot()?.desktopRuntimeConfig);
  const [value, setValue] = useState(initialSnapshot);
  const [baseline, setBaseline] = useState(initialSnapshot);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");
  const [statusTone, setStatusTone] = useState<"status" | "success" | "warning" | "error">("status");
  const [confirmRestartOpen, setConfirmRestartOpen] = useState(false);

  useEffect(() => {
    let disposed = false;
    loadPersistedConfig().then((config) => {
      if (!disposed) {
        const next = normalizeDesktopRuntimeSettings(config.desktopRuntimeConfig);
        setValue(next);
        setBaseline(next);
        onDirtyChange?.(false);
      }
    }).catch((error) => {
      if (!disposed) {
        setStatus(error.message);
        setStatusTone("error");
      }
    });
    return () => { disposed = true; };
  }, []);

  useEffect(() => {
    if (resetToken > 0) {
      const persisted = persistedDesktopSnapshot()?.desktopRuntimeConfig;
      const next = persisted ? normalizeDesktopRuntimeSettings(persisted) : baseline;
      setValue(next);
      setBaseline(next);
      setStatus("");
      setStatusTone("status");
      onDirtyChange?.(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [resetToken]);

  useEffect(() => {
    onDirtyChange?.(JSON.stringify(value) !== JSON.stringify(baseline));
  }, [value, baseline, onDirtyChange]);

  const change = (patch) => setValue((previous) => ({ ...previous, ...patch }));
  async function save(restart = false) {
    if (!Number.isInteger(value.maxRunningJobs) || value.maxRunningJobs < 1 || value.maxRunningJobs > 8) {
      setStatus("最大并发任务数必须为 1–8 的整数。");
      setStatusTone("error");
      return;
    }
    setBusy(true);
    try {
      const normalized = normalizeDesktopRuntimeSettings(value);
      const saved = await savePersistedDesktopConfig({ desktopRuntimeConfig: normalized });
      setValue(normalized);
      setBaseline(normalized);
      onDirtyChange?.(false);
      if (restart) {
        if (saved?.backendRestarted) {
          setStatus("已保存，本地后端服务已自动重启，设置已生效。");
          setStatusTone("success");
        } else {
          setStatus("正在重启本地服务…");
          setStatusTone("status");
          await restartDesktopBackend();
          setStatus("本地后端服务已重启，设置已生效。");
          setStatusTone("success");
        }
      } else if (saved?.backendRestarted) {
        setStatus("已保存，本地后端已自动重启并生效。");
        setStatusTone("success");
      } else if (saved?.backendRestartRequired) {
        setStatus("已保存，当前有任务正在运行，需重启本地服务生效。");
        setStatusTone("warning");
      } else {
        setStatus("已保存，重启本地服务生效。");
        setStatusTone("success");
      }
    } catch (error) {
      setStatus(error.message || "保存运行设置失败");
      setStatusTone("error");
    } finally {
      setBusy(false);
    }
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
    <SettingsPaneFooter active={active}>
    <div className="capability-actions-bar runtime-actions">
      <button type="button" className="app-button secondary" disabled={busy} onClick={() => void save(false)}>保存运行设置</button>
      <button type="button" className="app-button" disabled={busy} onClick={() => setConfirmRestartOpen(true)}>保存并重启本地后端服务</button>
    </div>
    {status ? <SettingAlert tone={statusTone}>{status}</SettingAlert> : null}
    </SettingsPaneFooter>
    <ConfirmActionDialog
      open={confirmRestartOpen}
      title="确认重启本地后端服务？"
      description="将保存当前运行环境配置并立即重启本地 Rust/Python 后端服务。"
      warning={hasRunningJob
        ? "检测到当前有任务正在运行，重启会中断该任务！"
        : "重启期间短时间内无法发起新任务，请确认无正在进行的翻译任务。"}
      confirmLabel="确认保存并重启"
      danger
      busy={busy}
      onCancel={() => setConfirmRestartOpen(false)}
      onConfirm={async () => {
        setConfirmRestartOpen(false);
        await save(true);
      }}
    />
  </SettingSection>;
}

export function RuntimeOptionsPanel({ active = true, onDirtyChange, resetToken = 0 }: {
  active?: boolean;
  onDirtyChange?: (dirty: boolean) => void;
  resetToken?: number;
}) {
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
    {isDesktopRuntime() ? <DesktopRuntimeOptions active={active} onDirtyChange={onDirtyChange} resetToken={resetToken} /> : null}
  </div>;
}
