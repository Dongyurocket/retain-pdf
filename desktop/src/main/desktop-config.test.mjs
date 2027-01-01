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
];

const MANAGED_ENV_NAMES = [
  ...CREDENTIAL_ENV_NAMES,
  "RETAIN_DEFAULT_OCR_PROVIDER",
  "RETAIN_DEFAULT_TRANSLATION_MODEL",
  "RETAIN_DEFAULT_TRANSLATION_BASE_URL",
  "RETAIN_DEFAULT_RENDER_ENGINE",
  "RETAIN_AI_LLM_API_KEY",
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
    assert.equal(JSON.stringify(raw).includes("paddle-secret-1"), false);

    const loaded = store.loadDesktopConfig();
    assert.equal(loaded.paddleToken, "paddle-secret-1");
    assert.equal(loaded.mineruToken, "mineru-secret-1");
    assert.equal(loaded.modelApiKey, "sk-secret-1");
    assert.equal(process.env.RETAIN_PADDLE_API_TOKEN, "paddle-secret-1");
    assert.equal(process.env.RETAIN_MINERU_API_TOKEN, "mineru-secret-1");
    assert.equal(process.env.RETAIN_TRANSLATION_API_KEY, "sk-secret-1");
    assert.equal(process.env.RETAIN_AI_LLM_API_KEY, undefined);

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
    assert.equal(JSON.stringify(migrated).includes("legacy-paddle"), false);

    const reloaded = createDesktopConfigStore(
      { getPath: () => root },
      { safeStorage: createFakeSafeStorage() },
    ).loadDesktopConfig();
    assert.equal(reloaded.paddleToken, "legacy-paddle");
    assert.equal(reloaded.modelApiKey, "legacy-model");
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
    health: async () => ({ data: { status: "up", db: "ok", counts_valid: true, running_jobs: 0, queue_depth: 0 } }), restart: async () => { restarts++; } };
  assert.deepEqual(await syncCredentialBackend(options), { backendRestarted: true, backendRestartRequired: false });
  for (const changes of [
    { health: async () => ({ data: { status: "up", db: "ok", counts_valid: true, running_jobs: 1, queue_depth: 0 } }) },
    { health: async () => ({ data: { status: "up", db: "ok", counts_valid: true, running_jobs: 0, queue_depth: 1 } }) },
    { health: async () => ({ data: { status: "degraded", db: "error", counts_valid: false, running_jobs: 0, queue_depth: 0 } }) },
    { health: async () => { throw Error("unavailable"); } },
    { health: async () => ({ data: {} }) },
    { external: true }, { running: false },
    { restart: async () => { throw Error("failed"); } },
  ]) assert.deepEqual(await syncCredentialBackend({ ...options, ...changes }), { backendRestarted: false, backendRestartRequired: true });
  assert.deepEqual(await syncCredentialBackend({ ...options, after: ["old"] }), { backendRestarted: false, backendRestartRequired: false });
  assert.equal(restarts, 1);
});

