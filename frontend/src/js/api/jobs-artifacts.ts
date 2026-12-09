import { buildApiHeaders, isMockMode } from "../config/runtime.js";
import { unwrapEnvelope } from "../job/core.js";
import {
  getMockJobArtifactsManifest,
  getMockJobMarkdown,
} from "../mock/index.js";
import { buildJobDetailEndpoint, fetchProtected } from "./http.js";
import { API_PREFIX } from "../config/api-constants.js";

export const JOB_EXPORTS = [
  { kind: "pdf", label: "译文 PDF", suffix: ".pdf", keys: ["translated_pdf", "pdf"] },
  { kind: "side-by-side", label: "双栏对照 PDF", suffix: ".compare.pdf", keys: ["translated_pdf", "pdf"] },
  { kind: "markdown-zip", label: "双语 Markdown ZIP", suffix: ".markdown.zip", keys: ["markdown_bundle_zip", "markdown_raw"] },
  { kind: "bundle", label: "整包 ZIP", suffix: ".zip", keys: ["translated_pdf", "pdf"] },
  { kind: "normalized-document", label: "归一化 JSON", suffix: ".normalized.json", keys: ["normalized_document_json"] },
  { kind: "normalization-report", label: "归一化报告", suffix: ".normalization-report.json", keys: ["normalization_report_json"] },
];

export function buildJobArtifactUrl(jobId: string, kind: string, apiPrefix = API_PREFIX) {
  const path = {
    pdf: "pdf", "side-by-side": "pdf/side-by-side", bundle: "download",
    "markdown-zip": "artifacts/markdown_bundle_zip",
    "normalized-document": "normalized-document", "normalization-report": "normalization-report",
  }[kind];
  if (!path) throw new Error(`未知导出类型：${kind}`);
  return `${buildJobDetailEndpoint(jobId, apiPrefix)}/${path}`;
}

export const fetchJobSideBySide = (jobId: string, apiPrefix = API_PREFIX) =>
  fetchProtected(buildJobArtifactUrl(jobId, "side-by-side", apiPrefix));
export const fetchJobBundle = (jobId: string, apiPrefix = API_PREFIX) =>
  fetchProtected(buildJobArtifactUrl(jobId, "bundle", apiPrefix));
export const fetchJobNormalizedDocument = (jobId: string, apiPrefix = API_PREFIX) =>
  fetchProtected(buildJobArtifactUrl(jobId, "normalized-document", apiPrefix));
export const fetchJobNormalizationReport = (jobId: string, apiPrefix = API_PREFIX) =>
  fetchProtected(buildJobArtifactUrl(jobId, "normalization-report", apiPrefix));


export async function fetchJobArtifactsManifest(jobId, apiPrefix) {
  if (isMockMode()) {
    void jobId;
    void apiPrefix;
    return getMockJobArtifactsManifest();
  }
  const resp = await fetchProtected(`${buildJobDetailEndpoint(jobId, apiPrefix)}/artifacts-manifest`);
  if (!resp.ok) {
    if (resp.status === 404) {
      return { items: [] };
    }
    throw new Error(`读取产物清单失败，请稍后重试。(${resp.status})`);
  }
  return unwrapEnvelope(await resp.json());
}

export async function fetchJobMarkdown(jobId, apiPrefix) {
  if (isMockMode()) {
    void jobId;
    void apiPrefix;
    return getMockJobMarkdown();
  }
  const resp = await fetch(`${buildJobDetailEndpoint(jobId, apiPrefix)}/markdown`, {
    headers: buildApiHeaders(),
  });
  if (!resp.ok) {
    if (resp.status === 404) {
      return null;
    }
    throw new Error(`读取 Markdown 失败，请稍后重试。(${resp.status})`);
  }
  return unwrapEnvelope(await resp.json());
}

export async function fetchJobMarkdownDocument(jobId, apiPrefix) {
  if (isMockMode()) {
    void jobId;
    void apiPrefix;
    return getMockJobMarkdown();
  }
  const resp = await fetch(`${buildJobDetailEndpoint(jobId, apiPrefix)}/markdown/document`, {
    headers: buildApiHeaders(),
  });
  if (!resp.ok) {
    if (resp.status === 404) {
      return null;
    }
    throw new Error(`读取结构化 Markdown 失败，请稍后重试。(${resp.status})`);
  }
  return unwrapEnvelope(await resp.json());
}
