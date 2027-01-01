import * as React from "react";
import { Popover as PopoverPrimitive } from "radix-ui";
import { Check, Loader2, Minus, Plus, Search } from "lucide-react";
import { cn } from "@/lib/utils";
import {
  CATEGORY_COLORS,
  CATEGORY_COLOR_LABELS,
  categoriesStore,
  useCategoriesStore,
  type CategoriesStore,
  type CategoryColor,
  type CategoryRecord,
} from "./categories-store.js";

interface CategoryPickerBaseProps {
  trigger: React.ReactNode;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  align?: "start" | "center" | "end";
  side?: "top" | "right" | "bottom" | "left";
  sideOffset?: number;
  store?: CategoriesStore;
  categories?: readonly CategoryRecord[];
  disabled?: boolean;
  className?: string;
}

export interface CategoryPickerSingleProps extends CategoryPickerBaseProps {
  mode?: "single";
  selectedCategoryIds: readonly string[];
  onToggleCategory: (categoryId: string, nextChecked: boolean) => void | Promise<void>;
}

export interface CategoryPickerBatchProps extends CategoryPickerBaseProps {
  mode: "batch";
  selectedCounts: Readonly<Record<string, number>>;
  totalSelectedDocs: number;
  onBatchToggleCategory: (
    categoryId: string,
    nextAction: "add" | "remove",
  ) => void | Promise<void>;
}

export type CategoryPickerPopoverProps =
  | CategoryPickerSingleProps
  | CategoryPickerBatchProps;

type CheckState = "checked" | "indeterminate" | "unchecked";

function resolveCheckState(
  props: CategoryPickerPopoverProps,
  categoryId: string,
): CheckState {
  if (props.mode === "batch") {
    const count = props.selectedCounts[categoryId] ?? 0;
    const total = Math.max(0, props.totalSelectedDocs);
    if (total > 0 && count >= total) {
      return "checked";
    }
    if (count > 0) {
      return "indeterminate";
    }
    return "unchecked";
  }
  return props.selectedCategoryIds.includes(categoryId) ? "checked" : "unchecked";
}

