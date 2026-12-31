// 主页顶部视图分栏（RetainPDF Lite：聚焦任务历史，已退役合集 / 收藏 / AI 问答）。

import { Tabs as TabsPrimitive } from "radix-ui";

// 任务历史:书脊/文档排列图标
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

const TABS = [
  { key: "library", label: "任务历史", Icon: IconLibrary },
];

export function LibraryTopTabs({ active, onChange }) {
  const current = active === "library" ? "library" : "library";
  return (
    <TabsPrimitive.Root
      className="library-top-tabs-root"
      value={current}
      onValueChange={onChange}
    >
      <TabsPrimitive.List className="library-top-tabs" aria-label="主页视图">
        {TABS.map((tab) => (
          <TabsPrimitive.Trigger
            key={tab.key}
            value={tab.key}
            id={`library-top-tab-${tab.key}`}
            className={`library-top-tab ${current === tab.key ? "is-active" : ""}`.trim()}
          >
            <tab.Icon />
            <span>{tab.label}</span>
            {/* 装饰钩子：默认无样式零渲染，皮肤可在 CSS 里给 tab 贴图换装 */}
            <span className="library-top-tab-ornament" aria-hidden="true" />
          </TabsPrimitive.Trigger>
        ))}
      </TabsPrimitive.List>
    </TabsPrimitive.Root>
  );
}
