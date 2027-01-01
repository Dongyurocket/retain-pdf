import { useSyncExternalStore } from "react";
import {
  API_PREFIX,
  buildApiEndpoint,
  fetchProtected,
} from "../../composition/external.js";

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

export interface CategoryListPayload extends WorkspaceCountsView {
  categories: CategoryRecord[];
}

export interface DeleteCategoryResult {
  deleted: boolean;
  category_id: string;
  affected_documents: number;
}

export interface CategoriesApiPort {
  listCategories: () => Promise<CategoryListPayload>;
  createCategory: (input: { name: string; color?: CategoryColor }) => Promise<CategoryRecord>;
  updateCategory: (
    categoryId: string,
    input: { name?: string; color?: CategoryColor; sort_order?: number },
  ) => Promise<CategoryRecord>;
  deleteCategory: (categoryId: string) => Promise<DeleteCategoryResult>;
}

export interface OptimisticCountsDelta {
  totalDelta?: number;
  favoriteDelta?: number;
  uncategorizedDelta?: number;
  statusDeltas?: Partial<WorkspaceStatusCounts>;
  categoryDocDeltas?: Record<string, number>;
}

export interface CategoriesState {
  categories: CategoryRecord[];
  counts: WorkspaceCountsView;
  loading: boolean;
  error: string | null;
  categoryMap: Readonly<Record<string, CategoryRecord>>;
}

export interface CategoriesStore {
  subscribe: (listener: (state: CategoriesState) => void) => () => void;
  getState: () => CategoriesState;
  getSnapshot: () => CategoriesState;
  getCategoryById: (categoryId: string) => CategoryRecord | undefined;
  refreshCategories: () => Promise<CategoryRecord[]>;
  setCounts: (counts: Partial<WorkspaceCountsView>) => CategoriesState;
  createCategory: (input: { name: string; color?: CategoryColor }) => Promise<CategoryRecord>;
  updateCategory: (
    categoryId: string,
    input: { name?: string; color?: CategoryColor; sort_order?: number },
  ) => Promise<CategoryRecord>;
  deleteCategory: (categoryId: string) => Promise<DeleteCategoryResult>;
  optimisticAdjustCounts: (delta: OptimisticCountsDelta) => () => void;
}

const EMPTY_STATUS_COUNTS: WorkspaceStatusCounts = {
  active: 0,
  done: 0,
  untranslated: 0,
  failed: 0,
};

const EMPTY_COUNTS: WorkspaceCountsView = {
  total_count: 0,
  favorite_count: 0,
  uncategorized_count: 0,
  status_counts: { ...EMPTY_STATUS_COUNTS },
};

function clampCount(value: number): number {
  return Number.isFinite(value) ? Math.max(0, Math.round(value)) : 0;
}

function buildCategoryMap(categories: readonly CategoryRecord[]): Readonly<Record<string, CategoryRecord>> {
  const map: Record<string, CategoryRecord> = {};
  for (const item of categories) {
    if (item && item.category_id) {
      map[item.category_id] = item;
    }
  }
  return Object.freeze(map);
}

function normalizeCounts(
  current: WorkspaceCountsView,
  patch: Partial<WorkspaceCountsView> | null | undefined,
): WorkspaceCountsView {
  if (!patch || typeof patch !== "object") {
    return current;
  }
  const statusPatch = patch.status_counts;
  return {
    total_count: patch.total_count !== undefined
      ? clampCount(patch.total_count)
      : current.total_count,
    favorite_count: patch.favorite_count !== undefined
      ? clampCount(patch.favorite_count)
      : current.favorite_count,
    uncategorized_count: patch.uncategorized_count !== undefined
      ? clampCount(patch.uncategorized_count)
      : current.uncategorized_count,
    status_counts: {
      active: statusPatch?.active !== undefined
        ? clampCount(statusPatch.active)
        : current.status_counts.active,
      done: statusPatch?.done !== undefined
        ? clampCount(statusPatch.done)
        : current.status_counts.done,
      untranslated: statusPatch?.untranslated !== undefined
        ? clampCount(statusPatch.untranslated)
        : current.status_counts.untranslated,
      failed: statusPatch?.failed !== undefined
        ? clampCount(statusPatch.failed)
        : current.status_counts.failed,
    },
  };
}