test("P0-D3: runningConfigSnapshot keeps backendRestartRequired true across repeated identical saves until actual restart", async () => {
  const root = mkdtempSync(join(tmpdir(), "retainpdf-d3-running-"));
  const envSnapshot = snapshotCredentialEnv();
  try {
    const store = createDesktopConfigStore(
      { getPath: () => root },
      { safeStorage: createFakeSafeStorage() },
    );
    const v1 = store.saveDesktopConfig({
      paddleToken: "p1",
      modelApiKey: "k1",
      desktopRuntimeConfig: { maxRunningJobs: 4 },
    });
    // Backend launches with v1
    store.markBackendRunningConfig(v1, process.env);
    assert.equal(store.buildDesktopConfigResponse(v1).backendRestartRequired, false);

    // Save v2 while backend is busy (1 running job) -> deferred restart required
    const prev1 = store.loadDesktopConfig();
    const before1 = snapshotDesktopCredentialEnv(process.env, prev1);
    const v2 = store.saveDesktopConfig({
      modelApiKey: "k2",
      desktopRuntimeConfig: { maxRunningJobs: 6 },
    });
    const after1 = snapshotDesktopCredentialEnv(process.env, v2);
    const busyHealth = async () => ({
      data: { status: "up", db: "ok", counts_valid: true, running_jobs: 1, queue_depth: 0 },
    });
    const res1 = await syncCredentialBackend({
      before: before1,
      after: after1,
      runningSnapshot: store.getRunningConfigSnapshot(),
      external: false,
      running: true,
      health: busyHealth,
      restart: async () => {},
    });
    assert.deepEqual(res1, { backendRestarted: false, backendRestartRequired: true });
    assert.equal(store.buildDesktopConfigResponse(v2).backendRestartRequired, true);

    // Codex P0-D3 反例：再次原样保存 v2，后端并未重启 -> backendRestartRequired 必须保持 true!
    const before2 = snapshotDesktopCredentialEnv(process.env, store.loadDesktopConfig());
    const v2Again = store.saveDesktopConfig({
      modelApiKey: "k2",
      desktopRuntimeConfig: { maxRunningJobs: 6 },
    });
    const after2 = snapshotDesktopCredentialEnv(process.env, v2Again);
    const res2 = await syncCredentialBackend({
      before: before2,
      after: after2,
      runningSnapshot: store.getRunningConfigSnapshot(),
      external: false,
      running: true,
      health: busyHealth,
      restart: async () => {},
    });
    assert.deepEqual(res2, { backendRestarted: false, backendRestartRequired: true });
    assert.equal(store.buildDesktopConfigResponse(v2Again).backendRestartRequired, true);

    // Real restart happens -> runningConfigSnapshot updates to v2 -> backendRestartRequired clears
    let restartCalls = 0;
    const res3 = await syncCredentialBackend({
      before: after2,
      after: after2,
      runningSnapshot: store.getRunningConfigSnapshot(),
      external: false,
      running: true,
      health: async () => ({
        data: { status: "up", db: "ok", counts_valid: true, running_jobs: 0, queue_depth: 0 },
      }),
      restart: async () => {
        restartCalls += 1;
        store.markBackendRunningConfig(v2Again, process.env);
      },
    });
    assert.equal(restartCalls, 1);
    assert.deepEqual(res3, { backendRestarted: true, backendRestartRequired: false });
    assert.equal(store.buildDesktopConfigResponse(v2Again).backendRestartRequired, false);
  } finally {
    restoreCredentialEnv(envSnapshot);
    rmSync(root, { recursive: true, force: true });
  }
});

