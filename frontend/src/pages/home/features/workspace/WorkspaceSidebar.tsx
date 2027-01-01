import { useEffect, useRef, useState } from "react";
import { Popover } from "radix-ui";
import { Check, Circle, CircleAlert, CircleCheck, Ellipsis, Files, FolderOpen, Loader, PanelLeftClose, PanelLeftOpen, Plus, Settings, Star, X } from "lucide-react";
import { toast } from "sonner";
import { BrandLogo } from "./BrandLogo.jsx";
import { categoriesStore, CATEGORY_COLOR_OPTIONS, useCategoriesStore, type CategoryColor, type CategoryRecord } from "./categories-store.js";
import { useWorkspaceFilterStore, workspaceFilterStore as filters } from "./workspace-filter-store.js";

export const statusLabels = { active: "翻译中", done: "已完成", untranslated: "未翻译", failed: "失败" };
const statusIcons = { active: Loader, done: CircleCheck, untranslated: Circle, failed: CircleAlert };

function Colors({ value, onChange }: { value: CategoryColor; onChange: (color: CategoryColor) => void }) {
  return <div className="ws-colors" role="group" aria-label="标签颜色">
    {CATEGORY_COLOR_OPTIONS.map(option => (
      <button key={option.value} type="button" data-cat-color={option.value} title={option.label}
        aria-label={option.label} aria-pressed={value === option.value} onClick={() => onChange(option.value)}>
        <i className="ws-cat-dot"/>
      </button>
    ))}
  </div>;
}

function CategoryEditor({ category, close }: { category?: CategoryRecord; close: () => void }) {
  const [name, setName] = useState(category?.name ?? "");
  const [color, setColor] = useState<CategoryColor>("blue");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function save() {
    if (!name.trim() || busy) return;
    setBusy(true);
    try {
      if (category) await categoriesStore.updateCategory(category.category_id, { name: name.trim() });
      else await categoriesStore.createCategory({ name: name.trim(), color });
      close();
    } catch (err) {
      setError(err instanceof Error ? err.message : "无法保存标签");
      setBusy(false);
    }
  }
  return <form className="ws-editor" onSubmit={event => { event.preventDefault(); void save(); }}
    onKeyDown={event => {
      if (event.key === "Escape" && !event.nativeEvent.isComposing) {
        event.stopPropagation();
        if (!busy) close();
      }
    }}>
    <fieldset disabled={busy}>
      <input autoFocus aria-label={category ? "重命名标签" : "新建标签"} placeholder="分类名称" value={name}
        onChange={event => { setName(event.target.value); setError(""); }}/>
      <button type="submit" disabled={!name.trim()} aria-label="保存"><Check size={15}/></button>
      <button type="button" onClick={close} aria-label="取消"><X size={15}/></button>
      {!category && <Colors value={color} onChange={setColor}/>}
    </fieldset>
    {error && <small role="alert">{error}</small>}
  </form>;
}

export interface WorkspaceSidebarProps {
  settingsHasAlert?: boolean;
  settingsOpen?: boolean;
  onOpenSettings: () => void;
  onRequestDeleteCategory: (category: CategoryRecord) => void;
}

function CategoryActions({ cat, rename, requestDelete }: {
  cat: CategoryRecord;
  rename: () => void;
  requestDelete: WorkspaceSidebarProps["onRequestDeleteCategory"];
}) {
  const [open, setOpen] = useState(false);
  const editing = useRef(false);
  return <Popover.Root open={open} onOpenChange={setOpen}>
    <Popover.Trigger asChild>
      <button type="button" className="ws-more" aria-label={cat.name + "的操作"}><Ellipsis size={16}/></button>
    </Popover.Trigger>
    <Popover.Portal>
      <Popover.Content className="ws-context-menu ws-cat-menu" side="right" collisionPadding={10} sideOffset={6}
        onCloseAutoFocus={event => { if (editing.current) event.preventDefault(); }}>
        <button type="button" onClick={() => { editing.current = true; setOpen(false); rename(); }}>重命名</button>
        <small>更换颜色</small>
        <Colors value={cat.color} onChange={color => {
          setOpen(false);
          void categoriesStore.updateCategory(cat.category_id, { color }).catch(err =>
            toast.error(err instanceof Error ? err.message : "无法更换颜色"));
        }}/>
        <button type="button" className="ws-danger" onClick={() => { setOpen(false); requestDelete(cat); }}>删除标签</button>
        <small>仅移除标签关联，不会删除任何文档</small>
      </Popover.Content>
    </Popover.Portal>
  </Popover.Root>;
}

