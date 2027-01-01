// BookDetailDialog —— 容器：组合 hooks + shell/tabs。
// 业务状态见 use-book-detail-*.js；UI 见 shell / tabs / panels。

import { useEffect, useState } from "react";
import { useHomeServices } from "../../../home-services-context.js";
import { useDialogState } from "../../../state/use-dialog-state.js";
import { useDialogReturnFocus } from "../../../../../shared/react/use-dialog-return-focus.js";
import { useRecentJobCover } from "../display/useRecentJobCover.js";
import { BookDetailShell } from "./shell/BookDetailShell.jsx";
import { CoverActionsPanel } from "./panels/CoverActionsPanel.jsx";
import {
  BookDetailRightTabs,
  BookDetailOverviewTab,
  BookDetailTranslateTab,
  BookDetailMoreTab,
} from "./tabs/index.js";
import { useBookDetailLiveItem } from "./use-book-detail-live-item.js";
import { useBookDetailDocument } from "./use-book-detail-document.js";
import { useBookDetailTranslate } from "./use-book-detail-translate.js";
import { isLibraryCardProcessing } from "../display/library-card-badge.js";
import { statusCardMatchesBook } from "./progress-job.js";
import { useStoreSnapshot } from "../../../../../shared/react/use-store.js";
import {
  isRecentJobActive,
  recentJobStageLabel,
  recentJobStatusLabel,
  isLibraryOnlyItem,
} from "../../../composition/external.js";

function statusOf(item) {
  if (isLibraryOnlyItem(item)) return { label: "未翻译", tone: "muted" };
  if (isRecentJobActive(item)) return { label: recentJobStageLabel(item), tone: "active" };
  const status = `${item.status || ""}`.trim();
  if (status === "succeeded") return { label: "已完成", tone: "done" };
  if (status === "failed") return { label: "失败", tone: "failed" };
  return { label: recentJobStatusLabel(status), tone: "muted" };
}

