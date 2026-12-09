/** Normalize both raw lists and the bounded {count,head,tail} summary format. */
function summarizeList(value: any) {
  if (Array.isArray(value)) return value.length ? `${value.length} 项：${value.join("、")}` : "0 项";
  if (value && typeof value === "object") {
    const entries = [...(value.head || []), ...(value.tail || [])];
    return `${value.count ?? entries.length} 项${entries.length ? `：${entries.join("、")}` : ""}`;
  }
  return value == null ? "暂无数据" : String(value);
}

function summarizeStats(value: any) {
  if (value == null) return "暂无数据";
  if (typeof value !== "object") return String(value);
  return Object.entries(value).map(([key, entry]) =>
    `${key}：${typeof entry === "object" ? JSON.stringify(entry) : entry}`).join("；") || "暂无数据";
}

export function buildRenderDiagnostics(payload: any) {
  const data = payload?.render_diagnostics;
  if (!data || typeof data !== "object") return null;
  const engine = data.render_engine_metadata
    || (typeof data.render_engine === "object" ? data.render_engine : {});
  return [
    { label: "实际排版引擎", value: engine.effective || (typeof data.render_engine === "string" ? data.render_engine : "") || "暂无数据" },
    { label: "请求引擎", value: engine.requested || data.render_engine_requested || "暂无数据" },
    { label: "引擎回退原因", value: [engine.fallback_reason || data.render_engine_fallback_reason,
      engine.fallback_message || data.render_engine_fallback_message].filter(Boolean).join("：") || "无" },
    { label: "Typst 兜底页码", value: summarizeList(data.typst_cover_fallback_pages) },
    { label: "Typst 兜底条目", value: summarizeList(data.typst_cover_fallback_items) },
    { label: "目录替换统计", value: summarizeStats(data.toc_replace) },
    { label: "符号表替换统计", value: summarizeStats(data.symbol_replace) },
  ];
}