export function CategoryPickerPopover(props: CategoryPickerPopoverProps) {
  const {
    trigger,
    open: controlledOpen,
    onOpenChange,
    align = "start",
    side = "bottom",
    sideOffset = 6,
    store = categoriesStore,
    categories: explicitCategories,
    disabled = false,
    className,
  } = props;

  const storeState = useCategoriesStore(store);
  const categories = explicitCategories ?? storeState.categories;

  const [uncontrolledOpen, setUncontrolledOpen] = React.useState(false);
  const isOpen = controlledOpen !== undefined ? controlledOpen : uncontrolledOpen;
  const setOpen = React.useCallback(
    (next: boolean) => {
      if (controlledOpen === undefined) {
        setUncontrolledOpen(next);
      }
      onOpenChange?.(next);
    },
    [controlledOpen, onOpenChange],
  );

  const [search, setSearch] = React.useState("");
  const [newColor, setNewColor] = React.useState<CategoryColor>("blue");
  const [creating, setCreating] = React.useState(false);
  const [createError, setCreateError] = React.useState<string | null>(null);
  const searchInputRef = React.useRef<HTMLInputElement | null>(null);

  React.useEffect(() => {
    if (!isOpen) {
      setSearch("");
      setCreateError(null);
    }
  }, [isOpen]);

  const trimmedQuery = search.trim();
  const normalizedQuery = trimmedQuery.toLowerCase();

  const filteredCategories = React.useMemo(() => {
    if (!normalizedQuery) {
      return categories;
    }
    return categories.filter((cat) => cat.name.toLowerCase().includes(normalizedQuery));
  }, [categories, normalizedQuery]);

  const hasExactMatch = React.useMemo(() => {
    if (!normalizedQuery) {
      return false;
    }
    return categories.some((cat) => cat.name.trim().toLowerCase() === normalizedQuery);
  }, [categories, normalizedQuery]);

  const handleToggle = React.useCallback(
    (categoryId: string) => {
      const checkState = resolveCheckState(props, categoryId);
      if (props.mode === "batch") {
        const nextAction = checkState === "checked" ? "remove" : "add";
        void props.onBatchToggleCategory(categoryId, nextAction);
        return;
      }
      void props.onToggleCategory(categoryId, checkState !== "checked");
    },
    [props],
  );

  const handleCreateAndAttach = React.useCallback(async () => {
    if (!trimmedQuery || creating) {
      return;
    }
    setCreating(true);
    setCreateError(null);
    try {
      const created = await store.createCategory({
        name: trimmedQuery,
        color: newColor,
      });
      if (props.mode === "batch") {
        await props.onBatchToggleCategory(created.category_id, "add");
      } else {
        await props.onToggleCategory(created.category_id, true);
      }
      setSearch("");
      searchInputRef.current?.focus();
    } catch (err) {
      setCreateError(err instanceof Error ? err.message : "创建分类失败，请稍后重试。");
    } finally {
      setCreating(false);
    }
  }, [creating, newColor, props, store, trimmedQuery]);

  return (
    <PopoverPrimitive.Root open={isOpen} onOpenChange={setOpen}>
      <PopoverPrimitive.Trigger asChild disabled={disabled}>
        {trigger}
      </PopoverPrimitive.Trigger>
      <PopoverPrimitive.Portal>
        <PopoverPrimitive.Content
          align={align}
          side={side}
          sideOffset={sideOffset}
          collisionPadding={12}
          onClick={(event) => event.stopPropagation()}
          onOpenAutoFocus={(event) => {
            event.preventDefault();
            searchInputRef.current?.focus();
          }}
          className={cn(
            "z-50 w-64 overflow-hidden border border-border bg-paper text-foreground",
            "rounded-[var(--ws-control-radius)] shadow-[0_14px_36px_color-mix(in_srgb,var(--shadow-color)_18%,transparent)]",
            "data-[state=open]:animate-in data-[state=closed]:animate-out",
            "data-[state=open]:fade-in-0 data-[state=closed]:fade-out-0",
            "data-[state=open]:zoom-in-95 data-[state=closed]:zoom-out-95",
            className,
          )}
        >
          {/* 顶部实时搜索 */}
          <div className="flex items-center gap-2 border-b border-border px-2.5 py-2">
            <Search className="size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
            <input
              ref={searchInputRef}
              type="text"
              value={search}
              onChange={(event) => {
                setSearch(event.target.value);
                if (createError) {
                  setCreateError(null);
                }
              }}
              onKeyDown={(event) => {
                if (event.key === "Enter" && trimmedQuery && !hasExactMatch) {
                  event.preventDefault();
                  void handleCreateAndAttach();
                }
              }}
              placeholder="搜索或新建分类标签..."
              aria-label="搜索或新建分类标签"
              className="w-full bg-transparent text-xs text-foreground placeholder:text-muted-foreground focus:outline-none"
            />
          </div>

          {/* 多选标签列表 */}
          <div
            role="listbox"
            aria-multiselectable="true"
            aria-label="分类标签列表"
            className="max-h-56 overflow-y-auto p-1.5"
          >
            {filteredCategories.length === 0 ? (
              <div className="px-2 py-4 text-center text-xs text-muted-foreground">
                {categories.length === 0
                  ? "暂无分类标签，输入名称即可新建"
                  : "没有匹配的分类标签"}
              </div>
            ) : (
              filteredCategories.map((cat) => {
                const checkState = resolveCheckState(props, cat.category_id);
                const batchCount = props.mode === "batch"
                  ? (props.selectedCounts[cat.category_id] ?? 0)
                  : 0;
                return (
                  <button
                    key={cat.category_id}
                    type="button"
                    role="option"
                    aria-selected={checkState === "checked"}
                    data-state={checkState}
                    onClick={() => handleToggle(cat.category_id)}
                    className={cn(
                      "flex w-full items-center gap-2 rounded-[6px] px-2 py-1.5 text-left text-xs transition-colors",
                      "hover:bg-[var(--ws-hover-bg)] focus-visible:bg-[var(--ws-hover-bg)] focus-visible:outline-none",
                    )}
                  >
                    <span
                      aria-hidden="true"
                      className={cn(
                        "flex size-4 shrink-0 items-center justify-center rounded-[4px] border transition-colors",
                        checkState === "unchecked"
                          ? "border-border bg-transparent text-transparent"
                          : "border-primary bg-primary text-primary-foreground",
                      )}
                    >
                      {checkState === "checked" ? (
                        <Check className="size-3" strokeWidth={2.5} />
                      ) : checkState === "indeterminate" ? (
                        <Minus className="size-3" strokeWidth={2.5} />
                      ) : null}
                    </span>

                    <span
                      data-cat-color={cat.color}
                      aria-hidden="true"
                      className="size-2.5 shrink-0 rounded-full"
                      style={{ backgroundColor: "var(--cat-dot)" }}
                    />

                    <span className="min-w-0 flex-1 truncate text-foreground">
                      {cat.name}
                    </span>

                    {props.mode === "batch" && batchCount > 0 ? (
                      <span className="shrink-0 tabular-nums text-[11px] text-muted-foreground">
                        {batchCount}/{props.totalSelectedDocs}
                      </span>
                    ) : null}
                  </button>
                );
              })
            )}
          </div>

          {/* 底部快速创建并添加 */}
          {trimmedQuery && !hasExactMatch ? (
            <div className="border-t border-border bg-[var(--ws-sidebar-bg)] p-2">
              <div className="mb-2 flex items-center justify-between gap-1 px-0.5">
                <span className="text-[11px] text-muted-foreground">标签色</span>
                <div className="flex items-center gap-1" role="radiogroup" aria-label="选择分类颜色">
                  {CATEGORY_COLORS.map((color) => {
                    const active = newColor === color;
                    return (
                      <button
                        key={color}
                        type="button"
                        role="radio"
                        aria-checked={active}
                        aria-label={CATEGORY_COLOR_LABELS[color]}
                        title={CATEGORY_COLOR_LABELS[color]}
                        data-cat-color={color}
                        onClick={() => setNewColor(color)}
                        className={cn(
                          "size-4 rounded-full border transition-transform",
                          active
                            ? "scale-110 ring-2 ring-primary ring-offset-1 ring-offset-paper"
                            : "opacity-80 hover:scale-105 hover:opacity-100",
                        )}
                        style={{
                          backgroundColor: "var(--cat-dot)",
                          borderColor: "var(--cat-border)",
                        }}
                      />
                    );
                  })}
                </div>
              </div>

              <button
                type="button"
                disabled={creating}
                onClick={() => void handleCreateAndAttach()}
                className={cn(
                  "flex w-full items-center gap-1.5 rounded-[6px] px-2 py-1.5 text-left text-xs font-medium",
                  "bg-[var(--ws-active-bg)] text-foreground transition-colors",
                  "hover:bg-primary hover:text-primary-foreground disabled:opacity-60",
                )}
              >
                {creating ? (
                  <Loader2 className="size-3.5 shrink-0 animate-spin" aria-hidden="true" />
                ) : (
                  <Plus className="size-3.5 shrink-0" aria-hidden="true" />
                )}
                <span className="min-w-0 flex-1 truncate">
                  创建并添加「{trimmedQuery}」
                </span>
              </button>

              {createError ? (
                <p className="mt-1.5 px-0.5 text-[11px] text-destructive" role="alert">
                  {createError}
                </p>
              ) : null}
            </div>
          ) : null}
        </PopoverPrimitive.Content>
      </PopoverPrimitive.Portal>
    </PopoverPrimitive.Root>
  );
}
