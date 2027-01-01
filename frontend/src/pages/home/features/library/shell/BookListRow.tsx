// 书架列表视图的行：清晰缩略图 + 全宽 CSS 单行截断标题 + 元信息 + 高对比状态徽标 +
// 最多 3 个多标签胶囊(+N) + 收藏星标 / 标签 Popover / 快速阅读眼睛 + 右键上下文菜单。

import { memo, useMemo, useState } from "react";
import { ContextMenu as ContextMenuPrimitive } from "radix-ui";
import { Check, Eye, Info, Star, Tag, Trash2 } from "lucide-react";
import { cn } from "@/lib/utils";
import {
  cardSignatureOf,
  extractItemCategoryIds,
  resolveFullCardTitle,
  resolveItemCategories,
  type CategoriesLookup,
} from "./BookCard.jsx";
import {
  isLibraryCardProcessing,
  isLibraryCardQueued,
  libraryCardBadge,
  libraryCardProcessingLabel,
} from "../display/library-card-badge.js";
import { BadgeIcon } from "../display/library-card-badge-icon.jsx";
import { BookCardProcessingOverlay } from "../display/BookCardProcessingOverlay.jsx";
import { useRecentJobCover } from "../display/useRecentJobCover.js";
import type { LibraryCardItem } from "../types.js";
import { CategoryPickerPopover } from "../../workspace/CategoryPickerPopover.jsx";
import {
  isRecentJobActive,
  recentJobProgressPercent,
} from "../../../composition/external.js";

function formatDate(value: string | null | undefined) {
  const raw = `${value || ""}`.trim();
  if (!raw) return "—";
  const parsed = new Date(raw);
  if (Number.isNaN(parsed.getTime())) return raw;
  return new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "numeric",
    day: "numeric",
  }).format(parsed);
}

export type BookListRowProps = {
  item: LibraryCardItem;
  onOpenDetail?: (item: LibraryCardItem) => void;
  onReader?: (jobId: string) => void;
  onReadSource?: (documentId: string) => void;
  onSelect?: (jobId: string) => void;
  batchMode?: boolean;
  selected?: boolean;
  onToggleSelect?: (documentId: string) => void;
  categoriesMap?: CategoriesLookup;
  onToggleFavorite?: (item: LibraryCardItem, nextFavorite: boolean) => void | Promise<void>;
  onToggleCategory?: (
    item: LibraryCardItem,
    categoryId: string,
    nextChecked: boolean,
  ) => void | Promise<void>;
  onSelectCategoryFilter?: (categoryId: string) => void;
  onDelete?: (item: LibraryCardItem) => void;
  fadingOut?: boolean;
};

function ThumbnailSkeletonPlaceholder() {
  return (
    <div
      className="flex h-full w-full flex-col justify-between bg-paper p-1.5"
      aria-hidden="true"
    >
      <div className="space-y-1 pt-0.5">
        <div className="h-1 w-4/5 rounded-full bg-muted/80" />
        <div className="h-1 w-3/5 rounded-full bg-muted/60" />
        <div className="h-1 w-full rounded-full bg-muted/50" />
      </div>
      <span className="self-end text-[7px] font-semibold tracking-wider text-muted-foreground/80">
        PDF
      </span>
    </div>
  );
}

function areEqual(prev: BookListRowProps, next: BookListRowProps) {
  return (
    prev.onOpenDetail === next.onOpenDetail &&
    prev.onReader === next.onReader &&
    prev.onReadSource === next.onReadSource &&
    prev.onSelect === next.onSelect &&
    prev.batchMode === next.batchMode &&
    prev.selected === next.selected &&
    prev.onToggleSelect === next.onToggleSelect &&
    prev.categoriesMap === next.categoriesMap &&
    prev.onToggleFavorite === next.onToggleFavorite &&
    prev.onToggleCategory === next.onToggleCategory &&
    prev.onSelectCategoryFilter === next.onSelectCategoryFilter &&
    prev.onDelete === next.onDelete &&
    prev.fadingOut === next.fadingOut &&
    cardSignatureOf(prev.item) === cardSignatureOf(next.item)
  );
}

const MAX_ROW_VISIBLE_TAGS = 3;