export function WorkspaceSidebar(props: WorkspaceSidebarProps) {
  const { activeScope: scope, statusFilter, sidebarCollapsed, mobileSidebarOpen } = useWorkspaceFilterStore();
  const { counts, categories } = useCategoriesStore();
  const [editor, setEditor] = useState<string | null>(null);
  const [mobile, setMobile] = useState(() => typeof window !== "undefined" && !!window.matchMedia?.("(max-width: 899px)").matches);
  const collapseButton = useRef<HTMLButtonElement>(null);
  const collapsed = !mobile && sidebarCollapsed;
  const closeDrawer = () => filters.setMobileSidebarOpen(false);
  useEffect(() => {
    const media = window.matchMedia?.("(max-width: 899px)");
    if (!media) return;
    function resize() {
      setMobile(media.matches);
      if (!media.matches) filters.setMobileSidebarOpen(false);
    }
    media.addEventListener("change", resize);
    return () => media.removeEventListener("change", resize);
  }, []);
  useEffect(() => {
    if (!mobileSidebarOpen) return;
    const previous = document.activeElement;
    collapseButton.current?.focus();
    return () => { if (previous instanceof HTMLElement) previous.focus(); };
  }, [mobileSidebarOpen]);
  function view(kind: "all" | "favorites" | "uncategorized", label: string, count: number, Icon: typeof Star) {
    return <button type="button" className="ws-nav" aria-pressed={scope.kind === kind} title={label}
      aria-label={label} onClick={() => { filters.setActiveScope({ kind }); closeDrawer(); }}>
      <Icon size={17} className={kind === "favorites" ? "ws-star" : undefined}/>
      <span>{label}</span><small>{count}</small>
    </button>;
  }
  return <>
    {mobileSidebarOpen && <div className="ws-backdrop" onClick={closeDrawer} aria-hidden="true"/>}
    <aside id="ws-sidebar" className="ws-sidebar" data-collapsed={collapsed} data-open={mobileSidebarOpen}
      role={mobileSidebarOpen ? "dialog" : undefined} aria-modal={mobileSidebarOpen || undefined} aria-label="文档导航"
      onKeyDown={event => { if (event.key === "Escape" && mobileSidebarOpen && !event.defaultPrevented) closeDrawer(); }}>
      <div className="ws-brand-row">
        <BrandLogo collapsed={collapsed}/>
        <button ref={collapseButton} type="button" aria-label={collapsed ? "展开侧栏" : "收起侧栏"}
          onClick={() => mobile ? closeDrawer() : filters.toggleSidebarCollapsed()}>
          {collapsed ? <PanelLeftOpen size={16}/> : <PanelLeftClose size={16}/>}
        </button>
      </div>
      <nav>
        <h2>视图</h2>
        {view("all", "全部文档", counts.total_count, Files)}
        {view("favorites", "收藏夹", counts.favorite_count, Star)}
        <h2>状态</h2>
        {(Object.keys(statusLabels) as Array<keyof typeof statusLabels>).map(key => {
          const Icon = statusIcons[key];
          const count = counts.status_counts[key];
          return <button type="button" key={key} className="ws-nav" title={statusLabels[key]} aria-label={statusLabels[key]}
            aria-pressed={statusFilter === key} onClick={() => { filters.toggleStatusFilter(key); closeDrawer(); }}>
            <Icon size={16}/><span>{statusLabels[key]}</span>
            {count > 0 && (key === "active" || key === "failed") && <i className={"ws-signal ws-" + key}/>}
            <small>{count}</small>
          </button>;
        })}
        <h2>我的分类
          <button type="button" title="新建分类" aria-label="新建分类" onClick={() => setEditor("")}><Plus size={16}/></button>
        </h2>
        {!collapsed && editor === "" && <CategoryEditor close={() => setEditor(null)}/>}
        {categories.map(cat => {
          const id = cat.category_id;
          if (!collapsed && editor === id) return <CategoryEditor key={id} category={cat} close={() => setEditor(null)}/>;
          return <div className="ws-category" key={id}>
            <button type="button" className="ws-nav" title={cat.name} aria-label={cat.name}
              aria-pressed={scope.kind === "categories" && scope.categoryIds.includes(id)}
              onClick={event => {
                const multi = event.ctrlKey || event.metaKey;
                filters.toggleCategoryScope(id, multi);
                if (!multi) closeDrawer();
              }}>
              <i className="ws-cat-dot" data-cat-color={cat.color}/><span>{cat.name}</span><small>{cat.document_count ?? 0}</small>
            </button>
            {!collapsed && <CategoryActions cat={cat} rename={() => setEditor(id)}
              requestDelete={cat => { closeDrawer(); props.onRequestDeleteCategory(cat); }}/>}
          </div>;
        })}
      </nav>
      {view("uncategorized", "未分类", counts.uncategorized_count, FolderOpen)}
      <footer>
        <button type="button" className="ws-nav" id="app-settings-btn" aria-label="设置" title="设置"
          aria-controls="app-settings-dialog" aria-expanded={!!props.settingsOpen}
          onClick={() => { closeDrawer(); props.onOpenSettings(); }}>
          <Settings size={17}/><span>设置</span>{props.settingsHasAlert && <i className="ws-signal"/>}
        </button>
      </footer>
    </aside>
  </>;
}
