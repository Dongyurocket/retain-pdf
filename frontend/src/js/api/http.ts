import {
  apiBase,
  buildApiHeaders,
  buildApiUrl,
  frontendApiKey,
  isMockMode,
} from "../config/runtime.js";
import { unwrapEnvelope } from "../job/core.js";
import { fetchMockProtected, submitMockJob, submitMockUpload } from "../mock/index.js";
import { clearIdempotencyKey, withIdempotencyKey } from "./idempotency.js";

/** HTTP 请求失败时挂载 status/url/code/details 的宽松错误类型 */
export interface HttpError extends Error {
  status?: number;
  url?: string;
  code?: string;
  details?: Record<string, unknown>;
  payload?: unknown;
}

/** Rust 后端 AppError.code 统一中文映射表 */
export const RUST_ERROR_CODE_MESSAGES: Readonly<Record<string, string>> = Object.freeze({
  feature_retired: "该功能在 RetainPDF Lite 中已退役，请改用 PaperQuay 或本地对应入口。",
  derived_job_active: "该任务已有正在执行的重试任务，请等待当前任务完成。",
  validation_error: "请求参数校验失败，请检查输入项。",
  invalid_request: "请求格式不正确，请刷新页面后重试。",
  unauthorized: "访问未授权，请检查 API Key 或重新启动本地服务。",
  forbidden: "当前无权限执行该操作。",
  not_found: "请求的资源不存在或已被删除。",
  upload_not_found: "上传文件已失效或不存在，请重新选择 PDF 上传。",
  job_not_found: "任务不存在或已被删除。",
  document_not_found: "文档不存在或已被删除。",
  conflict: "当前操作与正在进行的任务冲突，请稍后重试。",
  job_running: "任务正在运行中，暂不可执行该操作。",
  job_not_cancelable: "任务已结束，无需取消。",
  asset_install_in_progress: "运行时资产正在下载安装中，请等待完成。",
  payload_too_large: "文件或请求体超出大小限制。",
  rate_limited: "请求过于频繁，请稍后再试。",
  service_unavailable: "本地后端服务暂不可用，请确认服务已启动。",
  bad_gateway: "上游 OCR 或模型服务返回异常，请稍后重试。",
  internal_error: "服务端处理失败，请查看日志或稍后重试。",
});

export function extractApiErrorCode(payload: any): string {
  if (!payload || typeof payload !== "object") return "";
  return `${
    payload?.error?.code
    || payload?.code
    || payload?.error?.details?.reason
    || ""
  }`.trim();
}

export function formatApiErrorMessage(
  status: number,
  payload: any,
  fallbackText = "",
): string {
  const code = extractApiErrorCode(payload);
  const rawMessage = typeof payload === "object" && payload
    ? `${payload?.error?.message || payload?.message || payload?.detail || ""}`.trim()
    : `${fallbackText || ""}`.trim();
  const mapped = code ? RUST_ERROR_CODE_MESSAGES[code] : "";
  if (code === "feature_retired") {
    const replacement = `${payload?.error?.details?.replacement || payload?.replacement || "PaperQuay"}`.trim();
    return mapped || `该功能在 RetainPDF Lite 中已退役，请改用 ${replacement}。`;
  }
  if (mapped) {
    if (rawMessage && !rawMessage.includes(mapped) && rawMessage.length <= 160) {
      return `${mapped}（${rawMessage}）`;
    }
    return mapped;
  }
  if (status === 410) {
    return RUST_ERROR_CODE_MESSAGES.feature_retired;
  }
  if (status === 401) {
    return rawMessage ? `${RUST_ERROR_CODE_MESSAGES.unauthorized}（${rawMessage}）` : RUST_ERROR_CODE_MESSAGES.unauthorized;
  }
  if (status === 413) {
    return rawMessage || RUST_ERROR_CODE_MESSAGES.payload_too_large;
  }
  return rawMessage || `请求失败 (${status})`;
}

export function activeDerivedJobId(error: any): string {
  if (error?.code !== "derived_job_active"
    && error?.payload?.error?.code !== "derived_job_active"
    && error?.details?.reason !== "derived_job_active"
    && error?.payload?.error?.details?.reason !== "derived_job_active") {
    return "";
  }
  return `${error?.details?.active_job_id
    || error?.payload?.error?.details?.active_job_id
    || error?.payload?.active_job_id
    || ""}`.trim();
}

function isObject(value) {
  return value && typeof value === "object" && !Array.isArray(value);
}

function summarizeJobRequestContext(payload) {
  if (!isObject(payload)) {
    return "";
  }
  const workflow = `${payload.workflow || ""}`.trim();
  const provider = `${payload.ocr?.provider || ""}`.trim();
  const uploadId = `${payload.source?.upload_id || ""}`.trim();
  const artifactJobId = `${payload.source?.artifact_job_id || ""}`.trim();
  const parts = [];
  if (workflow) {
    parts.push(`workflow=${workflow}`);
  }
  if (provider) {
    parts.push(`ocr.provider=${provider}`);
  }
  if (uploadId) {
    parts.push(`source.upload_id=${uploadId}`);
  }
  if (artifactJobId) {
    parts.push(`source.artifact_job_id=${artifactJobId}`);
  }
  return parts.length > 0 ? ` [${parts.join(", ")}]` : "";
}

export function buildApiEndpoint(apiPrefix, relativePath = "") {
  return buildApiUrl(apiPrefix, relativePath);
}

export function buildJobsEndpoint(apiPrefix, scope = "jobs") {
  return buildApiEndpoint(apiPrefix, scope === "ocr" ? "ocr/jobs" : "jobs");
}

