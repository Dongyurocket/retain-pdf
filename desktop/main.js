const { app, BrowserWindow, dialog, ipcMain, shell } = require("electron");
const { spawn } = require("child_process");
const fs = require("fs");
const path = require("path");
const {
  canConnectToPort,
  createBackendStartupDiagnostics,
  waitForPort,
} = require("./src/main/backend-startup-diagnostics");
const { createBackendRestarter, stopOwnedChild } = require("./src/main/backend-restart");
const { buildBackendEnv } = require("./src/main/backend-env");
const {
  checkBackendIdle,
  computeDataRootId,
  computeInstanceId,
  createBackendHttp,
  readBackendLockFile,
} = require("./src/main/backend-http");
const { createBackendRuntime } = require("./src/main/backend-runtime");
const { createDesktopConfigStore, snapshotCredentialEnv, syncCredentialBackend } = require("./src/main/desktop-config");
const { createDesktopLogger } = require("./src/main/desktop-logging");
const { createDesktopWindows } = require("./src/main/desktop-windows");
const { createMcpIntegration } = require("./src/main/mcp-integration");
const { createPortOccupant } = require("./src/main/port-occupant");
const {
  describeProbe,
  findBindablePort,
  probePort,
} = require("./src/main/port-availability");
const {
  DEFAULT_API_PORT,
  DEFAULT_SIMPLE_PORT,
  resolveApiPortCandidates,
  resolveSimplePortCandidates,
} = require("./src/main/port-plan");
const {
  generateRuntimeId,
  readRuntimePorts,
  removeRuntimePorts,
  resolveRuntimePortsPath,
  writeRuntimePorts,
} = require("./src/main/runtime-ports");
const {
  evaluatePackagedStaleCleanup,
  stopStaleBackendOnPort,
} = require("./src/main/stale-backend-cleanup");

const appRoot = __dirname;
const desktopLogger = createDesktopLogger(app);
const {
  appendDesktopLog,
  getDesktopLogPath,
  logDesktop,
  logDesktopError,
  resolveDesktopLogPath,
  setDesktopLogPath,
} = desktopLogger;
const backendStartupDiagnostics = createBackendStartupDiagnostics({ getDesktopLogPath });
const backendRuntime = createBackendRuntime(app, { appRoot });
const {
  bundledPythonImportPaths,
  preparePythonRuntime,
  resolveBackendBinary,
  resolveBackendRoot,
  resolveBundledPythonHome,
  resolvePythonRuntime,
  resolveTypstBinary,
} = backendRuntime;

const DESKTOP_API_KEY = "retain-pdf-desktop";
const DESKTOP_EDITION = "lite";
const backendHttp = createBackendHttp({
  desktopApiKey: DESKTOP_API_KEY,
  logger: console,
});
const { canReuseExistingBackend, inspectBackendHealth, requestJson } = backendHttp;
const portOccupant = createPortOccupant({ canConnectToPort, logger: console });
const { killProcessTreeSync } = portOccupant;
const desktopConfigStore = createDesktopConfigStore(app, {
  desktopApiKey: DESKTOP_API_KEY,
  // 端口已动态化：渲染进程启动晚于后端，IPC 被调用时 resolvedApiPort 已就位。
  resolveApiBase: () => (resolvedApiPort ? `http://127.0.0.1:${resolvedApiPort}` : ""),
});
const {
  buildDesktopConfigResponse,
  loadDesktopConfig,
  saveDesktopConfig,
} = desktopConfigStore;
const mcpIntegration = createMcpIntegration(app, {
  appRoot,
  resolveApiBase: () => (resolvedApiPort ? `http://127.0.0.1:${resolvedApiPort}` : ""),
  resolveRuntimePortsPath: getRuntimePortsPath,
  openPath: (targetPath) => shell.openPath(targetPath),
});
let backendChild = null;
let backendStopping = false;
let splashWindow = null;
let usingExternalBackend = false;
let isQuitting = false;
// 本次启动实际绑定的主 API 端口；在 startBundledBackend 解析后赋值。
let resolvedApiPort = null;
let cachedRuntimePortsPath = null;
// 仅当本实例真正写过 runtime-ports.json 时，退出阶段才允许按 PID + runtime_id 校验清理。
let wroteRuntimePorts = false;
let runtimePortsInstanceId = "";
let runtimePortsRuntimeId = "";

