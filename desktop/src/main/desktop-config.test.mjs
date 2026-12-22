import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const require = createRequire(import.meta.url);
const { createDesktopConfigStore, snapshotCredentialEnv: snapshotDesktopCredentialEnv, syncCredentialBackend } = require("./desktop-config.js");
const { buildBackendEnv } = require("./backend-env.js");

const CREDENTIAL_ENV_NAMES = [
  "RETAIN_PADDLE_API_TOKEN",
  "RETAIN_MINERU_API_TOKEN",
  "RETAIN_TRANSLATION_API_KEY",
  "RETAIN_AI_LLM_API_KEY",
];

const MANAGED_ENV_NAMES = [
  ...CREDENTIAL_ENV_NAMES,
  "RETAIN_DEFAULT_OCR_PROVIDER",
  "RETAIN_DEFAULT_TRANSLATION_MODEL",
  "RETAIN_DEFAULT_TRANSLATION_BASE_URL",
  "RETAIN_DEFAULT_RENDER_ENGINE",
  "RETAIN_AI_LLM_MODEL",
  "RETAIN_AI_LLM_BASE_URL",
  "RETAIN_AI_LLM_URL",
];

function createFakeSafeStorage(options = {}) {
  return {
    isEncryptionAvailable: () => options.available !== false,
    encryptString: (value) => Buffer.from(`cipher:${value}`, "utf8"),
    decryptString: (buffer) => {
      if (options.failDecrypt) throw new Error("DPAPI decrypt failed");
      const text = buffer.toString("utf8");
      if (!text.startsWith("cipher:")) throw new Error("bad cipher payload");
      return text.slice("cipher:".length);
    },
  };
}

function readRawConfig(root) {
  return JSON.parse(readFileSync(join(root, "desktop-config.json"), "utf8"));
}

function snapshotCredentialEnv() {
  return Object.fromEntries(MANAGED_ENV_NAMES.map((name) => [name, process.env[name]]));
}

function restoreCredentialEnv(snapshot) {
  for (const name of MANAGED_ENV_NAMES) {
    if (snapshot[name] === undefined) delete process.env[name];
    else process.env[name] = snapshot[name];
  }
}

test("desktop config encrypts tokens with safeStorage and exports retry env", () => {
  const root = mkdtempSync(join(tmpdir(), "retainpdf-safe-storage-"));
  const envSnapshot = snapshotCredentialEnv();
  try {
    const store = createDesktopConfigStore(
      { getPath: () => root },
      { safeStorage: createFakeSafeStorage() },
    );
    store.saveDesktopConfig({
      paddleToken: "paddle-secret-1",
      mineruToken: "mineru-secret-1",
      modelApiKey: "sk-secret-1",
      aiAskConfig: { useSeparateModel: true, apiKey: "ask-secret-1" },
    });

    const raw = readRawConfig(root);
    for (const [key, plaintext] of [
      ["paddleToken", "paddle-secret-1"],
      ["mineruToken", "mineru-secret-1"],
      ["modelApiKey", "sk-secret-1"],
    ]) {
      assert.ok(raw[key].startsWith("safe:v1:"), `${key} should be encrypted at rest`);
      assert.equal(raw[key].includes(plaintext), false);
    }
    assert.ok(raw.aiAskConfig.apiKey.startsWith("safe:v1:"));
    assert.equal(JSON.stringify(raw).includes("paddle-secret-1"), false);

    const loaded = store.loadDesktopConfig();
    assert.equal(loaded.paddleToken, "paddle-secret-1");
    assert.equal(loaded.mineruToken, "mineru-secret-1");
    assert.equal(loaded.modelApiKey, "sk-secret-1");
    assert.equal(loaded.aiAskConfig.apiKey, "ask-secret-1");
    assert.equal(process.env.RETAIN_PADDLE_API_TOKEN, "paddle-secret-1");
    assert.equal(process.env.RETAIN_MINERU_API_TOKEN, "mineru-secret-1");
    assert.equal(process.env.RETAIN_TRANSLATION_API_KEY, "sk-secret-1");
    assert.equal(process.env.RETAIN_AI_LLM_API_KEY, "ask-secret-1");

    const response = store.buildDesktopConfigResponse(loaded);
    assert.equal(response.credentialStorageEncrypted, true);
    assert.equal(response.credentialStorageWarning, "");
    assert.equal(response.browserConfig.paddleToken, "paddle-secret-1");
  } finally {
    restoreCredentialEnv(envSnapshot);
    rmSync(root, { recursive: true, force: true });
  }
});