test("P0-05 Codex counterexample 5.1: nested sensitive options across all 4 config objects never write plaintext to desktop-config.json", () => {
  const root = mkdtempSync(join(tmpdir(), "retainpdf-p005-nested-"));
  const envSnapshot = snapshotCredentialEnv();
  try {
    const store = createDesktopConfigStore(
      { getPath: () => root },
      { safeStorage: createFakeSafeStorage() },
    );
    store.saveDesktopConfig({
      paddleToken: "top-level-paddle-secret",
      mineruToken: "top-level-mineru-secret",
      modelApiKey: "top-level-model-secret",
      ocrOptions: {
        paddle: {
          paddleModel: "PaddleOCR-VL-1.8",
          credential: "LEAK_OCR_PADDLE_CREDENTIAL",
          api_key: "LEAK_OCR_API_KEY",
          token: "LEAK_OCR_TOKEN",
        },
      },
      translationOptions: {
        max_tokens: 4096,
        extra_headers: {
          Authorization: "Bearer LEAK_TRANSLATION_AUTH_HEADER",
          "X-API-Key": "LEAK_TRANSLATION_X_API_KEY",
          "X-Custom-Header": "keep-custom-header",
        },
      },
      developerConfig: {
        model: "deepseek-chat",
        translationOptions: {
          engine: "agent",
          api_key: "LEAK_DEV_TRANSLATION_API_KEY",
          extra_headers: {
            Authorization: "Bearer LEAK_DEV_AUTH_HEADER",
          },
        },
        renderConfig: {
          engine: "typst",
          extra_headers: {
            Authorization: "Bearer LEAK_DEV_RENDER_AUTH_HEADER",
          },
        },
      },
      renderConfig: {
        engine: "typst",
        secret: "LEAK_RENDER_SECRET",
        password: "LEAK_RENDER_PASSWORD",
        extra_headers: {
          Authorization: "Bearer LEAK_RENDER_AUTH_HEADER",
          "X-Render-Trace": "keep-render-trace",
        },
      },
    });

    const diskText = readFileSync(join(root, "desktop-config.json"), "utf8");
    const diskJson = JSON.parse(diskText);

    // Top-level credentials must be safeStorage-encrypted, never plaintext on disk
    assert.ok(diskJson.paddleToken.startsWith("safe:v1:"));
    assert.ok(diskJson.mineruToken.startsWith("safe:v1:"));
    assert.ok(diskJson.modelApiKey.startsWith("safe:v1:"));

    // ZERO nested secret markers may appear anywhere in actual desktop-config.json on disk
    for (const marker of [
      "top-level-paddle-secret",
      "top-level-mineru-secret",
      "top-level-model-secret",
      "LEAK_OCR_PADDLE_CREDENTIAL",
      "LEAK_OCR_API_KEY",
      "LEAK_OCR_TOKEN",
      "LEAK_TRANSLATION_AUTH_HEADER",
      "LEAK_TRANSLATION_X_API_KEY",
      "LEAK_DEV_TRANSLATION_API_KEY",
      "LEAK_DEV_AUTH_HEADER",
      "LEAK_DEV_RENDER_AUTH_HEADER",
      "LEAK_RENDER_SECRET",
      "LEAK_RENDER_PASSWORD",
      "LEAK_RENDER_AUTH_HEADER",
    ]) {
      assert.equal(diskText.includes(marker), false, `desktop-config.json must never contain ${marker}`);
    }

    // Legitimate non-secret nested fields remain intact
    assert.equal(diskJson.ocrOptions.paddle.paddleModel, "PaddleOCR-VL-1.8");
    assert.equal(diskJson.translationOptions.max_tokens, 4096);
    assert.equal(diskJson.translationOptions.extra_headers["X-Custom-Header"], "keep-custom-header");
    assert.equal(diskJson.developerConfig.model, "deepseek-chat");
    assert.equal(diskJson.developerConfig.translationOptions.engine, "agent");
    assert.equal(diskJson.renderConfig.engine, "typst");
    assert.equal(diskJson.renderConfig.extra_headers["X-Render-Trace"], "keep-render-trace");

    // Legacy on-disk file containing nested plaintext secrets is also scrubbed on loadDesktopConfig
    writeFileSync(
      join(root, "desktop-config.json"),
      JSON.stringify({
        ocrOptions: { paddle: { paddleModel: "PaddleOCR-VL-1.6", credential: "LEGACY_NESTED_CRED" } },
        translationOptions: { extra_headers: { Authorization: "Bearer LEGACY_NESTED_AUTH" } },
        developerConfig: { translationOptions: { api_key: "LEGACY_NESTED_DEV_KEY" } },
        renderConfig: { extra_headers: { Authorization: "Bearer LEGACY_NESTED_RENDER_AUTH" } },
      }),
      "utf8",
    );
    const scrubbedStore = createDesktopConfigStore(
      { getPath: () => root },
      { safeStorage: createFakeSafeStorage() },
    );
    const scrubbedLoaded = scrubbedStore.loadDesktopConfig();
    const rewrittenText = readFileSync(join(root, "desktop-config.json"), "utf8");
    assert.equal(rewrittenText.includes("LEGACY_NESTED_"), false);
    assert.equal(scrubbedLoaded.ocrOptions.paddle.paddleModel, "PaddleOCR-VL-1.6");
  } finally {
    restoreCredentialEnv(envSnapshot);
    rmSync(root, { recursive: true, force: true });
  }
});