function unwrapApiEnvelope<T>(payload: any): T {
  if (payload && typeof payload === "object" && "data" in payload) {
    return payload.data as T;
  }
  return payload as T;
}

async function requestDefaultJson<T>(
  relativePath: string,
  options: {
    method?: string;
    body?: unknown;
    fallbackError: string;
  },
): Promise<T> {
  const url = buildApiEndpoint(API_PREFIX, relativePath);
  const hasBody = options.body !== undefined;
  const resp = await fetchProtected(url, {
    method: options.method || "GET",
    headers: hasBody ? { "Content-Type": "application/json" } : {},
    ...(hasBody ? { body: JSON.stringify(options.body) } : {}),
  });
  if (!resp.ok) {
    const payload = await resp.json().catch(() => null);
    const serverMessage = payload?.error?.message || payload?.message || payload?.detail || "";
    const error = new Error(
      serverMessage ? `${serverMessage}` : `${options.fallbackError}(${resp.status})`,
    ) as Error & { status?: number };
    error.status = resp.status;
    throw error;
  }
  if (resp.status === 204) {
    return {} as T;
  }
  return unwrapApiEnvelope<T>(await resp.json());
}

function createDefaultCategoriesApiPort(): CategoriesApiPort {
  return {
    listCategories: () => requestDefaultJson<CategoryListPayload>("categories", {
      fallbackError: "读取分类列表失败，请稍后重试。",
    }),
    createCategory: (input) => requestDefaultJson<CategoryRecord>("categories", {
      method: "POST",
      body: {
        name: `${input.name || ""}`.trim(),
        ...(input.color ? { color: input.color } : {}),
      },
      fallbackError: "创建分类失败，请稍后重试。",
    }),
    updateCategory: (categoryId, input) => requestDefaultJson<CategoryRecord>(
      `categories/${encodeURIComponent(categoryId)}`,
      {
        method: "PATCH",
        body: input,
        fallbackError: "更新分类失败，请稍后重试。",
      },
    ),
    deleteCategory: (categoryId) => requestDefaultJson<DeleteCategoryResult>(
      `categories/${encodeURIComponent(categoryId)}`,
      {
        method: "DELETE",
        fallbackError: "删除分类失败，请稍后重试。",
      },
    ),
  };
}

function sortCategories(items: readonly CategoryRecord[]): CategoryRecord[] {
  return [...items].sort((a, b) => {
    const orderDiff = (a.sort_order ?? 0) - (b.sort_order ?? 0);
    if (orderDiff !== 0) {
      return orderDiff;
    }
    return `${a.created_at || ""}`.localeCompare(`${b.created_at || ""}`);
  });
}