function BookListRowImpl({
  item,
  onOpenDetail,
  onReader,
  onReadSource,
  onSelect,
  batchMode = false,
  selected = false,
  onToggleSelect,
  categoriesMap,
  onToggleFavorite,
  onToggleCategory,
  onSelectCategoryFilter,
  onDelete,
  fadingOut = false,
}: BookListRowProps) {
  const [tagPopoverOpen, setTagPopoverOpen] = useState(false);

  const documentId = `${item.document_id || ""}`.trim();
  const jobId = `${item.job_id || ""}`.trim();
  const fullTitle = resolveFullCardTitle(item);
  const pageCount = item.page_count || "-";
  const readerAvailable = `${item.status || ""}`.trim() === "succeeded";
  const badge = libraryCardBadge(item);
  const processing = isLibraryCardProcessing(item);
  const queued = isLibraryCardQueued(item);
  const stageLabel = processing ? libraryCardProcessingLabel(item) : "";
  const active = isRecentJobActive(item);
  const percent = active ? recentJobProgressPercent(item) : NaN;
  const isFavorite = Boolean(item.is_favorite);
  const coverUrl = useRecentJobCover(item);

  const categoryIds = useMemo(() => extractItemCategoryIds(item), [item.category_ids]);
  const resolvedCategories = useMemo(
    () => resolveItemCategories(categoryIds, categoriesMap),
    [categoryIds, categoriesMap],
  );
  const visibleCategories = resolvedCategories.slice(0, MAX_ROW_VISIBLE_TAGS);
  const overflowCount = Math.max(0, resolvedCategories.length - MAX_ROW_VISIBLE_TAGS);
  const canManageTags = Boolean(onToggleCategory && documentId && !batchMode);

  function open() {
    if (batchMode) {
      if (documentId) onToggleSelect?.(documentId);
      return;
    }
    if (onOpenDetail && (documentId || jobId)) {
      onOpenDetail(item);
      return;
    }
    if (jobId) onSelect?.(jobId);
  }

  function handleClick(event: React.MouseEvent<HTMLDivElement>) {
    const target = event.target as HTMLElement | null;
    if (target?.closest?.("button, [data-stop-card-click='true'], [role='menu'], [role='listbox']")) {
      return;
    }
    event.preventDefault();
    open();
  }

  function handleKeyDown(event: React.KeyboardEvent<HTMLDivElement>) {
    if (event.key !== "Enter" && event.key !== " ") return;
    const target = event.target as HTMLElement | null;
    if (target?.closest?.("button, [data-stop-card-click='true']")) return;
    event.preventDefault();
    open();
  }

  function handleRead() {
    if (readerAvailable && jobId) {
      onReader?.(jobId);
      return;
    }
    if (documentId) {
      onReadSource?.(documentId);
    }
  }

  function handleEye(event: React.MouseEvent<HTMLButtonElement>) {
    event.preventDefault();
    event.stopPropagation();
    handleRead();
  }

  const rowBody = (
    <div
      className={cn(
        "recent-job-item group flex w-full cursor-pointer items-center gap-3.5 rounded-[var(--ws-card-radius)] border border-transparent px-3 py-2.5 text-left transition-[background-color,border-color,opacity,transform] duration-150 ease-[var(--ease-out)] hover:border-[var(--ws-hairline)] hover:bg-[var(--ws-hover-bg)] active:scale-[0.995] sm:px-3.5",
        batchMode && selected && "border-primary/40 bg-[var(--ws-active-bg)]",
        fadingOut && "pointer-events-none scale-[0.98] opacity-0 duration-250",
      )}
      role="button"
      tabIndex={0}
      data-job-id={item.job_id || ""}
      data-document-id={item.document_id || ""}
      data-library-only={item.library_only ? "true" : "false"}
      data-status={item.status || ""}
      data-favorite={isFavorite ? "true" : "false"}
      onClick={handleClick}
      onKeyDown={handleKeyDown}
    >
      {batchMode ? (
        <div
          className={cn(
            "flex h-5 w-5 shrink-0 items-center justify-center rounded-full border-2 transition-colors",
            selected
              ? "border-primary bg-primary text-primary-foreground"
              : "border-foreground/55 bg-paper text-transparent",
          )}
          aria-hidden="true"
        >
          <Check className="size-3" strokeWidth={2.75} />
        </div>
      ) : null}

      {/* 清晰小缩略图 */}
      <div
        className={cn(
          "relative aspect-[3/4] w-11 shrink-0 overflow-hidden rounded-[8px] border border-[var(--ws-hairline)] bg-paper shadow-[0_2px_8px_color-mix(in_srgb,var(--shadow-color)_7%,transparent)] sm:w-12",
          batchMode && selected && "ring-2 ring-primary ring-offset-1 ring-offset-background",
        )}
      >
        {coverUrl ? (
          <img src={coverUrl} alt="" className="h-full w-full bg-paper object-contain" />
        ) : (
          <ThumbnailSkeletonPlaceholder />
        )}
        {processing ? (
          <BookCardProcessingOverlay
            compact
            state={queued ? "queued" : "running"}
            percent={percent}
          />
        ) : null}
      </div>

      {/* 主体：全宽单行截断标题 + 状态徽标 + 元信息 + 多标签 */}
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2">
          <h3
            className="recent-job-id min-w-0 flex-1 truncate text-sm font-semibold leading-snug text-foreground transition-colors group-hover:text-primary"
            title={fullTitle}
          >
            {fullTitle}
          </h3>
          {processing ? (
            <span
              className="book-card-status-badge inline-flex h-5 shrink-0 items-center gap-1 whitespace-nowrap rounded-full border border-border bg-paper px-2 text-[10px] font-medium leading-none text-foreground tabular-nums"
              data-badge-label={stageLabel}
              data-badge-icon={queued ? "clock" : "loader"}
            >
              <BadgeIcon name={queued ? "clock" : "loader"} className={!queued ? "text-primary" : undefined} />
              <span className="shrink-0 whitespace-nowrap">{stageLabel}</span>
            </span>
          ) : badge ? (
            <span
              className={cn(
                "book-card-status-badge inline-flex h-5 shrink-0 items-center gap-1 whitespace-nowrap rounded-full pl-1.5 pr-2 text-[10px] font-medium leading-none",
                badge.cls,
              )}
              data-badge-label={badge.label}
              data-badge-icon={badge.icon}
            >
              <BadgeIcon name={badge.icon} />
              <span className="shrink-0 whitespace-nowrap">{badge.label}</span>
            </span>
          ) : null}
        </div>

        <div className="mt-1.5 flex flex-wrap items-center gap-x-2.5 gap-y-1">
          <p className="shrink-0 text-[11px] tabular-nums text-muted-foreground">
            {pageCount} 页 · 更新 {formatDate(item.updated_at)}
          </p>

          {visibleCategories.length > 0 ? (
            <div data-stop-card-click="true" className="flex flex-wrap items-center gap-1">
              {visibleCategories.map((cat) => (
                <button
                  key={cat.category_id}
                  type="button"
                  data-cat-color={cat.color}
                  title={`按「${cat.name}」筛选`}
                  onClick={(event) => {
                    event.preventDefault();
                    event.stopPropagation();
                    onSelectCategoryFilter?.(cat.category_id);
                  }}
                  className="inline-flex max-w-[116px] items-center gap-1 rounded-full border px-1.5 py-0.5 text-[10px] font-medium leading-none transition hover:brightness-95"
                  style={{
                    color: "var(--cat-fg)",
                    backgroundColor: "var(--cat-bg)",
                    borderColor: "var(--cat-border)",
                  }}
                >
                  <span
                    aria-hidden="true"
                    className="size-1.5 shrink-0 rounded-full"
                    style={{ backgroundColor: "var(--cat-dot)" }}
                  />
                  <span className="truncate">{cat.name}</span>
                </button>
              ))}
              {overflowCount > 0 ? (
                <button
                  type="button"
                  title={resolvedCategories.map((c) => c.name).join("、")}
                  aria-label={`还有 ${overflowCount} 个分类标签`}
                  onClick={(event) => {
                    event.preventDefault();
                    event.stopPropagation();
                    if (canManageTags) setTagPopoverOpen(true);
                  }}
                  className="inline-flex items-center rounded-full border border-border bg-muted/60 px-1.5 py-0.5 text-[10px] font-medium leading-none tabular-nums text-muted-foreground transition hover:bg-muted hover:text-foreground"
                >
                  +{overflowCount}
                </button>
              ) : null}
            </div>
          ) : null}
        </div>
      </div>

      {/* 右侧操作簇：收藏星标 + 标签 Popover + 快速阅读眼睛 */}
      {batchMode ? null : (
        <div
          data-stop-card-click="true"
          className="flex shrink-0 items-center gap-1.5 self-center"
        >
          {onToggleFavorite || isFavorite ? (
            <button
              type="button"
              aria-label={isFavorite ? "取消收藏" : "收藏文档"}
              aria-pressed={isFavorite}
              data-favorite={isFavorite ? "true" : "false"}
              title={isFavorite ? "取消收藏" : "收藏文档"}
              disabled={!onToggleFavorite}
              onClick={(event) => {
                event.preventDefault();
                event.stopPropagation();
                void onToggleFavorite?.(item, !isFavorite);
              }}
              className={cn(
                "flex h-8 w-8 items-center justify-center rounded-[var(--ws-control-radius)] transition active:scale-90",
                isFavorite
                  ? "text-[var(--ws-fav-color)] bg-[var(--ws-fav-bg)]"
                  : "text-muted-foreground opacity-60 hover:bg-muted/70 hover:text-[var(--ws-fav-color)] hover:opacity-100",
              )}
            >
              <Star
                className={cn("size-4", isFavorite && "fill-current")}
                strokeWidth={1.9}
                aria-hidden="true"
              />
            </button>
          ) : null}

          {canManageTags ? (
            <CategoryPickerPopover
              mode="single"
              open={tagPopoverOpen}
              onOpenChange={setTagPopoverOpen}
              selectedCategoryIds={categoryIds}
              onToggleCategory={(categoryId, nextChecked) =>
                onToggleCategory!(item, categoryId, nextChecked)
              }
              side="bottom"
              align="end"
              trigger={
                <button
                  type="button"
                  aria-label="管理分类标签"
                  title="管理分类标签"
                  onClick={(event) => event.stopPropagation()}
                  className="flex h-8 w-8 items-center justify-center rounded-[var(--ws-control-radius)] text-muted-foreground transition hover:bg-muted/70 hover:text-foreground active:scale-90"
                >
                  <Tag className="size-4" aria-hidden="true" />
                </button>
              }
            />
          ) : null}

          <button
            type="button"
            className="recent-job-reader flex h-8 w-8 items-center justify-center rounded-[var(--ws-control-radius)] bg-muted/50 text-foreground transition hover:bg-primary hover:text-primary-foreground active:scale-90"
            title={readerAvailable ? "对照阅读" : "读原文"}
            aria-label={readerAvailable ? "对照阅读" : "读原文"}
            onClick={handleEye}
          >
            <Eye className="size-4" aria-hidden="true" />
          </button>
        </div>
      )}
    </div>
  );

  if (batchMode) {
    return rowBody;
  }

  return (
    <ContextMenuPrimitive.Root>
      <ContextMenuPrimitive.Trigger asChild>{rowBody}</ContextMenuPrimitive.Trigger>
      <ContextMenuPrimitive.Portal>
        <ContextMenuPrimitive.Content
          className="z-50 min-w-[168px] overflow-hidden rounded-[var(--ws-control-radius)] border border-border bg-paper p-1 text-xs text-foreground shadow-[0_14px_36px_color-mix(in_srgb,var(--shadow-color)_18%,transparent)]"
        >
          <ContextMenuPrimitive.Item
            onSelect={handleRead}
            className="flex cursor-pointer select-none items-center gap-2 rounded-[6px] px-2.5 py-1.5 outline-none transition-colors focus:bg-[var(--ws-hover-bg)]"
          >
            <Eye className="size-3.5 text-muted-foreground" aria-hidden="true" />
            <span>{readerAvailable ? "对照阅读" : "读原文"}</span>
          </ContextMenuPrimitive.Item>

          {onOpenDetail || onSelect ? (
            <ContextMenuPrimitive.Item
              onSelect={open}
              className="flex cursor-pointer select-none items-center gap-2 rounded-[6px] px-2.5 py-1.5 outline-none transition-colors focus:bg-[var(--ws-hover-bg)]"
            >
              <Info className="size-3.5 text-muted-foreground" aria-hidden="true" />
              <span>查看详情</span>
            </ContextMenuPrimitive.Item>
          ) : null}

          {onToggleFavorite || canManageTags ? (
            <ContextMenuPrimitive.Separator className="my-1 h-px bg-border" />
          ) : null}

          {onToggleFavorite ? (
            <ContextMenuPrimitive.Item
              onSelect={() => void onToggleFavorite(item, !isFavorite)}
              className="flex cursor-pointer select-none items-center gap-2 rounded-[6px] px-2.5 py-1.5 outline-none transition-colors focus:bg-[var(--ws-hover-bg)]"
            >
              <Star
                className={cn(
                  "size-3.5",
                  isFavorite
                    ? "fill-[var(--ws-fav-color)] text-[var(--ws-fav-color)]"
                    : "text-muted-foreground",
                )}
                aria-hidden="true"
              />
              <span>{isFavorite ? "取消收藏" : "收藏文档"}</span>
            </ContextMenuPrimitive.Item>
          ) : null}

          {canManageTags ? (
            <ContextMenuPrimitive.Item
              onSelect={() => setTagPopoverOpen(true)}
              className="flex cursor-pointer select-none items-center gap-2 rounded-[6px] px-2.5 py-1.5 outline-none transition-colors focus:bg-[var(--ws-hover-bg)]"
            >
              <Tag className="size-3.5 text-muted-foreground" aria-hidden="true" />
              <span>管理分类标签</span>
            </ContextMenuPrimitive.Item>
          ) : null}

          {onDelete ? (
            <>
              <ContextMenuPrimitive.Separator className="my-1 h-px bg-border" />
              <ContextMenuPrimitive.Item
                onSelect={() => onDelete(item)}
                className="flex cursor-pointer select-none items-center gap-2 rounded-[6px] px-2.5 py-1.5 text-destructive outline-none transition-colors focus:bg-destructive/10 focus:text-destructive"
              >
                <Trash2 className="size-3.5" aria-hidden="true" />
                <span>删除文档</span>
              </ContextMenuPrimitive.Item>
            </>
          ) : null}
        </ContextMenuPrimitive.Content>
      </ContextMenuPrimitive.Portal>
    </ContextMenuPrimitive.Root>
  );
}

export const BookListRow = memo(BookListRowImpl, areEqual);
