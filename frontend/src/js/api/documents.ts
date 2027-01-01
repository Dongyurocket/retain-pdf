import { buildApiHeaders, isMockMode } from "../config/runtime.js";
import { unwrapEnvelope } from "../job/core.js";
import {
  deleteMockDocument,
  getMockDocument,
  getMockDocumentByJobId,
  getMockDocumentList,
  patchMockDocument,
  translateMockDocument,
  type MockDocumentListResult,
  type MockDocumentPatch,
  type MockDocumentWithMedia,
} from "../mock/documents.js";
import type { JobSubmissionView } from "../../pages/home/features/library/types.js";
import { clearIdempotencyKey } from "./idempotency.js";
import { ensureRenderEngineAvailable } from "./capabilities.js";
import { submitJson, activeDerivedJobId, buildApiEndpoint } from "./http.js";
import type { WorkspaceCountsView } from "./categories.js";

export type DocumentStatusFilter = "active" | "done" | "untranslated" | "failed";
export type DocumentSortMode = "updated" | "created" | "opened" | "title" | "favorited";
export type CategoryMatchMode = "any" | "all";

/** Document record returned by documents API (media URLs + v1.2 favorites/categories included). */
export type DocumentRecord = MockDocumentWithMedia & {
  is_favorite?: boolean;
  favorited_at?: string | null;
  category_ids?: string[];
};

export interface DocumentListQuery {
  limit?: number;
  offset?: number;
  readingStatus?: string;
  tag?: string;
  collectionId?: string;
  favorite?: boolean;
  category_id?: string;
  category_ids?: string[];
  category_match?: CategoryMatchMode;
  q?: string;
  status?: DocumentStatusFilter;
  sort?: DocumentSortMode;
  include_counts?: boolean;
}

export interface DocumentListResult extends Omit<MockDocumentListResult, "documents"> {
  documents: DocumentRecord[];
  counts?: WorkspaceCountsView;
}

export async function fetchDocumentList(
  apiPrefix: string,
  {
    limit = 50,
    offset = 0,
    readingStatus = "",
    tag = "",
    collectionId = "",
    favorite,
    category_id: categoryId = "",
    category_ids: categoryIds,
    category_match: categoryMatch,
    q = "",
    status,
    sort,
    include_counts: includeCounts,
  }: DocumentListQuery = {},
): Promise<DocumentListResult> {
  if (isMockMode()) {
    return getMockDocumentList({ limit, offset, readingStatus, tag, collectionId });
  }
  const params = new URLSearchParams();
  params.set("limit", `${limit}`);
  params.set("offset", `${offset}`);
  if (`${readingStatus || ""}`.trim()) {
    params.set("reading_status", `${readingStatus}`.trim());
  }
  if (`${tag || ""}`.trim()) {
    params.set("tag", `${tag}`.trim());
  }
  if (`${collectionId || ""}`.trim()) {
    params.set("collection_id", `${collectionId}`.trim());
  }
  if (typeof favorite === "boolean") {
    params.set("favorite", favorite ? "true" : "false");
  }
  if (`${categoryId || ""}`.trim()) {
    params.set("category_id", `${categoryId}`.trim());
  }
  if (Array.isArray(categoryIds) && categoryIds.length > 0) {
    const normalizedIds = categoryIds.map((id) => `${id || ""}`.trim()).filter(Boolean);
    if (normalizedIds.length > 0) {
      params.set("category_ids", normalizedIds.join(","));
    }
  }
  if (categoryMatch === "any" || categoryMatch === "all") {
    params.set("category_match", categoryMatch);
  }
  if (`${q || ""}`.trim()) {
    params.set("q", `${q}`.trim());
  }
  if (status && `${status}`.trim()) {
    params.set("status", `${status}`.trim());
  }
  if (sort && `${sort}`.trim()) {
    params.set("sort", `${sort}`.trim());
  }
  if (typeof includeCounts === "boolean") {
    params.set("include_counts", includeCounts ? "true" : "false");
  }
  const resp = await fetch(`${buildApiEndpoint(apiPrefix, "documents")}?${params.toString()}`, {
    headers: buildApiHeaders(),
  });
  if (!resp.ok) {
    throw new Error(`读取文档库失败，请稍后重试。(${resp.status})`);
  }
  return unwrapEnvelope<DocumentListResult>(await resp.json());
}

export const listDocuments = fetchDocumentList;