export function createCategoriesStore(options: {
  api?: Partial<CategoriesApiPort>;
} = {}): CategoriesStore {
  const defaultApi = createDefaultCategoriesApiPort();
  const api: CategoriesApiPort = {
    listCategories: options.api?.listCategories || defaultApi.listCategories,
    createCategory: options.api?.createCategory || defaultApi.createCategory,
    updateCategory: options.api?.updateCategory || defaultApi.updateCategory,
    deleteCategory: options.api?.deleteCategory || defaultApi.deleteCategory,
  };

  let state: CategoriesState = {
    categories: [],
    counts: {
      ...EMPTY_COUNTS,
      status_counts: { ...EMPTY_STATUS_COUNTS },
    },
    loading: false,
    error: null,
    categoryMap: Object.freeze({}),
  };

  const listeners = new Set<(next: CategoriesState) => void>();

  function commit(next: CategoriesState): CategoriesState {
    state = next;
    listeners.forEach((listener) => listener(state));
    return state;
  }

  return {
    subscribe(listener) {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    getState: () => state,
    getSnapshot: () => state,
    getCategoryById(categoryId) {
      return state.categoryMap[categoryId];
    },
    async refreshCategories() {
      commit({ ...state, loading: true, error: null });
      try {
        const result = await api.listCategories();
        const categories = sortCategories(Array.isArray(result?.categories) ? result.categories : []);
        const counts = normalizeCounts(state.counts, result);
        commit({
          categories,
          counts,
          loading: false,
          error: null,
          categoryMap: buildCategoryMap(categories),
        });
        return categories;
      } catch (err) {
        const message = err instanceof Error ? err.message : "读取分类失败。";
        commit({ ...state, loading: false, error: message });
        throw err;
      }
    },
    setCounts(counts) {
      const nextCounts = normalizeCounts(state.counts, counts);
      const cur = state.counts;
      if (
        cur.total_count === nextCounts.total_count
        && cur.favorite_count === nextCounts.favorite_count
        && cur.uncategorized_count === nextCounts.uncategorized_count
        && cur.status_counts.active === nextCounts.status_counts.active
        && cur.status_counts.done === nextCounts.status_counts.done
        && cur.status_counts.untranslated === nextCounts.status_counts.untranslated
        && cur.status_counts.failed === nextCounts.status_counts.failed
      ) {
        return state;
      }
      return commit({ ...state, counts: nextCounts });
    },
    async createCategory(input) {
      const created = await api.createCategory(input);
      const filtered = state.categories.filter((item) => item.category_id !== created.category_id);
      const categories = sortCategories([...filtered, created]);
      commit({
        ...state,
        categories,
        error: null,
        categoryMap: buildCategoryMap(categories),
      });
      return created;
    },
    async updateCategory(categoryId, input) {
      const updated = await api.updateCategory(categoryId, input);
      const exists = state.categories.some((item) => item.category_id === updated.category_id);
      const nextList = exists
        ? state.categories.map((item) => (
          item.category_id === updated.category_id
            ? { ...item, ...updated }
            : item
        ))
        : [...state.categories, updated];
      const categories = sortCategories(nextList);
      commit({
        ...state,
        categories,
        error: null,
        categoryMap: buildCategoryMap(categories),
      });
      return updated;
    },
    async deleteCategory(categoryId) {
      const res = await api.deleteCategory(categoryId);
      const categories = state.categories.filter((item) => item.category_id !== categoryId);
      commit({
        ...state,
        categories,
        error: null,
        categoryMap: buildCategoryMap(categories),
      });
      return res;
    },
    optimisticAdjustCounts(delta) {
      const previousState = state;
      const nextCounts: WorkspaceCountsView = {
        total_count: clampCount(state.counts.total_count + (delta.totalDelta ?? 0)),
        favorite_count: clampCount(state.counts.favorite_count + (delta.favoriteDelta ?? 0)),
        uncategorized_count: clampCount(
          state.counts.uncategorized_count + (delta.uncategorizedDelta ?? 0),
        ),
        status_counts: {
          active: clampCount(
            state.counts.status_counts.active + (delta.statusDeltas?.active ?? 0),
          ),
          done: clampCount(
            state.counts.status_counts.done + (delta.statusDeltas?.done ?? 0),
          ),
          untranslated: clampCount(
            state.counts.status_counts.untranslated + (delta.statusDeltas?.untranslated ?? 0),
          ),
          failed: clampCount(
            state.counts.status_counts.failed + (delta.statusDeltas?.failed ?? 0),
          ),
        },
      };

      let nextCategories = state.categories;
      let nextMap = state.categoryMap;
      const catDeltas = delta.categoryDocDeltas;
      if (catDeltas && Object.keys(catDeltas).length > 0) {
        nextCategories = state.categories.map((cat) => {
          const change = catDeltas[cat.category_id];
          if (!change) {
            return cat;
          }
          return {
            ...cat,
            document_count: clampCount((cat.document_count ?? 0) + change),
          };
        });
        nextMap = buildCategoryMap(nextCategories);
      }

      commit({
        ...state,
        categories: nextCategories,
        counts: nextCounts,
        categoryMap: nextMap,
      });

      return () => {
        commit(previousState);
      };
    },
  };
}

export const categoriesStore = createCategoriesStore();

export function useCategoriesStore(
  store: CategoriesStore = categoriesStore,
): CategoriesState {
  return useSyncExternalStore(
    store.subscribe,
    store.getSnapshot,
    store.getSnapshot,
  );
}
