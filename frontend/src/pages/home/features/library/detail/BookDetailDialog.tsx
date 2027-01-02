// BookDetailDialog —— 容器：组合 hooks + shell/tabs。
// 业务状态见 use-book-detail-*.js；UI 见 shell / tabs / panels。

import { useEffect, useState } from "react";
import type { ReactNode } from "react";
import { useHomeServices } from "../../../home-services-context.js";
import { useDialogState } from "../../../state/use-dialog-state.js";
import { useDialogReturnFocus } from "../../../../../shared/react/use-dialog-return-focus.js";
import { useRecentJobCover } from "../display/useRecentJobCover.js";
import { BookDetailShell } from "./shell/BookDetailShell.jsx";
import { CoverActionsPanel } from "./panels/CoverActionsPanel.jsx";
import type { DocumentCategoryTag } from "./panels/DocumentCategoriesSection.jsx";
import {
  BookDetailRightTabs,
  BookDetailOverviewTab,
  BookDetailTranslateTab,
  BookDetailMoreTab,
} from "./tabs/index.js";
import { useBookDetailLiveItem } from "./use-book-detail-live-item.js";
import { useBookDetailDocument } from "./use-book-detail-document.js";
import { useBookDetailTranslate } from "./use-book-detail-translate.js";
import { useOcrUploadLimits } from "../../upload/use-ocr-upload-limits.js";
import { isLibraryCardProcessing } from "../display/library-card-badge.js";
import { statusCardMatchesBook } from "./progress-job.js";
import { useStoreSnapshot } from "../../../../../shared/react/use-store.js";
import {
  APP_EVENTS,
  isRecentJobActive,
  recentJobStageLabel,
  recentJobStatusLabel,
  isLibraryOnlyItem,
} from "../../../composition/external.js";

export type BookDetailDialogProps = {
  isFavorite?: boolean;
  favoriteBusy?: boolean;
  onToggleFavorite?: (documentId: string, nextFavorite: boolean) => void | Promise<void>;
  categoryIds?: string[];
  categories?: DocumentCategoryTag[];
  availableCategories?: DocumentCategoryTag[];
  categoriesBusy?: boolean;
  onAddCategory?: (documentId: string, categoryId: string) => void | Promise<void>;
  onRemoveCategory?: (documentId: string, categoryId: string) => void | Promise<void>;
  renderCategoryPicker?: (ctx: {
    documentId: string;
    selectedCategoryIds: string[];
    disabled: boolean;
  }) => ReactNode;
};

function resolveTranslationEngine(resourceItem: Record<string, any>, cardJob: Record<string, any> | null | undefined): string {
  const parts: string[] = [];
  const ocr = `${
    resourceItem.ocr_provider
    || cardJob?.ocr_provider
    || cardJob?.options?.ocr?.provider
    || ""
  }`.trim();
  const translator = `${
    resourceItem.translation_engine
    || resourceItem.translation_provider
    || resourceItem.provider
    || cardJob?.translation_engine
    || cardJob?.options?.translation?.engine
    || cardJob?.options?.translation?.provider
    || cardJob?.options?.translation?.model
    || ""
  }`.trim();
  if (ocr) parts.push(ocr);
  if (translator && translator.toLowerCase() !== ocr.toLowerCase()) parts.push(translator);
  return parts.join(" / ");
}

function resolveDurationSeconds(resourceItem: Record<string, any>, cardJob: Record<string, any> | null | undefined): number | undefined {
  const candidates = [
    resourceItem.duration_seconds,
    cardJob?.duration_seconds,
    cardJob?.elapsed_seconds,
    cardJob?.metrics?.duration_seconds,
  ];
  for (const value of candidates) {
    const num = Number(value);
    if (Number.isFinite(num) && num > 0) return num;
  }
  const totalMs = Number(cardJob?.total_elapsed_ms);
  if (Number.isFinite(totalMs) && totalMs > 0) return totalMs / 1000;
  const startedRaw = `${cardJob?.started_at || cardJob?.timestamps?.started_at || resourceItem.started_at || ""}`.trim();
  const finishedRaw = `${cardJob?.finished_at || cardJob?.timestamps?.finished_at || resourceItem.finished_at || ""}`.trim();
  if (startedRaw && finishedRaw) {
    const diff = (new Date(finishedRaw).getTime() - new Date(startedRaw).getTime()) / 1000;
    if (Number.isFinite(diff) && diff > 0) return diff;
  }
  return undefined;
}

function statusOf(item) {
  if (isLibraryOnlyItem(item)) return { label: "未翻译", tone: "muted" };
  if (isRecentJobActive(item)) return { label: recentJobStageLabel(item), tone: "active" };
  const status = `${item.status || ""}`.trim();
  if (status === "succeeded") return { label: "已完成", tone: "done" };
  if (status === "failed") return { label: "失败", tone: "failed" };
  return { label: recentJobStatusLabel(status), tone: "muted" };
}

