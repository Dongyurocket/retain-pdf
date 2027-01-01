import { useEffect, useRef, useState, type ReactNode } from "react";
import type { RuntimeAsset } from "../../composition/external.js";
import { SettingAlert } from "./OptionFields.jsx";
import { useRuntimeAssets } from "./use-runtime-assets.js";

export type OptionalRuntimeAssetId = "rpr_fit" | "scan_ocr";

interface AssetInstallPreset {
  missingPrompt: string;
  installLabel: string;
  retryLabel: string;
  downloadingLabel: string;
  progressAriaLabel: string;
  readyStatus: string;
  otherDownloadingNote: string;
  nonDownloadableNote?: string;
  className?: string;
  rowClassName?: string;
  progressClassName?: string;
  buttonAttributes?: Record<string, boolean>;
  alertsBeforeOtherNote?: boolean;
}

const ASSET_PRESETS: Record<OptionalRuntimeAssetId, AssetInstallPreset> = {
  rpr_fit: {
    missingPrompt: "精准排版引擎尚未安装，可按需下载。",
    installLabel: "快速安装精准排版引擎",
    retryLabel: "重试安装精准排版引擎",
    downloadingLabel: "正在安装精准排版引擎",
    progressAriaLabel: "精准排版引擎安装进度",
    readyStatus: "精准排版引擎已就绪，可切换使用",
    otherDownloadingNote: "其他运行时资产正在下载，完成后可安装精准排版引擎。",
    alertsBeforeOtherNote: true,
  },
  scan_ocr: {
    missingPrompt: "扫描件公式编号识别组件尚未安装，可按需下载。",
    installLabel: "快速安装",
    retryLabel: "重试安装",
    downloadingLabel: "正在安装扫描件公式编号识别",
    progressAriaLabel: "扫描件公式编号识别安装进度",
    readyStatus: "扫描件公式编号识别已就绪，可开启使用",
    otherDownloadingNote: "其他运行时资产正在下载，完成后可安装扫描公式识别组件。",
    nonDownloadableNote: "当前服务未启用该可选资产的在线下载，请联系管理员安装。",
    className: "scan-ocr-install",
    rowClassName: "scan-ocr-install-row",
    progressClassName: "scan-ocr-install-progress",
    buttonAttributes: { "data-scan-ocr-install": true },
  },
};

export interface OptionalAssetInstallControlProps {
  assetId: OptionalRuntimeAssetId;
  active: boolean;
  installed: boolean;
  blocked?: boolean;
  blockedNotice?: ReactNode;
  fallbackAsset?: RuntimeAsset;
  onReady: () => void;
}

export function OptionalAssetInstallControl({
  assetId,
  active,
  installed,
  blocked = false,
  blockedNotice,
  fallbackAsset,
  onReady,
}: OptionalAssetInstallControlProps) {
  const preset = ASSET_PRESETS[assetId];
  const runtime = useRuntimeAssets(active);
  const [installStatus, setInstallStatus] = useState("");
  const installationRequested = useRef(false);

  const latestAsset = runtime.data?.assets.find((asset) => asset.id === assetId) ?? fallbackAsset;
  const canInstall = !installed && !blocked && latestAsset?.downloadable === true
    && ["missing", "failed"].includes(latestAsset.state);
  const downloading = latestAsset?.state === "downloading";
  const otherDownloading = Boolean(runtime.data?.assets.some((asset) => asset.id !== assetId && asset.state === "downloading"));
  const progress = latestAsset && latestAsset.bytes_total > 0
    ? Math.min(100, Math.round(latestAsset.bytes_done / latestAsset.bytes_total * 100)) : null;

  useEffect(() => {
    if (installationRequested.current && ["ready", "bundled"].includes(latestAsset?.state ?? "")) {
      installationRequested.current = false;
      setInstallStatus(preset.readyStatus);
      onReady();
    } else if (installationRequested.current && latestAsset?.state === "failed") {
      installationRequested.current = false;
    }
  }, [latestAsset?.state, preset.readyStatus, onReady]);

  const failed = latestAsset?.state === "failed";
  const assetError = `${latestAsset?.error || ""}`.trim();
  const rowClass = preset.rowClassName ? "rpr-install-row " + preset.rowClassName : "rpr-install-row";
  const progressClass = preset.progressClassName ? "rpr-install-progress " + preset.progressClassName : "rpr-install-progress";

  const otherNote = otherDownloading
    ? <p className="credential-dialog-note">{preset.otherDownloadingNote}</p> : null;
  const nonDownloadableNote = !installed && !blocked && latestAsset && latestAsset.downloadable === false && preset.nonDownloadableNote
    ? <p className="credential-dialog-note">{preset.nonDownloadableNote}</p> : null;
  const alerts = <>
    {assetError ? <SettingAlert tone="error">{assetError}</SettingAlert> : null}
    {runtime.error ? <SettingAlert tone="error">{runtime.error}</SettingAlert> : null}
    {installStatus ? <SettingAlert tone="success">{installStatus}</SettingAlert> : null}
  </>;

  const content = <>
    {blockedNotice}
    {canInstall ? <div className={rowClass}>
      <span className="credential-dialog-note">{failed ? "上次安装失败，可重试。" : preset.missingPrompt}</span>
      <button
        type="button"
        className="app-button secondary"
        {...preset.buttonAttributes}
        disabled={runtime.busy || runtime.hasDownloading}
        onClick={() => {
          installationRequested.current = true;
          setInstallStatus("");
          void runtime.install([assetId]);
        }}
      >
        {failed ? preset.retryLabel : preset.installLabel}
      </button>
    </div> : null}
    {downloading ? <div className={progressClass} role="status">
      <span>{preset.downloadingLabel}{progress === null ? ` · ${latestAsset?.bytes_done ?? 0} 字节` : ` · ${progress}%`}</span>
      <progress aria-label={preset.progressAriaLabel} value={latestAsset?.bytes_total ? latestAsset.bytes_done : undefined} max={latestAsset?.bytes_total || undefined} />
    </div> : null}
    {preset.alertsBeforeOtherNote ? <>{alerts}{otherNote}{nonDownloadableNote}</> : <>{otherNote}{nonDownloadableNote}{alerts}</>}
  </>;

  return preset.className ? <div className={preset.className}>{content}</div> : content;
}