export function BookDetailDialog() {
  const services = useHomeServices();
  const { dialogStore } = services.bookDetail;
  const actions = services.library.actions;
  const collectionsCtl = services.collections?.controller;
  const collectionsReload = services.collections?.reloadSignal;
  const dialogState: any = useDialogState(dialogStore);
  const open = Boolean(dialogState.open);
  const payloadItem: any = dialogState.payload || {};
  const { onCloseAutoFocus } = useDialogReturnFocus(open);

  const item = useBookDetailLiveItem(services, payloadItem);
  const statusCardState = useStoreSnapshot(services.statusCard.store);
  const cardSnapshot = statusCardState?.snapshot;
  const cardMatchesBook = statusCardMatchesBook(cardSnapshot, item);
  const cardStatus = cardMatchesBook ? `${cardSnapshot?.status || ""}`.trim().toLowerCase() : "";
  const cardJobId = cardMatchesBook ? `${cardSnapshot?.jobId || ""}`.trim() : "";
  const documentId = `${item.document_id || ""}`.trim();
  const jobId = `${item.job_id || item.active_job_id || cardJobId || ""}`.trim();
  const libraryOnly = isLibraryOnlyItem(item);
  const status = statusOf(item);

  // 点「翻译整本」/ 网格选中活跃任务：强制翻译 Tab，进度在 bd-job-status-inner
  const [preferTranslateTab, setPreferTranslateTab] = useState(false);
  useEffect(() => {
    if (!open) {
      setPreferTranslateTab(false);
      return;
    }
    if (payloadItem?.prefer_translate_tab) {
      setPreferTranslateTab(true);
    }
  }, [open, documentId, payloadItem?.prefer_translate_tab]);

  const close = () => dialogStore.close();

  const docState = useBookDetailDocument({
    open,
    documentId,
    item,
    actions,
    collectionsCtl,
    collectionsReload,
    onClose: close,
  });

  // 文档详情接口包含完成态资源，作为延迟书架投影的回退来源。
  const docResource = docState.doc || {};
  const resourceItem = {
    ...item,
    ...docResource,
    document_id: item.document_id || docResource.document_id || documentId,
    job_id: item.job_id || item.active_job_id || docResource.active_job_id || cardJobId,
    active_job_id: item.active_job_id || docResource.active_job_id || item.job_id,
    status: item.status || docResource.status,
  };
  const coverUrl = useRecentJobCover(resourceItem);
  const cardIsRunning = cardMatchesBook && ["running", "queued", "pending"].includes(cardStatus);
  const readerAvailable = `${resourceItem.status || ""}`.trim() === "succeeded"
    && !cardIsRunning;
  const normalizedStatus = `${item.status || ""}`.trim().toLowerCase();
  const canTranslate = libraryOnly
    || normalizedStatus === "failed"
    || normalizedStatus === "canceled"
    || normalizedStatus === "cancelled";
  const isActive = isRecentJobActive(item) || cardIsRunning;
  // 封面转圈：书架 live 行 + 当前书自身 statusCard 正在跑（严禁把其他书的运行态串台到本书）
  const coverProcessing = isActive
    || isLibraryCardProcessing(item)
    || (Boolean(cardJobId) && cardIsRunning);

  const translateState = useBookDetailTranslate({
    open,
    documentId,
    pageCount: docState.pageCount,
    actions,
    withBusy: docState.withBusy,
    setError: docState.setError,
    onTranslateStarted: () => setPreferTranslateTab(true),
  });

  const handleOpenChange = (next) => {
    if (!next) close();
  };

  const defaultTab = (
    preferTranslateTab
    || readerAvailable
    || isActive
    || normalizedStatus === "failed"
    || normalizedStatus === "canceled"
    || normalizedStatus === "cancelled"
  ) ? "translate" : "overview";

  return (
    <BookDetailShell
      open={open}
      onOpenChange={handleOpenChange}
      onCloseAutoFocus={onCloseAutoFocus}
      left={(
        <CoverActionsPanel
          coverUrl={coverUrl}
          readerAvailable={readerAvailable}
          documentId={documentId}
          busy={docState.busy}
          processing={coverProcessing}
          onCompare={() => {
            actions.openJobReader(jobId);
            close();
          }}
          onReadSource={() => {
            actions.openSourceReader(documentId);
            close();
          }}
        />
      )}
      right={(
        <BookDetailRightTabs
          open={open}
          resetKey={documentId}
          defaultTab={defaultTab}
          overviewTab={(
            <BookDetailOverviewTab
              pageCount={docState.pageCount}
              bytes={docState.doc?.bytes}
              addedAt={docState.doc?.added_at}
              memberCollections={docState.memberCollections}
              editing={docState.editing}
              titleText={docState.titleText}
              tagsText={docState.tagsText}
              tags={docState.tags}
              authors={docState.authors}
              year={docState.doc?.year}
              displayTitle={docState.doc?.title || docState.titleText}
              busy={docState.busy}
              onStartEdit={docState.startEdit}
              onCancelEdit={() => docState.setEditing(false)}
              onSave={docState.handleSaveEdit}
              onTitleChange={docState.setTitleText}
              onTagsTextChange={docState.setTagsText}
            />
          )}
          translateTab={({ activeTab }) => (
            <BookDetailTranslateTab
              item={item}
              status={status}
              isActive={isActive}
              canTranslate={canTranslate}
              readerAvailable={readerAvailable}
              dialogOpen={open}
              tabActive={activeTab === "translate"}
              glossaries={translateState.glossaries}
              glossaryId={translateState.glossaryId}
              onGlossaryChange={translateState.setGlossaryId}
              rangeOn={translateState.rangeOn}
              startPage={translateState.startPage}
              endPage={translateState.endPage}
              pageCount={docState.pageCount}
              busy={docState.busy}
              error={docState.error}
              onRangeOnChange={translateState.setRangeOn}
              onStartPageChange={translateState.setStartPage}
              onEndPageChange={translateState.setEndPage}
              onTranslate={translateState.handleTranslate}
            />
          )}
          moreTab={(
            <BookDetailMoreTab
              jobId={resourceItem.job_id || ""}
              updatedAt={resourceItem.updated_at || ""}
              readingStatus={docState.readingStatus}
              busy={docState.busy}
              onReadingStatusChange={docState.handleReadingStatus}
              collections={docState.collections}
              collectionsBusy={docState.collectionsBusy}
              onToggleCollection={docState.toggleCollection}
              error={docState.error}
              confirmingDelete={docState.confirmingDelete}
              onDelete={docState.handleDelete}
            />
          )}
        />
      )}
    />
  );
}
