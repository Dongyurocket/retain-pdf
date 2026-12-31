// 阅读器工具定义（RetainPDF Lite：本地批注 + Markdown 预览/导出，下载在 FAB 另区）

export type ReaderToolId = "notes" | "markdown";

export type ReaderToolDef = {
  id: ReaderToolId;
  label: string;
  /** 副文案（关 / 开） */
  subIdle: string;
  subOpen: string;
  /** 源文档只读时是否禁用 */
  needsJob: boolean;
};

export const READER_TOOLS: readonly ReaderToolDef[] = Object.freeze([
  {
    id: "notes",
    label: "批注",
    subIdle: "选中文字后添加",
    subOpen: "关闭悬浮窗",
    needsJob: false,
  },
  {
    id: "markdown",
    label: "Markdown",
    subIdle: "识别 / 译文文本",
    subOpen: "关闭悬浮窗",
    needsJob: true,
  },
]);