test("desktop config migrates legacy plaintext tokens to safeStorage once", () => {
  const root = mkdtempSync(join(tmpdir(), "retainpdf-safe-migrate-"));
  const envSnapshot = snapshotCredentialEnv();
  try {
    writeFileSync(
      join(root, "desktop-config.json"),
      JSON.stringify({
        firstRunCompleted: true,
        paddleToken: "legacy-paddle",
        modelApiKey: "legacy-model",
        aiAskConfig: { useSeparateModel: true, apiKey: "legacy-ask" },
      }),
      "utf8",
    );
    const store = createDesktopConfigStore(
      { getPath: () => root },
      { safeStorage: createFakeSafeStorage() },
    );

    const loaded = store.loadDesktopConfig();
    assert.equal(loaded.paddleToken, "legacy-paddle");
    const migrated = readRawConfig(root);
    assert.ok(migrated.paddleToken.startsWith("safe:v1:"));
    assert.ok(migrated.aiAskConfig.apiKey.startsWith("safe:v1:"));
    assert.equal(JSON.stringify(migrated).includes("legacy-paddle"), false);

    const reloaded = createDesktopConfigStore(
      { getPath: () => root },
      { safeStorage: createFakeSafeStorage() },
    ).loadDesktopConfig();
    assert.equal(reloaded.paddleToken, "legacy-paddle");
    assert.equal(reloaded.modelApiKey, "legacy-model");
    assert.equal(reloaded.aiAskConfig.apiKey, "legacy-ask");
  } finally {
    restoreCredentialEnv(envSnapshot);
    rmSync(root, { recursive: true, force: true });
  }
});

test("desktop config refuses plaintext token writes when safeStorage is unavailable", () => {
  const root = mkdtempSync(join(tmpdir(), "retainpdf-safe-unavailable-"));
  const envSnapshot = snapshotCredentialEnv();
  try {
    const store = createDesktopConfigStore(
      { getPath: () => root },
      {
        safeStorage: {
          isEncryptionAvailable: () => false,
          encryptString: () => {
            throw new Error("encryption should not be attempted");
          },
          decryptString: () => "",
        },
      },
    );

    assert.throws(
      () => store.saveDesktopConfig({ paddleToken: "must-not-be-written" }),
      /系统安全存储（safeStorage）不可用/,
    );
    assert.equal(existsSync(join(root, "desktop-config.json")), false);

    writeFileSync(
      join(root, "desktop-config.json"),
      JSON.stringify({ paddleToken: "legacy-plaintext" }),
      "utf8",
    );
    const loaded = store.loadDesktopConfig();
    assert.equal(loaded.paddleToken, "legacy-plaintext");
    assert.match(
      store.buildDesktopConfigResponse(loaded).credentialStorageWarning,
      /安全存储不可用/,
    );
    assert.equal(readRawConfig(root).paddleToken, "legacy-plaintext");
  } finally {
    restoreCredentialEnv(envSnapshot);
    rmSync(root, { recursive: true, force: true });
  }
});

test("desktop config reports undecryptable tokens instead of silently clearing them", () => {
  const root = mkdtempSync(join(tmpdir(), "retainpdf-safe-undecryptable-"));
  const envSnapshot = snapshotCredentialEnv();
  try {
    writeFileSync(
      join(root, "desktop-config.json"),
      JSON.stringify({ paddleToken: "safe:v1:bm90LXJlYWw=" }),
      "utf8",
    );
    const store = createDesktopConfigStore(
      { getPath: () => root },
      { safeStorage: createFakeSafeStorage({ failDecrypt: true }) },
    );

    const loaded = store.loadDesktopConfig();
    assert.equal(loaded.paddleToken, "");
    assert.match(
      store.buildDesktopConfigResponse(loaded).credentialStorageWarning,
      /无法解密；请重新输入 Token/,
    );
    assert.equal(readRawConfig(root).paddleToken, "safe:v1:bm90LXJlYWw=");
  } finally {
    restoreCredentialEnv(envSnapshot);
    rmSync(root, { recursive: true, force: true });
  }
});

