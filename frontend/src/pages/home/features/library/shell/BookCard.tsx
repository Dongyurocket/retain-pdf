// BookCard —— 图书馆一等 UI 组件：纸感封面壳 + 四角零碰撞交互。
//
// 壳负责:
//   - 封面 / 纸张骨架占位 / 左上状态徽标(或批量勾选框) / 右上收藏星标 / 底部进度与快捷浮条
//   - 右键上下文菜单(对照阅读 / 详情 / 收藏 / 分类标签 / 删除)
//   - 标题(CSS line-clamp-2，无 JS 30 字硬截断) + 单行元信息 + 多标签胶囊(最多 2 个 + +N)
//   - 点卡片本体 → 打开详情(或批量选中)

import { memo, useMemo, useState } from "react";
import { ContextMenu as ContextMenuPrimitive } from "radix-ui";
import {
  Check,
  Eye,
  Info,
  Languages,
  Plus,
  Star,
  Tag,
  Trash2,
} from "lucide-react";
import { cn } from "@/lib/utils";
import {
  isLibraryCardProcessing,
  isLibraryCardQueued,
  libraryCardBadge,
  libraryCardProcessingLabel,
} from "../display/library-card-badge.js";
import { BadgeIcon } from "../display/library-card-badge-icon.jsx";
import { BookCardProcessingOverlay } from "../display/BookCardProcessingOverlay.jsx";
import { useRecentJobCover } from "../display/useRecentJobCover.js";
import {
  bookCardActionsSignature,
  buildDefaultBookCardActions,
} from "../actions/index.js";
import type { BookCardAction, LibraryCardItem } from "../types.js";
import { CategoryPickerPopover } from "../../workspace/CategoryPickerPopover.jsx";
import type { CategoryRecord } from "../../workspace/categories-store.js";
import {
  isRecentJobActive,
  recentJobProgressPercent,
  isLibraryOnlyItem,
} from "../../../composition/external.js";

export type CategoriesLookup =
  | ReadonlyMap<string, CategoryRecord>
  | Readonly<Record<string, CategoryRecord>>;