test("P0-05 Codex counterexample 5.2: external reused backend preserves backendRestartRequired across repeated identical saves with 0 restarts", async () => {
  const root = mkdtempSync(join(tmpdir(), "retainpdf-p005-external-restart-"));
  const envSnapshot = snapshotCredentialEnv();
  try {
    const store = createDesktopConfigStore(
      { getPath: () => root },
      { safeStorage: createFakeSafeStorage() },
    );
    // Persist initial config with trustEnvProxy = true
    const initial = store.saveDesktopConfig({
      desktopRuntimeConfig: { trustEnvProxy: true },
    });
    // Simulate attaching to an external backend (no runningConfigSnapshot available)
    store.clearBackendRunningConfig({ resetPendingRestart: true });
    assert.equal(store.getRunningConfigSnapshot(), null);
    assert.equal(store.buildDesktopConfigResponse(initial).backendRestartRequired, false);

    let restartCalls = 0;
    const runSaveWithExternalBackend = async (payload) => {
      const prev = store.loadDesktopConfig();
      const before = snapshotDesktopCredentialEnv(process.env, prev);
      const wasPending = store.isPendingRestartRequired();
      const saved = store.saveDesktopConfig(payload);
      const after = snapshotDesktopCredentialEnv(process.env, saved);
      const syncResult = await syncCredentialBackend({
        before,
        after,
        runningSnapshot: store.getRunningConfigSnapshot(),
        pendingRestartRequired: wasPending || store.isPendingRestartRequired(),
        onPendingRestartChange: (pending) => store.setPendingRestartRequired(pending),
        external: true,
        running: false,
        health: async () => ({ data: { status: "up", db: "ok", counts_valid: true, running_jobs: 0, queue_depth: 0 } }),
        restart: async () => {
          restartCalls += 1;
        },
      });
      return {
        response: { ...store.buildDesktopConfigResponse(saved), ...syncResult },
        syncResult,
      };
    };

    // First save: change trustEnvProxy -> backendRestartRequired MUST be true, 0 restarts
    const first = await runSaveWithExternalBackend({
      desktopRuntimeConfig: { trustEnvProxy: false },
    });
    assert.equal(first.syncResult.backendRestarted, false);
    assert.equal(first.syncResult.backendRestartRequired, true);
    assert.equal(first.response.backendRestartRequired, true);
    assert.equal(restartCalls, 0);

    // Second save: identical payload saved again -> backendRestartRequired MUST STAY true, 0 restarts
    const second = await runSaveWithExternalBackend({
      desktopRuntimeConfig: { trustEnvProxy: false },
    });
    assert.equal(second.syncResult.backendRestarted, false);
    assert.equal(second.syncResult.backendRestartRequired, true);
    assert.equal(second.response.backendRestartRequired, true);
    assert.equal(restartCalls, 0);

    // Reloading config via loadDesktopConfig also still reports backendRestartRequired === true
    assert.equal(
      store.buildDesktopConfigResponse(store.loadDesktopConfig()).backendRestartRequired,
      true,
    );

    // Only after real backend restart / re-verification does the flag clear
    store.clearPendingRestartRequired();
    assert.equal(
      store.buildDesktopConfigResponse(store.loadDesktopConfig()).backendRestartRequired,
      false,
    );
  } finally {
    restoreCredentialEnv(envSnapshot);
    rmSync(root, { recursive: true, force: true });
  }
});

test("P0-D2: explicit clearUndecryptableCredentials deletes undecryptable ciphertext and env var", () => {
  const root = mkdtempSync(join(tmpdir(), "retainpdf-d2-clear-"));
  const envSnapshot = snapshotCredentialEnv();
  try {
    writeFileSync(
      join(root, "desktop-config.json"),
      JSON.stringify({ paddleToken: "safe:v1:dW5kZWNyeXB0YWJsZQ==", modelApiKey: "safe:v1:a2V5" }),
      "utf8",
    );
    process.env.RETAIN_PADDLE_API_TOKEN = "stale-env";
    const store = createDesktopConfigStore(
      { getPath: () => root },
      { safeStorage: createFakeSafeStorage({ failDecrypt: true }) },
    );
    store.loadDesktopConfig();
    store.saveDesktopConfig({ clearUndecryptableCredentials: ["paddleToken"] });
    const raw = readRawConfig(root);
    assert.equal(raw.paddleToken, "");
    assert.equal(raw.modelApiKey, "safe:v1:a2V5");
    assert.equal(process.env.RETAIN_PADDLE_API_TOKEN, undefined);
  } finally {
    restoreCredentialEnv(envSnapshot);
    rmSync(root, { recursive: true, force: true });
  }
});