function getRuntimePortsPath() {
  if (!cachedRuntimePortsPath) {
    cachedRuntimePortsPath = resolveRuntimePortsPath(app);
  }
  return cachedRuntimePortsPath;
}

function broadcastApiBaseChanged(apiPort) {
  if (!apiPort) {
    return;
  }
  const payload = {
    apiPort,
    apiBase: `http://127.0.0.1:${apiPort}`,
  };
  for (const win of BrowserWindow.getAllWindows()) {
    if (!win || win.isDestroyed()) {
      continue;
    }
    try {
      win.webContents.send("desktop:api-base-changed", payload);
    } catch (error) {
      logDesktopError(`[desktop] failed to broadcast apiBase change: ${error?.message || error}`);
    }
  }
}

function updateSplashProgress(progress, title, detail) {
  if (!splashWindow || splashWindow.isDestroyed()) {
    return;
  }
  splashWindow.webContents.send("startup-progress", {
    progress,
    title,
    detail,
  });
}

function closeSplashWindow() {
  if (splashWindow && !splashWindow.isDestroyed()) {
    splashWindow.close();
    splashWindow = null;
  }
}

const desktopWindows = createDesktopWindows(app, {
  appRoot: __dirname,
  closeSplashWindow,
  isQuitting: () => isQuitting,
  loadDesktopConfig,
  logDesktop,
  logDesktopError,
  markQuitting: () => {
    isQuitting = true;
  },
  saveDesktopConfig,
  updateSplashProgress,
});
const {
  createTray,
  createWindow,
  hasLiveMainWindow,
  resolveWindowIcon,
  setCloseToTrayHintShown,
  showExistingDesktopWindow,
  showMainWindow,
} = desktopWindows;

const gotSingleInstanceLock = app.requestSingleInstanceLock();
if (!gotSingleInstanceLock) {
  app.quit();
} else {
  app.on("second-instance", () => {
    logDesktop("[desktop] second instance requested; restoring existing window");
    showExistingDesktopWindow(splashWindow);
  });
}

async function createSplashWindow() {
  splashWindow = new BrowserWindow({
    width: 520,
    height: 360,
    frame: false,
    resizable: false,
    maximizable: false,
    minimizable: false,
    fullscreenable: false,
    autoHideMenuBar: true,
    center: true,
    backgroundColor: "#f5f5f7",
    icon: resolveWindowIcon(),
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false,
    },
  });
  await splashWindow.loadFile(path.join(__dirname, "splash.html"));
  updateSplashProgress(6, "正在准备运行环境", "正在检查桌面组件与本地资源");
}

