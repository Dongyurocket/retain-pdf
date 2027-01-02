import { withTimeout } from "../../utils/async-timeout.js";
import { buildErrorDiagnostic } from "../../utils/error-diagnostics.js";
import {
  getUploadStatePort,
  type UploadPayload,
  type UploadState,
  type UploadStatePort,
} from "./state.js";
import { defaultUploadConfigPort } from "./config-port.js";

export interface ConstrainPageRangesOptions {
  source?: string;
}

export interface UploadViewPort {
  clearPageRanges: () => void;
  markUploadReady: (ready: boolean) => void;
  readPageRanges: () => { start: string; end: string };
  writePageRanges: (ranges: { start?: string; end?: string }) => void;
  setInlinePageRangeVisible: (visible: boolean) => void;
  openPageRangeDialog: (options: { applied?: string; maxPage?: number }) => void;
  closePageRangeDialog: () => void;
  selectedFile: () => File | null;
  setFileLabel: (file: File | null, defaultFileLabel: string) => void;
  showUploadStatus: (message: string) => void;
}

export interface UploadConfigPortLike {
  buildUploadUrl: (apiPrefix?: string) => string;
}

export interface UploadResponsePayload {
  page_count?: number;
  upload_id?: string;
  filename?: string;
  bytes?: number;
  [key: string]: unknown;
}

export interface UploadLimitsLike {
  maxBytes: number;
  maxPages: number;
  bypassesMaxBytes?: boolean;
  bypassesMaxPages?: boolean;
  providerMaxBytes?: number;
  providerMaxPages?: number;
  capabilitiesReachable?: boolean;
  allowLibraryIngestOverLimit?: boolean;
}

export function countEffectiveSelectedPages(spec: string, totalPages: number): number {
  const total = Math.max(0, Math.floor(Number(totalPages) || 0));
  const raw = `${spec || ""}`.trim();
  if (!raw || raw.toLowerCase() === "all") {
    return total;
  }
  const intervals: Array<[number, number]> = [];
  for (const part of raw.split(",")) {
    const token = part.trim();
    if (!token) continue;
    const match = token.match(/^(\d+)(?:\s*-\s*(\d+))?$/);
    if (!match) {
      return total;
    }
    const start = Number(match[1]);
    const end = Number(match[2] ?? match[1]);
    if (!Number.isInteger(start) || !Number.isInteger(end) || start < 1 || end < start) {
      return total;
    }
    if (total > 0 && end > total) {
      return total;
    }
    intervals.push([start, end]);
  }
  if (!intervals.length) {
    return total;
  }
  intervals.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  let count = 0;
  let [curStart, curEnd] = intervals[0];
  for (let i = 1; i < intervals.length; i += 1) {
    const [nextStart, nextEnd] = intervals[i];
    if (nextStart <= curEnd + 1) {
      curEnd = Math.max(curEnd, nextEnd);
    } else {
      count += curEnd - curStart + 1;
      curStart = nextStart;
      curEnd = nextEnd;
    }
  }
  count += curEnd - curStart + 1;
  return count;
}

export interface MountUploadFeatureOptions {
  state?: unknown;
  uploadStatePort?: Partial<UploadStatePort> | UploadStatePort | null;
  apiBase?: string;
  apiPrefix?: string;
  frontMaxBytes: number;
  frontMaxPageCount: number;
  getUploadLimits?: () => Promise<UploadLimitsLike>;
  countPdfPages?: (file: File) => Promise<number> | number;
  defaultFileLabel: string;
  collectUploadFormData: (file: File) => FormData | unknown;
  submitUploadRequest: (
    url: string,
    formData: unknown,
    setProgress?: (loaded: number, total: number) => void,
    options?: { signal?: AbortSignal },
  ) => Promise<UploadResponsePayload>;
  resetUploadedFile?: () => void;
  resetUploadProgress?: () => void;
  setUploadProgress?: (loaded: number, total: number) => void;
  clearFileInputValue?: () => void;
  setText: (id: string, value?: unknown) => void;
  applyWorkflowMode: () => void;
  refreshSubmitControls: () => void;
  refreshDeepSeekBalance?: ((options?: {
    silent?: boolean;
  }) => Promise<{ status?: string } | unknown>) | null;
  workflowNeedsUpload: (workflow?: string) => boolean;
  configPort?: UploadConfigPortLike;
  viewPort: UploadViewPort;
}

