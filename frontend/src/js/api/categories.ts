import { API_PREFIX } from "../config/api-constants.js";
import { buildApiHeaders } from "../config/runtime.js";
import { unwrapEnvelope } from "../job/core.js";
import {
  buildApiEndpoint,
  extractApiErrorCode,
  formatApiErrorMessage,
  type HttpError,
} from "./http.js";
import type { DocumentRecord } from "./documents.js";

export type CategoryColor =
  | "slate"
  | "blue"
  | "teal"
  | "green"
  | "amber"
  | "orange"
  | "rose"
  | "violet";

export const CATEGORY_COLORS: readonly CategoryColor[] = Object.freeze([
  "slate",
  "blue",
  "teal",
  "green",
  "amber",
  "orange",
  "rose",
  "violet",
] as const);

export const CATEGORY_COLOR_LABELS: Readonly<Record<CategoryColor, string>> = Object.freeze({
  slate: "石板灰",
  blue: "钴蓝",
  teal: "青碧",
  green: "松绿",
  amber: "琥珀",
  orange: "暖橙",
  rose: "玫瑰红",
  violet: "堇紫",
});

export const CATEGORY_COLOR_OPTIONS: readonly Readonly<{
  value: CategoryColor;
  label: string;
}>[] = Object.freeze(
  CATEGORY_COLORS.map((value) => Object.freeze({
    value,
    label: CATEGORY_COLOR_LABELS[value],
  })),
);

export interface CategoryRecord {
  category_id: string;
  name: string;
  color: CategoryColor;
  sort_order: number;
  document_count?: number;
  created_at: string;
  updated_at: string;
}

export interface WorkspaceStatusCounts {
  active: number;
  done: number;
  untranslated: number;
  failed: number;
}

export interface WorkspaceCountsView {
  total_count: number;
  favorite_count: number;
  uncategorized_count: number;
  status_counts: WorkspaceStatusCounts;
}

export interface CategoryListResponse extends WorkspaceCountsView {
  categories: CategoryRecord[];
}

export interface CreateCategoryInput {
  name: string;
  color?: CategoryColor;
}

export interface UpdateCategoryInput {
  name?: string;
  color?: CategoryColor;
  sort_order?: number;
}

export interface DeleteCategoryResponse {
  deleted: boolean;
  category_id: string;
  affected_documents: number;
}

export type BatchDocumentsActionType =
  | "favorite"
  | "unfavorite"
  | "add_categories"
  | "remove_categories"
  | "set_categories";

export interface BatchDocumentsActionPayload {
  document_ids: string[];
  action: BatchDocumentsActionType;
  category_ids?: string[];
}

export interface BatchDocumentsActionResponse {
  updated_count: number;
  document_ids: string[];
}

async function requestJson<T>(
  url: string,
  options: {
    method?: string;
    body?: unknown;
    fallbackError: string;
  },
): Promise<T> {
  const method = options.method || "GET";
  const hasBody = options.body !== undefined;
  const headers: Record<string, string> = {
    ...buildApiHeaders(),
    ...(hasBody ? { "Content-Type": "application/json" } : {}),
  };
  const resp = await fetch(url, {
    method,
    headers,
    ...(hasBody ? { body: JSON.stringify(options.body) } : {}),
  });

  if (!resp.ok) {
    const contentType = resp.headers.get("content-type") || "";
    let payload: any = null;
    let fallbackText = "";
    if (contentType.includes("application/json")) {
      payload = await resp.json().catch(() => null);
    } else {
      fallbackText = await resp.text().catch(() => "");
    }
    const friendly = formatApiErrorMessage(resp.status, payload, fallbackText);
    const error = new Error(friendly || `${options.fallbackError}(${resp.status})`) as HttpError;
    error.status = resp.status;
    error.url = url;
    error.payload = payload;
    error.code = extractApiErrorCode(payload) || undefined;
    error.details = payload?.error?.details || {};
    throw error;
  }

  if (resp.status === 204) {
    return {} as T;
  }
  return unwrapEnvelope<T>(await resp.json());
}

function requireNonEmptyId(value: string, label: string): string {
  const normalized = `${value || ""}`.trim();
  if (!normalized) {
    throw new Error(`缺少 ${label}。`);
  }
  return normalized;
}

export async function listCategories(
  apiPrefix = API_PREFIX,
): Promise<CategoryListResponse> {
  return requestJson<CategoryListResponse>(
    buildApiEndpoint(apiPrefix, "categories"),
    { fallbackError: "读取分类列表失败，请稍后重试。" },
  );
}

export async function createCategory(
  input: CreateCategoryInput,
  apiPrefix = API_PREFIX,
): Promise<CategoryRecord> {
  const name = `${input?.name || ""}`.trim();
  if (!name) {
    throw new Error("分类名称不能为空。");
  }
  const body: CreateCategoryInput = { name };
  if (input?.color) {
    body.color = input.color;
  }
  return requestJson<CategoryRecord>(
    buildApiEndpoint(apiPrefix, "categories"),
    {
      method: "POST",
      body,
      fallbackError: "创建分类失败，请稍后重试。",
    },
  );
}

