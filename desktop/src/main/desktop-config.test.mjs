import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const require = createRequire(import.meta.url);
const { createDesktopConfigStore } = require("./desktop-config.js");
const { buildBackendEnv } = require("./backend-env.js");

test("desktop config disk and runtime preserve full model and render configuration", () => {
  const root = mkdtempSync(join(tmpdir(), "retainpdf-config-"));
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
  } finally { rmSync(root, { recursive: true, force: true }); }
});

test("advanced settings saved via developer section survive reload and all desktop shadows", () => {
  const root = mkdtempSync(join(tmpdir(), "retainpdf-phase1-config-"));
  try {
    const store = createDesktopConfigStore({ getPath: () => root });
    const renderConfig = {
      engine: "rpr_fit", renderMode: "dual", sourceCleanupStrategy: "typst_fill",
      typstFontFamily: "Noto Serif CJK SC", fontUnifyMode: "off", bodyFontSizeFactor: 0.88,
      bodyLeadingFactor: 1.2, pdfCompressDpi: 200, compileWorkers: 0,
      tocMode: "replace", symbolReplace: false, rprFontWeight: 400,
      innerBboxShrinkX: 1, innerBboxShrinkY: 2, innerBboxDenseShrinkX: 3, innerBboxDenseShrinkY: 4,
    };
    const translationOptions = { engine: "agent", agent_structure: "page", read_first: false, review: false,
      tables: "agent", toc: "agent", toc_context: "model", repair_profile: "quality" };
    store.saveDesktopConfig({ developerConfig: { renderConfig, translationOptions,
      memoryMode: "broad", ruleProfileName: "software_manual", translateTitles: false } });
    const reloaded = createDesktopConfigStore({ getPath: () => root });
    const response = reloaded.buildDesktopConfigResponse(reloaded.loadDesktopConfig());
    for (const section of [response.browserConfig, response.developerConfig, response.runtimeConfig]) {
      assert.deepEqual(section.renderConfig, renderConfig);
      assert.deepEqual(section.translationOptions, translationOptions);
    }
    assert.equal(response.developerConfig.translateTitles, false);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});
