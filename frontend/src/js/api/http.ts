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

/** HTTP 请求失败时挂载 status/url 的宽松错误类型 */
export interface HttpError extends Error {
  status?: number;
  url?: string;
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
      const error = new Error(`提交失败: ${resp.status} ${errorPayload.message || JSON.stringify(errorPayload)}${requestContext}`) as HttpError;
      error.status = resp.status;
      error.url = url;
      (error as any).payload = errorPayload;
      (error as any).code = errorPayload?.error?.code || errorPayload?.error?.details?.reason;
      (error as any).details = errorPayload?.error?.details || {};
      throw error;
    }
    const text = await resp.text();
    const error = new Error(`提交失败: ${resp.status} ${text}${requestContext}`) as HttpError;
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

export function submitUploadRequest(url, form, onProgress) {
  if (isMockMode()) {
    void url;
    void form;
    onProgress?.(1, 1);
    return Promise.resolve(submitMockUpload());
  }
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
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
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(unwrapEnvelope(xhr.response));
        return;
      }
      const message = typeof xhr.response === "object" && xhr.response
        ? (xhr.response.message || JSON.stringify(xhr.response))
        : (xhr.responseText || "");
      const error = new Error(`提交失败: ${xhr.status} ${message}`) as HttpError;
      error.status = xhr.status;
      error.url = url;
      reject(error);
    });

    xhr.addEventListener("error", () => {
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