export function mountUploadFeature({
  state,
  uploadStatePort,
  apiBase,
  apiPrefix,
  frontMaxBytes,
  frontMaxPageCount,
  getUploadLimits,
  countPdfPages,
  defaultFileLabel,
  collectUploadFormData,
  submitUploadRequest,
  resetUploadedFile,
  resetUploadProgress,
  setUploadProgress,
  clearFileInputValue,
  setText,
  applyWorkflowMode,
  refreshSubmitControls,
  refreshDeepSeekBalance,
  workflowNeedsUpload,
  configPort = defaultUploadConfigPort,
  viewPort,
}: MountUploadFeatureOptions) {
  const BALANCE_CHECK_TIMEOUT_MS = 12000;
  const uploadState = uploadStatePort || getUploadStatePort();
  let selectionVersion = 0;
  let activeUploadAbortController: AbortController | null = null;

  function abortActiveUpload() {
    if (activeUploadAbortController) {
      try {
        activeUploadAbortController.abort();
      } catch {
        // ignore
      }
      activeUploadAbortController = null;
    }
  }

  function emptyUploadState(): UploadState {
    return {
      uploadId: "",
      uploadedFileName: "",
      uploadedPageCount: 0,
      uploadedBytes: 0,
      appliedPageRange: "",
      submitBusy: false,
    };
  }

  function readUploadState(): UploadState {
    return uploadState.getSnapshot?.() || emptyUploadState();
  }

  function updateUploadState(payload: UploadPayload = {}) {
    return uploadState.setUpload?.(payload) || readUploadState();
  }

  function updateAppliedPageRange(value = "") {
    return uploadState.setAppliedPageRange?.(value) || readUploadState();
  }

  function resetAppliedPageRange() {
    return uploadState.clearAppliedPageRange?.() || readUploadState();
  }

  function resetUploadSession() {
    selectionVersion++;
    abortActiveUpload();
    const snapshot = uploadState.reset?.() || readUploadState();
    resetUploadedFile?.();
    resetUploadProgress?.();
    clearFileInputValue?.();
    viewPort.clearPageRanges();
    viewPort.markUploadReady(false);
    renderPageRangeSummary();
    refreshSubmitControls();
    return snapshot;
  }

  function formatByteLimit(bytes) {
    const mb = Number(bytes) / (1024 * 1024);
    return Number.isFinite(mb) && mb > 0 ? `${Math.round(mb)}MB` : "当前";
  }

  function normalizePageRangeValue(startValue = "", endValue = "") {
    const start = startValue.trim();
    const end = endValue.trim();
    if (!start && !end) {
      return "";
    }
    if (start && end) {
      return start === end ? start : `${start}-${end}`;
    }
    return start || end;
  }

  function currentPageRanges() {
    const { start, end } = viewPort.readPageRanges();
    return normalizePageRangeValue(start, end);
  }

  function pageRangeLimit() {
    const snapshot = readUploadState();
    const uploadedPages = Number(snapshot.uploadedPageCount || 0);
    if (uploadedPages > 0) {
      return uploadedPages;
    }
    return frontMaxPageCount || 0;
  }

  function normalizePageNumberInput(value) {
    const text = `${value ?? ""}`.trim();
    if (!text) {
      return "";
    }
    const page = Number(text);
    if (!Number.isFinite(page)) {
      return "";
    }
    return Math.max(1, Math.trunc(page));
  }

  function constrainPageRanges({ source = "" }: ConstrainPageRangesOptions = {}) {
    const { start: rawStart, end: rawEnd } = viewPort.readPageRanges();
    const maxPage = pageRangeLimit();
    let start = normalizePageNumberInput(rawStart);
    let end = normalizePageNumberInput(rawEnd);

    if (maxPage > 0) {
      if (start !== "") {
        start = Math.min(Number(start), maxPage);
      }
      if (end !== "") {
        end = Math.min(Number(end), maxPage);
      }
    }

    if (start !== "" && end !== "" && start > end) {
      if (source === "end") {
        end = start;
      } else {
        start = end;
      }
    }

    const next = {
      start: start === "" ? "" : `${start}`,
      end: end === "" ? "" : `${end}`,
    };
    viewPort.writePageRanges(next);
    updateAppliedPageRange(normalizePageRangeValue(next.start, next.end));
    refreshSubmitControls();
    return { ...next, maxPage };
  }

  function validatePageRanges() {
    const { start: rawStart, end: rawEnd } = viewPort.readPageRanges();
    const start = rawStart.trim();
    const end = rawEnd.trim();
    const maxPage = pageRangeLimit();
    if ((start && Number(start) < 1) || (end && Number(end) < 1)) {
      setText("error-box", "页码必须从 1 开始");
      return false;
    }
    if ((start && maxPage && Number(start) > maxPage) || (end && maxPage && Number(end) > maxPage)) {
      setText("error-box", `页码不能超过 ${maxPage}`);
      return false;
    }
    if (start && end && Number(start) > Number(end)) {
      setText("error-box", "起始页不能大于结束页");
      return false;
    }
    if (maxPage && start && end && Number(end) - Number(start) + 1 > maxPage) {
      setText("error-box", `页码区间不能超过 ${maxPage} 页`);
      return false;
    }
    updateAppliedPageRange(normalizePageRangeValue(start, end));
    return true;
  }

  function renderPageRangeSummary() {
    const snapshot = readUploadState();
    viewPort.setInlinePageRangeVisible(workflowNeedsUpload() && Boolean(snapshot.uploadId));
  }

  function openPageRangeDialog() {
    const snapshot = readUploadState();
    viewPort.openPageRangeDialog({
      applied: snapshot.appliedPageRange || "",
      maxPage: pageRangeLimit(),
    });
  }

  function applyPageRanges() {
    viewPort.closePageRangeDialog();
  }

  function clearPageRanges() {
    viewPort.clearPageRanges();
    resetAppliedPageRange();
    renderPageRangeSummary();
    refreshSubmitControls();
    viewPort.closePageRangeDialog();
  }

  async function handleFileSelected(explicitFile?: File | null) {
    const version = ++selectionVersion;
    abortActiveUpload();
    const file = explicitFile ?? viewPort.selectedFile();
    uploadState.reset?.();
    resetUploadedFile();
    resetUploadProgress();
    viewPort.clearPageRanges();
    renderPageRangeSummary();
    applyWorkflowMode();
    viewPort.setFileLabel(file, defaultFileLabel);
    if (!file) {
      return;
    }
    const limits: UploadLimitsLike = getUploadLimits
      ? await getUploadLimits()
      : { maxBytes: frontMaxBytes, maxPages: frontMaxPageCount };
    if (version !== selectionVersion) return;
    const skipUploadOcrBlock = limits.capabilitiesReachable === false || limits.allowLibraryIngestOverLimit === true;
    const maxBytes = skipUploadOcrBlock || limits.bypassesMaxBytes
      ? 0
      : Math.max(0, Number(limits.maxBytes) || 0);
    const maxPages = skipUploadOcrBlock || limits.bypassesMaxPages
      ? 0
      : Math.max(0, Number(limits.maxPages) || 0);
    if (maxBytes > 0 && file.size > maxBytes) {
      setText("error-box", `当前 OCR 引擎限制为 ${formatByteLimit(maxBytes)} 以内 PDF`);
      viewPort.showUploadStatus("文件超出大小限制");
      return;
    }
    if (maxPages && countPdfPages) {
      viewPort.showUploadStatus("正在校验页数…");
      try {
        const localPageCount = await countPdfPages(file);
        if (version !== selectionVersion) return;
        if (!Number.isFinite(localPageCount) || localPageCount <= 0) {
          setText("error-box", "PDF 解析失败，请检查文件是否损坏或可访问性异常。");
          viewPort.showUploadStatus("文件校验失败");
          clearFileInputValue();
          return;
        }
        if (localPageCount > maxPages) {
          setText("error-box", `PDF 页数超过限制：最多 ${maxPages} 页`);
          viewPort.showUploadStatus("文件超出页数限制");
          clearFileInputValue();
          return;
        }
      } catch (err) {
        if (version !== selectionVersion) return;
        setText("error-box", buildErrorDiagnostic(err, {
          operation: "校验 PDF 文件",
          details: {
            file_name: file.name,
            file_size: file.size,
            max_pages: maxPages || limits.providerMaxPages || frontMaxPageCount,
          },
        }));
        viewPort.showUploadStatus("文件校验失败");
        clearFileInputValue();
        return;
      }
    }
    setText("error-box", "-");
    viewPort.showUploadStatus("正在上传…");

    const uploadUrl = configPort.buildUploadUrl(apiPrefix);
    const guardedSetUploadProgress = setUploadProgress
      ? (loaded: number, total: number) => {
          if (version !== selectionVersion) return;
          setUploadProgress(loaded, total);
        }
      : undefined;
    const abortController = typeof AbortController !== "undefined" ? new AbortController() : null;
    activeUploadAbortController = abortController;
    try {
      const payload = await submitUploadRequest(
        uploadUrl,
        collectUploadFormData(file),
        guardedSetUploadProgress,
        abortController ? { signal: abortController.signal } : undefined,
      );
      if (activeUploadAbortController === abortController) {
        activeUploadAbortController = null;
      }
      if (version !== selectionVersion) return;
      const uploadedPageCount = Number(payload.page_count || 0);
      if (maxPages > 0 && uploadedPageCount > maxPages) {
        setText("error-box", `PDF 页数超过限制：最多 ${maxPages} 页`);
        viewPort.showUploadStatus("文件超出页数限制");
        clearFileInputValue();
        resetUploadedFile();
        return;
      }
      const snapshot = updateUploadState({
        uploadId: payload.upload_id || "",
        uploadedFileName: payload.filename || file.name,
        uploadedPageCount,
        uploadedBytes: Number(payload.bytes || file.size || 0),
      });
      viewPort.writePageRanges({
        start: uploadedPageCount > 0 ? "1" : "",
        end: uploadedPageCount > 0 ? `${uploadedPageCount}` : "",
      });
      updateAppliedPageRange(currentPageRanges());
      viewPort.markUploadReady(!!snapshot.uploadId);
      const providerLimitExceeded = limits.allowLibraryIngestOverLimit === true
        && limits.capabilitiesReachable !== false
        && !limits.bypassesMaxPages
        && Number(limits.maxPages) > 0
        && uploadedPageCount > Number(limits.maxPages);
      viewPort.showUploadStatus(
        providerLimitExceeded
          ? `上传完成（${uploadedPageCount} 页）：可仅加入任务列表；当前 OCR 引擎单次最多 ${limits.maxPages} 页，直接翻译请缩小页码范围或切换引擎。`
          : "上传完成：可直接翻译，或仅加入任务列表。",
      );
      clearFileInputValue();
      renderPageRangeSummary();
      refreshSubmitControls();
      if (refreshDeepSeekBalance) {
        viewPort.showUploadStatus("上传完成，正在检测余额…");
        void withTimeout(
          refreshDeepSeekBalance({ silent: true }),
          BALANCE_CHECK_TIMEOUT_MS,
          "DeepSeek 余额检测超时",
        )
          .then((result) => {
            if (version !== selectionVersion) return;
            const status = `${(result as { status?: string } | null | undefined)?.status || ""}`;
            if (status === "network_error" || status === "missing_key") {
              viewPort.showUploadStatus("上传完成，余额未确认，提交前会再次检测。");
              return;
            }
            viewPort.showUploadStatus("上传完成，可以开始任务。");
          })
          .catch(() => {
            if (version !== selectionVersion) return;
            viewPort.showUploadStatus("上传完成，余额未确认，提交前会再次检测。");
          })
          .finally(() => {
            if (version !== selectionVersion) return;
            refreshSubmitControls();
          });
      }
    } catch (err) {
      if (activeUploadAbortController === abortController) {
        activeUploadAbortController = null;
      }
      if (version !== selectionVersion || err?.name === "AbortError") return;
      resetUploadedFile();
      clearFileInputValue();
      setText("error-box", buildErrorDiagnostic(err, {
        operation: "上传 PDF 文件",
        url: uploadUrl,
        details: {
          file_name: file.name,
          file_size: file.size,
          max_pages: frontMaxPageCount,
        },
      }));
      viewPort.showUploadStatus("上传失败");
      applyWorkflowMode();
    }
  }

  async function validateUploadLimits() {
    if (!getUploadLimits || !workflowNeedsUpload()) return true;
    const limits = await getUploadLimits();
    if (limits.capabilitiesReachable === false) {
      return true;
    }
    const maxBytes = limits.bypassesMaxBytes ? 0 : Math.max(0, Number(limits.maxBytes) || 0);
    const maxPages = limits.bypassesMaxPages ? 0 : Math.max(0, Number(limits.maxPages) || 0);
    const snapshot = readUploadState();
    const appliedRange = currentPageRanges() || snapshot.appliedPageRange || "";
    const effectivePages = countEffectiveSelectedPages(appliedRange, snapshot.uploadedPageCount);
    const isSubset = Boolean(appliedRange)
      && snapshot.uploadedPageCount > 0
      && effectivePages > 0
      && effectivePages < snapshot.uploadedPageCount;
    if (maxBytes > 0 && !isSubset && snapshot.uploadedBytes > maxBytes) {
      setText("error-box", `当前 OCR 引擎限制为 ${formatByteLimit(maxBytes)} 以内 PDF，请切换引擎或重新上传。`);
      return false;
    }
    if (maxPages > 0 && effectivePages > maxPages) {
      setText("error-box", `当前 OCR 引擎最多支持 ${maxPages} 页，请缩小页码范围、切换引擎或重新上传。`);
      return false;
    }
    return true;
  }

  return {
    applyPageRanges,
    clearPageRanges,
    constrainPageRanges,
    currentPageRanges,
    handleFileSelected,
    normalizePageRangeValue,
    openPageRangeDialog,
    renderPageRangeSummary,
    resetUploadSession,
    validatePageRanges,
    validateUploadLimits,
  };
}
