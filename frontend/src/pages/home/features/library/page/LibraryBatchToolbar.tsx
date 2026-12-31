// 批量选择工具栏（RetainPDF Lite：取消 / 全选 / 删除；已移除合集分组操作）。

function IconTrash(props) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" width="14" height="14" {...props}>
      <path d="M4 7h16M9 7V5a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2m-9 0 1 13a1 1 0 0 0 1 1h8a1 1 0 0 0 1-1l1-13" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

export function LibraryBatchToolbar({
  count,
  totalSelectable,
  allSelected,
  onSelectAll,
  onCancel,
  onDelete,
  busy = false,
}: {
  count: number;
  totalSelectable: number;
  allSelected: boolean;
  onSelectAll: () => void;
  onCancel: () => void;
  onDelete: () => void;
  busy?: boolean;
}) {
  const hasSelection = count > 0;

  return (
    <div className="library-search-dock" aria-label="批量操作工具栏">
      <div className="flex min-h-[52px] flex-wrap items-center gap-2 rounded-full border border-[color-mix(in_srgb,color-mix(in_srgb,var(--line)_85%,var(--muted))_82%,transparent)] bg-paper/82 p-2 pl-4 shadow-[0_18px_46px_color-mix(in_srgb,var(--shadow-color)_12%,transparent)] backdrop-blur-[18px]">
        <button
          type="button"
          className="shrink-0 rounded-[var(--btn-radius)] px-2 py-1 text-xs font-medium text-muted-foreground transition active:scale-95 hover:bg-muted/40 hover:text-foreground"
          onClick={onCancel}
        >取消</button>

        <span className="shrink-0 text-xs tabular-nums text-muted-foreground">
          已选 {count}{Number.isFinite(totalSelectable) ? ` / ${totalSelectable}` : ""}
        </span>

        <button
          type="button"
          className="shrink-0 rounded-[var(--btn-radius)] border border-border px-3 py-1.5 text-xs transition active:scale-95 hover:bg-muted/30 disabled:pointer-events-none disabled:opacity-50"
          disabled={busy || !totalSelectable}
          onClick={onSelectAll}
        >{allSelected ? "取消全选" : `全选已加载${Number.isFinite(totalSelectable) ? `(${totalSelectable})` : ""}`}</button>

        <div className="ml-auto flex shrink-0 items-center gap-2">
          <button
            type="button"
            className="inline-flex h-8 items-center gap-1.5 rounded-[var(--btn-radius)] border border-destructive/30 bg-paper px-3 text-xs font-medium text-destructive transition active:scale-95 hover:bg-destructive/10 disabled:pointer-events-none disabled:opacity-50"
            disabled={busy || !hasSelection}
            onClick={onDelete}
          >
            <IconTrash />
            删除
          </button>
        </div>
      </div>
    </div>
  );
}
