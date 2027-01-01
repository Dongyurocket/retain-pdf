// 单一「任务历史工作台」根组件（RetainPDF Lite v1.2）。
//
// 架构要点：
// - 以 WorkspaceShell（左侧轻量化导航栏 + 右侧一体化顶栏 + 条件式底部批量条）承载全部文档浏览与筛选；
// - 保留既有 DOM 契约 ID（#library-view、#recent-jobs-scroll-body、#recent-jobs-summary、
//   #recent-jobs-empty、#library-grid、#recent-jobs-list、#library-search-input、
//   #library-add-pdf-btn、#app-settings-btn）；
// - 真实后端模式下所有筛选/排序/搜索/计数直连 GET /api/v1/documents + GET /api/v1/categories，
//   Mock 模式下自动走本地客户端筛选与本地计数回退。

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";
import { useStoreSnapshot } from "../../../../../shared/react/use-store.js";
import { EmptyState } from "../../../../../shared/icons/EmptyState.jsx";
import { ConfirmActionDialog } from "../../../../../shared/react/ConfirmActionDialog.jsx";
import { useHomeServices } from "../../../home-services-context.js";
import { useDialogState } from "../../../state/use-dialog-state.js";
import { BookCard, buildDefaultBookCardActions } from "../shell/BookCard.jsx";
import { BookListRow } from "../shell/BookListRow.jsx";
import { LibraryPagination } from "./LibraryPagination.jsx";
import { useHomeReturnRestore } from "./useHomeReturnRestore.js";
import type { LibraryCardItem } from "../types.js";
import { WorkspaceShell } from "../../workspace/WorkspaceShell.jsx";
import {
  useWorkspaceFilterStore,
  workspaceFilterStore,
  type WorkspaceScope,
  type WorkspaceSortMode,
  type WorkspaceStatusFilter,
} from "../../workspace/workspace-filter-store.js";
import {
  categoriesStore,
  useCategoriesStore,
  type CategoryRecord,
  type WorkspaceCountsView,
} from "../../workspace/categories-store.js";
import { useWorkspaceMutations } from "../../workspace/useWorkspaceMutations.js";
import {
  buildRecentJobsSummaryViewModel,
  HOME_LOADING_STATES,
  isLibraryOnlyItem,
  isMockMode,
  isRecentJobActive,
} from "../../../composition/external.js";

/** 每页条数:与 recent-jobs 引擎 RECENT_JOBS_PAGE_SIZE 保持一致(24)。 */
export const LIBRARY_PAGE_SIZE = 24;

function statusOfItem(item: LibraryCardItem): "active" | "done" | "untranslated" | "failed" {
  if (isLibraryOnlyItem(item)) return "untranslated";
  if (isRecentJobActive(item)) return "active";
  const s = `${item.status || ""}`.trim().toLowerCase();
  if (s === "succeeded") return "done";
  if (s === "failed" || s === "canceled" || s === "cancelled") return "failed";
  return "untranslated";
}

function matchesClientFilters(
  item: LibraryCardItem,
  scope: WorkspaceScope,
  statusFilter: WorkspaceStatusFilter,
  query: string,
): boolean {
  if (statusFilter && statusOfItem(item) !== statusFilter) {
    return false;
  }
  const catIds = Array.isArray(item.category_ids) ? item.category_ids : [];
  if (scope.kind === "favorites" && !item.is_favorite) {
    return false;
  }
  if (scope.kind === "uncategorized" && catIds.length > 0) {
    return false;
  }
  if (scope.kind === "categories" && scope.categoryIds.length > 0) {
    const matched = scope.match === "all"
      ? scope.categoryIds.every((id) => catIds.includes(id))
      : scope.categoryIds.some((id) => catIds.includes(id));
    if (!matched) return false;
  }
  const trimmed = query.trim().toLowerCase();
  if (trimmed) {
    const haystack = `${item.title || ""} ${item.display_name || ""} ${item.source_file_name || ""}`.toLowerCase();
    if (!haystack.includes(trimmed)) return false;
  }
  return true;
}