async function startBundledBackend() {
  updateSplashProgress(18, "正在检查运行文件", "正在校验后端、Python 和脚本资源");
  const backendRoot = resolveBackendRoot();
  const backendBin = resolveBackendBinary(backendRoot);
  let pythonRuntime = resolvePythonRuntime(backendRoot);
  const scriptsDir = path.join(backendRoot, "scripts");
  const typstBin = resolveTypstBinary(backendRoot);
  const bundledFontPath = path.join(backendRoot, "fonts", "SourceHanSerifSC-Regular.otf");
  const bundledTitleBoldFontPath = path.join(backendRoot, "fonts", "SourceHanSerifSC-Bold.otf");
  const bundledTypstFontDir = path.join(backendRoot, "fonts");
  const dataRoot = path.join(app.getPath("userData"), "data");
  const rustApiRoot = path.join(dataRoot, "rust_api");
  const typstPackagePath = path.join(backendRoot, "typst-packages");
  const typstPackageCachePath = path.join(dataRoot, "typst-package-cache");
  // 两个端口都动态解析（真实 bind 探测 + 候选回退，见 port-plan.js），
  // 结果写入 runtime-ports.json 供 MCP 与 PaperQuay 等外部进程发现，并注入前端 apiBase。
  let apiPort = null;
  let simplePort = DEFAULT_SIMPLE_PORT;

  logDesktop(
    [
      "[desktop] starting bundled backend",
      `platform=${process.platform}`,
      `packaged=${app.isPackaged}`,
      `backendRoot=${backendRoot}`,
      `backendBin=${backendBin}`,
      `python=${pythonRuntime.command || "<missing>"}`,
      `pythonHome=${pythonRuntime.bundledHome || "<system>"}`,
      `scriptsDir=${scriptsDir}`,
      `typst=${typstBin || "<missing>"}`,
      `log=${getDesktopLogPath() || "<unavailable>"}`,
    ].join(" "),
  );

  if (!fs.existsSync(backendBin)) {
    throw new Error(`missing bundled backend binary: ${backendBin}`);
  }
  if (!pythonRuntime.command) {
    throw new Error("missing python runtime");
  }
  if (!fs.existsSync(scriptsDir)) {
    throw new Error(`missing bundled scripts directory: ${scriptsDir}`);
  }
  if (app.isPackaged && !typstBin) {
    throw new Error(`missing bundled typst runtime under ${path.join(backendRoot, "typst")}`);
  }

  pythonRuntime = await preparePythonRuntime(pythonRuntime, {
    updateSplashProgress,
  });
  if (app.isPackaged && !pythonRuntime.bundledHome) {
    throw new Error(
      `missing bundled python runtime under ${path.join(backendRoot, "python")}`,
    );
  }

  fs.mkdirSync(dataRoot, { recursive: true });
  fs.mkdirSync(rustApiRoot, { recursive: true });
  fs.mkdirSync(typstPackageCachePath, { recursive: true });
  updateSplashProgress(34, "正在准备工作目录", "正在初始化本地数据目录");

  const expectedDataRootId = computeDataRootId(dataRoot);
  const expectedInstanceId = computeInstanceId(dataRoot, DESKTOP_EDITION);
  const lockInfo = readBackendLockFile(dataRoot);
  const allowExternalBackend = process.env.RETAINPDF_DESKTOP_ALLOW_EXTERNAL_BACKEND === "1";
  const isPackagedManagedMode = Boolean(app.isPackaged && !allowExternalBackend);
  const expectedIdentity = {
    expectedEdition: DESKTOP_EDITION,
    expectedDataRootId,
    expectedInstanceId,
    expectedRuntimeId: lockInfo?.runtimeId || "",
    ...(isPackagedManagedMode ? { requireRuntimeId: true } : {}),
  };

  // 主 API 口动态解析。真实 bind 试探：reserved、无关进程、Classic 或其他数据目录实例
  // 一律不自动强杀，直接退避至下一候选端口（41200+）。仅在锁文件与 /health 同时证实为
  // 完整可信的同数据目录 Lite 实例、且确认 db=ok / counts_valid=true 且无运行/排队任务时
  // 才允许清理残留或复用。
  const previousPorts = readRuntimePorts(getRuntimePortsPath());
  const apiCandidates = resolveApiPortCandidates({ lastPort: previousPorts?.apiPort });
  const apiAttempts = [];
  for (const candidate of apiCandidates) {
    const probe = await probePort("127.0.0.1", candidate, { canConnectToPort });
    logDesktop(
      `[desktop] port ${candidate} state=${probe.state}${probe.code ? ` code=${probe.code}` : ""}`,
    );
    if (probe.state === "reserved") {
      apiAttempts.push({ port: candidate, probe, note: "系统保留" });
      continue;
    }
    if (probe.state === "listening") {
      const health = await inspectBackendHealth(candidate, expectedIdentity);
      if (health.kind !== "same_instance") {
        logDesktop(
          `[desktop] port ${candidate} held by non-matching service (${health.kind}: ${health.reason}); backing off to next candidate`,
        );
        apiAttempts.push({
          port: candidate,
          probe,
          note: health.kind === "classic_or_legacy"
            ? "被 RetainPDF Classic 或旧版后端占用"
            : `被其他进程或实例占用 (${health.reason})`,
        });
        continue;
      }
      if (isPackagedManagedMode) {
        const cleanupDecision = evaluatePackagedStaleCleanup({
          health,
          lockInfo,
          expected: expectedIdentity,
        });
        if (cleanupDecision.action === "busy") {
          throw new Error(
            [
              `端口 ${candidate} 被同一数据目录的 RetainPDF Lite 后端占用（${health.runningJobs} 个运行中、${health.queueDepth} 个排队任务）。`,
              "请先等待任务完成或关闭另一个 RetainPDF Lite 实例后再启动。",
            ].join("\n"),
          );
        }
        if (cleanupDecision.action !== "cleanup") {
          logDesktop(
            `[desktop] port ${candidate} refused auto-kill (${cleanupDecision.reason}); backing off to next candidate`,
          );
          apiAttempts.push({ port: candidate, probe, note: cleanupDecision.note });
          continue;
        }
        updateSplashProgress(38, "检测到同实例残留服务", "正在安全清理残留后端并重新启动");
        const cleanup = await stopStaleBackendOnPort(candidate, {
          canConnectToPort,
          identityVerified: true,
          expectedPid: cleanupDecision.expectedPid,
          expectedExePath: backendBin,
          logger: { log: logDesktop, warn: logDesktopError },
        });
        logDesktop(`[desktop] stale backend cleanup: cleaned=${cleanup.cleaned} reason=${cleanup.reason}`);
        if (!cleanup.cleaned) {
          logDesktop(
            `[desktop] port ${candidate} stale backend not cleaned (${cleanup.reason}); backing off to next candidate`,
          );
          apiAttempts.push({ port: candidate, probe, note: `残留清理跳过 (${cleanup.reason})` });
          continue;
        }
        logDesktop("[desktop] stale backend cleaned; continuing with fresh backend startup");
        apiPort = candidate;
        break;
      }
      if (await canReuseExistingBackend(candidate, expectedIdentity)) {
        usingExternalBackend = true;
        apiPort = candidate;
        break;
      }
      logDesktop(`[desktop] port ${candidate} same-instance backend not reusable; trying next candidate`);
      apiAttempts.push({ port: candidate, probe, note: "已有后端凭据不匹配" });
      continue;
    }
    apiPort = candidate;
    break;
  }
  if (apiPort === null) {
    const detail = apiAttempts
      .map((attempt) => {
        const state = `端口 ${attempt.port}: ${attempt.probe.state}${attempt.probe.code ? ` (${attempt.probe.code})` : ""}`;
        return attempt.note ? `${state} ${attempt.note}` : state;
      })
      .join("\n");
    throw new Error(
      [
        `主 API 端口全部不可用（已尝试 ${apiCandidates.join("、")}）。`,
        detail,
        "可设置环境变量 RETAINPDF_DESKTOP_API_PORT 指定一个可用端口后重试。",
      ].filter(Boolean).join("\n"),
    );
  }
  resolvedApiPort = apiPort;
  if (!usingExternalBackend && apiPort !== DEFAULT_API_PORT) {
    logDesktop(`[desktop] main api port resolved to ${apiPort} (preferred ${DEFAULT_API_PORT} unavailable)`);
  }

  if (usingExternalBackend) {
    logDesktop(`[desktop] reusing existing backend on port ${apiPort}`);
    updateSplashProgress(52, "检测到已有本地服务", "桌面端将直接复用当前后端");
    await waitForPort("127.0.0.1", apiPort, 5000);
    // 复用外部后端时无法可靠获取其启动环境变量，清空托管快照并初始化独立待重启状态。
    desktopConfigStore.clearBackendRunningConfig({ resetPendingRestart: true });
    runtimePortsRuntimeId = generateRuntimeId();
    // simple 口归被复用的后端所有，这里如实记为未知。
    writeRuntimePorts(getRuntimePortsPath(), {
      apiPort,
      simplePort: null,
      appVersion: app.getVersion(),
      dataRoot,
      edition: DESKTOP_EDITION,
      instanceId: expectedInstanceId,
      dataRootId: expectedDataRootId,
      runtimeId: runtimePortsRuntimeId,
    });
    wroteRuntimePorts = true;
    runtimePortsInstanceId = expectedInstanceId;
    updateSplashProgress(92, "本地服务已就绪", "正在加载主界面");
    return;
  }

  // multipart 提交口没有硬编码消费者，被占用或被系统保留时自动换到相邻端口，
  // 而不是直接让整个桌面端起不来。显式指定 RETAINPDF_DESKTOP_SIMPLE_PORT 时只试该端口。
  const simpleCandidates = resolveSimplePortCandidates();
  const simpleResult = await findBindablePort("127.0.0.1", simpleCandidates, { canConnectToPort });
  for (const attempt of simpleResult.attempts) {
    logDesktop(
      `[desktop] port ${attempt.port} state=${attempt.state}${attempt.code ? ` code=${attempt.code}` : ""}`,
    );
  }
  if (simpleResult.port === null) {
    const lastAttempt = simpleResult.attempts[simpleResult.attempts.length - 1];
    throw new Error(
      [
        `multipart 提交端口全部不可用（已尝试 ${simpleCandidates.join("、")}）。`,
        describeProbe(lastAttempt?.port, lastAttempt),
        "可设置环境变量 RETAINPDF_DESKTOP_SIMPLE_PORT 指定一个可用端口后重试。",
      ].filter(Boolean).join("\n"),
    );
  }
  simplePort = simpleResult.port;
  if (simplePort !== DEFAULT_SIMPLE_PORT) {
    logDesktop(
      `[desktop] multipart api port fell back to ${simplePort} (default ${DEFAULT_SIMPLE_PORT} unavailable)`,
    );
  }

  const bundledPythonHome = resolveBundledPythonHome(pythonRuntime.bundledHome);
  const launchedConfig = loadDesktopConfig();
  const env = buildBackendEnv({
    nodeBin: process.env.RETAINPDF_NODE_BIN || process.execPath,
    desktopRuntimeConfig: launchedConfig.desktopRuntimeConfig,
    apiPort,
    backendRoot,
    bundledFontPath,
    bundledPythonHome,
    bundledPythonImportPaths: bundledPythonImportPaths(pythonRuntime.bundledHome),
    bundledTitleBoldFontPath,
    bundledTypstFontDir,
    dataRoot,
    desktopApiKey: DESKTOP_API_KEY,
    inheritHostPythonPath: !app.isPackaged,
    pythonRuntime,
    rustApiRoot,
    scriptsDir,
    simplePort,
    typstBin,
    typstPackageCachePath,
    typstPackagePath,
  });
  const launchedConfigSnapshot = snapshotCredentialEnv(env, launchedConfig);

  updateSplashProgress(52, "正在启动本地服务", "Rust API 服务正在启动");
  logDesktop(`[desktop] spawning backend: ${backendBin}`);
  backendStartupDiagnostics.reset(backendBin, backendRoot);
  backendChild = spawn(backendBin, [], {
    cwd: backendRoot,
    env,
    windowsHide: process.platform === "win32",
    stdio: ["ignore", "pipe", "pipe"],
  });

  backendChild.stdout.on("data", (chunk) => {
    backendStartupDiagnostics.rememberOutput("stdout", chunk);
    const message = `[rust_api] ${chunk}`;
    process.stdout.write(message);
    appendDesktopLog(message.trimEnd());
  });
  backendChild.stderr.on("data", (chunk) => {
    backendStartupDiagnostics.rememberOutput("stderr", chunk);
    const message = `[rust_api] ${chunk}`;
    process.stderr.write(message);
    appendDesktopLog(message.trimEnd());
  });

  const spawnedBackend = backendChild;
  backendChild.once("exit", (code, signal) => {
    if (backendChild === spawnedBackend) backendChild = null;
    if (backendStopping) {
      return;
    }
    const detail = `code=${code ?? "null"} signal=${signal ?? "null"}`;
    backendStartupDiagnostics.markExit(detail);
    logDesktopError(`[desktop] Rust API worker crashed: ${detail}`);
    dialog.showErrorBox("Rust API worker crashed", detail);
  });

  let waitingProgress = 58;
  const waitingTimer = setInterval(() => {
    waitingProgress = Math.min(waitingProgress + 3, 88);
    updateSplashProgress(
      waitingProgress,
      "正在连接本地服务",
      "首次启动可能稍慢，请稍候",
    );
  }, 500);
  const backendReadyTimeoutMs = app.isPackaged ? 90000 : 30000;
  logDesktop(`[desktop] waiting for backend port ${apiPort} timeoutMs=${backendReadyTimeoutMs}`);
  try {
    await backendStartupDiagnostics.waitForBackendReady("127.0.0.1", apiPort, backendReadyTimeoutMs);
  } finally {
    clearInterval(waitingTimer);
  }
  logDesktop(`[desktop] backend ready on port ${apiPort}`);
  desktopConfigStore.markBackendRunningConfig(launchedConfigSnapshot);
  runtimePortsRuntimeId = generateRuntimeId();
  writeRuntimePorts(getRuntimePortsPath(), {
    apiPort,
    simplePort,
    appVersion: app.getVersion(),
    dataRoot,
    edition: DESKTOP_EDITION,
    instanceId: expectedInstanceId,
    dataRootId: expectedDataRootId,
    runtimeId: runtimePortsRuntimeId,
  });
  wroteRuntimePorts = true;
  runtimePortsInstanceId = expectedInstanceId;
  updateSplashProgress(92, "本地服务已就绪", "正在加载主界面");
}

