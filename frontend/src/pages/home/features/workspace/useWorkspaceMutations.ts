import { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import {
  addDocumentCategory,
  batchDocumentsAction,
  isMockMode,
  removeDocumentCategory,
  setDocumentFavorite,
} from "../../composition/external.js";
import type { HomeServices } from "../../composition/types.js";
import type { LibraryCardItem } from "../library/types.js";
import { categoriesStore } from "./categories-store.js";
import { workspaceFilterStore } from "./workspace-filter-store.js";

function normalizeIds(raw: unknown): string[] {
  if (!Array.isArray(raw)) return [];
  const seen = new Set<string>();
  const out: string[] = [];
  for (const value of raw) {
    const id = `${value || ""}`.trim();
    if (id && !seen.has(id)) {
      seen.add(id);
      out.push(id);
    }
  }
  return out;
}

export function useWorkspaceMutations(services: HomeServices) {
  const actions = services.library.actions;
  const [fadingIds, setFadingIds] = useState<ReadonlySet<string>>(() => new Set());
  const timersRef = useRef<Map<string, ReturnType<typeof setTimeout>>>(new Map());

  useEffect(() => () => {
    for (const timer of timersRef.current.values()) {
      clearTimeout(timer);
    }
    timersRef.current.clear();
  }, []);

  const scheduleFadeReload = useCallback((documentId: string) => {
    const existing = timersRef.current.get(documentId);
    if (existing) clearTimeout(existing);
    setFadingIds((prev) => {
      const next = new Set(prev);
      next.add(documentId);
      return next;
    });
    const timer = setTimeout(() => {
      timersRef.current.delete(documentId);
      setFadingIds((prev) => {
        if (!prev.has(documentId)) return prev;
        const next = new Set(prev);
        next.delete(documentId);
        return next;
      });
      void services.features.recentJobsFeature?.loadRecentJobs({
        reset: true,
        silent: true,
        preservePage: true,
      });
    }, 250);
    timersRef.current.set(documentId, timer);
  }, [services]);

  const cancelFade = useCallback((documentId: string) => {
    const existing = timersRef.current.get(documentId);
    if (existing) {
      clearTimeout(existing);
      timersRef.current.delete(documentId);
    }
    setFadingIds((prev) => {
      if (!prev.has(documentId)) return prev;
      const next = new Set(prev);
      next.delete(documentId);
      return next;
    });
  }, []);

  const toggleFavorite = useCallback(async (
    target: LibraryCardItem | string,
    nextFavorite: boolean,
  ) => {
    const documentId = typeof target === "string"
      ? target.trim()
      : `${target?.document_id || ""}`.trim();
    if (!documentId) return;

    const items = (services.library.recentJobsStore.getSnapshot()?.items || []) as LibraryCardItem[];
    const currentItem = typeof target === "object" && target
      ? target
      : items.find((row) => `${row?.document_id || ""}`.trim() === documentId);
    const prevFavorite = Boolean(currentItem?.is_favorite);
    const prevFavoritedAt = currentItem?.favorited_at ?? null;
    if (prevFavorite === nextFavorite) return;

    const optimisticFavoritedAt = nextFavorite ? new Date().toISOString() : null;
    actions.patchDocumentItem?.(documentId, {
      is_favorite: nextFavorite,
      favorited_at: optimisticFavoritedAt,
    });
    const rollbackCounts = categoriesStore.optimisticAdjustCounts({
      favoriteDelta: nextFavorite ? 1 : -1,
    });

    const scope = workspaceFilterStore.getState().activeScope;
    const leavingFavoritesView = !nextFavorite && scope.kind === "favorites";
    if (leavingFavoritesView) {
      scheduleFadeReload(documentId);
    }

    try {
      if (!isMockMode()) {
        const updated = await setDocumentFavorite(documentId, nextFavorite);
        actions.patchDocumentItem?.(documentId, {
          is_favorite: Boolean(updated?.is_favorite ?? nextFavorite),
          favorited_at: updated?.favorited_at ?? optimisticFavoritedAt,
          ...(Array.isArray(updated?.category_ids) ? { category_ids: updated.category_ids } : {}),
        });
      }
      if (leavingFavoritesView) {
        toast("已取消收藏", {
          action: {
            label: "撤销",
            onClick: () => {
              cancelFade(documentId);
              void toggleFavorite(documentId, true);
            },
          },
        });
      }
    } catch (err: any) {
      cancelFade(documentId);
      rollbackCounts();
      actions.patchDocumentItem?.(documentId, {
        is_favorite: prevFavorite,
        favorited_at: prevFavoritedAt,
      });
      toast.error(err?.message || "更新收藏状态失败，请稍后重试");
    }
  }, [actions, cancelFade, scheduleFadeReload, services]);

  const toggleCategory = useCallback(async (
    target: LibraryCardItem | string,
    categoryId: string,
    nextChecked: boolean,
  ) => {
    const documentId = typeof target === "string"
      ? target.trim()
      : `${target?.document_id || ""}`.trim();
    const catId = `${categoryId || ""}`.trim();
    if (!documentId || !catId) return;

    const items = (services.library.recentJobsStore.getSnapshot()?.items || []) as LibraryCardItem[];
    const currentItem = typeof target === "object" && target
      ? target
      : items.find((row) => `${row?.document_id || ""}`.trim() === documentId);
    const prevCategoryIds = normalizeIds(currentItem?.category_ids);
    const hadCategory = prevCategoryIds.includes(catId);
    if (hadCategory === nextChecked) return;

    const nextCategoryIds = nextChecked
      ? [...prevCategoryIds, catId]
      : prevCategoryIds.filter((id) => id !== catId);

    const wasUncategorized = prevCategoryIds.length === 0;
    const isNowUncategorized = nextCategoryIds.length === 0;
    const uncategorizedDelta = (isNowUncategorized ? 1 : 0) - (wasUncategorized ? 1 : 0);

    actions.patchDocumentItem?.(documentId, { category_ids: nextCategoryIds });
    const rollbackCounts = categoriesStore.optimisticAdjustCounts({
      uncategorizedDelta,
      categoryDocDeltas: { [catId]: nextChecked ? 1 : -1 },
    });

    const scope = workspaceFilterStore.getState().activeScope;
    const leavingCategoryView = (
      (!nextChecked && scope.kind === "categories" && scope.categoryIds.includes(catId) && (scope.categoryIds.length === 1 || scope.match === "all"))
      || (nextChecked && scope.kind === "uncategorized")
    );
    if (leavingCategoryView) {
      scheduleFadeReload(documentId);
    }

    try {
      if (!isMockMode()) {
        const updated = nextChecked
          ? await addDocumentCategory(documentId, catId)
          : await removeDocumentCategory(documentId, catId);
        if (Array.isArray(updated?.category_ids)) {
          actions.patchDocumentItem?.(documentId, { category_ids: updated.category_ids });
        }
      }
      if (leavingCategoryView) {
        const catName = categoriesStore.getCategoryById(catId)?.name || "分类";
        toast(nextChecked ? `已加入「${catName}」` : `已从「${catName}」移除`, {
          action: {
            label: "撤销",
            onClick: () => {
              cancelFade(documentId);
              void toggleCategory(documentId, catId, !nextChecked);
            },
          },
        });
      }
    } catch (err: any) {
      cancelFade(documentId);
      rollbackCounts();
      actions.patchDocumentItem?.(documentId, { category_ids: prevCategoryIds });
      toast.error(err?.message || "更新分类标签失败，请稍后重试");
    }
  }, [actions, cancelFade, scheduleFadeReload, services]);

  const batchFavorite = useCallback(async (documentIds: string[], favorite: boolean) => {
    const ids = normalizeIds(documentIds);
    if (!ids.length) return;
    const items = (services.library.recentJobsStore.getSnapshot()?.items || []) as LibraryCardItem[];
    const snapshots = ids.map((id) => {
      const row = items.find((item) => `${item?.document_id || ""}`.trim() === id);
      return { id, prev: Boolean(row?.is_favorite), prevAt: row?.favorited_at ?? null };
    });
    const optimisticAt = favorite ? new Date().toISOString() : null;
    for (const { id } of snapshots) {
      actions.patchDocumentItem?.(id, { is_favorite: favorite, favorited_at: optimisticAt });
    }
    try {
      if (!isMockMode()) {
        await batchDocumentsAction({
          document_ids: ids,
          action: favorite ? "favorite" : "unfavorite",
        });
        void categoriesStore.refreshCategories();
      }
      toast.success(favorite ? `已收藏 ${ids.length} 篇文档` : `已取消收藏 ${ids.length} 篇文档`);
      if (!favorite && workspaceFilterStore.getState().activeScope.kind === "favorites") {
        void services.features.recentJobsFeature?.loadRecentJobs({
          reset: true,
          silent: true,
          preservePage: true,
        });
      }
    } catch (err: any) {
      for (const { id, prev, prevAt } of snapshots) {
        actions.patchDocumentItem?.(id, { is_favorite: prev, favorited_at: prevAt });
      }
      toast.error(err?.message || "批量更新收藏失败，请稍后重试");
    }
  }, [actions, services]);

  const batchToggleCategory = useCallback(async (
    documentIds: string[],
    categoryId: string,
    action: "add" | "remove",
  ) => {
    const ids = normalizeIds(documentIds);
    const catId = `${categoryId || ""}`.trim();
    if (!ids.length || !catId) return;
    const items = (services.library.recentJobsStore.getSnapshot()?.items || []) as LibraryCardItem[];
    const snapshots = ids.map((id) => {
      const row = items.find((item) => `${item?.document_id || ""}`.trim() === id);
      return { id, prevIds: normalizeIds(row?.category_ids) };
    });
    for (const { id, prevIds } of snapshots) {
      const nextIds = action === "add"
        ? (prevIds.includes(catId) ? prevIds : [...prevIds, catId])
        : prevIds.filter((c) => c !== catId);
      actions.patchDocumentItem?.(id, { category_ids: nextIds });
    }
    try {
      if (!isMockMode()) {
        await batchDocumentsAction({
          document_ids: ids,
          action: action === "add" ? "add_categories" : "remove_categories",
          category_ids: [catId],
        });
        void categoriesStore.refreshCategories();
      }
      const catName = categoriesStore.getCategoryById(catId)?.name || "分类";
      toast.success(
        action === "add"
          ? `已为 ${ids.length} 篇文档添加「${catName}」`
          : `已从 ${ids.length} 篇文档移除「${catName}」`,
      );
      void services.features.recentJobsFeature?.loadRecentJobs({
        reset: true,
        silent: true,
        preservePage: true,
      });
    } catch (err: any) {
      for (const { id, prevIds } of snapshots) {
        actions.patchDocumentItem?.(id, { category_ids: prevIds });
      }
      toast.error(err?.message || "批量更新分类失败，请稍后重试");
    }
  }, [actions, services]);

  const deleteCategoryAndReload = useCallback(async (categoryId: string, categoryName: string) => {
    try {
      await categoriesStore.deleteCategory(categoryId);
      const scope = workspaceFilterStore.getState().activeScope;
      if (scope.kind === "categories" && scope.categoryIds.includes(categoryId)) {
        const remaining = scope.categoryIds.filter((id) => id !== categoryId);
        workspaceFilterStore.setActiveScope(
          remaining.length > 0
            ? { kind: "categories", categoryIds: remaining, match: scope.match }
            : { kind: "all" },
        );
      }
      // Patch loaded items locally so deleted category pills disappear immediately
      const items = (services.library.recentJobsStore.getSnapshot()?.items || []) as LibraryCardItem[];
      for (const item of items) {
        const docId = `${item?.document_id || ""}`.trim();
        const catIds = normalizeIds(item?.category_ids);
        if (docId && catIds.includes(categoryId)) {
          actions.patchDocumentItem?.(docId, {
            category_ids: catIds.filter((id) => id !== categoryId),
          });
        }
      }
      toast.success(`已删除分类「${categoryName}」（文档已全部保留）`);
      void services.features.recentJobsFeature?.loadRecentJobs({
        reset: true,
        silent: true,
        preservePage: true,
      });
    } catch (err: any) {
      toast.error(err?.message || "删除分类失败，请稍后重试");
    }
  }, [actions, services]);

  return {
    fadingIds,
    toggleFavorite,
    toggleCategory,
    batchFavorite,
    batchToggleCategory,
    deleteCategoryAndReload,
  };
}