// 按任意 job_id(含历史 run)直查其所属文档,后端负责解析——前端不再扫列表反查。
// 返回该文档记录或 null(job 不属于任何文档时)。
export async function fetchDocumentByJobId(
  apiPrefix: string,
  jobId: string,
): Promise<DocumentRecord | null> {
  const normalized = `${jobId || ""}`.trim();
  if (!normalized) {
    return null;
  }
  if (isMockMode()) {
    return getMockDocumentByJobId(normalized);
  }
  const params = new URLSearchParams();
  params.set("job_id", normalized);
  const resp = await fetch(`${buildApiEndpoint(apiPrefix, "documents")}?${params.toString()}`, {
    headers: buildApiHeaders(),
  });
  if (!resp.ok) {
    throw new Error(`按 job 查文档失败，请稍后重试。(${resp.status})`);
  }
  const payload = unwrapEnvelope<MockDocumentListResult>(await resp.json()) || {
    documents: [],
    total: 0,
    limit: 0,
    offset: 0,
  };
  const { documents = [] } = payload;
  return Array.isArray(documents) && documents.length ? documents[0] : null;
}

export async function fetchDocument(
  apiPrefix: string,
  documentId: string,
): Promise<DocumentRecord> {
  const normalized = `${documentId || ""}`.trim();
  if (!normalized) {
    throw new Error("缺少 document_id。");
  }
  if (isMockMode()) {
    return getMockDocument(normalized);
  }
  const resp = await fetch(buildApiEndpoint(apiPrefix, `documents/${encodeURIComponent(normalized)}`), {
    headers: buildApiHeaders(),
  });
  if (!resp.ok) {
    throw new Error(`读取文档详情失败，请稍后重试。(${resp.status})`);
  }
  return unwrapEnvelope<DocumentRecord>(await resp.json());
}

// body 支持 { title?, reading_status?, tags? };tags 是整体替换语义(传 [] 即清空)
export async function patchDocument(
  apiPrefix: string,
  documentId: string,
  payload: MockDocumentPatch = {},
): Promise<DocumentRecord> {
  const normalized = `${documentId || ""}`.trim();
  if (!normalized) {
    throw new Error("缺少 document_id。");
  }
  if (isMockMode()) {
    return patchMockDocument(normalized, payload);
  }
  const resp = await fetch(buildApiEndpoint(apiPrefix, `documents/${encodeURIComponent(normalized)}`), {
    method: "PATCH",
    headers: {
      ...buildApiHeaders(),
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
  });
  if (!resp.ok) {
    const envelope = await resp.json().catch(() => null);
    throw new Error(`${envelope?.message || "更新文档失败，请稍后重试。"}(${resp.status})`);
  }
  return unwrapEnvelope<DocumentRecord>(await resp.json());
}

// 文档级删除:删掉 document + 名下所有 job/upload/文件(后端 DELETE /documents/:id)。
// 被收藏引用时后端返回 409(force 可覆盖运行中的 job,不覆盖收藏保护)。
export async function deleteDocument(apiPrefix, documentId, { force = false } = {}) {
  const normalized = `${documentId || ""}`.trim();
  if (!normalized) {
    throw new Error("缺少 document_id。");
  }
  if (isMockMode()) {
    return deleteMockDocument(normalized);
  }
  const params = force ? "?force=true" : "";
  const resp = await fetch(
    buildApiEndpoint(apiPrefix, `documents/${encodeURIComponent(normalized)}`) + params,
    { method: "DELETE", headers: buildApiHeaders() },
  );
  if (!resp.ok) {
    const envelope = await resp.json().catch(() => null);
    const error = new Error(`${envelope?.message || "删除文档失败，请稍后重试。"}(${resp.status})`) as Error & { status?: number };
    error.status = resp.status;
    throw error;
  }
  return unwrapEnvelope(await resp.json());
}

// 对馆藏文档发起"以后再翻":复用文档已存的 upload 起 book 翻译 job。
// 后端 translate_document 会注入该文档的 upload_id 并把 workflow 归一到 book/translate,
// 前端只需带一个最小 CreateJobInput(workflow 缺省即 book)。返回 JobSubmissionView。
export async function translateDocument(
  apiPrefix: string,
  documentId: string,
  payload: Record<string, unknown> = {},
): Promise<JobSubmissionView> {
  const normalized = `${documentId || ""}`.trim();
  if (!normalized) {
    throw new Error("缺少 document_id。");
  }
  if (isMockMode()) {
    return translateMockDocument(normalized);
  }
  const url = buildApiEndpoint(apiPrefix, `documents/${encodeURIComponent(normalized)}/translate`);
  await ensureRenderEngineAvailable(payload.render);
  try {
    return await submitJson(url, payload, { idempotencyScope: `document-translate:${url}` }) as JobSubmissionView;
  } catch (error) {
    const jobId = activeDerivedJobId(error);
    if (jobId && (error as { status?: number }).status === 409) {
      clearIdempotencyKey(`document-translate:${url}`);
      return { job_id: jobId, status: "running" } as JobSubmissionView;
    }
    throw error;
  }
}