if (gotSingleInstanceLock) {
  app.whenReady().then(() => {
    setDesktopLogPath(resolveDesktopLogPath());
    appendDesktopLog("========== RetainPDF Lite desktop startup ==========");
    logDesktop(`[desktop] app ready version=${app.getVersion()} packaged=${app.isPackaged} userData=${app.getPath("userData")}`);
    setCloseToTrayHintShown(loadDesktopConfig().closeToTrayHintShown);
    createSplashWindow()
      .then(() => startBundledBackend())
      .then(() => {
        createTray();
        createWindow();
        app.on("activate", () => {
          if (!hasLiveMainWindow()) {
            createWindow();
            return;
          }
          showMainWindow();
        });
      })
      .catch((error) => {
        const detail = String(error && error.stack ? error.stack : error && error.message ? error.message : error);
        logDesktopError(`[desktop] startup failed: ${detail}`);
        const desktopLogPath = getDesktopLogPath();
        const dialogDetail = [
          String(error && error.message ? error.message : error),
          desktopLogPath ? `\n完整日志: ${desktopLogPath}` : "",
        ].filter(Boolean).join("\n");
        dialog.showErrorBox("RetainPDF Lite startup failed", dialogDetail);
        app.quit();
      });
  });

  app.on("before-quit", () => {
    isQuitting = true;
    backendStopping = true;
    // 仅在持有单实例锁、本实例确实写过端口文件且 PID 归属本进程时才清理。
    if (gotSingleInstanceLock && wroteRuntimePorts) {
      removeRuntimePorts(getRuntimePortsPath(), {
        expectedPid: process.pid,
        expectedRuntimeId: runtimePortsRuntimeId,
        expectedInstanceId: runtimePortsInstanceId,
      });
      wroteRuntimePorts = false;
    }
    // Synchronously terminate whole process trees: plain ChildProcess.kill()
    // only kills the direct child, leaving supervised grandchildren
    // (workers) orphaned and holding ports.
    if (!usingExternalBackend && backendChild && !backendChild.killed && backendChild.pid) {
      killProcessTreeSync(backendChild.pid);
    }
  });
}

