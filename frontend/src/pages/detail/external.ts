// pages/detail 对 src/js/* 的唯一出口。
// DetailApp / components 禁止直接 import ../../js/**；缺符号只改本文件。

// —— job ——
export { normalizeJobPayload } from "../../js/job/normalize.js";
export { isJobTerminal } from "../../js/job/core.js";
export {
  formatEventTimestamp,
  formatRuntimeDuration,
} from "../../js/job/formatters.js";
export { stageHistoryDisplay } from "../../js/job/stage-history.js";

// —— job-detail ——
export { getJobIdFromQuery } from "../../js/job-detail/routing.js";
export { defaultJobDetailConfigPort } from "../../js/job-detail/config-port.js";
export { defaultJobDetailDataPort } from "../../js/job-detail/data-port.js";
export { defaultJobDetailResumePort } from "../../js/job-detail/resume-port.js";
export { bindRerunButton } from "../../js/job-detail/resume.js";
export { renderJobDetailOverview } from "../../js/job-detail/overview-renderer.js";
export { loadAndRenderMarkdownFlow } from "../../js/job-detail/markdown-flow.js";
export {
  createJobDetailPageState,
  revokeJobDetailMarkdownImageUrls,
} from "../../js/job-detail/page-state.js";
export { buildJobDetailEventViewModel } from "../../js/job-detail/status-view-model.js";

// —— downloads ——
export {
  fileNameFromDisposition,
  prepareDownloadTarget,
  saveResponseDownload,
} from "../../js/utils/downloads.js";
export {
  completeDownloadToast,
  failDownloadToast,
  showDownloadPreparing,
  updateDownloadProgress,
} from "../../js/utils/download-feedback.js";
export { API_PREFIX } from "../../js/config/api-constants.js";
export { fetchJobStageActions, retryJobStage } from "../../js/api/jobs-actions.js";
export {
  fetchTranslationDiagnostics, fetchTranslationItems, fetchTranslationItem, replayTranslationItem,
} from "../../js/api/translation-debug.js";
export { createTranslationState } from "../../js/features/status-detail/translation-state.js";
export { createStatusDetailTranslationDataPort } from "../../js/features/status-detail/translation-data-port.js";
export { createStatusDetailTranslationTabCoordinator } from "../../js/features/status-detail/translation-tab-coordinator.js";
export {
  buildJobArtifactUrl, fetchJobSideBySide, fetchJobBundle, fetchJobNormalizedDocument,
  fetchJobNormalizationReport,
} from "../../js/api/jobs-artifacts.js";
export { RenderDiagnosticsPanel } from "../../shared/react/RenderDiagnosticsPanel.jsx";
export { ArtifactExportPanel } from "../../shared/react/ArtifactExportPanel.jsx";
export { TranslationDebugTab } from "../home/features/status-detail/TranslationDebugTab.jsx";

export { bootstrapDesktopRuntime } from "../../js/config/desktop-persistence.js";
export { downloadJobArtifact } from "../../js/features/artifact-downloads/job-export.js";