test("desktop config disk and runtime preserve full model and render configuration", () => {
  const root = mkdtempSync(join(tmpdir(), "retainpdf-config-"));
  const envSnapshot = snapshotCredentialEnv();
  try {
    const store = createDesktopConfigStore({ getPath: () => root });
    const options = { engine: "agent", review: "split" };
    const renderConfig = { source_cleanup_strategy: "typst_fill" };
    const developerConfig = {
      url: "https://proxy.example/custom", temperature: 0, topP: 0.9, maxRetries: 0,
      reasoningEffort: "high", translationMode: "precise", contextMode: "off",
      glossaryMode: "off", customRulesText: "保留公式", workers: 0,
      translationOptions: options, renderConfig,
    };
    store.saveDesktopConfig({ ocrProvider: " Local-Test_1 ", model: "custom", baseUrl: "https://proxy.example", url: developerConfig.url, translationOptions: options, renderConfig, developerConfig });
    const loaded = store.loadDesktopConfig();
    assert.equal(loaded.ocrProvider, "local-test_1");
    assert.deepEqual(loaded.developerConfig, developerConfig);
    const response = store.buildDesktopConfigResponse(loaded);
    for (const target of [loaded, response.browserConfig, response.runtimeConfig]) {
      assert.equal(target.model, "custom");
      assert.equal(target.baseUrl, "https://proxy.example");
      assert.equal(target.url, developerConfig.url);
      assert.deepEqual(target.translationOptions, options);
      assert.deepEqual(target.renderConfig, renderConfig);
    }
    store.saveDesktopConfig({ ocrProvider: "../bad" });
    assert.equal(store.loadDesktopConfig().ocrProvider, "paddle");
    store.saveDesktopConfig({ runtimeConfig: { model: "runtime", renderConfig: { engine: "typst" } } });
    assert.equal(store.loadDesktopConfig().model, "runtime");
    assert.deepEqual(store.loadDesktopConfig().renderConfig, { engine: "typst" });
  } finally {
    restoreCredentialEnv(envSnapshot);
    rmSync(root, { recursive: true, force: true });
  }
});

test("backend environment does not inject retired normal upload limits", () => {
  const env = buildBackendEnv({ backendRoot: "C:/backend", pythonRuntime: { command: "python" }, scriptsDir: "C:/scripts", typstBin: "C:/missing/typst.exe", typstPackagePath: "C:/missing/packages" });
  assert.equal(Object.hasOwn(env, "RUST_API_NORMAL_MAX_BYTES"), false);
  assert.equal(Object.hasOwn(env, "RUST_API_NORMAL_MAX_PAGES"), false);
});

test("backend environment supplies Electron Node and optional downloads without enabling core downloads", () => {
  const names = ["RETAINPDF_NODE_BIN", "RETAIN_PDF_OPTIONAL_ASSETS", "RETAIN_PDF_RUNTIME_ASSETS"];
  const previous = Object.fromEntries(names.map((name) => [name, process.env[name]]));
  try {
    for (const name of names) delete process.env[name];
    const options = { backendRoot: "C:/backend", pythonRuntime: { command: "python" }, scriptsDir: "C:/scripts", typstBin: "C:/missing/typst.exe", typstPackagePath: "C:/missing/packages" };
    const defaults = buildBackendEnv(options);
    assert.equal(defaults.RETAINPDF_NODE_BIN, process.execPath);
    assert.equal(defaults.RETAIN_PDF_OPTIONAL_ASSETS, "on_demand");
    assert.equal(Object.hasOwn(defaults, "RETAIN_PDF_RUNTIME_ASSETS"), false);
    for (const nodeBin of ["C:/dev/electron.exe", "C:/Program Files/RetainPDF/RetainPDF.exe"]) {
      assert.equal(buildBackendEnv({ ...options, nodeBin }).RETAINPDF_NODE_BIN, nodeBin);
    }
    process.env.RETAINPDF_NODE_BIN = "C:/custom/node.exe";
    process.env.RETAIN_PDF_OPTIONAL_ASSETS = "off";
    process.env.RETAIN_PDF_RUNTIME_ASSETS = "off";
    const overridden = buildBackendEnv(options);
    assert.equal(overridden.RETAINPDF_NODE_BIN, "C:/custom/node.exe");
    assert.equal(overridden.RETAIN_PDF_OPTIONAL_ASSETS, "off");
    assert.equal(overridden.RETAIN_PDF_RUNTIME_ASSETS, "off");
    assert.equal(buildBackendEnv({ ...options, nodeBin: "C:/explicit/node.exe" }).RETAINPDF_NODE_BIN, "C:/explicit/node.exe");
  } finally {
    for (const name of names) {
      if (previous[name] === undefined) delete process.env[name];
      else process.env[name] = previous[name];
    }
  }
});

