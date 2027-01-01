import type { ReactNode } from "react";
import { X } from "lucide-react";
import { useCategoriesStore } from "./categories-store.js";
import { useWorkspaceFilterStore, workspaceFilterStore as filters } from "./workspace-filter-store.js";
import { WorkspaceSidebar, statusLabels, type WorkspaceSidebarProps } from "./WorkspaceSidebar.jsx";
import { WorkspaceTopBar, type WorkspaceTopBarProps } from "./WorkspaceTopBar.jsx";
import { WorkspaceBatchBar, type WorkspaceBatchBarProps } from "./WorkspaceBatchBar.jsx";

export interface WorkspaceShellProps extends WorkspaceSidebarProps, WorkspaceTopBarProps, WorkspaceBatchBarProps {
  children: ReactNode;
}

function FilterStrip() {
  const { activeScope: scope, statusFilter, query } = useWorkspaceFilterStore();
  const { categoryMap } = useCategoriesStore();
  const multi = scope.kind === "categories" && scope.categoryIds.length >= 2;
  if (!query && !statusFilter && !multi) return null;
  return <div className="ws-filters" role="group" aria-label="已选条件">
    {query && <button type="button" aria-label={"移除搜索条件 " + query} onClick={() => filters.setQuery("")}>
      <span>{query}</span><X size={13}/>
    </button>}
    {statusFilter && <button type="button" onClick={() => filters.setStatusFilter("")}>
      {statusLabels[statusFilter]}<X size={13}/>
    </button>}
    {multi && <>
      {scope.categoryIds.map(id => (
        <button key={id} type="button" className="ws-cat-chip" data-cat-color={categoryMap[id]?.color}
          onClick={() => filters.toggleCategoryScope(id, true)}>
          <span>{categoryMap[id]?.name ?? id}</span><X size={13}/>
        </button>
      ))}
      <div className="ws-segment">
        <button type="button" aria-pressed={scope.match === "any"} onClick={() => filters.setCategoryMatch("any")}>任意匹配</button>
        <button type="button" aria-pressed={scope.match === "all"} onClick={() => filters.setCategoryMatch("all")}>全部匹配</button>
      </div>
    </>}
    <button type="button" onClick={() => filters.clearFilters()}>清空全部</button>
  </div>;
}

export function WorkspaceShell(props: WorkspaceShellProps) {
  const { mobileSidebarOpen } = useWorkspaceFilterStore();
  return <div className="ws-shell">
    <WorkspaceSidebar {...props}/>
    <div className="ws-column" inert={mobileSidebarOpen}>
      <WorkspaceTopBar {...props}/>
      <FilterStrip/>
      <main className="ws-canvas">{props.children}</main>
      <WorkspaceBatchBar {...props}/>
    </div>
  </div>;
}