export async function updateCategory(
  categoryId: string,
  input: UpdateCategoryInput,
  apiPrefix = API_PREFIX,
): Promise<CategoryRecord> {
  const id = requireNonEmptyId(categoryId, "category_id");
  const body: UpdateCategoryInput = {};
  if (input?.name !== undefined) {
    const trimmed = `${input.name}`.trim();
    if (!trimmed) {
      throw new Error("分类名称不能为空。");
    }
    body.name = trimmed;
  }
  if (input?.color !== undefined) {
    body.color = input.color;
  }
  if (input?.sort_order !== undefined) {
    body.sort_order = input.sort_order;
  }
  return requestJson<CategoryRecord>(
    buildApiEndpoint(apiPrefix, `categories/${encodeURIComponent(id)}`),
    {
      method: "PATCH",
      body,
      fallbackError: "更新分类失败，请稍后重试。",
    },
  );
}

export async function deleteCategory(
  categoryId: string,
  apiPrefix = API_PREFIX,
): Promise<DeleteCategoryResponse> {
  const id = requireNonEmptyId(categoryId, "category_id");
  return requestJson<DeleteCategoryResponse>(
    buildApiEndpoint(apiPrefix, `categories/${encodeURIComponent(id)}`),
    {
      method: "DELETE",
      fallbackError: "删除分类失败，请稍后重试。",
    },
  );
}

export async function setDocumentFavorite(
  documentId: string,
  isFavorite: boolean,
  apiPrefix = API_PREFIX,
): Promise<DocumentRecord> {
  const id = requireNonEmptyId(documentId, "document_id");
  return requestJson<DocumentRecord>(
    buildApiEndpoint(apiPrefix, `documents/${encodeURIComponent(id)}/favorite`),
    {
      method: "PATCH",
      body: { is_favorite: Boolean(isFavorite) },
      fallbackError: "更新收藏状态失败，请稍后重试。",
    },
  );
}

export async function setDocumentCategories(
  documentId: string,
  categoryIds: string[],
  apiPrefix = API_PREFIX,
): Promise<DocumentRecord> {
  const id = requireNonEmptyId(documentId, "document_id");
  const normalizedIds = Array.from(
    new Set(
      (Array.isArray(categoryIds) ? categoryIds : [])
        .map((item) => `${item || ""}`.trim())
        .filter(Boolean),
    ),
  );
  return requestJson<DocumentRecord>(
    buildApiEndpoint(apiPrefix, `documents/${encodeURIComponent(id)}/categories`),
    {
      method: "PUT",
      body: { category_ids: normalizedIds },
      fallbackError: "更新文档分类失败，请稍后重试。",
    },
  );
}

export async function addDocumentCategory(
  documentId: string,
  categoryId: string,
  apiPrefix = API_PREFIX,
): Promise<DocumentRecord> {
  const docId = requireNonEmptyId(documentId, "document_id");
  const catId = requireNonEmptyId(categoryId, "category_id");
  return requestJson<DocumentRecord>(
    buildApiEndpoint(
      apiPrefix,
      `documents/${encodeURIComponent(docId)}/categories/${encodeURIComponent(catId)}`,
    ),
    {
      method: "POST",
      fallbackError: "添加文档分类失败，请稍后重试。",
    },
  );
}

export async function removeDocumentCategory(
  documentId: string,
  categoryId: string,
  apiPrefix = API_PREFIX,
): Promise<DocumentRecord> {
  const docId = requireNonEmptyId(documentId, "document_id");
  const catId = requireNonEmptyId(categoryId, "category_id");
  return requestJson<DocumentRecord>(
    buildApiEndpoint(
      apiPrefix,
      `documents/${encodeURIComponent(docId)}/categories/${encodeURIComponent(catId)}`,
    ),
    {
      method: "DELETE",
      fallbackError: "移除文档分类失败，请稍后重试。",
    },
  );
}

export async function batchDocumentsAction(
  payload: BatchDocumentsActionPayload,
  apiPrefix = API_PREFIX,
): Promise<BatchDocumentsActionResponse> {
  const documentIds = Array.from(
    new Set(
      (Array.isArray(payload?.document_ids) ? payload.document_ids : [])
        .map((item) => `${item || ""}`.trim())
        .filter(Boolean),
    ),
  );
  if (documentIds.length === 0) {
    throw new Error("请至少选择一篇文档。");
  }
  const body: BatchDocumentsActionPayload = {
    document_ids: documentIds,
    action: payload.action,
  };
  if (payload.category_ids !== undefined) {
    body.category_ids = Array.from(
      new Set(
        payload.category_ids
          .map((item) => `${item || ""}`.trim())
          .filter(Boolean),
      ),
    );
  }
  return requestJson<BatchDocumentsActionResponse>(
    buildApiEndpoint(apiPrefix, "documents/batch"),
    {
      method: "POST",
      body,
      fallbackError: "批量操作失败，请稍后重试。",
    },
  );
}
