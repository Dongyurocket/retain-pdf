import { API_PREFIX } from "../../config/api-constants.js";
import { isMockMode } from "../../config/runtime.js";
import { fetchProtected, buildJobDetailEndpoint } from "../../api/http.js";
import { JOB_EXPORTS, buildJobArtifactUrl } from "../../api/jobs-artifacts.js";
import { fetchReaderRegions } from "../../api/reader.js";
import { buildMarkdownZip, buildReaderMarkdownExport } from "../../reader/markdown-export.js";
import { fileNameFromDisposition, prepareDownloadTarget, saveResponseDownload } from "../../utils/downloads.js";
import { showDownloadPreparing, updateDownloadProgress, completeDownloadToast, failDownloadToast } from "../../utils/download-feedback.js";

export async function downloadJobArtifact(jobId: string, kind: string, apiPrefix = API_PREFIX) {
  const definition = JOB_EXPORTS.find((item) => item.kind === kind);
  if (!definition) throw new Error(`未知导出类型：${kind}`);
  const suggestedName = `${jobId}${definition.suffix}`;
  const target = await prepareDownloadTarget(suggestedName);
  if (target.kind === "aborted") return;
  try {
    showDownloadPreparing(suggestedName);
    let response: Response;
    let generatedName = "";
    let notice = "";
    if (kind === "markdown-zip") {
      try {
        const regions = await fetchReaderRegions(jobId, apiPrefix);
        const imagesBaseUrl = `${buildJobDetailEndpoint(jobId, apiPrefix)}/markdown/images/`;
        const markdown = buildReaderMarkdownExport(regions, imagesBaseUrl);
        if (!markdown?.hasTranslation) throw new Error("该任务缺少结构化双语条目");
        const bundle = await buildMarkdownZip({ regions, title: "", fallbackName: jobId, imagesBaseUrl, fetchProtected });
        if (!bundle) throw new Error("双语 Markdown 生成失败");
        generatedName = bundle.filename;
        response = new Response(bundle.blob, { headers: { "Content-Length": `${bundle.blob.size}` } });
      } catch {
        notice = "该任务暂无完整双语条目，已导出服务端 Markdown ZIP。";
      }
    }
    if (!response) response = await fetchProtected(isMockMode()
      ? (kind === "pdf" || kind === "side-by-side" ? "mock://translated.pdf" : "mock://bundle.zip")
      : buildJobArtifactUrl(jobId, kind, apiPrefix));
    if (!response.ok) throw new Error(`产物尚未就绪或下载失败 (${response.status})`);
    const filename = generatedName || fileNameFromDisposition(response.headers.get("content-disposition"), suggestedName);
    await saveResponseDownload(response, { target, filename, onProgress: (progress) => {
      if (!progress.done) updateDownloadProgress(progress);
    } });
    completeDownloadToast(filename);
    return notice;
  } catch (error) {
    failDownloadToast(error.message || "下载失败");
    throw error;
  }
}