test("dynamic OCR providers preserve V4 numbers and booleans, strip command configuration", () => {
  const root = mkdtempSync(join(tmpdir(), "retainpdf-phase2-config-"));
  const envSnapshot = snapshotCredentialEnv();
  try {
    const store = createDesktopConfigStore({ getPath: () => root });
    store.saveDesktopConfig({ ocrProvider: "local_test", ocrOptions: {
      paddle: { paddleModel: "PaddleOCR-VL-1.8", use_layout_deform: true, layout_deform_conf_thresh: 0.65,
        merge_tables: false, command: "unsafe" },
      mineru: { is_ocr: true, poll_interval: 5, poll_timeout: 1800, extra_formats: "docx,html" },
      local_test: { command: "unsafe", raw_provider: "unsafe", nested: {}, invalid: Infinity },
    } });
    const loaded = store.loadDesktopConfig();
    const response = store.buildDesktopConfigResponse(loaded);
    for (const section of [loaded, response.browserConfig, response.runtimeConfig]) {
      assert.equal(section.ocrProvider, "local_test");
      assert.equal(section.ocrOptions.paddle.layout_deform_conf_thresh, 0.65);
      assert.equal(section.ocrOptions.paddle.merge_tables, false);
      assert.equal(section.ocrOptions.paddle.command, undefined);
      assert.deepEqual(section.ocrOptions.local_test, {});
      assert.equal(section.ocrOptions.mineru.poll_interval, 5);
    }
  } finally { restoreCredentialEnv(envSnapshot); rmSync(root, { recursive: true, force: true }); }
});

test("advanced settings saved via developer section preserve renderConfig mirror without clobbering task translationOptions", () => {
  const root = mkdtempSync(join(tmpdir(), "retainpdf-phase1-config-"));
  const envSnapshot = snapshotCredentialEnv();
  try {
    const store = createDesktopConfigStore({ getPath: () => root });
    const taskTranslationOptions = {
      translationMode: "sci",
      workers: 16,
      batchSize: 1,
      customRulesText: "保留术语",
    };
    store.saveDesktopConfig({ translationOptions: taskTranslationOptions });

    const renderConfig = {
      engine: "rpr_fit", renderMode: "dual", sourceCleanupStrategy: "typst_fill",
      typstFontFamily: "Noto Serif CJK SC", fontUnifyMode: "off", bodyFontSizeFactor: 0.88,
      bodyLeadingFactor: 1.2, pdfCompressDpi: 200, compileWorkers: 0,
      tocMode: "replace", symbolReplace: false, rprFontWeight: 400,
      innerBboxShrinkX: 1, innerBboxShrinkY: 2, innerBboxDenseShrinkX: 3, innerBboxDenseShrinkY: 4,
    };
    const engineTranslationOptions = { engine: "agent", agent_structure: "page", read_first: false, review: false,
      tables: "agent", toc: "agent", toc_context: "model", repair_profile: "quality" };
    store.saveDesktopConfig({ developerConfig: { renderConfig, translationOptions: engineTranslationOptions,
      memoryMode: "broad", ruleProfileName: "software_manual", translateTitles: false } });
    const reloaded = createDesktopConfigStore({ getPath: () => root });
    const response = reloaded.buildDesktopConfigResponse(reloaded.loadDesktopConfig());
    for (const section of [response.browserConfig, response.developerConfig, response.runtimeConfig]) {
      assert.deepEqual(section.renderConfig, renderConfig);
    }
    assert.deepEqual(response.developerConfig.translationOptions, engineTranslationOptions);
    assert.deepEqual(response.browserConfig.translationOptions, taskTranslationOptions);
    assert.deepEqual(response.runtimeConfig.translationOptions, taskTranslationOptions);
    assert.equal(response.developerConfig.translateTitles, false);
  } finally {
    restoreCredentialEnv(envSnapshot);
    rmSync(root, { recursive: true, force: true });
  }
});


