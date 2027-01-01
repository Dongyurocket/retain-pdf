import { useSyncExternalStore } from "react";

export const WORKSPACE_PREFS_STORAGE_KEY = "retainpdf.workspace.prefs.v1";

export type WorkspaceViewMode = "grid" | "list";
export type WorkspaceSortMode = "updated" | "created" | "opened" | "title" | "favorited";
export type WorkspaceStatusFilter = "" | "active" | "done" | "untranslated" | "failed";
export type WorkspaceCategoryMatch = "any" | "all";

export type WorkspaceScope =
  | { kind: "all" }
  | { kind: "favorites" }
  | { kind: "uncategorized" }
  | { kind: "categories"; categoryIds: string[]; match: WorkspaceCategoryMatch };

export interface WorkspacePersistedPrefs {
  sidebarCollapsed: boolean;
  viewMode: WorkspaceViewMode;
  sortMode: WorkspaceSortMode;
}

export interface WorkspaceFilterState extends WorkspacePersistedPrefs {
  activeScope: WorkspaceScope;
  statusFilter: WorkspaceStatusFilter;
  query: string;
  mobileSidebarOpen: boolean;
}

export interface WorkspaceFilterStore {
  subscribe: (listener: (state: WorkspaceFilterState) => void) => () => void;
  getState: () => WorkspaceFilterState;
  getSnapshot: () => WorkspaceFilterState;
  setSidebarCollapsed: (collapsed: boolean) => WorkspaceFilterState;
  toggleSidebarCollapsed: () => WorkspaceFilterState;
  setViewMode: (viewMode: WorkspaceViewMode) => WorkspaceFilterState;
  setSortMode: (sortMode: WorkspaceSortMode) => WorkspaceFilterState;
  setActiveScope: (scope: WorkspaceScope) => WorkspaceFilterState;
  toggleCategoryScope: (categoryId: string, multiSelect?: boolean) => WorkspaceFilterState;
  setCategoryMatch: (match: WorkspaceCategoryMatch) => WorkspaceFilterState;
  toggleStatusFilter: (status: Exclude<WorkspaceStatusFilter, "">) => WorkspaceFilterState;
  setStatusFilter: (status: WorkspaceStatusFilter) => WorkspaceFilterState;
  setQuery: (query: string) => WorkspaceFilterState;
  clearFilters: () => WorkspaceFilterState;
  setMobileSidebarOpen: (open: boolean) => WorkspaceFilterState;
}

const VALID_VIEW_MODES: readonly WorkspaceViewMode[] = ["grid", "list"];
const VALID_SORT_MODES: readonly WorkspaceSortMode[] = [
  "updated",
  "created",
  "opened",
  "title",
  "favorited",
];

const DEFAULT_PREFS: WorkspacePersistedPrefs = {
  sidebarCollapsed: false,
  viewMode: "grid",
  sortMode: "updated",
};

function resolveStorage(customStorage?: Storage | null): Storage | null {
  if (customStorage !== undefined) {
    return customStorage;
  }
  try {
    if (typeof window !== "undefined" && window.localStorage) {
      return window.localStorage;
    }
  } catch {
    // ignore restricted storage environments
  }
  return null;
}

function readPersistedPrefs(storage: Storage | null): WorkspacePersistedPrefs {
  if (!storage) {
    return { ...DEFAULT_PREFS };
  }
  try {
    const raw = storage.getItem(WORKSPACE_PREFS_STORAGE_KEY);
    if (!raw) {
      return { ...DEFAULT_PREFS };
    }
    const parsed = JSON.parse(raw) as Partial<WorkspacePersistedPrefs> | null;
    if (!parsed || typeof parsed !== "object") {
      return { ...DEFAULT_PREFS };
    }
    return {
      sidebarCollapsed: Boolean(parsed.sidebarCollapsed),
      viewMode: VALID_VIEW_MODES.includes(parsed.viewMode as WorkspaceViewMode)
        ? (parsed.viewMode as WorkspaceViewMode)
        : DEFAULT_PREFS.viewMode,
      sortMode: VALID_SORT_MODES.includes(parsed.sortMode as WorkspaceSortMode)
        ? (parsed.sortMode as WorkspaceSortMode)
        : DEFAULT_PREFS.sortMode,
    };
  } catch {
    return { ...DEFAULT_PREFS };
  }
}

function writePersistedPrefs(storage: Storage | null, state: WorkspaceFilterState): void {
  if (!storage) {
    return;
  }
  try {
    const payload: WorkspacePersistedPrefs = {
      sidebarCollapsed: state.sidebarCollapsed,
      viewMode: state.viewMode,
      sortMode: state.sortMode,
    };
    storage.setItem(WORKSPACE_PREFS_STORAGE_KEY, JSON.stringify(payload));
  } catch {
    // ignore storage quota / private mode errors
  }
}