test("desktop config publishes translation/OCR credentials and non-secret defaults without AI sidecar env", () => {
  const root = mkdtempSync(join(tmpdir(), "retainpdf-lite-env-"));
  const envSnapshot = snapshotCredentialEnv();
  try {
    for (const name of MANAGED_ENV_NAMES) delete process.env[name];
    const store = createDesktopConfigStore(
      { getPath: () => root },
      { safeStorage: createFakeSafeStorage() },
    );

    const beforeChange = snapshotDesktopCredentialEnv();
    store.saveDesktopConfig({
      ocrProvider: "mineru",
      paddleToken: "pad-token-1",
      mineruToken: "mineru-token-1",
      modelApiKey: "sk-trans-only",
      model: "deepseek-chat",
      baseUrl: "https://proxy.example/v1",
      renderConfig: { engine: "rpr_fit" },
    });
    const afterChange = snapshotDesktopCredentialEnv();
    assert.notDeepEqual(beforeChange, afterChange);
    assert.equal(process.env.RETAIN_PADDLE_API_TOKEN, "pad-token-1");
    assert.equal(process.env.RETAIN_MINERU_API_TOKEN, "mineru-token-1");
    assert.equal(process.env.RETAIN_TRANSLATION_API_KEY, "sk-trans-only");
    assert.equal(process.env.RETAIN_DEFAULT_OCR_PROVIDER, "mineru");
    assert.equal(process.env.RETAIN_DEFAULT_TRANSLATION_MODEL, "deepseek-chat");
    assert.equal(process.env.RETAIN_DEFAULT_TRANSLATION_BASE_URL, "https://proxy.example/v1");
    assert.equal(process.env.RETAIN_DEFAULT_RENDER_ENGINE, "rpr_fit");

    // Translation credentials must never publish or light up retired AI Q&A sidecar env vars.
    assert.equal(process.env.RETAIN_AI_LLM_API_KEY, undefined);
    assert.equal(process.env.RETAIN_AI_LLM_MODEL, undefined);
    assert.equal(process.env.RETAIN_AI_LLM_BASE_URL, undefined);
    assert.equal(process.env.RETAIN_AI_LLM_URL, undefined);

    store.saveDesktopConfig({ modelApiKey: "" });
    assert.equal(process.env.RETAIN_TRANSLATION_API_KEY, undefined);
  } finally {
    restoreCredentialEnv(envSnapshot);
    rmSync(root, { recursive: true, force: true });
  }
});

test("buildBackendEnv inherits Lite defaults and omits retired AI sidecar variables", () => {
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

    const env = buildBackendEnv(baseOptions);
    assert.equal(env.RETAIN_PDF_EDITION, "lite");
    assert.equal(env.RETAIN_DEFAULT_OCR_PROVIDER, "paddle");
    assert.equal(env.RETAIN_DEFAULT_TRANSLATION_MODEL, "deepseek-flash");
    assert.equal(env.RETAIN_DEFAULT_TRANSLATION_BASE_URL, "https://api.deepseek.com/v1");
    assert.equal(env.RETAIN_DEFAULT_RENDER_ENGINE, "typst");
    assert.equal(Object.hasOwn(env, "RUST_API_AI_SERVICE_BASE"), false);
    assert.equal(Object.hasOwn(env, "RETAIN_AI_HOST"), false);
    assert.equal(Object.hasOwn(env, "RETAIN_AI_PORT"), false);
    assert.equal(Object.hasOwn(env, "RETAIN_AI_LLM_MODEL"), false);
    assert.equal(Object.hasOwn(env, "RETAIN_AI_LLM_BASE_URL"), false);
    assert.equal(Object.hasOwn(env, "RETAIN_AI_LLM_API_KEY"), false);
    assert.equal(env.PYTHONPATH.includes("ai_service"), false);
  } finally {
    restoreCredentialEnv(envSnapshot);
  }
});