test("clearing credentials removes their environment variables", () => {
  const root = mkdtempSync(join(tmpdir(), "retainpdf-clear-"));
  const snapshot = snapshotCredentialEnv();
  try {
    const store = createDesktopConfigStore({ getPath: () => root }, { safeStorage: createFakeSafeStorage() });
    store.saveDesktopConfig({ paddleToken: "p", mineruToken: "m", modelApiKey: "k" });
    store.saveDesktopConfig({ paddleToken: "", mineruToken: "", modelApiKey: "" });
    for (const name of CREDENTIAL_ENV_NAMES) assert.equal(process.env[name], undefined);
  } finally { restoreCredentialEnv(snapshot); rmSync(root, { recursive: true, force: true }); }
});

test("credential changes restart only an idle owned backend", async () => {
  let restarts = 0;
  const options = { before: ["old"], after: ["new"], external: false, running: true,
    health: async () => ({ data: { running_jobs: 0, queue_depth: 0 } }), restart: async () => { restarts++; } };
  assert.deepEqual(await syncCredentialBackend(options), { backendRestarted: true, backendRestartRequired: false });
  for (const changes of [
    { health: async () => ({ data: { running_jobs: 1, queue_depth: 0 } }) },
    { health: async () => ({ data: { running_jobs: 0, queue_depth: 1 } }) },
    { health: async () => { throw Error("unavailable"); } },
    { health: async () => ({ data: {} }) },
    { external: true }, { running: false },
    { restart: async () => { throw Error("failed"); } },
  ]) assert.deepEqual(await syncCredentialBackend({ ...options, ...changes }), { backendRestarted: false, backendRestartRequired: true });
  assert.deepEqual(await syncCredentialBackend({ ...options, after: ["old"] }), { backendRestarted: false, backendRestartRequired: false });
  assert.equal(restarts, 1);
});