function normalizeScope(scope: WorkspaceScope): WorkspaceScope {
  if (scope.kind !== "categories") {
    return scope;
  }
  const uniqueIds = Array.from(
    new Set(
      (Array.isArray(scope.categoryIds) ? scope.categoryIds : [])
        .map((id) => `${id || ""}`.trim())
        .filter(Boolean),
    ),
  );
  if (uniqueIds.length === 0) {
    return { kind: "all" };
  }
  return {
    kind: "categories",
    categoryIds: uniqueIds,
    match: scope.match === "all" ? "all" : "any",
  };
}

export function createWorkspaceFilterStore(options: {
  storage?: Storage | null;
} = {}): WorkspaceFilterStore {
  const storage = resolveStorage(options.storage);
  const initialPrefs = readPersistedPrefs(storage);

  let state: WorkspaceFilterState = {
    ...initialPrefs,
    activeScope: { kind: "all" },
    statusFilter: "",
    query: "",
    mobileSidebarOpen: false,
  };

  const listeners = new Set<(next: WorkspaceFilterState) => void>();

  function commit(next: WorkspaceFilterState, persist = false): WorkspaceFilterState {
    state = next;
    if (persist) {
      writePersistedPrefs(storage, state);
    }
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
    setSidebarCollapsed(collapsed) {
      const next = Boolean(collapsed);
      if (state.sidebarCollapsed === next) {
        return state;
      }
      return commit({ ...state, sidebarCollapsed: next }, true);
    },
    toggleSidebarCollapsed() {
      return commit({ ...state, sidebarCollapsed: !state.sidebarCollapsed }, true);
    },
    setViewMode(viewMode) {
      const next = VALID_VIEW_MODES.includes(viewMode) ? viewMode : "grid";
      if (state.viewMode === next) {
        return state;
      }
      return commit({ ...state, viewMode: next }, true);
    },
    setSortMode(sortMode) {
      const next = VALID_SORT_MODES.includes(sortMode) ? sortMode : "updated";
      if (state.sortMode === next) {
        return state;
      }
      return commit({ ...state, sortMode: next }, true);
    },
    setActiveScope(scope) {
      const nextScope = normalizeScope(scope);
      return commit({ ...state, activeScope: nextScope });
    },
    toggleCategoryScope(categoryId, multiSelect = false) {
      const id = `${categoryId || ""}`.trim();
      if (!id) {
        return state;
      }
      const current = state.activeScope;
      if (!multiSelect) {
        if (
          current.kind === "categories"
          && current.categoryIds.length === 1
          && current.categoryIds[0] === id
        ) {
          return commit({ ...state, activeScope: { kind: "all" } });
        }
        return commit({
          ...state,
          activeScope: { kind: "categories", categoryIds: [id], match: "any" },
        });
      }

      if (current.kind === "categories") {
        const exists = current.categoryIds.includes(id);
        const nextIds = exists
          ? current.categoryIds.filter((item) => item !== id)
          : [...current.categoryIds, id];
        return commit({
          ...state,
          activeScope: nextIds.length > 0
            ? { kind: "categories", categoryIds: nextIds, match: current.match }
            : { kind: "all" },
        });
      }

      return commit({
        ...state,
        activeScope: { kind: "categories", categoryIds: [id], match: "any" },
      });
    },
    setCategoryMatch(match) {
      if (state.activeScope.kind !== "categories") {
        return state;
      }
      const nextMatch: WorkspaceCategoryMatch = match === "all" ? "all" : "any";
      if (state.activeScope.match === nextMatch) {
        return state;
      }
      return commit({
        ...state,
        activeScope: {
          ...state.activeScope,
          match: nextMatch,
        },
      });
    },
    toggleStatusFilter(status) {
      const nextStatus: WorkspaceStatusFilter = state.statusFilter === status ? "" : status;
      return commit({ ...state, statusFilter: nextStatus });
    },
    setStatusFilter(status) {
      if (state.statusFilter === status) {
        return state;
      }
      return commit({ ...state, statusFilter: status });
    },
    setQuery(query) {
      const next = `${query ?? ""}`;
      if (state.query === next) {
        return state;
      }
      return commit({ ...state, query: next });
    },
    clearFilters() {
      return commit({
        ...state,
        activeScope: { kind: "all" },
        statusFilter: "",
        query: "",
      });
    },
    setMobileSidebarOpen(open) {
      const next = Boolean(open);
      if (state.mobileSidebarOpen === next) {
        return state;
      }
      return commit({ ...state, mobileSidebarOpen: next });
    },
  };
}

export const workspaceFilterStore = createWorkspaceFilterStore();

export function useWorkspaceFilterStore(
  store: WorkspaceFilterStore = workspaceFilterStore,
): WorkspaceFilterState {
  return useSyncExternalStore(
    store.subscribe,
    store.getSnapshot,
    store.getSnapshot,
  );
}
