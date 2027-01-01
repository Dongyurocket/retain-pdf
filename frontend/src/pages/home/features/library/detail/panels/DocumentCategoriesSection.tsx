// 书籍详情「简介」Tab：收藏开关 + 多标签分类管理区。
// 兼容 Wave 2 接入 categories-store / CategoryPickerPopover，也支持独立 props 驱动。

import { useMemo, useState } from "react";
import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

export type DocumentCategoryTag = {
  category_id: string;
  name: string;
  color?: string;
};

export type DocumentCategoriesSectionProps = {
  documentId?: string;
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

function IconStar({ filled }: { filled: boolean }) {
  return (
    <svg
      viewBox="0 0 24 24"
      width="13"
      height="13"
      fill={filled ? "currentColor" : "none"}
      stroke="currentColor"
      strokeWidth="1.9"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2" />
    </svg>
  );
}

export function DocumentCategoriesSection({
  documentId = "",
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
}: DocumentCategoriesSectionProps) {
  const [pickerOpen, setPickerOpen] = useState(false);

  const resolvedCategories = useMemo<DocumentCategoryTag[]>(() => {
    if (Array.isArray(categories) && categories.length > 0) {
      return categories;
    }
    if (!Array.isArray(categoryIds) || categoryIds.length === 0) {
      return [];
    }
    const byId = new Map(availableCategories.map((c) => [c.category_id, c]));
    return categoryIds
      .map((id) => byId.get(id))
      .filter((item): item is DocumentCategoryTag => Boolean(item));
  }, [categories, categoryIds, availableCategories]);

  const selectedIds = useMemo(
    () => (categoryIds.length > 0 ? categoryIds : resolvedCategories.map((c) => c.category_id)),
    [categoryIds, resolvedCategories],
  );
  const selectedSet = useMemo(() => new Set(selectedIds), [selectedIds]);
  const unassignedCategories = useMemo(
    () => availableCategories.filter((c) => !selectedSet.has(c.category_id)),
    [availableCategories, selectedSet],
  );

  const canToggleFavorite = Boolean(documentId && onToggleFavorite);
  const canUseBuiltInPicker = !renderCategoryPicker && Boolean(documentId && onAddCategory && availableCategories.length > 0);

  return (
    <div className="book-detail-org-section rounded-xl border border-border/60 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
          收藏与分类
        </span>
        <button
          id="book-detail-favorite-btn"
          type="button"
          className={cn("book-detail-fav-btn", isFavorite && "is-favorite")}
          aria-pressed={Boolean(isFavorite)}
          disabled={!canToggleFavorite || favoriteBusy}
          title={canToggleFavorite ? (isFavorite ? "取消收藏" : "加入收藏夹") : "收藏状态"}
          onClick={() => {
            if (canToggleFavorite) {
              void onToggleFavorite?.(documentId, !isFavorite);
            }
          }}
        >
          <IconStar filled={Boolean(isFavorite)} />
          <span>{isFavorite ? "已收藏" : "收藏"}</span>
        </button>
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-1.5">
        {resolvedCategories.length > 0 ? (
          resolvedCategories.map((cat) => (
            <span
              key={cat.category_id}
              className="book-detail-cat-chip"
              data-cat-color={cat.color || "slate"}
            >
              <span className="book-detail-cat-dot" aria-hidden="true" />
              <span className="max-w-[140px] truncate">{cat.name}</span>
              {onRemoveCategory && documentId ? (
                <button
                  type="button"
                  className="book-detail-cat-remove"
                  aria-label={`移除分类 ${cat.name}`}
                  disabled={categoriesBusy}
                  onClick={() => void onRemoveCategory(documentId, cat.category_id)}
                >
                  ×
                </button>
              ) : null}
            </span>
          ))
        ) : (
          <span className="text-xs text-muted-foreground">未分类</span>
        )}

        {renderCategoryPicker ? (
          renderCategoryPicker({
            documentId,
            selectedCategoryIds: selectedIds,
            disabled: Boolean(categoriesBusy || !documentId),
          })
        ) : canUseBuiltInPicker ? (
          <div className="relative">
            <button
              id="book-detail-add-category-btn"
              type="button"
              className="book-detail-cat-add-btn"
              disabled={categoriesBusy || unassignedCategories.length === 0}
              onClick={() => setPickerOpen((prev) => !prev)}
            >
              + 添加标签
            </button>
            {pickerOpen && unassignedCategories.length > 0 ? (
              <div
                className="book-detail-cat-popover"
                role="menu"
                aria-label="选择分类标签"
              >
                {unassignedCategories.map((cat) => (
                  <button
                    key={cat.category_id}
                    type="button"
                    role="menuitem"
                    className="book-detail-cat-option"
                    data-cat-color={cat.color || "slate"}
                    disabled={categoriesBusy}
                    onClick={() => {
                      setPickerOpen(false);
                      void onAddCategory?.(documentId, cat.category_id);
                    }}
                  >
                    <span className="book-detail-cat-dot" aria-hidden="true" />
                    <span className="truncate">{cat.name}</span>
                  </button>
                ))}
              </div>
            ) : null}
          </div>
        ) : null}
      </div>
    </div>
  );
}