test("desktop config publishes AI credential fallback and non-secret default envs", () => {
  const root = mkdtempSync(join(tmpdir(), "retainpdf-ai-env-"));
  const envSnapshot = snapshotCredentialEnv();
  try {
    for (const name of MANAGED_ENV_NAMES) delete process.env[name];
    const store = createDesktopConfigStore(
      { getPath: () => root },
      { safeStorage: createFakeSafeStorage() },
    );

    // 1. Translation key only -> RETAIN_AI_LLM_API_KEY falls back to modelApiKey,
    //    and non-secret defaults + AI model/baseUrl are published.
    store.saveDesktopConfig({
      ocrProvider: "mineru",
      modelApiKey: "sk-trans-only",
      model: "deepseek-chat",
      baseUrl: "https://proxy.example/v1",
      renderConfig: { engine: "rpr_fit" },
    });
    assert.equal(process.env.RETAIN_TRANSLATION_API_KEY, "sk-trans-only");
    assert.equal(process.env.RETAIN_AI_LLM_API_KEY, "sk-trans-only");
    assert.equal(process.env.RETAIN_DEFAULT_OCR_PROVIDER, "mineru");
    assert.equal(process.env.RETAIN_DEFAULT_TRANSLATION_MODEL, "deepseek-chat");
    assert.equal(process.env.RETAIN_DEFAULT_TRANSLATION_BASE_URL, "https://proxy.example/v1");
    assert.equal(process.env.RETAIN_DEFAULT_RENDER_ENGINE, "rpr_fit");
    assert.equal(process.env.RETAIN_AI_LLM_MODEL, "deepseek-chat");
    assert.equal(process.env.RETAIN_AI_LLM_BASE_URL, "https://proxy.example/v1");

    // 2. Separate AI config overrides AI key, model, and baseUrl while keeping translation envs.
    const beforeAiChange = snapshotDesktopCredentialEnv();
    store.saveDesktopConfig({
      aiAskConfig: {
        useSeparateModel: true,
        apiKey: "sk-ai-separate",
        model: "deepseek-reasoner",
        baseUrl: "https://ai.example/v1",
      },
    });
    const afterAiChange = snapshotDesktopCredentialEnv();
    assert.notDeepEqual(beforeAiChange, afterAiChange);
    assert.equal(process.env.RETAIN_TRANSLATION_API_KEY, "sk-trans-only");
    assert.equal(process.env.RETAIN_AI_LLM_API_KEY, "sk-ai-separate");
    assert.equal(process.env.RETAIN_AI_LLM_MODEL, "deepseek-reasoner");
    assert.equal(process.env.RETAIN_AI_LLM_BASE_URL, "https://ai.example/v1");
    assert.equal(process.env.RETAIN_DEFAULT_TRANSLATION_MODEL, "deepseek-chat");

    // 3. Disabling separate AI model falls back to translation key/model/baseUrl.
    store.saveDesktopConfig({
      aiAskConfig: { useSeparateModel: false, apiKey: "sk-ai-separate" },
    });
    assert.equal(process.env.RETAIN_AI_LLM_API_KEY, "sk-trans-only");
    assert.equal(process.env.RETAIN_AI_LLM_MODEL, "deepseek-chat");
    assert.equal(process.env.RETAIN_AI_LLM_BASE_URL, "https://proxy.example/v1");

    // 4. Clearing modelApiKey clears both RETAIN_TRANSLATION_API_KEY and RETAIN_AI_LLM_API_KEY.
    store.saveDesktopConfig({ modelApiKey: "" });
    assert.equal(process.env.RETAIN_TRANSLATION_API_KEY, undefined);
    assert.equal(process.env.RETAIN_AI_LLM_API_KEY, undefined);
  } finally {
    restoreCredentialEnv(envSnapshot);
    rmSync(root, { recursive: true, force: true });
  }
});

test("buildBackendEnv inherits defaults and falls back RETAIN_AI_LLM_API_KEY to RETAIN_TRANSLATION_API_KEY", () => {
  const envSnapshot = snapshotCredentialEnv();
  try {
    for (const name of MANAGED_ENV_NAMES) delete process.env[name];
    const baseOptions = {
      backendRoot: "C:/backend",
      pythonRuntime: { command: "python" },
      scriptsDir: "C:/scripts",
      typstBin: "C:/missing/typst.exe",
      typstPackagePath: "C:/missing/packages",
    };

    const empty = buildBackendEnv(baseOptions);
    assert.equal(empty.RETAIN_DEFAULT_OCR_PROVIDER, "paddle");
    assert.equal(empty.RETAIN_DEFAULT_TRANSLATION_MODEL, "deepseek-flash");
    assert.equal(empty.RETAIN_DEFAULT_TRANSLATION_BASE_URL, "https://api.deepseek.com/v1");
    assert.equal(empty.RETAIN_DEFAULT_RENDER_ENGINE, "typst");
    assert.equal(empty.RETAIN_AI_LLM_MODEL, "deepseek-flash");
    assert.equal(empty.RETAIN_AI_LLM_BASE_URL, "https://api.deepseek.com/v1");
    assert.equal(Object.hasOwn(empty, "RETAIN_AI_LLM_API_KEY"), false);

    process.env.RETAIN_TRANSLATION_API_KEY = "sk-fallback-from-translation";
    const withFallback = buildBackendEnv(baseOptions);
    assert.equal(withFallback.RETAIN_AI_LLM_API_KEY, "sk-fallback-from-translation");

    process.env.RETAIN_AI_LLM_API_KEY = "sk-explicit-ai";
    const withExplicit = buildBackendEnv(baseOptions);
    assert.equal(withExplicit.RETAIN_AI_LLM_API_KEY, "sk-explicit-ai");
  } finally {
    restoreCredentialEnv(envSnapshot);
  }
});
