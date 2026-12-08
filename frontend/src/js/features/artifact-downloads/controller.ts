import {
  fileNameFromDisposition,
  formatTransferSize,
  prepareDownloadTarget,
  saveResponseDownload,
} from "../../utils/downloads.js";
import {
  completeDownloadToast,
  failDownloadToast,
  showDownloadPreparing,
  updateDownloadProgress,
} from "../../utils/download-feedback.js";
import { buildErrorDiagnostic } from "../../utils/error-diagnostics.js";
import {
  downloadActionForLink,
  defaultDownloadNameResolver,
  resolveDownloadActionTarget,
} from "./download-actions.js";
import { createArtifactDownloadsRuntimePort } from "./runtime-port.js";
import { fetchReaderRegions } from "../../api/reader.js";
import { API_PREFIX } from "../../config/api-constants.js";
import { resolveResourceUrl } from "../../job/artifacts.js";
import { buildMarkdownZip } from "../../reader/markdown-export.js";
import { DOWNLOAD_ACTION_IDS } from "../../contracts/download-action-contract.js";

export function mountArtifactDownloadsFeature({
  state,
  fetchProtected,
  setText,
  runtimePort = createArtifactDownloadsRuntimePort(),
  viewPort,
  downloadNameResolver = defaultDownloadNameResolver,
}: any) {
  function summarizeDownloadProgress(receivedBytes, totalBytes, percent) {
    const receivedText = formatTransferSize(receivedBytes);
    if (Number.isFinite(totalBytes) && totalBytes > 0) {
      const totalText = formatTransferSize(totalBytes);
      const safePercent = Math.max(0, Math.min(100, Number(percent) || 0));
      return `正在下载 ${receivedText} / ${totalText} (${safePercent.toFixed(0)}%)`;
    }
    return receivedText ? `正在下载 ${receivedText}` : "正在下载...";
  }

  async function handleProtectedArtifactClick(event, matchedLink = null) {
    const link = matchedLink || event.currentTarget;
    if (!link) {
      return;
    }
    const disabled = viewPort.isLinkDisabled(link);
    const url = link.dataset.url || "";
    if (disabled || !url) {
      event.preventDefault();
      return;
    }

    event.preventDefault();
    setText("error-box", "-");
    const action = downloadActionForLink(link);
    const jobId = runtimePort.currentJobId(state) || "result";
    const {
      fallbackName,
      preferredName,
      preferSuggestedName,
    } = resolveDownloadActionTarget({
      action,
      state,
      jobId,
      nameResolver: downloadNameResolver,
    });
    const downloadTarget = await prepareDownloadTarget(preferredName);
    if (downloadTarget.kind === "aborted") {
      return;
    }

    try {
      viewPort.setLinkBusy(link, true, "下载中...");
      showDownloadPreparing(preferredName);
      let resp: Response;
      let generatedFilename = "";
      const isMarkdownZip = [
        DOWNLOAD_ACTION_IDS.MARKDOWN_BUNDLE,
        DOWNLOAD_ACTION_IDS.STATUS_MARKDOWN_BUNDLE,
      ].includes(link.id);
      if (isMarkdownZip && jobId !== "result") {
        const snapshot = runtimePort.currentJobSnapshot?.(state) || {};
        const title = snapshot.title
          || snapshot.display_name
          || snapshot.request_payload?.filename
          || snapshot.request_payload?.source?.filename
          || "";
        try {
          const regions = await fetchReaderRegions(jobId, API_PREFIX);
          const imagesBaseUrl = resolveResourceUrl(
            `/api/v1/jobs/${encodeURIComponent(jobId)}/markdown/images/`,
          );
          const browserBundle = await buildMarkdownZip({
            regions,
            title,
            fallbackName: jobId,
            imagesBaseUrl,
            fetchProtected,
          });
          if (browserBundle) {
            generatedFilename = browserBundle.filename;
            resp = new Response(browserBundle.blob, {
              headers: { "Content-Length": `${browserBundle.blob.size}` },
            });
          } else {
            resp = await fetchProtected(url);
          }
        } catch {
          // Reader data can be absent on older jobs; preserve the server artifact fallback.
          resp = await fetchProtected(url);
        }
      } else {
        resp = await fetchProtected(url);
      }
      if (!resp.ok) {
        const text = await resp.text();
        const error: any = new Error(`下载失败: ${resp.status} ${text || "unknown error"}`);
        error.status = resp.status;
        error.url = url;
        throw error;
      }

      const disposition = resp.headers.get("content-disposition") || "";
      const filename = generatedFilename || (preferSuggestedName
        ? preferredName
        : fileNameFromDisposition(disposition, fallbackName));
      await saveResponseDownload(resp, {
        target: downloadTarget,
        filename,
        onProgress: ({ receivedBytes, totalBytes, percent, done }) => {
          if (done) {
            setText("error-box", `已开始保存 ${filename}`);
            viewPort.setLinkBusy(link, true, "已完成");
            completeDownloadToast(filename);
            return;
          }
          setText("error-box", summarizeDownloadProgress(receivedBytes, totalBytes, percent));
          viewPort.setLinkBusy(
            link,
            true,
            Number.isFinite(percent) ? `${Math.max(0, Math.min(100, Number(percent) || 0)).toFixed(0)}%` : "下载中...",
          );
          updateDownloadProgress({
            filename,
            receivedBytes,
            totalBytes,
            percent,
          });
        },
      });
    } catch (err) {
      setText("error-box", buildErrorDiagnostic(err, {
        operation: "下载任务产物",
        url,
        jobId,
        details: {
          action,
          filename: preferredName,
        },
      }));
      failDownloadToast(err.message || "下载失败");
    } finally {
      viewPort.setLinkBusy(link, false);
    }
  }

  function bindEvents() {
    viewPort.bindProtectedLinks(handleProtectedArtifactClick);
  }

  return {
    bindEvents,
    handleProtectedArtifactClick,
  };
}
