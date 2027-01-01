// home 页 React 编排根（RetainPDF Lite v1.2：单一「任务历史工作台」+ 收藏夹与多标签分类）。

import { useCallback, useState } from "react";
import { Plus } from "lucide-react";
import { HomeServicesProvider, useHomeServices } from "./home-services-context.js";
import type { HomeServices } from "./composition/types.js";
import { MockModeBanner } from "./features/app-shell/MockModeBanner.jsx";
import { TranslationWorkflowDialog } from "./features/workflow/TranslationWorkflowDialog.jsx";
import { PageRangeDialog } from "./features/upload/PageRangeDialog.jsx";
import {
  RecentJobsLibrary,
  BookDetailDialog,
} from "./features/library/index.js";
import { CredentialsDialog } from "./features/credentials/CredentialsDialog.jsx";
import { GlossariesDialog } from "./features/glossaries/GlossariesDialog.jsx";
import { SettingsHubDialog } from "./features/settings/SettingsHubDialog.jsx";
import { StatusDetailDialog } from "./features/status-detail/StatusDetailDialog.jsx";
import { ReaderDialog } from "./features/reader/ReaderDialog.jsx";
import { SoftReaderHost } from "./features/reader/SoftReaderHost.jsx";
import { DownloadToastHost } from "../../shared/react/DownloadToastHost.jsx";
import { useCategoriesStore } from "./features/workspace/categories-store.js";
import { CategoryPickerPopover } from "./features/workspace/CategoryPickerPopover.jsx";
import { useWorkspaceMutations } from "./features/workspace/useWorkspaceMutations.js";

function ConnectedBookDetailDialog() {
  const services = useHomeServices();
  const { categories } = useCategoriesStore();
  const { toggleFavorite, toggleCategory } = useWorkspaceMutations(services);

  const renderCategoryPicker = useCallback(({
    documentId,
    selectedCategoryIds,
    disabled,
  }: {
    documentId: string;
    selectedCategoryIds: string[];
    disabled: boolean;
  }) => (
    <CategoryPickerPopover
      mode="single"
      selectedCategoryIds={selectedCategoryIds}
      disabled={disabled}
      onToggleCategory={(categoryId, nextChecked) => toggleCategory(documentId, categoryId, nextChecked)}
      trigger={(
        <button
          type="button"
          className="book-detail-cat-add-btn"
          disabled={disabled}
        >
          <Plus size={12} aria-hidden="true" />
          <span>添加标签</span>
        </button>
      )}
    />
  ), [toggleCategory]);

  return (
    <BookDetailDialog
      availableCategories={categories}
      onToggleFavorite={(documentId, nextFav) => toggleFavorite(documentId, nextFav)}
      onAddCategory={(documentId, categoryId) => toggleCategory(documentId, categoryId, true)}
      onRemoveCategory={(documentId, categoryId) => toggleCategory(documentId, categoryId, false)}
      renderCategoryPicker={renderCategoryPicker}
    />
  );
}

function HomeShell() {
  const [batchModeActive, setBatchModeActive] = useState(false);

  return (
    <>
      <div id="app-shell" className="page app-shell ws-app-shell" data-home-spa="">
        <MockModeBanner />
        <RecentJobsLibrary
          batchMode={batchModeActive}
          onBatchModeChange={setBatchModeActive}
        />
        <button id="open-query-btn" type="button" className="secondary hidden" aria-hidden="true">最近任务</button>
        <recent-jobs-dialog></recent-jobs-dialog>
        <SettingsHubDialog />
        <TranslationWorkflowDialog />
      </div>
      <CredentialsDialog />
      <GlossariesDialog />
      <developer-auth-dialog></developer-auth-dialog>
      <developer-settings-dialog></developer-settings-dialog>
      <PageRangeDialog />
      <StatusDetailDialog />
      <ReaderDialog />
      <SoftReaderHost />
      <ConnectedBookDetailDialog />
      <DownloadToastHost />
    </>
  );
}

export function HomeApp({ services }: { services: HomeServices }) {
  return (
    <HomeServicesProvider value={services}>
      <HomeShell />
    </HomeServicesProvider>
  );
}
