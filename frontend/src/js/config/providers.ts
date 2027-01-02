export const DEFAULT_OCR_PROVIDER = "paddle";

/**
 * OCR provider 选项默认值（与 backend/config/ocr_providers.json 的
 * options.default 对齐）。本项目核心场景是扫描/图片型 PDF + 行内公式，
 * 因此 MinerU 默认开公式/表格识别（disable_* = false）、vlm 模型、中文；
 * PaddleOCR 默认 PaddleOCR-VL-1.6，api url 留空时提交链路回落到公共端点。
 */
export const OCR_PROVIDER_OPTION_DEFAULTS = {
  paddle: {
    paddleApiUrl: "",
    paddleModel: "PaddleOCR-VL-1.6",
  },
  mineru: {
    modelVersion: "vlm",
    language: "ch",
    disableFormula: false,
    disableTable: false,
  },
};

export const OCR_PROVIDER_DEFINITIONS = [
  {
    id: "paddle",
    label: "PaddleOCR",
    description: "在线 OCR（默认）。",
    tokenField: "paddle_token",
    runtimeConfigKey: "paddleToken",
    tokenLabel: "API 令牌",
    tokenPlaceholder: "API 令牌",
    validationButtonLabel: "检测 Paddle",
    validationIdleMessage: "未检测",
    validationMissingMessage: "请先填写 Paddle Access Token。",
    validationUnavailableMessage: "",
    docsUrl: "https://aistudio.baidu.com/account/accessToken",
    docsLabel: "获取 Token",
    supportsValidation: true,
    options: [
      {
        key: "paddleModel",
        label: "模型",
        type: "select",
        choices: [
          { value: "PaddleOCR-VL-1.6", label: "PaddleOCR-VL-1.6（稳定默认）" },
          { value: "PaddleOCR-VL-1.8", label: "PaddleOCR-VL-1.8（新版版面）" },
          { value: "PaddleOCR-VL-1.5", label: "PaddleOCR-VL-1.5（兼容旧版）" },
          { value: "PP-StructureV3", label: "PP-StructureV3（固定参数）" },
        ],
      },
      {
        key: "paddleApiUrl",
        label: "API 地址",
        type: "text",
        placeholder: "https://paddleocr.aistudio-app.com",
        hint: "留空使用官方公共端点，自动启用大文件分片",
      },
    ],
  },
  {
    id: "mineru",
    label: "MinerU",
    description: "在线 OCR。",
    tokenField: "mineru_token",
    runtimeConfigKey: "mineruToken",
    tokenLabel: "API 令牌",
    tokenPlaceholder: "API 令牌",
    validationButtonLabel: "检测 MinerU",
    validationIdleMessage: "未检测",
    validationMissingMessage: "请先填写 MinerU API Token。",
    validationUnavailableMessage: "",
    docsUrl: "https://mineru.net/apiManage",
    docsLabel: "获取 Token",
    supportsValidation: true,
    options: [
      {
        key: "modelVersion",
        label: "模型版本",
        type: "select",
        choices: [
          { value: "vlm", label: "视觉大模型（VLM，默认）" },
          { value: "pipeline", label: "传统流水线（Pipeline）" },
        ],
      },
      {
        key: "language",
        label: "文档语言",
        type: "select",
        choices: [
          { value: "ch", label: "中文（默认）" },
          { value: "en", label: "English" },
          { value: "japan", label: "日文" },
          { value: "korean", label: "韩文" },
          { value: "chinese_cht", label: "繁体中文" },
        ],
      },
      {
        key: "disableFormula",
        label: "禁用公式识别",
        type: "checkbox",
        hint: "开启后跳过公式识别，行内公式可能变成普通文本。",
      },
      {
        key: "disableTable",
        label: "禁用表格识别",
        type: "checkbox",
        hint: "开启后表格将按普通文本处理，跨页合表效果会受影响。",
      },
    ],
  },
];

/**
 * 余额查询是 DeepSeek 官方 API 的私有接口；OpenAI 兼容中转/自建网关通常没有
 * 对应端点，甚至不实现 GET /models。只有官方域名才应触发余额校验与拦截。
 * 空值表示未显式配置，仍按默认官方地址处理。
 */
export function isOfficialDeepSeekEndpoint(value: unknown) {
  const raw = `${value ?? ""}`.trim();
  if (!raw) {
    return true;
  }
  try {
    const host = new URL(raw).hostname.toLowerCase();
    return host === "api.deepseek.com" || host.endsWith(".api.deepseek.com");
  } catch {
    return /^api\.deepseek\.com([/:]|$)/i.test(raw);
  }
}

export const TRANSLATION_PROVIDER_DEFINITION = {
  id: "deepseek",
  label: "DeepSeek",
  keyLabel: "DeepSeek Key",
  keyPlaceholder: "DeepSeek API Key",
  description: "翻译模型。",
  docsUrl: "https://platform.deepseek.com/api_keys",
  docsLabel: "获取 Key",
  validationButtonLabel: "检测 DeepSeek",
  validationIdleMessage: "未检测",
  validationMissingMessage: "请先填写 DeepSeek Key。",
  validationSuccessMessage: "DeepSeek 接口连接成功。",
  validationNetworkMessage: "DeepSeek 接口检测失败，请检查网络或浏览器跨域限制。",
  validationUnauthorizedMessage: "DeepSeek Key 无效或已过期。",
};