export function BookDetailDialog(props: BookDetailDialogProps = {}) {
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
  const cardJob = cardMatchesBook ? (cardSnapshot?.job as Record<string, any> | null | undefined) : null;
  const cardIsRunning = cardMatchesBook && ["running", "queued", "pending"].includes(cardStatus);
  const cardIsTerminal = cardMatchesBook
    && ["succeeded", "failed", "canceled", "cancelled"].includes(cardStatus);
  // 实时轮询的 statusCard 终态/运行态同步覆盖打开弹窗时的旧快照，避免内嵌卡显示 100% 完成、外层却卡在「翻译中」。
  const liveItem = cardMatchesBook && cardStatus
    ? {
        ...item,
        job_id: cardJobId || item.job_id,
        active_job_id: cardJobId || item.active_job_id,
        library_only: false,
        status: cardStatus,
        stage: cardJob?.stage ?? item.stage,
        display_stage: cardJob?.display_stage ?? (cardStatus === "succeeded" ? "done" : item.display_stage),
        substage: cardIsTerminal ? "" : (cardJob?.substage ?? item.substage),
        stage_detail: cardJob?.stage_detail ?? item.stage_detail,
      }
    : item;
  const documentId = `${liveItem.document_id || ""}`.trim();
  const jobId = `${liveItem.job_id || liveItem.active_job_id || cardJobId || ""}`.trim();
  const libraryOnly = isLibraryOnlyItem(liveItem);
  const status = statusOf(liveItem);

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
    item: liveItem,
    actions,
    collectionsCtl,
    collectionsReload,
    onClose: close,
  });

  // 文档详情接口包含完成态资源，作为延迟书架投影的回退来源。
  const docResource = docState.doc || {};
  const effectiveStatus = (
    cardIsTerminal
      ? cardStatus
      : `${liveItem.status || docResource.status || ""}`.trim().toLowerCase()
  );
  const resourceItem = {
    ...liveItem,
    ...docResource,
    document_id: liveItem.document_id || docResource.document_id || documentId,
    job_id: liveItem.job_id || liveItem.active_job_id || docResource.active_job_id || cardJobId,
    active_job_id: liveItem.active_job_id || docResource.active_job_id || liveItem.job_id,
    status: effectiveStatus,
  };
  const coverUrl = useRecentJobCover(resourceItem);
  const readerAvailable = effectiveStatus === "succeeded" && !cardIsRunning;
  const normalizedStatus = effectiveStatus;
  const canTranslate = libraryOnly
    || normalizedStatus === "failed"
    || normalizedStatus === "canceled"
    || normalizedStatus === "cancelled";
  const isActive = !cardIsTerminal && (isRecentJobActive(liveItem) || cardIsRunning);
  // 封面转圈：书架 live 行 + 当前书自身 statusCard 正在跑（严禁把其他书的运行态串台到本书；终态立停）
  const coverProcessing = isActive
    || (!cardIsTerminal && isLibraryCardProcessing(liveItem))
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

  const ocrLimits = useOcrUploadLimits({
    workflow: "book",
    hasPageRanges: translateState.rangeOn,
    enabled: open,
  });

  const handleOpenChange = (next) => {
    if (!next) close();
  };

  const translationEngine = resolveTranslationEngine(resourceItem, cardJob);
  const durationSeconds = resolveDurationSeconds(resourceItem, cardJob);
  const resolvedIsFavorite = props.isFavorite ?? Boolean(resourceItem.is_favorite);
  const resolvedCategoryIds = props.categoryIds
    ?? (Array.isArray(resourceItem.category_ids) ? resourceItem.category_ids : []);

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
              documentId={documentId}
              pageCount={docState.pageCount}
              bytes={docState.doc?.bytes ?? item.bytes}
              addedAt={docState.doc?.added_at ?? item.added_at ?? item.created_at}
              updatedAt={resourceItem.updated_at}
              translationEngine={translationEngine}
              durationSeconds={durationSeconds}
              isFavorite={resolvedIsFavorite}
              favoriteBusy={props.favoriteBusy}
              onToggleFavorite={props.onToggleFavorite}
              categoryIds={resolvedCategoryIds}
              categories={props.categories}
              availableCategories={props.availableCategories}
              categoriesBusy={props.categoriesBusy}
              onAddCategory={props.onAddCategory}
              onRemoveCategory={props.onRemoveCategory}
              renderCategoryPicker={props.renderCategoryPicker}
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
              item={liveItem}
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
              ocrLimits={ocrLimits}
              busy={docState.busy}
              error={docState.error}
              onRangeOnChange={translateState.setRangeOn}
              onStartPageChange={translateState.setStartPage}
              onEndPageChange={translateState.setEndPage}
              onTranslate={translateState.handleTranslate}
            />
          )}
          moreTab={({ setActiveTab }) => (
            <BookDetailMoreTab
              jobId={resourceItem.job_id || ""}
              isActive={isActive}
              readingStatus={docState.readingStatus}
              busy={docState.busy}
              onReadingStatusChange={docState.handleReadingStatus}
              onForceRetranslate={() => {
                const targetJobId = `${resourceItem.job_id || ""}`.trim();
                if (!targetJobId) return;
                setActiveTab?.("translate");
                if (globalThis.document?.dispatchEvent && typeof globalThis.CustomEvent === "function") {
                  globalThis.document.dispatchEvent(
                    new globalThis.CustomEvent(APP_EVENTS.retryStage, {
                      bubbles: true,
                      composed: true,
                      detail: {
                        stage: "ocr",
                        jobId: targetJobId,
                        forceFullReprocess: true,
                      },
                    }),
                  );
                }
              }}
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