app.on("window-all-closed", () => {
  if (process.platform !== "darwin" && isQuitting) {
    app.quit();
  }
});

async function assertBackendIdleForRestart() {
  if (!backendChild || backendChild.killed || !resolvedApiPort) {
    return;
  }
  const idleCheck = await checkBackendIdle(
    () => requestJson(`http://127.0.0.1:${resolvedApiPort}/health`, {}, 2000),
  );
  if (idleCheck.idle) {
    return;
  }
  if (idleCheck.reason === "busy") {
    throw new Error(
      `当前仍有任务执行或排队（运行中 ${idleCheck.runningJobs}、排队 ${idleCheck.queueDepth}），请等待任务完成后再重启本地后端。`,
    );
  }
  throw new Error("无法确认本地后端当前任务状态，为避免中断正在执行的任务已取消重启，请稍后重试。");
}

const restartBackend = createBackendRestarter({
  isExternal: () => usingExternalBackend,
  getChildren: () => [backendChild],
  setStopping: (value) => { backendStopping = value; },
  checkCanRestart: assertBackendIdleForRestart,
  stop: (child) => stopOwnedChild(child, killProcessTreeSync),
  start: async () => {
    const previousPort = resolvedApiPort;
    backendChild = null;
    usingExternalBackend = false;
    await startBundledBackend();
    if (resolvedApiPort && resolvedApiPort !== previousPort) {
      logDesktop(`[desktop] backend restarted on new port ${resolvedApiPort} (previous ${previousPort}); broadcasting apiBase`);
    }
    broadcastApiBaseChanged(resolvedApiPort);
    return {
      apiPort: resolvedApiPort,
      apiBase: resolvedApiPort ? `http://127.0.0.1:${resolvedApiPort}` : "",
    };
  },
});