function isObject(value) {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function normalizeOcrProvider(value) {
  const provider = `${value || ""}`.trim().toLowerCase();
  return /^[a-z][a-z0-9_-]*$/.test(provider) ? provider : DEFAULT_OCR_PROVIDER;
}

export function getOcrProviderDefinition(provider) {
  const id = normalizeOcrProvider(provider);
  return OCR_PROVIDER_DEFINITIONS.find((item) => item.id === id) || {
    ...OCR_PROVIDER_DEFINITIONS[0], id, label: id, tokenField: "", runtimeConfigKey: "",
    supportsValidation: false, options: [], description: "由服务端环境变量配置",
  };
}

export type OcrOptionValue = string | number | boolean;
export const PADDLE_ADVANCED_OPTIONS = [
  { key: "use_seal_recognition", label: "印章识别", type: "checkbox", hint: "识别扫描件中的印章，可能增加少量耗时。" },
  { key: "restructure_pages", label: "跨页重组", type: "checkbox", hint: "按阅读顺序合并被分页切断的段落。" },
  { key: "merge_tables", label: "跨页合表", type: "checkbox", hint: "尝试把跨页表格合并为一张表。" },
  { key: "relevel_titles", label: "标题层级重建", type: "checkbox", hint: "按版面层级重建标题结构。" },
];
export const PADDLE_VL18_OPTIONS = [
  { key: "use_layout_deform", label: "版面变形检测", type: "checkbox", hint: "检测纸张弯曲、倾斜等版面变形。" },
  { key: "layout_split_formula", label: "独立公式拆分", type: "checkbox", hint: "把独立成行的公式拆分为可渲染单元。" },
];
export const PADDLE_THRESHOLD_OPTIONS = [
  { key: "layout_deform_conf_thresh", label: "变形置信阈值", type: "number", min: 0, max: 1, placeholder: "0–1，留空自动" },
  { key: "layout_deform_min_roll", label: "最小旋转阈值", type: "number", min: 0, placeholder: "角度，留空自动" },
  { key: "layout_deform_min_shear", label: "最小剪切阈值", type: "number", min: 0, placeholder: "留空自动" },
  { key: "layout_deform_min_keystone", label: "最小梯形阈值", type: "number", min: 0, placeholder: "留空自动" },
];
export const MINERU_ADVANCED_OPTIONS = [
  { key: "is_ocr", label: "强制 OCR", type: "checkbox", hint: "扫描件可开启；原生文本 PDF 通常无需强制。" },
  { key: "poll_interval", label: "轮询间隔（秒）", type: "number", min: 1, integer: true },
  { key: "poll_timeout", label: "轮询超时（秒）", type: "number", min: 1, integer: true },
];

export function defaultOcrOptions(provider): Record<string, OcrOptionValue> {
  const id = normalizeOcrProvider(provider);
  const defaults = OCR_PROVIDER_OPTION_DEFAULTS[id] || {};
  return { ...defaults };
}

/**
 * 合并用户配置与默认值。仅保留已声明的客户端选项；
 * 服务端配置的 provider 不接受客户端命令或原始参数。
 */
export function normalizeOcrOptions(provider, options = {}): Record<string, OcrOptionValue> {
  const defaults = defaultOcrOptions(provider);
  const source = isObject(options) ? options : {};
  const normalized: Record<string, OcrOptionValue> = {};
  for (const key of Object.keys(defaults)) {
    const value = (source as Record<string, unknown>)[key];
    if (typeof defaults[key] === "boolean") {
      normalized[key] = typeof value === "boolean" ? value : defaults[key];
      continue;
    }
    normalized[key] = typeof value === "string" && value.trim() ? value.trim() : defaults[key];
  }
  const fields = provider === "paddle"
    ? [...PADDLE_ADVANCED_OPTIONS, ...PADDLE_VL18_OPTIONS, ...PADDLE_THRESHOLD_OPTIONS]
    : provider === "mineru" ? MINERU_ADVANCED_OPTIONS : [];
  for (const field of fields) {
    const value = source[field.key];
    if (field.type === "checkbox" && typeof value === "boolean") normalized[field.key] = value;
    if (field.type === "text" && typeof value === "string" && value.trim()) normalized[field.key] = value.trim();
    if (field.type === "number" && value !== "" && (typeof value === "number" || typeof value === "string")) {
      const number = Number(value);
      if (Number.isFinite(number) && (!field["integer"] || Number.isInteger(number))
        && number >= (field["min"] ?? 0) && number <= (field["max"] ?? Infinity)) {
        normalized[field.key] = number;
      }
    }
  }
  if (provider === "paddle" && typeof (source as Record<string, unknown>).transport === "string") {
    const transport = `${(source as Record<string, unknown>).transport}`.trim();
    if (/^[a-z][a-z0-9_-]*$/i.test(transport)) {
      normalized.transport = transport;
    }
  }
  return normalized;
}

/** 归一化整份 ocrOptions 映射：{ [providerId]: { ...options } }。 */
export function normalizeOcrOptionsMap(source = {}): Record<string, Record<string, OcrOptionValue>> {
  const map = isObject(source) ? source : {};
  const normalized: Record<string, Record<string, OcrOptionValue>> = {};
  for (const definition of OCR_PROVIDER_DEFINITIONS) {
    normalized[definition.id] = normalizeOcrOptions(definition.id, (map as Record<string, unknown>)[definition.id]);
  }
  for (const id of Object.keys(map)) {
    if (normalizeOcrProvider(id) === id && !Object.hasOwn(normalized, id)) normalized[id] = {};
  }
  return normalized;
}
