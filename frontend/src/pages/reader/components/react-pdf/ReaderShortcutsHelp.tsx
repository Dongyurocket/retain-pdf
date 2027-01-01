// 快捷键说明：底栏键盘图标 + 浮层列表；h / ? 也可打开。

import { useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { READER_ZOOM_MIN, READER_ZOOM_MAX } from "../../pdf/reader-zoom.js";
import { Keyboard } from "lucide-react";

const SHORTCUT_GROUPS: { title: string; items: { keys: string; desc: string }[] }[] = [
  {
    title: "浏览与翻页",
    items: [
      { keys: "↑ / ↓", desc: "平滑滚动" },
      { keys: "J · PgDn", desc: "下一页" },
      { keys: "K · PgUp", desc: "上一页" },
      { keys: "Home / End", desc: "首页 / 末页" },
      { keys: "点底栏页码", desc: "输入页码跳转" },
    ],
  },
  {
    title: "缩放",
    items: [
      { keys: "Ctrl + 滚轮", desc: "平滑缩放" },
      { keys: "+ / −", desc: `放大 / 缩小（${Math.round(READER_ZOOM_MIN * 100)}% – ${Math.round(READER_ZOOM_MAX * 100)}%）` },
      { keys: "0", desc: "重置为模式默认" },
      { keys: "点百分比", desc: "重置为模式默认" },
    ],
  },
  {
    title: "模式",
    items: [
      { keys: "1", desc: "原文" },
      { keys: "2", desc: "译文" },
      { keys: "3", desc: "对照阅读" },
    ],
  },
];

function isEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  const tag = target.tagName;
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return true;
  if (target.isContentEditable) return true;
  return Boolean(target.closest("input, textarea, select, [contenteditable='true']"));
}

export function ReaderShortcutsHelp() {
  const [open, setOpen] = useState(false);
  const panelId = useId();
  const rootRef = useRef<HTMLDivElement | null>(null);
  const panelRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const onDoc = (event: MouseEvent) => {
      const root = rootRef.current;
      if (!root) return;
      if (event.target instanceof Node && !root.contains(event.target) && !panelRef.current?.contains(event.target)) {
        setOpen(false);
      }
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        setOpen(false);
      }
    };
    document.addEventListener("mousedown", onDoc);
    window.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDoc);
      window.removeEventListener("keydown", onKey);
    };
  }, [open]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey) return;
      if (isEditableTarget(event.target)) return;
      const key = event.key;
      if (key === "?" || key === "h" || key === "H" || key === "/") {
        // / 在部分键盘上是 ? 未 shift；也接受 h
        if (key === "/" && !event.shiftKey) {
          // 单独 / 不当帮助，避免误触
          return;
        }
        event.preventDefault();
        setOpen((v) => !v);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  return (
    <div className="reader-react-shortcuts" ref={rootRef} data-reader-shortcuts="">
      <button
        type="button"
        className={`reader-react-hud-btn reader-react-shortcuts-btn${open ? " is-active" : ""}`}
        aria-label="快捷键说明"
        aria-expanded={open}
        aria-controls={panelId}
        title="快捷键（H 或 ?）"
        onClick={() => setOpen((v) => !v)}
      >
        <Keyboard className="reader-react-shortcuts-icon" size={16} strokeWidth={2.25} aria-hidden />
      </button>
      {open ? createPortal(
        <div
          ref={panelRef}
          id={panelId}
          className="reader-react-shortcuts-panel"
          role="dialog"
          aria-label="阅读器快捷键"
        >
          <div className="reader-react-shortcuts-head">
            <strong>快捷键</strong>
            <button
              type="button"
              className="reader-react-shortcuts-close"
              aria-label="关闭"
              onClick={() => setOpen(false)}
            >
              ×
            </button>
          </div>
          <div className="reader-react-shortcuts-body">
            {SHORTCUT_GROUPS.map((group) => (
              <section key={group.title} className="reader-react-shortcuts-group">
                <h3>{group.title}</h3>
                <ul>
                  {group.items.map((item) => (
                    <li key={`${group.title}-${item.keys}`}>
                      <kbd>{item.keys}</kbd>
                      <span>{item.desc}</span>
                    </li>
                  ))}
                </ul>
              </section>
            ))}
          </div>
          <p className="reader-react-shortcuts-foot">在输入框内不会触发快捷键</p>
        </div>, document.body
      ) : null}
    </div>
  );
}
