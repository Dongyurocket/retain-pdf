// 主页顶部视图标识（RetainPDF Lite：单视图聚焦任务历史，简化为轻量标识，不再渲染冗余分段切换胶囊）。

function IconLibrary() {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="m16 6 4 14" />
      <path d="M12 6v14" />
      <path d="M8 8v12" />
      <path d="M4 4v16" />
    </svg>
  );
}

export function LibraryTopTabs({ active: _active, onChange: _onChange }: { active?: string; onChange?: (next: string) => void } = {}) {
  return (
    <div className="library-top-tabs-root" aria-label="主页视图">
      <div id="library-top-tab-library" className="inline-flex items-center gap-1.5 px-2 py-1 text-xs font-semibold text-foreground/90">
        <IconLibrary />
        <span>任务历史</span>
      </div>
    </div>
  );
}