function sortClientItems(items: LibraryCardItem[], sortMode: WorkspaceSortMode): LibraryCardItem[] {
  const arr = [...items];
  const desc = (key: keyof LibraryCardItem) => (a: LibraryCardItem, b: LibraryCardItem) =>
    `${b?.[key] || ""}`.localeCompare(`${a?.[key] || ""}`);
  switch (sortMode) {
    case "created":
      return arr.sort(desc("added_at"));
    case "opened":
      return arr.sort(desc("last_opened_at"));
    case "favorited":
      return arr.sort(desc("favorited_at"));
    case "title":
      return arr.sort((a, b) =>
        `${a?.title || a?.display_name || ""}`.localeCompare(`${b?.title || b?.display_name || ""}`, "zh-CN"),
      );
    case "updated":
    default:
      return arr.sort(desc("updated_at"));
  }
}

function computeLocalCounts(items: LibraryCardItem[]): WorkspaceCountsView {
  const statusCounts = { active: 0, done: 0, untranslated: 0, failed: 0 };
  let favoriteCount = 0;
  let uncategorizedCount = 0;
  for (const item of items) {
    statusCounts[statusOfItem(item)] += 1;
    if (item.is_favorite) favoriteCount += 1;
    const catIds = Array.isArray(item.category_ids) ? item.category_ids : [];
    if (catIds.length === 0) uncategorizedCount += 1;
  }
  return {
    total_count: items.length,
    favorite_count: favoriteCount,
    uncategorized_count: uncategorizedCount,
    status_counts: statusCounts,
  };
}

const EMPTY_SNAPSHOT: Record<string, any> = Object.freeze({});
const EMPTY_DIALOG_SNAPSHOT = Object.freeze({ open: false, payload: null });

const FALLBACK_EMPTY_STORE = Object.freeze({
  getSnapshot: () => EMPTY_SNAPSHOT,
  subscribe: () => () => {},
});

const FALLBACK_DIALOG_STORE = Object.freeze({
  getState: () => EMPTY_DIALOG_SNAPSHOT,
  subscribe: () => () => {},
  open: () => {},
  close: () => {},
});

