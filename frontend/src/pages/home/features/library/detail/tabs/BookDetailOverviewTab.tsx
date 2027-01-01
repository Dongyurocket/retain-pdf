// Tab「书籍简介」——标题 / 标签 / 编辑 + 收藏与多标签分类 + Lite 真实元信息网格。
// 彻底移除 Classic 残留字段（合集 / 未知作者）。

import { TitleMetaPanel } from "../panels/TitleMetaPanel.jsx";
import {
  DocumentCategoriesSection,
  type DocumentCategoryTag,
} from "../panels/DocumentCategoriesSection.jsx";

function formatBytes(bytes: unknown) {
  const n = Number(bytes);
  if (!Number.isFinite(n) || n <= 0) return "";
  return n < 1024 * 1024 ? `${(n / 1024).toFixed(0)} KB` : `${(n / 1024 / 1024).toFixed(1)} MB`;
}

function formatDate(value: unknown) {
  const raw = `${value || ""}`.trim();
  if (!raw) return "";
  const parsed = new Date(raw);
  if (Number.isNaN(parsed.getTime())) return raw;
  return new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(parsed);
}

function formatDuration(seconds: unknown) {
  const n = Number(seconds);
  if (!Number.isFinite(n) || n <= 0) return "";
  const total = Math.round(n);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  if (hours > 0) return `${hours}小时 ${minutes}分`;
  if (minutes > 0) return `${minutes}分 ${secs}秒`;
  return `${secs}秒`;
}

function MetaCell({ label, children }: { label: string; children: any }) {
  return (
    <div className="min-w-0">
      <dt className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground/80">{label}</dt>
      <dd className="mt-0.5 truncate text-sm font-medium text-foreground tabular-nums">{children}</dd>
    </div>
  );
}

export type BookDetailOverviewTabProps = {
  documentId?: string;
  pageCount?: number;
  bytes?: number;
  addedAt?: string;
  updatedAt?: string;
  translationEngine?: string;
  durationSeconds?: number;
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
  }) => any;
  [key: string]: any;
};

export function BookDetailOverviewTab({
  documentId = "",
  pageCount,
  bytes,
  addedAt,
  updatedAt,
  translationEngine = "",
  durationSeconds,
  isFavorite = false,
  favoriteBusy = false,
  onToggleFavorite,
  categoryIds = [],
  categories,
  availableCategories = [],
  categoriesBusy = false,
  onAddCategory,
  onRemoveCategory,
  renderCategoryPicker,
  ...titleMetaProps
}: BookDetailOverviewTabProps) {
  const sizeText = formatBytes(bytes);
  const addedText = formatDate(addedAt);
  const updatedText = formatDate(updatedAt);
  const durationText = formatDuration(durationSeconds);
  const engineText = `${translationEngine || ""}`.trim();

  return (
    <div
      className="book-detail-tab-overview space-y-4"
      data-book-detail-tab="overview"
    >
      <TitleMetaPanel {...(titleMetaProps as any)} />

      <DocumentCategoriesSection
        documentId={documentId}
        isFavorite={isFavorite}
        favoriteBusy={favoriteBusy}
        onToggleFavorite={onToggleFavorite}
        categoryIds={categoryIds}
        categories={categories}
        availableCategories={availableCategories}
        categoriesBusy={categoriesBusy}
        onAddCategory={onAddCategory}
        onRemoveCategory={onRemoveCategory}
        renderCategoryPicker={renderCategoryPicker}
      />

      <dl className="grid grid-cols-2 gap-x-6 gap-y-4 rounded-xl border border-border/60 p-4 sm:grid-cols-3">
        <MetaCell label="页数">{pageCount ? `${pageCount} 页` : "—"}</MetaCell>
        <MetaCell label="文件大小">{sizeText || "—"}</MetaCell>
        <MetaCell label="入库时间">{addedText || "—"}</MetaCell>
        {updatedText ? <MetaCell label="更新时间">{updatedText}</MetaCell> : null}
        {engineText ? <MetaCell label="翻译引擎">{engineText}</MetaCell> : null}
        {durationText ? <MetaCell label="翻译耗时">{durationText}</MetaCell> : null}
      </dl>
    </div>
  );
}
