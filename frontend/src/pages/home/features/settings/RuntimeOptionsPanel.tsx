import { useEffect, useState } from "react";
import {
  downloadRuntimeAssets, fetchRuntimeAssets, isDesktopRuntime, loadPersistedConfig,
  normalizeDesktopRuntimeSettings, persistedDesktopSnapshot, restartDesktopBackend,
  savePersistedDesktopConfig, type RuntimeAssets,
} from "../../composition/external.js";
import { NumberField, SelectField, SettingSection, ToggleField } from "./OptionFields.jsx";

const STATE_LABELS = { bundled: "应用内置", ready: "已就绪", missing: "未安装", downloading: "下载中", failed: "下载失败" };
const STATE_CLASSES = { bundled: "is-ready", ready: "is-ready", missing: "is-missing", downloading: "is-downloading", failed: "is-error" };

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
    <ToggleField label="使用系统代理" value={value.trustEnvProxy} onChange={(trustEnvProxy) => change({ trustEnvProxy })} />
    <ToggleField label="DeepSeek / LLM 流式请求" value={value.deepseekStream} onChange={(deepseekStream) => change({ deepseekStream })} />
    <ToggleField label="允许连接本地或局域网私网端点" value={value.allowPrivateProviderUrls} onChange={(allowPrivateProviderUrls) => change({ allowPrivateProviderUrls })} />
    <p className="credential-dialog-note">私网连接仅用于桌面单机的本地 / 内网 Ollama 或 PaddleOCR 服务。</p>
    <div className="runtime-settings-grid">
      <NumberField label="最大并发任务数（1–8）" value={value.maxRunningJobs} min={1} max={8} step="1" onChange={(maxRunningJobs) => change({ maxRunningJobs })} />
      <SelectField label="渲染中间缓存保留" value={value.derivedCacheRetentionDays}
      choices={[[0, "永久"], [7, "7 天"], [14, "14 天"], [30, "30 天"]]}
      onChange={(next) => change({ derivedCacheRetentionDays: Number(next) })} />
      <SelectField label="翻译 / 领域 / Agent 缓存 TTL" value={value.translationCacheTtlDays}
      choices={[[30, "30 天"], [90, "90 天"], [365, "365 天"]]}
      onChange={(next) => change({ translationCacheTtlDays: Number(next) })} />
    </div>
    <div className="capability-actions-bar runtime-actions">
      <button type="button" className="app-button secondary" disabled={busy} onClick={() => save()}>保存运行设置</button>
      <button type="button" className="app-button" disabled={busy} onClick={() => save(true)}>保存并重启本地后端服务</button>
    </div>
    <p role="status">{status}</p>
  </SettingSection>;
}

export function RuntimeOptionsPanel({ active = true }) {
  const [data, setData] = useState<RuntimeAssets | null>(null);
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const [pollUntil, setPollUntil] = useState(0);
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    let disposed = false;
    async function poll() {
      try {
        const next = await fetchRuntimeAssets(controller.signal);
        if (disposed) return;
        setData(next); setStatus("");
        if (next.assets.some((asset) => asset.state === "downloading") || Date.now() < pollUntil) {
          timer = setTimeout(poll, 1500);
        }
      } catch (error) {
        if (!disposed) setStatus(error.message);
      }
    }
    poll();
    return () => { disposed = true; controller.abort(); clearTimeout(timer); };
  }, [active, pollUntil, refresh]);
  async function download() {
    setBusy(true);
    try {
      setData(await downloadRuntimeAssets());
      // Trigger returns before the background worker publishes "downloading".
      setPollUntil(Date.now() + 15000);
      setRefresh((previous) => previous + 1);
      setStatus("下载已请求，正在查询进度。");
    } catch (error) { setStatus(error.message); }
    finally { setBusy(false); }
  }
  return <div className="capability-options-form" data-runtime-options-panel>
    <SettingSection title="运行时资产" className="runtime-assets-section">
      {!data && !status ? <p role="status">正在查询运行资产…</p> : null}
      {data?.assets.map((asset) => <article key={asset.id} className="runtime-asset-item">
        <h5>{asset.title} <span className={["runtime-asset-state", STATE_CLASSES[asset.state]].filter(Boolean).join(" ")}>{STATE_LABELS[asset.state] ?? asset.state}</span></h5>
        <p>版本：{asset.version || "未知"} · 来源：{asset.source || (asset.state === "bundled" ? "随应用内置" : "本机或服务端管理")}</p>
        {asset.state === "downloading" ? <div>
          <progress aria-label={`${asset.title}下载进度`} value={asset.bytes_total > 0 ? asset.bytes_done : undefined} max={asset.bytes_total || undefined} />
          <span>{asset.bytes_total > 0 ? `${Math.min(100, Math.round(asset.bytes_done / asset.bytes_total * 100))}%` : `${asset.bytes_done} 字节`}</span>
        </div> : null}
        {asset.error ? <p role="alert">{asset.error}</p> : null}
      </article>)}
      {data?.downloads_enabled && data.assets.some((asset) => ["missing", "failed"].includes(asset.state))
        ? <button type="button" className="app-button" disabled={busy} onClick={download}>{busy ? "请求中…" : "下载 / 重试缺失资产"}</button> : null}
      {data && !data.downloads_enabled ? <p className="credential-dialog-note">当前服务未启用在线下载，请由服务端管理员安装缺失资产。</p> : null}
      <button type="button" className="app-button secondary" disabled={busy} onClick={() => setRefresh((previous) => previous + 1)}>刷新资产状态</button>
      <p role="status">{status}</p>
    </SettingSection>
    {isDesktopRuntime() ? <DesktopRuntimeOptions /> : null}
  </div>;
}