export function buildJobDetailEndpoint(jobId, apiPrefix) {
  return buildJobsEndpoint(apiPrefix, "jobs") + `/${jobId}`;
}

export async function submitJson(url, payload, options: {
  headers?: HeadersInit;
  idempotencyScope?: string;
} = {}) {
  if (isMockMode()) {
    void payload;
    if (/\/jobs(?:$|\?)/.test(url)) {
      return submitMockJob();
    }
    if (/\/cancel(?:$|\?)/.test(url)) {
      return { ok: true };
    }
  }
  const headers = options.idempotencyScope
    ? await withIdempotencyKey(options.headers, options.idempotencyScope, payload)
    : new Headers(options.headers);
  headers.set("Content-Type", headers.get("Content-Type") || "application/json");
  const resp = await fetch(url, {
    method: "POST",
    headers: buildApiHeaders(Object.fromEntries(headers.entries())),
    body: JSON.stringify(payload),
  });
  if (!resp.ok) {
    const requestContext = /\/api\/v1\/jobs(?:$|\?)/.test(url)
      ? summarizeJobRequestContext(payload)
      : "";
    const contentType = resp.headers.get("content-type") || "";
    if (contentType.includes("application/json")) {
      const errorPayload = await resp.json();
      const code = extractApiErrorCode(errorPayload);
      const friendly = formatApiErrorMessage(resp.status, errorPayload);
      const error = new Error(`提交失败: ${resp.status} ${friendly}${requestContext}`) as HttpError;
      error.status = resp.status;
      error.url = url;
      error.payload = errorPayload;
      error.code = code || undefined;
      error.details = errorPayload?.error?.details || {};
      throw error;
    }
    const text = await resp.text();
    const friendly = formatApiErrorMessage(resp.status, null, text);
    const error = new Error(`提交失败: ${resp.status} ${friendly}${requestContext}`) as HttpError;
    error.status = resp.status;
    error.url = url;
    throw error;
  }
  if (options.idempotencyScope) clearIdempotencyKey(options.idempotencyScope);
  if (resp.status === 204) {
    return { ok: true };
  }
  const contentType = (resp.headers.get("content-type") || "").toLowerCase();
  const text = await resp.text();
  if (!text.trim()) {
    return { ok: true };
  }
  if (!contentType.includes("application/json")) {
    return text;
  }
  return unwrapEnvelope(JSON.parse(text));
}

export function submitUploadRequest(
  url,
  form,
  onProgress,
  options: { signal?: AbortSignal } = {},
) {
  if (isMockMode()) {
    void url;
    void form;
    if (options.signal?.aborted) {
      const abortErr = new Error("上传已取消") as HttpError;
      abortErr.name = "AbortError";
      return Promise.reject(abortErr);
    }
    onProgress?.(1, 1);
    return Promise.resolve(submitMockUpload());
  }
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    const signal = options.signal;
    const onAbort = () => {
      try {
        xhr.abort();
      } catch {
        // ignore
      }
    };
    if (signal) {
      if (signal.aborted) {
        const abortErr = new Error("上传已取消") as HttpError;
        abortErr.name = "AbortError";
        reject(abortErr);
        return;
      }
      signal.addEventListener("abort", onAbort, { once: true });
    }
    const cleanup = () => {
      if (signal) signal.removeEventListener("abort", onAbort);
    };

    xhr.open("POST", url);
    xhr.responseType = "json";
    const apiKey = frontendApiKey();
    if (apiKey) {
      xhr.setRequestHeader("X-API-Key", apiKey);
    }

    xhr.upload.addEventListener("progress", (event) => {
      if (!onProgress) {
        return;
      }
      if (event.lengthComputable) {
        onProgress(event.loaded, event.total);
      } else {
        onProgress(NaN, NaN);
      }
    });

    xhr.addEventListener("load", () => {
      cleanup();
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(unwrapEnvelope(xhr.response));
        return;
      }
      let payload: any = null;
      if (typeof xhr.response === "object" && xhr.response) {
        payload = xhr.response;
      } else if (typeof xhr.responseText === "string" && xhr.responseText.trim().startsWith("{")) {
        try {
          payload = JSON.parse(xhr.responseText);
        } catch {
          payload = null;
        }
      }
      const friendly = formatApiErrorMessage(xhr.status, payload, xhr.responseText || "");
      const error = new Error(`提交失败: ${xhr.status} ${friendly}`) as HttpError;
      error.status = xhr.status;
      error.url = url;
      error.payload = payload;
      error.code = extractApiErrorCode(payload) || undefined;
      error.details = payload?.error?.details || {};
      reject(error);
    });

    xhr.addEventListener("abort", () => {
      cleanup();
      const abortErr = new Error("上传已取消") as HttpError;
      abortErr.name = "AbortError";
      abortErr.url = url;
      reject(abortErr);
    });

    xhr.addEventListener("error", () => {
      cleanup();
      const error = new Error(`提交失败: 网络错误。当前 API Base 为 ${apiBase()}，上传地址为 ${url}。请确认本地服务已经启动。`) as HttpError;
      error.url = url;
      reject(error);
    });

    xhr.send(form);
  });
}

export async function fetchProtected(url, options: RequestInit = {}) {
  if (isMockMode() && `${url || ""}`.startsWith("mock://")) {
    return fetchMockProtected(url);
  }
  const headers = buildApiHeaders(options.headers || {});
  return fetch(url, {
    ...options,
    headers,
  });
}
