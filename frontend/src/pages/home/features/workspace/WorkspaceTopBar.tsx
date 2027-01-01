import { useEffect, useRef } from "react";
import { ArrowDownWideNarrow, LayoutGrid, List, ListChecks, Menu, PanelLeftOpen, Plus, RefreshCw, Search, Star, X } from "lucide-react";
import { TRANSLATION_WORKFLOW_DIALOG } from "../../composition/external.js";
import { useCategoriesStore } from "./categories-store.js";
import { useWorkspaceFilterStore, workspaceFilterStore as filters, type WorkspaceSortMode } from "./workspace-filter-store.js";

const sortLabels: Record<WorkspaceSortMode, string> = {
  updated: "最近更新", created: "最近添加", opened: "最近阅读", title: "标题 A-Z", favorited: "收藏时间",
};

export interface WorkspaceTopBarProps {
  resultCount: number;
  batchMode: boolean;
  refreshing?: boolean;
  workflowOpen?: boolean;
  workflowMode?: string;
  onToggleBatchMode: () => void;
  onRefresh: () => void;
  onAddPdf: () => void;
}

export function WorkspaceTopBar(props: WorkspaceTopBarProps) {
  const { activeScope: scope, query, sortMode, viewMode, sidebarCollapsed, mobileSidebarOpen } = useWorkspaceFilterStore();
  const { categoryMap } = useCategoriesStore();
  const categories = scope.kind === "categories" ? scope.categoryIds.map(id => categoryMap[id]).filter(Boolean) : [];
  const title = scope.kind === "categories" ? categories.map(cat => cat.name).join("、") || "我的分类"
    : { all: "全部文档", favorites: "收藏夹", uncategorized: "未分类" }[scope.kind];
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => {
    function focusSearch(event: KeyboardEvent) {
      if (!(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== "k" || event.defaultPrevented
        || document.querySelector('[role="dialog"][data-state="open"], [aria-modal="true"]')) return;
      event.preventDefault();
      input.current?.focus();
      input.current?.select();
    }
    window.addEventListener("keydown", focusSearch);
    return () => window.removeEventListener("keydown", focusSearch);
  }, []);

  return (
    <header className="ws-topbar">
      <button className="ws-mobile" type="button" aria-label="打开侧栏" aria-expanded={mobileSidebarOpen}
        aria-controls="ws-sidebar" onClick={() => filters.setMobileSidebarOpen(true)}><Menu size={18}/></button>
      {sidebarCollapsed && <button className="ws-desktop" type="button" aria-label="展开侧栏"
        onClick={() => filters.setSidebarCollapsed(false)}><PanelLeftOpen size={17}/></button>}
      <div className="ws-heading">
        {scope.kind === "favorites" && <Star size={16} fill="currentColor" className="ws-star"/>}
        {categories.slice(0, 3).map(cat => <i key={cat.category_id} className="ws-cat-dot" data-cat-color={cat.color}/>)}
        <h1 title={title}>{title}</h1><span>{props.resultCount}</span>
      </div>
      <div className="ws-search" role="search">
        <Search size={15}/>
        <input id="library-search-input" type="search" autoComplete="off" aria-label="搜索任务"
          ref={input} value={query} placeholder="搜索标题或文件名…" aria-keyshortcuts="Control+k Meta+k"
          onChange={event => filters.setQuery(event.target.value)} />
        {query ? <button type="button" aria-label="清空搜索" onClick={() => {
          filters.setQuery("");
          input.current?.focus();
        }}><X size={14}/></button> : <kbd>Ctrl K</kbd>}
      </div>
      <label className="ws-sort" title={sortLabels[sortMode]}>
        <ArrowDownWideNarrow size={16}/>
        <select aria-label="排序" value={sortMode} onChange={event => filters.setSortMode(event.target.value as WorkspaceSortMode)}>
          {Object.entries(sortLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
      </label>
      <div className="ws-segment" role="group" aria-label="显示方式">
        <button type="button" aria-label="网格视图" aria-pressed={viewMode === "grid"} onClick={() => filters.setViewMode("grid")}><LayoutGrid size={16}/></button>
        <button type="button" aria-label="列表视图" aria-pressed={viewMode === "list"} onClick={() => filters.setViewMode("list")}><List size={17}/></button>
      </div>
      <button type="button" aria-pressed={props.batchMode} onClick={props.onToggleBatchMode}
        aria-label={props.batchMode ? "退出批量" : "批量"}>
        <ListChecks size={17}/><span>{props.batchMode ? "退出批量" : "批量"}</span>
      </button>
      <button type="button" title="刷新" aria-label="刷新列表" disabled={props.refreshing} onClick={props.onRefresh}>
        <RefreshCw size={16} className={props.refreshing ? "ws-spin" : undefined}/>
      </button>
      <button id="library-add-pdf-btn" type="button" className="ws-primary" aria-label="添加 PDF" title="新建翻译"
        aria-controls="translation-workflow-dialog" aria-expanded={!!props.workflowOpen}
        data-workflow-open={props.workflowOpen ? TRANSLATION_WORKFLOW_DIALOG.datasetValues.open : TRANSLATION_WORKFLOW_DIALOG.datasetValues.closed}
        data-workflow-mode={props.workflowMode} onClick={props.onAddPdf}><Plus size={17}/>新建翻译</button>
      <div hidden>
        <button id="developer-btn" type="button">开发者</button>
        <button id="open-output-btn" type="button">打开输出目录</button>
      </div>
    </header>
  );
}