ipcMain.handle("desktop:invoke", async (_event, command, args = {}) => {
  switch (command) {
    case "load_desktop_config": {
      const config = loadDesktopConfig();
      return buildDesktopConfigResponse(config);
    }
    case "save_desktop_config": {
      const previousConfig = loadDesktopConfig();
      const before = snapshotCredentialEnv(process.env, previousConfig);
      const wasPendingRestart = desktopConfigStore.isPendingRestartRequired();
      const config = saveDesktopConfig(args?.payload || {});
      const after = snapshotCredentialEnv(process.env, config);
      const result = await syncCredentialBackend({
        before,
        after,
        runningSnapshot: desktopConfigStore.getRunningConfigSnapshot(),
        pendingRestartRequired: wasPendingRestart || desktopConfigStore.isPendingRestartRequired(),
        onPendingRestartChange: (pending) => desktopConfigStore.setPendingRestartRequired(pending),
        external: usingExternalBackend,
        running: Boolean(backendChild && !backendChild.killed && resolvedApiPort),
        health: () => requestJson(`http://127.0.0.1:${resolvedApiPort}/health`, {}, 2000),
        restart: restartBackend,
      });
      return { ...buildDesktopConfigResponse(config), ...result };
    }
    case "restart_backend":
      return restartBackend();
    case "open_output_directory": {
      const outputDir = path.join(app.getPath("userData"), "data", "jobs");
      fs.mkdirSync(outputDir, { recursive: true });
      const result = await shell.openPath(outputDir);
      if (result) {
        throw new Error(result);
      }
      return { ok: true, outputDir };
    }
    case "get_mcp_integration_info":
      return mcpIntegration.getMcpIntegrationInfo();
    case "open_skills_directory":
      return mcpIntegration.openSkillsDirectory();
    case "install_mcp_skills":
      return mcpIntegration.installMcpSkills(args || {});
    default:
      throw new Error(`unsupported desktop command: ${command}`);
  }
});

ipcMain.on("desktop:renderer-issue", (_event, payload = {}) => {
  const type = payload?.type || "unknown";
  const message = payload?.message || "unknown renderer issue";
  const filename = payload?.filename || "";
  const lineno = payload?.lineno || 0;
  const colno = payload?.colno || 0;
  logDesktopError(`[desktop][renderer-issue] type=${type} file=${filename} line=${lineno} col=${colno} message=${message}`);
});
