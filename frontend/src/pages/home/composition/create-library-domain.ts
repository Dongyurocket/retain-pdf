// recent-jobs ports + library controller + collections。

import {
  API_PREFIX,
  isMockMode,
  ensureDeepSeekBudgetReady,
  ensureOcrCredentialsForSubmit,
  APP_EVENTS,
  createStore,
  createRecentJobsStatePort,
  createRecentJobActions,
  createRecentJobsRuntimePort,
  createRecentJobsReaderPort,
  createRecentJobsNavigationPort,
  createRecentJobsLibraryRefreshPort,
  readActiveJobId,
  deleteLibraryBook,
  fetchDocumentList,
  fetchLibraryBookList,
  createDocumentLibraryResource,
} from "./external.js";
import {
  createLibraryController,
  createRecentJobsReactViewPort,
} from "../features/library/index.js";
import { workspaceFilterStore } from "../features/workspace/workspace-filter-store.js";
import { categoriesStore } from "../features/workspace/categories-store.js";
import { createCollectionsController } from "../features/collections/controller.js";
import { createCollectionManageDialogStore } from "../features/collections/collection-manage-dialog-store.js";
import type {
  CollectionsController,
  CollectionsReloadSignal,
  HomeFeatures,
  RecentJobActions,
} from "./types.js";
import type {
  LibraryController,
  RecentJobsReactViewPort,
  ReloadRecentJobsOptions,
} from "../features/library/types.js";
import type { DialogStore } from "../state/dialog-store.js";
import type { LibraryCardItem } from "../features/library/types.js";

type ReaderAnchor = {
  pageIdx?: number | null;
  blockId?: string;
} | null;

type CreateLibraryDomainArgs = {
  features: HomeFeatures;
  documentRef: Document;
  statusArea: { setVisible: (visible: boolean) => void };
};