export type BookCardProps = {
  item: LibraryCardItem;
  actions?: BookCardAction[];
  onSelect?: (jobId: string) => void;
  onOpenDetail?: (item: LibraryCardItem) => void;
  onReader?: (jobId: string) => void;
  onReadSource?: (documentId: string) => void;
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

function formatCardDate(value: string | null | undefined) {
  const raw = `${value || ""}`.trim();
  if (!raw) return "-";
  const parsed = new Date(raw);
  if (Number.isNaN(parsed.getTime())) return raw;
  return new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(parsed);
}

export function extractItemCategoryIds(item: LibraryCardItem = {}): string[] {
  const raw = item.category_ids;
  if (!Array.isArray(raw)) return [];
  const result: string[] = [];
  for (const id of raw) {
    if (typeof id === "string") {
      const trimmed = id.trim();
      if (trimmed) result.push(trimmed);
    }
  }
  return result;
}

export function resolveItemCategories(
  categoryIds: readonly string[],
  categoriesMap?: CategoriesLookup,
): CategoryRecord[] {
  if (!categoriesMap || categoryIds.length === 0) return [];
  const resolved: CategoryRecord[] = [];
  for (const id of categoryIds) {
    const rec = categoriesMap instanceof Map
      ? categoriesMap.get(id)
      : (categoriesMap as Readonly<Record<string, CategoryRecord>>)[id];
    if (rec) resolved.push(rec);
  }
  return resolved;
}

export function resolveFullCardTitle(item: LibraryCardItem = {}): string {
  const raw = `${item.title || item.display_name || item.job_id || "-"}`.trim();
  return raw || "-";
}

/** memo / 列表行共用：item 展示签名（进度、标题、收藏、分类变了才重渲）。 */
export function cardSignatureOf(item: LibraryCardItem = {}) {
  const progress = item.progress && typeof item.progress === "object" ? item.progress : {};
  const runtimeProgress =
    item.runtime_status?.progress && typeof item.runtime_status.progress === "object"
      ? item.runtime_status.progress
      : {};
  const categoryIds = extractItemCategoryIds(item).join(",");
  return [
    item.job_id,
    item.document_id,
    item.library_only ? "lib" : "",
    item.reading_status,
    item.updated_at,
    item.status,
    item.display_stage,
    item.substage,
    progress.current,
    progress.total,
    progress.percent,
    runtimeProgress.current,
    runtimeProgress.total,
    runtimeProgress.percent,
    item.title,
    item.display_name,
    item.page_count,
    item.cover_url,
    item.thumbnail_url,
    item.stage_detail,
    item.runtime_status?.detail,
    item.is_favorite ? "1" : "0",
    item.favorited_at,
    categoryIds,
  ]
    .map((value) => `${value ?? ""}`)
    .join("|");
}

const renderCountsForTests = new Map<string, number>();
export function getCardRenderCountForTests(jobId?: string | null) {
  return renderCountsForTests.get(`${jobId || ""}`) || 0;
}
export function resetCardRenderCountsForTests() {
  renderCountsForTests.clear();
}

function resolveActionIcon(icon: BookCardAction["icon"]) {
  if (icon == null || icon === "eye") return <Eye className="size-3.5 shrink-0" aria-hidden="true" />;
  if (icon === "languages") return <Languages className="size-3.5 shrink-0" aria-hidden="true" />;
  if (icon === "info") return <Info className="size-3.5 shrink-0" aria-hidden="true" />;
  return icon;
}

/**
 * 壳上的单个操作钮（也可被外部单独 import 复用）。
 */
export function BookCardActionButton({
  action,
  item,
  compact = false,
  className,
}: {
  action?: BookCardAction | null;
  item?: LibraryCardItem;
  compact?: boolean;
  className?: string;
}) {
  const label = `${action?.label || action?.id || "操作"}`.trim();
  return (
    <button
      type="button"
      data-book-card-action={action?.id || ""}
      className={cn(
        "book-card-action-btn pointer-events-auto inline-flex items-center justify-center gap-1 rounded-[var(--ws-control-radius)] border border-[var(--ws-hairline)] bg-paper/95 text-foreground shadow-sm backdrop-blur-[6px] transition hover:bg-primary hover:text-primary-foreground active:scale-95 disabled:opacity-50",
        compact ? "h-7 w-7 shrink-0" : "h-7 flex-1 px-2 text-[11px] font-medium leading-none",
        action?.className,
        className,
      )}
      title={label}
      aria-label={label}
      disabled={Boolean(action?.disabled)}
      onClick={(event) => {
        event.preventDefault();
        event.stopPropagation();
        if (action?.disabled) return;
        action?.onClick?.(event, item);
      }}
    >
      {resolveActionIcon(action?.icon)}
      {!compact ? <span className="truncate">{label}</span> : null}
    </button>
  );
}

/** 无封面时的极简纸张骨架占位（替代冰冷灰图标） */
function CoverSkeletonPlaceholder() {
  return (
    <div
      className="relative flex h-full w-full flex-col justify-between bg-paper p-4 text-muted-foreground"
      aria-hidden="true"
    >
      <div className="space-y-2 pt-5">
        <div className="h-2 w-3/4 rounded-full bg-muted/80" />
        <div className="h-2 w-1/2 rounded-full bg-muted/65" />
        <div className="pt-2 space-y-1.5">
          <div className="h-1.5 w-full rounded-full bg-muted/55" />
          <div className="h-1.5 w-11/12 rounded-full bg-muted/55" />
          <div className="h-1.5 w-4/5 rounded-full bg-muted/45" />
          <div className="h-1.5 w-9/12 rounded-full bg-muted/40" />
        </div>
      </div>
      <div className="flex items-center justify-between border-t border-[var(--ws-hairline)] pt-2">
        <span className="h-1.5 w-10 rounded-full bg-muted/55" />
        <span className="rounded px-1.5 py-0.5 text-[9px] font-semibold tracking-wider text-muted-foreground/80 bg-muted/50">
          PDF
        </span>
      </div>
    </div>
  );
}

function areBookCardPropsEqual(prev: BookCardProps, next: BookCardProps) {
  return (
    prev.onSelect === next.onSelect &&
    prev.onOpenDetail === next.onOpenDetail &&
    prev.batchMode === next.batchMode &&
    prev.selected === next.selected &&
    prev.onToggleSelect === next.onToggleSelect &&
    prev.onReader === next.onReader &&
    prev.onReadSource === next.onReadSource &&
    prev.categoriesMap === next.categoriesMap &&
    prev.onToggleFavorite === next.onToggleFavorite &&
    prev.onToggleCategory === next.onToggleCategory &&
    prev.onSelectCategoryFilter === next.onSelectCategoryFilter &&
    prev.onDelete === next.onDelete &&
    prev.fadingOut === next.fadingOut &&
    bookCardActionsSignature(prev.actions) === bookCardActionsSignature(next.actions) &&
    cardSignatureOf(prev.item) === cardSignatureOf(next.item)
  );
}

const MAX_CARD_VISIBLE_TAGS = 2;

function BookCardImpl({
  item,
  actions: actionsProp,
  onSelect,
  onOpenDetail,
  onReader,
  onReadSource,
  batchMode = false,
  selected = false,
  onToggleSelect,
  categoriesMap,
  onToggleFavorite,
  onToggleCategory,
  onSelectCategoryFilter,
  onDelete,
  fadingOut = false,
}: BookCardProps) {
  const [tagPopoverOpen, setTagPopoverOpen] = useState(false);

  const libraryOnly = isLibraryOnlyItem(item);
  const documentId = `${item.document_id || ""}`.trim();
  const jobId = `${item.job_id || ""}`.trim();
  const active = isRecentJobActive(item);
  const fullTitle = resolveFullCardTitle(item);
  const pageCount = item.page_count || "-";
  const updatedAt = formatCardDate(item.updated_at);
  const badge = libraryCardBadge(item);
  const processing = isLibraryCardProcessing(item);
  const queued = isLibraryCardQueued(item);
  const stageLabel = processing ? libraryCardProcessingLabel(item) : "";
  const percent = active ? recentJobProgressPercent(item) : NaN;
  const isFavorite = Boolean(item.is_favorite);
  const readerAvailable = `${item.status || ""}`.trim() === "succeeded";

  const categoryIds = useMemo(() => extractItemCategoryIds(item), [item.category_ids]);
  const resolvedCategories = useMemo(
    () => resolveItemCategories(categoryIds, categoriesMap),
    [categoryIds, categoriesMap],
  );
  const visibleCategories = resolvedCategories.slice(0, MAX_CARD_VISIBLE_TAGS);
  const overflowCount = Math.max(0, resolvedCategories.length - MAX_CARD_VISIBLE_TAGS);

  renderCountsForTests.set(jobId, (renderCountsForTests.get(jobId) || 0) + 1);
  const coverUrl = useRecentJobCover(item);

  const actions = Array.isArray(actionsProp)
    ? actionsProp
    : buildDefaultBookCardActions(item, { onReader, onReadSource });

  const primaryAction = actions[0] ?? null;
  const extraActions = actions.slice(1);
  const canManageTags = Boolean(onToggleCategory && documentId && !batchMode);

  function openTarget() {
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

  function handleCardClick(event: React.MouseEvent<HTMLDivElement>) {
    const target = event.target as HTMLElement | null;
    if (target?.closest?.("button, [data-stop-card-click='true'], [role='menu'], [role='listbox']")) {
      return;
    }
    event.preventDefault();
    openTarget();
  }

  function handleKeyDown(event: React.KeyboardEvent<HTMLDivElement>) {
    if (event.key !== "Enter" && event.key !== " ") return;
    const target = event.target as HTMLElement | null;
    if (target?.closest?.("button, [data-stop-card-click='true']")) return;
    event.preventDefault();
    openTarget();
  }

  function handleReadFromMenu() {
    if (primaryAction && !primaryAction.disabled) {
      primaryAction.onClick?.(undefined, item);
      return;
    }
    if (readerAvailable && jobId) {
      onReader?.(jobId);
      return;
    }
    if (documentId) {
      onReadSource?.(documentId);
    }
  }

  const cardBody = (
    <div
      className={cn(
        "book-card recent-job-item group text-left transition-[transform,opacity] duration-200 ease-[var(--ease-out)] active:scale-[0.99]",
        fadingOut && "pointer-events-none scale-[0.97] opacity-0 duration-250",
      )}
      role="button"
      tabIndex={0}
      data-book-card="true"
      data-job-id={item.job_id || ""}
      data-document-id={item.document_id || ""}
      data-library-only={libraryOnly ? "true" : "false"}
      data-status={item.status || ""}
      data-updated-at={item.updated_at || ""}
      data-favorite={isFavorite ? "true" : "false"}
      onClick={handleCardClick}
      onKeyDown={handleKeyDown}
    >
      {/* 纸感封面区：aspect-[3/4]，四角零碰撞 */}
      <div
        className={cn(
          "relative aspect-[3/4] w-full overflow-hidden rounded-[var(--ws-card-radius)] border border-[var(--ws-hairline)] bg-[var(--ws-card-bg)] shadow-[0_2px_12px_color-mix(in_srgb,var(--shadow-color)_7%,transparent)] transition-[transform,box-shadow,border-color] duration-200 ease-[var(--ease-out)]",
          !batchMode &&
            "group-hover:-translate-y-0.5 group-hover:shadow-[0_10px_28px_color-mix(in_srgb,var(--shadow-color)_13%,transparent)]",
          !batchMode &&
            "group-focus-within:-translate-y-0.5 group-focus-within:shadow-[0_10px_28px_color-mix(in_srgb,var(--shadow-color)_13%,transparent)]",
          batchMode && selected && "ring-2 ring-primary ring-offset-2 ring-offset-background",
        )}
      >
        {coverUrl ? (
          <img src={coverUrl} alt="" className="h-full w-full bg-paper object-contain" />
        ) : (
          <CoverSkeletonPlaceholder />
        )}

        {/* 左侧书脊微高光 */}
        <div
          className="pointer-events-none absolute inset-y-0 left-0 z-[2] w-1 bg-gradient-to-r from-scrim/10 to-transparent"
          aria-hidden="true"
        />

        {/* 进行中浮层（区分排队中 vs 运行中） */}
        {processing ? (
          <BookCardProcessingOverlay
            state={queued ? "queued" : "running"}
            stageLabel={stageLabel}
            percent={percent}
            hideTopBadge={batchMode}
          />
        ) : null}

        {/* 左上角：批量勾选框 OR 语义状态徽标 */}
        {batchMode ? (
          <>
            <div
              className={cn(
                "pointer-events-none absolute inset-0 z-[6] transition-colors",
                selected ? "bg-primary/10" : "bg-transparent",
              )}
              aria-hidden="true"
            />
            <div
              className={cn(
                "absolute left-2 top-2 z-10 flex h-5 w-5 items-center justify-center rounded-full border-2 shadow-sm transition-colors",
                selected
                  ? "border-primary bg-primary text-primary-foreground"
                  : "border-foreground/55 bg-paper/90 text-transparent backdrop-blur-[2px]",
              )}
              aria-hidden="true"
            >
              <Check className="size-3" strokeWidth={2.75} />
            </div>
          </>
        ) : badge && !processing ? (
          <div className="pointer-events-none absolute left-2 top-2 z-10 max-w-[calc(100%-3rem)]">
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
          </div>
        ) : null}

        {/* 右上角：独立收藏星标按钮 */}
        {!batchMode && (onToggleFavorite || isFavorite) ? (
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
              "absolute right-2 top-2 z-10 flex h-7 w-7 items-center justify-center rounded-full border border-[var(--ws-hairline)] shadow-sm backdrop-blur-[4px] transition-all duration-150 active:scale-90",
              isFavorite
                ? "opacity-100 bg-paper/95 text-[var(--ws-fav-color)]"
                : "opacity-0 group-hover:opacity-100 group-focus-within:opacity-100 focus-visible:opacity-100 bg-paper/90 text-muted-foreground hover:text-[var(--ws-fav-color)]",
            )}
          >
            <Star
              className={cn("size-3.5 transition-transform", isFavorite && "fill-current")}
              strokeWidth={2}
              aria-hidden="true"
            />
          </button>
        ) : null}

        {/* 底部悬停快捷浮条（滑入不整体遮暗封面） */}
        {!batchMode && (primaryAction || canManageTags || onOpenDetail || onSelect) ? (
          <div
            data-stop-card-click="true"
            className={cn(
              "book-card-actions pointer-events-none absolute inset-x-2 z-10 flex items-center gap-1 transition-all duration-150 ease-[var(--ease-out)]",
              processing && !queued ? "bottom-2.5" : "bottom-2",
              tagPopoverOpen
                ? "translate-y-0 opacity-100"
                : "translate-y-1.5 opacity-0 group-hover:translate-y-0 group-hover:opacity-100 group-focus-within:translate-y-0 group-focus-within:opacity-100",
            )}
          >
            {primaryAction ? (
              <BookCardActionButton action={primaryAction} item={item} />
            ) : null}
            {extraActions.map((action) => (
              <BookCardActionButton
                key={action.id || action.label}
                action={action}
                item={item}
                compact
              />
            ))}
            {canManageTags ? (
              <CategoryPickerPopover
                mode="single"
                open={tagPopoverOpen}
                onOpenChange={setTagPopoverOpen}
                selectedCategoryIds={categoryIds}
                onToggleCategory={(categoryId, nextChecked) =>
                  onToggleCategory!(item, categoryId, nextChecked)
                }
                side="top"
                align="end"
                trigger={
                  <button
                    type="button"
                    aria-label="管理分类标签"
                    title="管理分类标签"
                    onClick={(event) => event.stopPropagation()}
                    className="pointer-events-auto flex h-7 w-7 shrink-0 items-center justify-center rounded-[var(--ws-control-radius)] border border-[var(--ws-hairline)] bg-paper/95 text-foreground shadow-sm backdrop-blur-[6px] transition hover:bg-primary hover:text-primary-foreground active:scale-95"
                  >
                    <Tag className="size-3.5" aria-hidden="true" />
                  </button>
                }
              />
            ) : null}
            {onOpenDetail || onSelect ? (
              <button
                type="button"
                aria-label="查看详情"
                title="查看详情"
                onClick={(event) => {
                  event.preventDefault();
                  event.stopPropagation();
                  openTarget();
                }}
                className="pointer-events-auto flex h-7 w-7 shrink-0 items-center justify-center rounded-[var(--ws-control-radius)] border border-[var(--ws-hairline)] bg-paper/95 text-foreground shadow-sm backdrop-blur-[6px] transition hover:bg-primary hover:text-primary-foreground active:scale-95"
              >
                <Info className="size-3.5" aria-hidden="true" />
              </button>
            ) : null}
          </div>
        ) : null}
      </div>

      {/* 卡片信息区：2 行标题 + 单行元信息 + 多标签胶囊 */}
      <div className="mt-2 flex flex-col gap-1">
        <h3
          className="book-card-title recent-job-id line-clamp-2 text-xs font-semibold leading-snug text-foreground transition-colors group-hover:text-primary"
          title={fullTitle}
        >
          {fullTitle}
        </h3>
        <p className="book-card-meta recent-job-real-id line-clamp-1 text-[11px] tabular-nums text-muted-foreground">
          {pageCount} 页 · {updatedAt}
        </p>

        {/* 多标签分类胶囊区 */}
        {visibleCategories.length > 0 || canManageTags ? (
          <div
            data-stop-card-click="true"
            className="mt-0.5 flex min-h-[20px] flex-wrap items-center gap-1"
          >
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
                className="inline-flex max-w-[96px] items-center gap-1 rounded-full border px-1.5 py-0.5 text-[10px] font-medium leading-none transition hover:brightness-95"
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

            {visibleCategories.length === 0 && canManageTags ? (
              <button
                type="button"
                aria-label="添加分类标签"
                onClick={(event) => {
                  event.preventDefault();
                  event.stopPropagation();
                  setTagPopoverOpen(true);
                }}
                className="inline-flex items-center gap-0.5 rounded-full border border-dashed border-border px-1.5 py-0.5 text-[10px] leading-none text-muted-foreground opacity-0 transition group-hover:opacity-100 group-focus-within:opacity-100 hover:border-foreground/40 hover:text-foreground focus-visible:opacity-100"
              >
                <Plus className="size-2.5" aria-hidden="true" />
                <span>标签</span>
              </button>
            ) : null}
          </div>
        ) : null}
      </div>
    </div>
  );

  if (batchMode) {
    return cardBody;
  }

  return (
    <ContextMenuPrimitive.Root>
      <ContextMenuPrimitive.Trigger asChild>{cardBody}</ContextMenuPrimitive.Trigger>
      <ContextMenuPrimitive.Portal>
        <ContextMenuPrimitive.Content
          className="z-50 min-w-[168px] overflow-hidden rounded-[var(--ws-control-radius)] border border-border bg-paper p-1 text-xs text-foreground shadow-[0_14px_36px_color-mix(in_srgb,var(--shadow-color)_18%,transparent)]"
        >
          <ContextMenuPrimitive.Item
            onSelect={handleReadFromMenu}
            className="flex cursor-pointer select-none items-center gap-2 rounded-[6px] px-2.5 py-1.5 outline-none transition-colors focus:bg-[var(--ws-hover-bg)]"
          >
            <Eye className="size-3.5 text-muted-foreground" aria-hidden="true" />
            <span>{readerAvailable ? "对照阅读" : "读原文"}</span>
          </ContextMenuPrimitive.Item>

          {onOpenDetail || onSelect ? (
            <ContextMenuPrimitive.Item
              onSelect={openTarget}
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

export const BookCard = memo(BookCardImpl, areBookCardPropsEqual);

// 工厂 re-export：阅读 / 翻译各自独立模块，见 book-card-actions/
export {
  BOOK_CARD_ACTION_READ,
  BOOK_CARD_ACTION_TRANSLATE,
  buildReadBookCardAction,
  buildTranslateBookCardAction,
  buildDefaultBookCardActions,
  buildShelfBookCardActions,
  bookCardActionsSignature,
} from "../actions/index.js";
