import { Columns2, FileText, Languages } from "lucide-react";
import type { ReaderMode } from "../../hooks/use-reader-session.js";

const MODES: {
  id: ReaderMode;
  label: string;
  shortLabel: string;
  Icon: typeof FileText;
}[] = [
  { id: "source", label: "原文", shortLabel: "原文", Icon: FileText },
  { id: "translated", label: "译文", shortLabel: "译文", Icon: Languages },
  { id: "compare", label: "对照阅读", shortLabel: "对照", Icon: Columns2 },
];

export type ReaderModeTabsProps = {
  mode: ReaderMode;
  sourceOnly: boolean;
  documentTitle?: string;
  onModeChange: (mode: ReaderMode) => void;
};

export function ReaderModeTabs({
  mode,
  sourceOnly,
  documentTitle = "",
  onModeChange,
}: ReaderModeTabsProps) {
  const cleanTitle = `${documentTitle || ""}`.trim();
  // sourceOnly 时不显示无意义的单图标模式切换胶囊，仅在有文档标题时显示轻量标题胶囊
  if (sourceOnly) {
    if (!cleanTitle) return null;
    return (
      <header className="reader-topbar reader-react-topbar" data-reader-topbar="">
        <span className="reader-topbar-title is-standalone" title={cleanTitle}>
          {cleanTitle}
        </span>
      </header>
    );
  }

  return (
    <header className="reader-topbar reader-react-topbar" data-reader-topbar="">
      {cleanTitle ? (
        <span className="reader-topbar-title" title={cleanTitle}>
          {cleanTitle}
        </span>
      ) : null}
      <div className="reader-tabs" role="tablist" aria-label="阅读模式">
        {MODES.map((item) => {
          const active = mode === item.id;
          const { Icon } = item;
          return (
            <button
              key={item.id}
              type="button"
              className={`reader-tab reader-tab-icon${active ? " is-active" : ""}`}
              role="tab"
              aria-selected={active}
              aria-label={item.label}
              title={item.label}
              data-reader-mode={item.id}
              onClick={() => onModeChange(item.id)}
            >
              <Icon className="reader-tab-lucide" size={16} strokeWidth={2.25} aria-hidden />
              <span className="reader-tab-label">{item.shortLabel}</span>
            </button>
          );
        })}
      </div>
    </header>
  );
}