export function createLibraryDomain({ features, documentRef, statusArea }: CreateLibraryDomainArgs) {
  const libraryEventPort = createRecentJobsLibraryRefreshPort({ target: documentRef });
  const recentJobsStatePort = createRecentJobsStatePort();
  const recentJobsViewPort = createRecentJobsReactViewPort() as RecentJobsReactViewPort;
  const documentLibraryResource = createDocumentLibraryResource({
    fetchDocumentList,
    fetchLibraryBookList,
    apiPrefix: API_PREFIX,
    getFilterParams: () => {
      const state = workspaceFilterStore.getState();
      const params: Record<string, unknown> = {
        sort: state.sortMode || "updated",
        include_counts: true,
      };
      if (state.statusFilter) {
        params.status = state.statusFilter;
      }
      const scope = state.activeScope;
      if (scope.kind === "favorites") {
        params.favorite = true;
      } else if (scope.kind === "uncategorized") {
        params.category_id = "__uncategorized__";
      } else if (scope.kind === "categories" && scope.categoryIds.length > 0) {
        if (scope.categoryIds.length === 1) {
          params.category_id = scope.categoryIds[0];
        } else {
          params.category_ids = scope.categoryIds;
          params.category_match = scope.match || "any";
        }
      }
      return params;
    },
    onCountsReceived: (counts) => {
      categoriesStore.setCounts(counts);
    },
  });

  // 下层 port 工厂 `= {}` 默认参会丢掉无默认字段（openJob / closeDialog 等）。
  const recentJobsJobRuntimePort = createRecentJobsRuntimePort({
    // 网格点任务：仅 silent 轮询（进度在详情 Tab）；不抬主工作流
    openJob: (jobId: string) => (
      features.jobRuntimeFeature.startPolling(jobId, {
        silent: true,
        showWorkflow: false,
        publishLibrary: false,
      })
    ),
    // 冷启动恢复活跃任务：silent，不抬主状态区、不刷库 create 事件
    recoverJob: (jobId: string) => (
      features.jobRuntimeFeature.startPolling(jobId, { silent: true })
    ),
    currentJobId: () => features.jobRuntimeFeature.currentJobId() || "",
  });

  const recentJobsReaderPort = createRecentJobsReaderPort({
    openReader: (jobId: string, anchor: ReaderAnchor = null) => {
      const normalizedJobId = `${jobId || ""}`.trim();
      if (!normalizedJobId) return;
      // 打开阅读器（尤其是查看已完成/历史书）时绝不中断后台运行中任务的轮询，
      // 也不覆写 activeJobId；仅当后台无其他活跃任务在轮询时才静默同步当前 job。
      const activePolling = Boolean(features.jobRuntimeFeature.isActivePolling?.());
      const currentTrackedId = `${features.jobRuntimeFeature.currentJobId() || ""}`.trim();
      if (!activePolling && currentTrackedId !== normalizedJobId) {
        features.jobRuntimeFeature.startPolling(normalizedJobId, {
          silent: true,
          preserveBackgroundPolling: true,
          preserveActiveJobId: true,
        });
      }
      documentRef.dispatchEvent(new globalThis.CustomEvent(APP_EVENTS.openReaderRequested, {
        detail: {
          jobId: normalizedJobId,
          pageIdx: Number.isFinite(anchor?.pageIdx) ? anchor.pageIdx : null,
          blockId: anchor?.blockId || "",
        },
      }));
    },
  });

  const recentJobsNavigationPort = createRecentJobsNavigationPort({
    closeDialog: () => {},
    currentJobId: () => features.jobRuntimeFeature.currentJobId() || "",
    jobRuntimePort: recentJobsJobRuntimePort,
    readerPort: recentJobsReaderPort,
    doc: documentRef,
  });

  // startPolling/openReader/closeRecentJobsDialog 可由 navigationPort 兜底；签名仍标必填。
  const recentJobActions = {
    ...createRecentJobActions({
    apiPrefix: API_PREFIX,
    deleteLibraryBook,
    activeJobRecoveryPort: { readActiveJobId },
    navigationPort: recentJobsNavigationPort,
    renderCurrentRecentJobs: () => {},
    renderRecentJobsEmpty: recentJobsViewPort.renderEmpty,
    renderRecentJobsError: recentJobsViewPort.renderError,
    statePort: recentJobsStatePort,
  }),
    refresh: async () => {
      await features.recentJobsFeature.loadRecentJobs({
        reset: true,
        silent: true,
        preservePage: true,
        throwOnError: true,
      });
    },
  } as RecentJobActions & { refresh: () => Promise<void> };

  const libraryController = createLibraryController({
    documentRef,
    libraryEventPort,
    reloadRecentJobs: async (opts?: ReloadRecentJobsOptions) => {
      await features.recentJobsFeature.loadRecentJobs(opts);
    },
    removeLibraryDocuments: (documentIds: string[]) => {
      const idSet = new Set((documentIds || []).map((id) => `${id || ""}`.trim()).filter(Boolean));
      if (!idSet.size) {
        return;
      }
      const { items } = recentJobsStatePort.getSnapshot();
      recentJobsStatePort.setItems(
        items.filter((item) => !idSet.has(`${item?.document_id || ""}`.trim())),
      );
    },
    patchLibraryDocumentItem: (documentId: string, patch) => {
      const id = `${documentId || ""}`.trim();
      if (!id || !patch || typeof patch !== "object") {
        return;
      }
      const { items } = recentJobsStatePort.getSnapshot();
      recentJobsStatePort.setItems(
        items.map((item) => (
          `${item?.document_id || ""}`.trim() === id ? { ...item, ...patch } : item
        )),
      );
    },
    deleteJob: async (jobId: string) => {
      await recentJobActions.deleteJob(jobId);
    },
    beforeTranslate: async (payload, pageCount) => {
      if (isMockMode()) return;
      const credentials = features.browserCredentialsFeature;
      if (!credentials.hasBrowserCredentials()) throw new Error("请先在设置中配置 OCR / 翻译凭据。");
      let message = "";
      const setText = (_id: string, value: unknown) => { message = String(value || ""); };
      const ready = await ensureDeepSeekBudgetReady({
        workflow: "book", workflowNeedsUpload: () => true,
        currentBudgetState: () => features.workflowFeature.currentBudgetState("book", { pageRanges: String(payload.ocr?.page_ranges || ""), pageCount }),
        refreshDeepSeekBalance: credentials.refreshDeepSeekBalance, setText,
      });
      if (!ready) throw new Error(message || "余额预检未通过");
      if (!await ensureOcrCredentialsForSubmit({ workflow: "book", workflowNeedsCredentials: () => true, ensureOcrCredentialsReady: credentials.ensureOcrCredentialsReady, setText })) throw new Error(message || "OCR 凭据预检未通过");
    },
    buildTranslateConfig: (pageRanges?: string) => features.workflowFeature.buildTranslateJobConfig(pageRanges),
    startPolling: (
      jobId: string,
      options?: {
        silent?: boolean;
        showWorkflow?: boolean;
        publishLibrary?: boolean;
        preserveBackgroundPolling?: boolean;
        preserveActiveJobId?: boolean;
      },
    ) => {
      features.jobRuntimeFeature.startPolling(jobId, options);
    },
    hideStatusArea: () => statusArea.setVisible(false),
  }) as LibraryController;

  return {
    libraryEventPort,
    recentJobsStatePort,
    recentJobsViewPort,
    documentLibraryResource,
    recentJobsJobRuntimePort,
    recentJobsReaderPort,
    recentJobsNavigationPort,
    recentJobActions,
    libraryController,
    bookDetailStore: libraryController.bookDetailStore as DialogStore<LibraryCardItem | null>,
    collectionsController: createCollectionsController({ apiPrefix: API_PREFIX }) as unknown as CollectionsController,
    collectionManageDialogStore: createCollectionManageDialogStore(),
    collectionsReloadSignal: createStore<
      { version: number },
      { bump: (state: { version: number }) => { version: number } }
    >({
      name: "collectionsReload",
      initialState: { version: 0 },
      actions: {
        bump: (state) => ({ version: state.version + 1 }),
      },
    }) as CollectionsReloadSignal,
  };
}
