// 书架工具栏(照搬 PDF_MD_lib 的 LibraryCollectionContextBar):左侧上下文标签 +
// 数量;右侧排序下拉 + 网格/列表切换(筛选按钮在后续阶段接)。

import { cn } from "@/lib/utils";
import { RefreshCw } from "lucide-react";

const SORT_OPTIONS = [
  { value: "updated", label: "最近更新" },
  { value: "created", label: "最近上传" },
  { value: "opened", label: "最近阅读" },
  { value: "title", label: "标题" },
];

function IconGrid() {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" width="14" height="14">
      <rect x="3" y="3" width="7" height="7" rx="1.5" /><rect x="14" y="3" width="7" height="7" rx="1.5" />
      <rect x="3" y="14" width="7" height="7" rx="1.5" /><rect x="14" y="14" width="7" height="7" rx="1.5" />
    </svg>
  );
}
function IconList() {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" width="14" height="14" strokeLinecap="round">
      <path d="M8 6h13M8 12h13M8 18h13M3.5 6h.01M3.5 12h.01M3.5 18h.01" />
    </svg>
  );
}
function IconCheckSquare(props) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" width="14" height="14" strokeLinecap="round" strokeLinejoin="round" {...props}>
      <rect x="3.5" y="3.5" width="17" height="17" rx="3" />
      <path d="m8 12 2.5 2.5L16 9" />
    </svg>
  );
}

export function LibraryToolbar({
  count, viewMode, setViewMode, sortMode, setSortMode, filterSlot = null,
  batchMode = false, onToggleBatchMode = null, onRefresh = null, refreshing = false,
}) {
  return (
    <div className="mb-4 border-b border-border/60 pb-3">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex min-w-0 items-baseline gap-2">
          <span className="truncate text-[15px] font-semibold tracking-tight text-foreground sm:text-[16px]">任务历史</span>
          {Number.isFinite(count) ? (
            <span className="inline-flex h-5 shrink-0 items-center rounded-full bg-muted/75 px-2 text-[11px] font-medium tabular-nums text-muted-foreground">{count}</span>
          ) : null}
        </div>

        <div className="flex flex-wrap items-center gap-2 sm:justify-end">
          {onToggleBatchMode ? (
            <button
              type="button"
              title="批量操作" aria-label="批量操作" aria-pressed={batchMode}
              onClick={() => onToggleBatchMode(!batchMode)}
              className={cn(
                "inline-flex h-8 items-center gap-1.5 rounded-[var(--btn-radius)] border px-3 text-xs font-medium transition active:scale-95",
                batchMode
                  ? "border-transparent bg-primary text-primary-foreground"
                  : "border-border text-foreground hover:bg-muted/40",
              )}
            ><IconCheckSquare className={batchMode ? "opacity-100" : "opacity-80"} />批量</button>
          ) : null}

          {onRefresh ? (
            <button
              type="button"
              title="刷新列表"
              aria-label="刷新列表"
              onClick={onRefresh}
              disabled={refreshing}
              className="inline-flex h-8 w-8 items-center justify-center rounded-[var(--btn-radius)] border border-border text-foreground hover:bg-muted/40 disabled:cursor-wait disabled:opacity-50"
            >
              <RefreshCw size={14} className={refreshing ? "animate-spin" : ""} aria-hidden />
            </button>
          ) : null}

          {filterSlot}

          <label className="inline-flex h-8 shrink-0 items-center rounded-[var(--btn-radius)] px-2.5 text-xs transition-colors hover:bg-muted/40">
            <span className="sr-only">排序</span>
            <select
              value={sortMode}
              onChange={(e) => setSortMode(e.target.value)}
              aria-label="排序方式"
              className="h-full max-w-[7.5rem] cursor-pointer rounded-none border-0 bg-transparent py-0 pl-0 pr-5 text-xs text-foreground outline-none"
            >
              {SORT_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
          </label>

          <div className="hidden h-5 w-px bg-border/70 sm:block" aria-hidden />

          <div className="inline-flex h-8 shrink-0 items-center rounded-[var(--btn-radius)] bg-muted/40 p-0.5" role="group" aria-label="视图">
            <button
              type="button" title="网格" aria-label="网格视图" aria-pressed={viewMode === "grid"}
              onClick={() => setViewMode("grid")}
              className={cn("inline-flex h-7 w-7 items-center justify-center rounded-[var(--btn-radius)] transition active:scale-90",
                viewMode === "grid" ? "bg-paper text-foreground shadow-sm" : "text-muted-foreground hover:bg-paper/70 hover:text-foreground")}
            ><IconGrid /></button>
            <button
              type="button" title="列表" aria-label="列表视图" aria-pressed={viewMode === "list"}
              onClick={() => setViewMode("list")}
              className={cn("inline-flex h-7 w-7 items-center justify-center rounded-[var(--btn-radius)] transition active:scale-90",
                viewMode === "list" ? "bg-paper text-foreground shadow-sm" : "text-muted-foreground hover:bg-paper/70 hover:text-foreground")}
            ><IconList /></button>
          </div>
        </div>
      </div>
    </div>
  );
}
