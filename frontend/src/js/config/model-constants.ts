export const DEFAULT_MODEL = "deepseek-flash";
export const DEFAULT_BASE_URL = "https://api.deepseek.com/v1";
export const DEFAULT_MODEL_URL = "";
export const DEFAULT_MODEL_VERSION = "vlm";

export const DEFAULT_TEMPERATURE = 0.2;
export const DEFAULT_TOP_P = 1.0;
// Keep the full precision of supported values such as 0.95.
export function formatTopPValue(value: unknown = DEFAULT_TOP_P): string {
  const number = Number(value);
  return Number.isFinite(number) && number > 0 && number <= 1
    ? (Number.isInteger(number) ? number.toFixed(1) : String(number))
    : DEFAULT_TOP_P.toFixed(1);
}
export const DEFAULT_TIMEOUT_SECONDS = 120;
export const DEFAULT_MAX_RETRIES = 2;
export const DEFAULT_REASONING_EFFORT = "auto";
export const DEFAULT_TRANSLATION_MODE = "sci";
export const DEFAULT_MATH_MODE = "direct_typst";
export const DEFAULT_WORKERS = 0;
// Keep in sync with backend/rust_api/src/models/input/resolved.rs:
// loopback / RFC1918 / IPv6-ULA endpoints use 4 workers when workers=0.
export const DEFAULT_LOCAL_WORKERS = 4;
export const DEFAULT_CONTEXT_MODE = "needed";
export const DEFAULT_GLOSSARY_MODE = "matched";

export const TEMPERATURE_OPTIONS = [
  { value: "0.0", label: "0.0（严谨保真，适合科技学术）" },
  { value: "0.2", label: "0.2（默认推荐，平衡准确与通顺）" },
  { value: "0.5", label: "0.5（适度自然）" },
  { value: "0.7", label: "0.7（意译润色，适合泛阅读）" },
  { value: "1.0", label: "1.0（高多样性）" },
];

export const TOP_P_OPTIONS = [
  { value: "1.0", label: "1.0（全量候选，默认）" },
  { value: "0.95", label: "0.95（轻度截断）" },
  { value: "0.9", label: "0.9（高质量过滤）" },
  { value: "0.8", label: "0.8（严格聚焦）" },
];

export const TIMEOUT_OPTIONS = [
  { value: "60", label: "60 秒（快速响应）" },
  { value: "120", label: "120 秒（默认推荐）" },
  { value: "180", label: "180 秒（长文/复杂公式）" },
  { value: "300", label: "300 秒（深度推理）" },
];

export const RETRY_OPTIONS = [
  { value: "0", label: "0 次（不重试）" },
  { value: "1", label: "1 次（轻度重试）" },
  { value: "2", label: "2 次（默认推荐）" },
  { value: "3", label: "3 次（高可靠）" },
  { value: "5", label: "5 次（深度容错）" },
];

export const REASONING_EFFORT_OPTIONS = [
  { value: "auto", label: "跟随模型默认" },
  { value: "disabled", label: "关闭思考" },
  { value: "low", label: "轻度思考" },
  { value: "medium", label: "中度思考" },
  { value: "high", label: "深度思考" },
];

export const TRANSLATION_MODE_OPTIONS = [
  { value: "sci", label: "学术科技（默认）" },
  { value: "fast", label: "快速通用" },
];

export const MATH_MODE_OPTIONS = [
  { value: "direct_typst", label: "直出公式（推荐）" },
  { value: "placeholder", label: "占位保护" },
];

export const WORKERS_OPTIONS = [
  { value: "0", label: `自动并发（默认；本地/私网 ${DEFAULT_LOCAL_WORKERS}）` },
  { value: "1", label: "单线程串行" },
  { value: "2", label: "轻度并发" },
  { value: "4", label: "推荐并发" },
  { value: "8", label: "高并发" },
];

export const CONTEXT_MODE_OPTIONS = [
  { value: "needed", label: "按需注入前文（推荐）" },
  { value: "off", label: "独立翻译，无上下文" },
  { value: "all", label: "篇章完整上下文（实验性 · 显著增加耗时与 Token）" },
];

export const GLOSSARY_MODE_OPTIONS = [
  { value: "matched", label: "智能匹配术语表（默认）" },
  { value: "off", label: "不注入术语表" },
  { value: "all", label: "全量注入术语表（实验性 · 显著增加耗时与 Token）" },
];