export function RecentJobsLibrary({ batchMode: controlledBatchMode, onBatchModeChange }: any = {}) {
  const services = useHomeServices();
  const { viewPort, recentJobsStore, actions } = services.library;

  const recentJobs = useStoreSnapshot(recentJobsStore);
  const homeState = useStoreSnapshot(services.stores?.homeState || FALLBACK_EMPTY_STORE);
  const view = useStoreSnapshot(viewPort.store);
  const settingsDialogState = useDialogState((services.settingsHub?.dialogStore || FALLBACK_DIALOG_STORE) as any);
  const dialogState = useStoreSnapshot(services.stores?.dialog || FALLBACK_EMPTY_STORE);
  const appUpdateState = useStoreSnapshot(services.appUpdate?.view?.store || FALLBACK_EMPTY_STORE);
  const credentialsViewState = useStoreSnapshot(services.stores?.credentialsView || FALLBACK_EMPTY_STORE);

  const filterState = useWorkspaceFilterStore();
  const { viewMode, sortMode, activeScope, statusFilter, query } = filterState;
  const { categoryMap } = useCategoriesStore();

  const {
    fadingIds,
    toggleFavorite,
    toggleCategory,
    batchFavorite,
    batchToggleCategory,
    deleteCategoryAndReload,
  } = useWorkspaceMutations(services);

  const scrollBodyRef = useRef<HTMLDivElement | null>(null);

  // 批量选择：统一为单一真相
  const isControlledBatch = typeof controlledBatchMode === "boolean";
  const [uncontrolledBatchMode, setUncontrolledBatchMode] = useState(false);
  const batchMode = isControlledBatch ? controlledBatchMode : uncontrolledBatchMode;
  const [selectedIds, setSelectedIds] = useState(() => new Set<string>());
  const [batchBusy, setBatchBusy] = useState(false);
  const [refreshing, setRefreshing] = useState(false);

  // 自定义确认弹窗（彻底替换原生 window.confirm）
  const [confirmBatchDeleteOpen, setConfirmBatchDeleteOpen] = useState(false);
  const [pendingDeleteItem, setPendingDeleteItem] = useState<LibraryCardItem | null>(null);
  const [pendingDeleteCategory, setPendingDeleteCategory] = useState<CategoryRecord | null>(null);

  const mock = isMockMode();

  // 初始化拉取分类标签与侧栏计数
  useEffect(() => {
    if (mock) return;
    void categoriesStore.refreshCategories().catch(() => {});
  }, [mock]);

  // 将搜索词同步到 viewPort（驱动防抖服务端检索）
  const prevQueryRef = useRef(query);
  useEffect(() => {
    if (prevQueryRef.current === query) return;
    prevQueryRef.current = query;
    viewPort.store.actions.setQuery(query);
    viewPort.handlersRef.current.onSearch?.(query);
  }, [query, viewPort]);

  // 视图范围 / 状态 / 排序变化时触发服务端重载（跳过首次挂载重复请求）
  const filterKey = useMemo(
    () => JSON.stringify({ activeScope, statusFilter, sortMode }),
    [activeScope, statusFilter, sortMode],
  );
  const prevFilterKeyRef = useRef(filterKey);
  useEffect(() => {
    if (prevFilterKeyRef.current === filterKey) return;
    prevFilterKeyRef.current = filterKey;
    setSelectedIds(new Set());
    if (mock) return;
    void services.features.recentJobsFeature?.loadRecentJobs({
      reset: true,
      silent: true,
    });
  }, [filterKey, mock, services]);

  const setBatchMode = useCallback((next: boolean) => {
    const normalized = Boolean(next);
    if (!isControlledBatch) {
      setUncontrolledBatchMode(normalized);
    }
    if (!normalized) {
      setSelectedIds(new Set());
    }
    onBatchModeChange?.(normalized);
  }, [isControlledBatch, onBatchModeChange]);

  useEffect(() => {
    if (!batchMode) {
      setSelectedIds(new Set());
      return undefined;
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !event.defaultPrevented) {
        setBatchMode(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [batchMode, setBatchMode]);

  useEffect(() => () => {
    onBatchModeChange?.(false);
  }, [onBatchModeChange]);

  const toggleSelect = useCallback((documentId: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(documentId)) next.delete(documentId);
      else next.add(documentId);
      return next;
    });
  }, []);

  const handleRefresh = useCallback(async () => {
    if (refreshing) return;
    setRefreshing(true);
    try {
      await Promise.all([
        actions.refresh(),
        mock ? Promise.resolve() : categoriesStore.refreshCategories().catch(() => {}),
      ]);
    } catch (err: any) {
      toast.error(err?.message || "刷新失败，请稍后重试");
    } finally {
      setRefreshing(false);
    }
  }, [actions, mock, refreshing]);

  const items: LibraryCardItem[] = Array.isArray(recentJobs.items) ? recentJobs.items : [];

  // Mock 模式本地同步计数，真实模式以服务端 counts 为准
  useEffect(() => {
    if (!mock) return;
    categoriesStore.setCounts(computeLocalCounts(items));
  }, [items, mock]);

  const visibleItems = useMemo(() => {
    if (!mock) return items;
    const filtered = items.filter((item) => matchesClientFilters(item, activeScope, statusFilter, query));
    return sortClientItems(filtered, sortMode);
  }, [items, mock, activeScope, statusFilter, query, sortMode]);

  const selectableIds = useMemo(
    () => visibleItems.map((item) => `${item.document_id || ""}`.trim()).filter(Boolean),
    [visibleItems],
  );

  const selectedItems = useMemo(
    () => visibleItems.filter((item) => selectedIds.has(`${item.document_id || ""}`.trim())),
    [visibleItems, selectedIds],
  );

  const allSelected = selectableIds.length > 0 && selectableIds.every((id) => selectedIds.has(id));
  const allFavorited = selectedItems.length > 0 && selectedItems.every((item) => Boolean(item.is_favorite));

  const selectedCategoryCounts = useMemo(() => {
    const map: Record<string, number> = {};
    for (const item of selectedItems) {
      const catIds = Array.isArray(item.category_ids) ? item.category_ids : [];
      for (const id of catIds) {
        map[id] = (map[id] || 0) + 1;
      }
    }
    return map;
  }, [selectedItems]);

  const handleSelectAllToggle = useCallback(() => {
    setSelectedIds(allSelected ? new Set() : new Set(selectableIds));
  }, [allSelected, selectableIds]);

  const executeBatchDelete = useCallback(async () => {
    const ids = [...selectedIds];
    if (!ids.length || batchBusy) return;
    setBatchBusy(true);
    try {
      const { confirmed, failed } = await actions.deleteDocuments(ids);
      if (failed === 0) toast.success(`已删除 ${confirmed} 篇文档`);
      else if (confirmed > 0) toast.warning(`已删除 ${confirmed} 篇，${failed} 篇失败`);
      else toast.error("删除失败，请稍后重试");
      setBatchMode(false);
      if (!mock) {
        void categoriesStore.refreshCategories().catch(() => {});
      }
    } catch (err: any) {
      toast.error(err?.message || "删除失败，请稍后重试");
    } finally {
      setBatchBusy(false);
    }
  }, [actions, batchBusy, mock, selectedIds, setBatchMode]);

  const executeSingleDelete = useCallback(async () => {
    if (!pendingDeleteItem) return;
    const docId = `${pendingDeleteItem.document_id || ""}`.trim();
    const jobId = `${pendingDeleteItem.job_id || ""}`.trim();
    try {
      if (docId) {
        await actions.deleteDocument(docId);
      } else if (jobId) {
        await actions.deleteJob(jobId);
      }
      toast.success("已删除文档");
      if (!mock) {
        void categoriesStore.refreshCategories().catch(() => {});
      }
    } catch (err: any) {
      toast.error(err?.message || "删除失败，请稍后重试");
    }
  }, [actions, mock, pendingDeleteItem]);

  const handleSelectCategoryFilter = useCallback((categoryId: string) => {
    workspaceFilterStore.setActiveScope({
      kind: "categories",
      categoryIds: [categoryId],
      match: "any",
    });
  }, []);

  const handleRequestDeleteItem = useCallback((target: LibraryCardItem) => {
    setPendingDeleteItem(target);
  }, []);

  const hasActiveFilters = Boolean(
    query.trim()
    || statusFilter
    || activeScope.kind !== "all",
  );

  const hasItems = visibleItems.length > 0;
  const isLoading = homeState.recentJobsLoadingState === HOME_LOADING_STATES.LOADING;
  const isErrorState = !hasItems
    && (homeState.recentJobsLoadingState === HOME_LOADING_STATES.ERROR || view.mode === "error");

  const mode = hasItems ? "list" : (isLoading ? "loading" : (isErrorState ? "error" : "empty"));
  const loadMoreLoading = hasItems && isLoading;
  const errorMessage = view.mode === "error" && view.message
    ? view.message
    : (homeState.recentJobsError || "加载任务列表失败");

  const summary = buildRecentJobsSummaryViewModel(recentJobs.invocationSummary, visibleItems);

  const total = mock
    ? visibleItems.length
    : Math.max(0, Number(recentJobs.total) || visibleItems.length);
  const currentPage = Math.max(1, Number(recentJobs.currentPage) || 1);
  const totalPages = Math.max(1, Math.ceil(total / LIBRARY_PAGE_SIZE));
  const safeCurrentPage = Math.min(currentPage, totalPages);

  useHomeReturnRestore(hasItems || mode === "empty" || mode === "error");

  function handlePageChange(nextPage: number) {
    const page = Math.max(1, Math.min(totalPages, Number(nextPage) || 1));
    if (page === currentPage) return;
    viewPort.handlersRef.current.onPageChange?.(page);
    if (scrollBodyRef.current) {
      scrollBodyRef.current.scrollTop = 0;
    }
  }

  const settingsHasAlert = Boolean(
    appUpdateState?.status === "available"
    || credentialsViewState?.needsSetup,
  );

  const activeFilterSummary = useMemo(() => {
    const parts: string[] = [];
    if (activeScope.kind === "favorites") parts.push("收藏夹");
    else if (activeScope.kind === "uncategorized") parts.push("未分类");
    else if (activeScope.kind === "categories") {
      const names = activeScope.categoryIds.map((id) => categoryMap[id]?.name || id);
      if (names.length) parts.push(`分类：${names.join("、")}`);
    }
    if (statusFilter) {
      const labels: Record<string, string> = {
        active: "翻译中",
        done: "已完成",
        untranslated: "未翻译",
        failed: "失败",
      };
      parts.push(`状态：${labels[statusFilter] || statusFilter}`);
    }
    if (query.trim()) parts.push(`关键词「${query.trim()}」`);
    return parts.join(" · ");
  }, [activeScope, categoryMap, query, statusFilter]);

  return (
    <>
      <WorkspaceShell
        resultCount={total}
        batchMode={batchMode}
        selectedCount={selectedIds.size}
        allSelected={allSelected}
        allFavorited={allFavorited}
        selectedCounts={selectedCategoryCounts}
        refreshing={refreshing}
        settingsHasAlert={settingsHasAlert}
        settingsOpen={Boolean(settingsDialogState.open)}
        workflowOpen={Boolean(dialogState.open)}
        workflowMode={String(dialogState.mode || "idle")}
        onOpenSettings={() => services.settingsHub?.dialogStore?.open({})}
        onAddPdf={() => services.workflowDialog?.requestOpenUpload()}
        onRefresh={() => void handleRefresh()}
        onToggleBatchMode={() => setBatchMode(!batchMode)}
        onToggleSelectAll={handleSelectAllToggle}
        onBatchFavorite={(fav) => void batchFavorite([...selectedIds], fav)}
        onBatchToggleCategory={(catId, action) => batchToggleCategory([...selectedIds], catId, action)}
        onBatchDelete={() => {
          if (selectedIds.size > 0 && !batchBusy) {
            setConfirmBatchDeleteOpen(true);
          }
        }}
        onRequestDeleteCategory={(cat) => setPendingDeleteCategory(cat)}
      >
        <section id="library-view" className="library-view" aria-label="任务历史">
          <div id="recent-jobs-scroll-body" className="library-scroll-body" ref={scrollBodyRef}>
            <div id="recent-jobs-summary" className="status-panel-note library-summary">
              {summary.text}
            </div>
            <div id="recent-jobs-empty" className={mode === "list" ? "hidden" : undefined}>
              {mode === "loading" ? (
                <div className="events-empty">正在加载最近任务…</div>
              ) : mode === "error" ? (
                <div className="events-empty recent-jobs-error-state" role="alert">
                  <p>{errorMessage}</p>
                  <button
                    id="recent-jobs-retry-btn"
                    type="button"
                    className="app-button secondary recent-jobs-retry-btn"
                    disabled={refreshing}
                    onClick={() => void handleRefresh()}
                  >
                    {refreshing ? "正在重试…" : "重试加载"}
                  </button>
                </div>
              ) : hasActiveFilters ? (
                <div className="ws-empty-filter-box" data-empty-filter-state="">
                  <p className="ws-empty-filter-title">未找到匹配的文档</p>
                  <p className="ws-empty-filter-desc">
                    当前条件（{activeFilterSummary || "筛选条件"}）下没有匹配的记录。
                  </p>
                  <div className="ws-empty-filter-actions">
                    <button
                      type="button"
                      className="app-button secondary"
                      onClick={() => workspaceFilterStore.clearFilters()}
                    >
                      清空全部筛选
                    </button>
                  </div>
                </div>
              ) : (
                <EmptyState
                  instrument="microscope"
                  title="暂无最近任务"
                  hint="上传 PDF 后会出现在这里，支持收藏夹与多标签分类整理。"
                >
                  <button
                    type="button"
                    className="app-button empty-state-action"
                    onClick={() => services.workflowDialog.requestOpenUpload()}
                  >
                    新建翻译
                  </button>
                </EmptyState>
              )}
            </div>

            <div id="library-grid" className="library-grid-host">
              <div
                id="recent-jobs-list"
                className={`${viewMode === "list" ? "flex flex-col gap-1" : "recent-jobs-list library-grid"}${mode === "list" ? "" : " hidden"}`}
              >
                {visibleItems.map((item) => {
                  const docId = `${item.document_id || ""}`.trim();
                  const isFading = Boolean(docId && fadingIds.has(docId));
                  return viewMode === "list" ? (
                    <BookListRow
                      key={item.job_id || docId}
                      item={item}
                      onSelect={actions.selectJob}
                      onReader={actions.openJobReader}
                      onReadSource={actions.openSourceReader}
                      onOpenDetail={actions.openBookDetail}
                      batchMode={batchMode}
                      selected={Boolean(docId && selectedIds.has(docId))}
                      onToggleSelect={toggleSelect}
                      categoriesMap={categoryMap}
                      onToggleFavorite={toggleFavorite}
                      onToggleCategory={toggleCategory}
                      onSelectCategoryFilter={handleSelectCategoryFilter}
                      onDelete={handleRequestDeleteItem}
                      fadingOut={isFading}
                    />
                  ) : (
                    <BookCard
                      key={item.job_id || docId}
                      item={item}
                      actions={buildDefaultBookCardActions(item, {
                        onReader: actions.openJobReader,
                        onReadSource: actions.openSourceReader,
                      })}
                      onSelect={actions.selectJob}
                      onOpenDetail={actions.openBookDetail}
                      onReader={actions.openJobReader}
                      onReadSource={actions.openSourceReader}
                      batchMode={batchMode}
                      selected={Boolean(docId && selectedIds.has(docId))}
                      onToggleSelect={toggleSelect}
                      categoriesMap={categoryMap}
                      onToggleFavorite={toggleFavorite}
                      onToggleCategory={toggleCategory}
                      onSelectCategoryFilter={handleSelectCategoryFilter}
                      onDelete={handleRequestDeleteItem}
                      fadingOut={isFading}
                    />
                  );
                })}
              </div>
            </div>

            {mode === "list" && totalPages > 1 ? (
              <div className="recent-jobs-more-row">
                <LibraryPagination
                  currentPage={safeCurrentPage}
                  totalPages={totalPages}
                  busy={loadMoreLoading}
                  onPageChange={handlePageChange}
                />
              </div>
            ) : null}
          </div>
        </section>
      </WorkspaceShell>

      {/* 批量删除确认（替代原生 window.confirm） */}
      <ConfirmActionDialog
        open={confirmBatchDeleteOpen}
        onCancel={() => {
          if (!batchBusy) setConfirmBatchDeleteOpen(false);
        }}
        title={`删除选中的 ${selectedIds.size} 篇文档？`}
        description="将同时删除所选文档及其关联的翻译任务记录与产物，此操作不可恢复。"
        confirmLabel={batchBusy ? "正在删除…" : `确认删除（${selectedIds.size}）`}
        cancelLabel="取消"
        danger
        busy={batchBusy}
        onConfirm={async () => {
          await executeBatchDelete();
          setConfirmBatchDeleteOpen(false);
        }}
      />

      {/* 右键菜单单篇删除确认 */}
      <ConfirmActionDialog
        open={Boolean(pendingDeleteItem)}
        onCancel={() => setPendingDeleteItem(null)}
        title={`删除「${pendingDeleteItem?.title || pendingDeleteItem?.display_name || "该文档"}」？`}
        description="将同时删除该文档的源文件及关联翻译任务记录，此操作不可恢复。"
        confirmLabel="确认删除"
        cancelLabel="取消"
        danger
        onConfirm={async () => {
          await executeSingleDelete();
          setPendingDeleteItem(null);
        }}
      />

      {/* 删除分类标签确认（绝不删书） */}
      <ConfirmActionDialog
        open={Boolean(pendingDeleteCategory)}
        onCancel={() => setPendingDeleteCategory(null)}
        title={`删除分类标签「${pendingDeleteCategory?.name || ""}」？`}
        description="仅移除此分类标签及文档关联，不会删除任何 PDF 文档或译文；失去所有标签的文档将自动归入「未分类」。"
        confirmLabel="删除标签"
        cancelLabel="取消"
        danger
        onConfirm={async () => {
          if (!pendingDeleteCategory) return;
          const target = pendingDeleteCategory;
          setPendingDeleteCategory(null);
          await deleteCategoryAndReload(target.category_id, target.name);
        }}
      />
    </>
  );
}

export function useLibrarySearchBinding() {
  const { query } = useWorkspaceFilterStore();
  function onSearchChange(event: { target: { value: string } }) {
    workspaceFilterStore.setQuery(event.target.value);
  }
  return { query, onSearchChange };
}
