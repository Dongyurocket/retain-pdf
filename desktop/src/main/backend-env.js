const fs = require("fs");
const path = require("path");
const { normalizeDesktopRuntimeSettings } = require("./runtime-settings");

function buildBackendEnv(options = {}) {
  const {
    apiPort,
    backendRoot,
    bundledFontPath,
    bundledPythonHome,
    bundledPythonImportPaths = [],
    bundledTitleBoldFontPath,
    bundledTypstFontDir,
    dataRoot,
    desktopApiKey,
    nodeBin = process.env.RETAINPDF_NODE_BIN || process.execPath,
    pythonRuntime,
    rustApiRoot,
    scriptsDir,
    simplePort,
    typstBin,
    typstPackageCachePath,
    typstPackagePath,
  } = options;
  const inheritHostPythonPath = options.inheritHostPythonPath === true;
  const aiServicePort = options.aiServicePort || 41100;
  const aiServiceRoot = options.aiServiceRoot || path.join(backendRoot, "ai_service");
  const runtime = normalizeDesktopRuntimeSettings(options.desktopRuntimeConfig);
  const env = {
    ...process.env,
    RETAINPDF_NODE_BIN: nodeBin,
    RETAIN_PDF_OPTIONAL_ASSETS: process.env.RETAIN_PDF_OPTIONAL_ASSETS ?? "on_demand",
    RUST_API_BIND_HOST: "127.0.0.1",
    RUST_API_PORT: String(apiPort),
    RUST_API_SIMPLE_PORT: String(simplePort),
    RUST_API_KEYS: desktopApiKey,
    RUST_API_DATA_ROOT: dataRoot,
    RUST_API_ROOT: rustApiRoot,
    RUST_API_PROJECT_ROOT: backendRoot,
    RUST_API_SCRIPTS_DIR: scriptsDir,
    // 前端 /api/v1/ai/* 由 Rust 反代到 retainpdf-ai
    RUST_API_AI_SERVICE_BASE: `http://127.0.0.1:${aiServicePort}`,
    PYTHON_BIN: pythonRuntime.command,
    PYTHONPATH: [
      scriptsDir,
      aiServiceRoot,
      ...bundledPythonImportPaths,
      inheritHostPythonPath ? process.env.PYTHONPATH || "" : "",
    ].filter(Boolean).join(path.delimiter),
    PYTHONUNBUFFERED: "1",
    PYTHONUTF8: "1",
    PYTHONDONTWRITEBYTECODE: "1",
    PDF_TRANSLATOR_TRUST_ENV_PROXY: runtime.trustEnvProxy ? "1" : "0",
    PDF_TRANSLATOR_DEEPSEEK_STREAM: runtime.deepseekStream ? "1" : "0",
    RUST_API_ALLOW_PRIVATE_PROVIDER_URLS: runtime.allowPrivateProviderUrls ? "1" : "0",
    RUST_API_MAX_RUNNING_JOBS: String(runtime.maxRunningJobs),
    RUST_API_DERIVED_CACHE_RETENTION_DAYS: String(runtime.derivedCacheRetentionDays),
    RETAIN_TRANSLATION_UNIT_CACHE_TTL_DAYS: String(runtime.translationCacheTtlDays),
    RETAIN_DOMAIN_CONTEXT_CACHE_TTL_DAYS: String(runtime.translationCacheTtlDays),
    RETAIN_AGENT_REQUEST_CACHE_TTL_DAYS: String(runtime.translationCacheTtlDays),
    RETAIN_PDF_FONT_PATH: bundledFontPath,
    RETAIN_PDF_TITLE_BOLD_FONT_PATH: bundledTitleBoldFontPath,
    RETAIN_PDF_TYPST_FONT_DIRS: bundledTypstFontDir,
    RETAIN_PDF_TYPST_FONT_FAMILY: "Source Han Serif SC",
    TYPST_PACKAGE_CACHE_PATH: typstPackageCachePath,
    // retainpdf-ai（main 进程 spawn 时再叠一层也可）
    RETAIN_AI_HOST: "127.0.0.1",
    RETAIN_AI_PORT: String(aiServicePort),
    RETAIN_AI_API_KEYS: desktopApiKey,
    RETAIN_AI_RUST_API_KEY: desktopApiKey,
    RETAIN_AI_RUST_API_BASE: `http://127.0.0.1:${apiPort}`,
    RETAIN_AI_DATA_ROOT: dataRoot,
    // 非敏感默认值与 AI 模型兜底（优先使用 desktop-config 已发布值）
    RETAIN_DEFAULT_OCR_PROVIDER: process.env.RETAIN_DEFAULT_OCR_PROVIDER || "paddle",
    RETAIN_DEFAULT_TRANSLATION_MODEL: process.env.RETAIN_DEFAULT_TRANSLATION_MODEL || "deepseek-flash",
    RETAIN_DEFAULT_TRANSLATION_BASE_URL:
      process.env.RETAIN_DEFAULT_TRANSLATION_BASE_URL || "https://api.deepseek.com/v1",
    RETAIN_DEFAULT_RENDER_ENGINE: process.env.RETAIN_DEFAULT_RENDER_ENGINE || "typst",
    RETAIN_AI_LLM_MODEL:
      process.env.RETAIN_AI_LLM_MODEL || process.env.RETAIN_DEFAULT_TRANSLATION_MODEL || "deepseek-flash",
    RETAIN_AI_LLM_BASE_URL:
      process.env.RETAIN_AI_LLM_BASE_URL
      || process.env.RETAIN_DEFAULT_TRANSLATION_BASE_URL
      || "https://api.deepseek.com/v1",
  };
  const resolvedAiApiKey = (
    process.env.RETAIN_AI_LLM_API_KEY
    || process.env.RETAIN_TRANSLATION_API_KEY
    || ""
  ).trim();
  if (resolvedAiApiKey) {
    env.RETAIN_AI_LLM_API_KEY = resolvedAiApiKey;
  }
  if (fs.existsSync(typstPackagePath)) {
    env.TYPST_PACKAGE_PATH = typstPackagePath;
  }
  if (bundledPythonHome) {
    env.PYTHONHOME = bundledPythonHome;
  } else {
    delete env.PYTHONHOME;
  }
  if (fs.existsSync(typstBin)) {
    env.TYPST_BIN = typstBin;
  }
  return env;
}

module.exports = {
  buildBackendEnv,
};
