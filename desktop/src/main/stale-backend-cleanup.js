// 清理占用后端端口的残留 rust_api 进程。
// 场景：升级安装或异常退出后，旧版同实例 rust_api.exe 仍占用端口。
// 安全红线：绝不仅凭进程名 rust_api 强杀未知实例或 Classic 后端；
// 调用方必须先通过 /health 确认 edition === "lite" 且 data_root_id/instance_id 一致，
// 本模块同时校验监听者 PID（来自锁文件）或可执行文件路径归属。

const { execFile } = require("child_process");
const path = require("path");

const STALE_BACKEND_NAME_PATTERN = /^rust_api(\.exe)?$/i;

function runCommand(command, args, timeoutMs = 8000) {
  return new Promise((resolve) => {
    execFile(
      command,
      args,
      { timeout: timeoutMs, windowsHide: true },
      (error, stdout) => {
        resolve({ ok: !error, stdout: String(stdout || "") });
      },
    );
  });
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function normalizeExePath(filePath, platform = process.platform) {
  const raw = typeof filePath === "string" ? filePath.trim() : "";
  if (!raw) {
    return "";
  }
  const normalized = path.resolve(raw).replace(/\\/g, "/");
  return platform === "win32" ? normalized.toLowerCase() : normalized;
}

// 返回 [{ pid, name, path }]，仅包含真实监听该端口的进程。
async function listPortListeners(port) {
  if (process.platform === "win32") {
    const script = [
      `$conns = Get-NetTCPConnection -LocalPort ${port} -State Listen -ErrorAction SilentlyContinue`,
      "$items = @()",
      "foreach ($c in $conns) {",
      "  $p = Get-Process -Id $c.OwningProcess -ErrorAction SilentlyContinue",
      "  if ($p) { $items += [pscustomobject]@{ pid = $p.Id; name = $p.ProcessName; path = $p.Path } }",
      "}",
      "if ($items.Count -eq 0) { '[]' } else { $items | ConvertTo-Json -Compress }",
    ].join("; ");
    const { ok, stdout } = await runCommand("powershell", ["-NoProfile", "-Command", script]);
    if (!ok || !stdout.trim()) {
      return [];
    }
    try {
      const parsed = JSON.parse(stdout.trim());
      const list = Array.isArray(parsed) ? parsed : [parsed];
      return list.filter((item) => item && typeof item.pid === "number" && item.pid > 4);
    } catch (_err) {
      return [];
    }
  }

  // macOS / Linux：lsof 取监听 PID，再用 ps 校验进程名。
  const { ok, stdout } = await runCommand("lsof", ["-nP", `-iTCP:${port}`, "-sTCP:LISTEN", "-t"]);
  if (!ok || !stdout.trim()) {
    return [];
  }
  const pids = stdout
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => /^\d+$/.test(line))
    .map(Number)
    .filter((pid) => pid > 4);
  const listeners = [];
  for (const pid of pids) {
    const nameResult = await runCommand("ps", ["-p", String(pid), "-o", "comm="]);
    const name = nameResult.stdout.trim();
    listeners.push({ pid, name, path: name });
  }
  return listeners;
}

async function killProcess(pid) {
  if (process.platform === "win32") {
    const { ok } = await runCommand("taskkill", ["/F", "/T", "/PID", String(pid)]);
    return ok;
  }
  const { ok } = await runCommand("kill", ["-TERM", String(pid)]);
  return ok;
}

async function waitForPortFree(canConnectToPort, host, port, timeoutMs) {
  const startedAt = Date.now();
  while (Date.now() - startedAt < timeoutMs) {
    const busy = await canConnectToPort(host, port);
    if (!busy) {
      return true;
    }
    await sleep(250);
  }
  return false;
}

/**
 * 生产自动清理前置判定：必须具备完整可信的锁文件启动身份与有效零活跃计数，
 * 任一字段缺失或不匹配均禁止自动终止（退避换端口）。
 * @returns {{ action: "cleanup" | "busy" | "backoff", reason: string, note: string, expectedPid?: number }}
 */
function evaluatePackagedStaleCleanup({ health, lockInfo, expected = {} } = {}) {
  const expectedEdition = typeof expected.expectedEdition === "string" && expected.expectedEdition.trim()
    ? expected.expectedEdition.trim().toLowerCase()
    : "lite";
  const expectedDataRootId = typeof expected.expectedDataRootId === "string"
    ? expected.expectedDataRootId.trim().toLowerCase()
    : "";
  const expectedInstanceId = typeof expected.expectedInstanceId === "string"
    ? expected.expectedInstanceId.trim().toLowerCase()
    : "";

  if (!health || health.kind !== "same_instance") {
    return {
      action: "backoff",
      reason: health?.reason || "identity_not_verified",
      note: "实例身份未完整核验",
    };
  }
  if (
    health.db !== "ok"
    || health.countsValid !== true
    || health.runningJobs === null
    || health.queueDepth === null
  ) {
    return {
      action: "backoff",
      reason: `health_not_verifiable(db=${health.db || "<missing>"},counts_valid=${health.countsValid})`,
      note: "健康检查降级或无法确认活跃任务状态",
    };
  }
  if (health.runningJobs > 0 || health.queueDepth > 0) {
    return {
      action: "busy",
      reason: "active_jobs_present",
      note: "存在活跃任务",
    };
  }

  const lockPid = Number.isInteger(lockInfo?.pid) && lockInfo.pid > 0 ? lockInfo.pid : null;
  const lockRuntimeId = typeof lockInfo?.runtimeId === "string"
    ? lockInfo.runtimeId.trim().toLowerCase()
    : "";
  const lockEdition = typeof lockInfo?.edition === "string"
    ? lockInfo.edition.trim().toLowerCase()
    : "";
  const lockDataRootId = typeof lockInfo?.dataRootId === "string"
    ? lockInfo.dataRootId.trim().toLowerCase()
    : "";
  const lockInstanceId = typeof lockInfo?.instanceId === "string"
    ? lockInfo.instanceId.trim().toLowerCase()
    : "";
  const healthRuntimeId = typeof health.runtimeId === "string"
    ? health.runtimeId.trim().toLowerCase()
    : "";

  const completeTrustedIdentity = Boolean(
    lockPid
    && lockRuntimeId
    && lockEdition === expectedEdition
    && expectedDataRootId
    && lockDataRootId === expectedDataRootId
    && expectedInstanceId
    && lockInstanceId === expectedInstanceId
    && healthRuntimeId === lockRuntimeId
    && health.db === "ok"
    && health.countsValid === true
    && health.runningJobs === 0
    && health.queueDepth === 0,
  );
  if (!completeTrustedIdentity) {
    return {
      action: "backoff",
      reason: "incomplete_or_mismatched_startup_identity",
      note: "锁文件启动身份缺失或与监听进程不一致",
    };
  }

  return {
    action: "cleanup",
    reason: "trusted_idle_stale_backend",
    note: "",
    expectedPid: lockPid,
  };
}

/**
 * 尝试终止监听指定端口的同实例残留 rust_api 进程。
 * 必须已通过实例身份校验（identityVerified === true），且同时匹配期望 PID 与可执行路径；
 * 任何归属不明、缺少期望 PID 或属于其他版本/实例的监听者一律拒绝查杀。
 * @returns {Promise<{cleaned: boolean, reason: string, listeners: Array}>}
 */
async function stopStaleBackendOnPort(
  port,
  {
    canConnectToPort,
    host = "127.0.0.1",
    logger = console,
    identityVerified = false,
    expectedPid = null,
    expectedExePath = "",
    platform = process.platform,
    listListeners = listPortListeners,
    killPid = killProcess,
    waitTimeoutMs = 10000,
  } = {},
) {
  if (identityVerified !== true) {
    logger.warn?.(`[desktop] refusing to stop backend on port ${port}: instance identity not verified`);
    return { cleaned: false, reason: "instance identity not verified", listeners: [] };
  }

  const listeners = await listListeners(port);
  if (listeners.length === 0) {
    const freed = await waitForPortFree(canConnectToPort, host, port, Math.min(waitTimeoutMs, 5000));
    return { cleaned: freed, reason: freed ? "port freed without kill" : "no listener found", listeners: [] };
  }

  const staleBackends = listeners.filter((item) => STALE_BACKEND_NAME_PATTERN.test(item.name || ""));
  const outsiders = listeners.filter((item) => !STALE_BACKEND_NAME_PATTERN.test(item.name || ""));
  if (outsiders.length > 0) {
    logger.warn?.(
      `[desktop] port ${port} is held by non-rust_api process(es): ${outsiders
        .map((item) => `${item.name}(pid=${item.pid})`)
        .join(", ")}; refusing to kill`,
    );
    return { cleaned: false, reason: "port held by unrelated process", listeners };
  }

  const normalizedExpectedPid = Number.isInteger(expectedPid) && expectedPid > 0 ? expectedPid : null;
  if (normalizedExpectedPid === null) {
    logger.warn?.(
      `[desktop] refusing to stop backend on port ${port}: expected pid missing`,
    );
    return { cleaned: false, reason: "expected pid missing", listeners };
  }
  const normalizedExpectedExe = normalizeExePath(expectedExePath, platform);
  if (!normalizedExpectedExe) {
    logger.warn?.(
      `[desktop] refusing to stop backend on port ${port}: expected executable path missing`,
    );
    return { cleaned: false, reason: "expected executable path missing", listeners };
  }
  for (const item of staleBackends) {
    if (item.pid !== normalizedExpectedPid) {
      logger.warn?.(
        `[desktop] port ${port} listener pid=${item.pid} does not match expected instance pid=${normalizedExpectedPid}; refusing to kill`,
      );
      return { cleaned: false, reason: "listener pid does not match expected instance", listeners };
    }
    // 严格同时核对监听进程的 PID 与可执行文件路径归属，
    // 防止 PID 复用或锁文件陈旧导致误杀其他安装目录/Classic 后端。
    const listenerExe = normalizeExePath(item.path, platform);
    if (!listenerExe || listenerExe !== normalizedExpectedExe) {
      logger.warn?.(
        `[desktop] port ${port} listener path=${item.path || "<unknown>"} does not match expected binary=${expectedExePath}; refusing to kill`,
      );
      return { cleaned: false, reason: "listener executable path does not match expected instance", listeners };
    }
  }

  for (const item of staleBackends) {
    logger.log?.(`[desktop] stopping stale backend ${item.name}(pid=${item.pid}) path=${item.path || "<unknown>"}`);
    await killPid(item.pid);
  }

  const freed = await waitForPortFree(canConnectToPort, host, port, waitTimeoutMs);
  if (!freed) {
    return { cleaned: false, reason: "port still busy after kill", listeners };
  }
  return { cleaned: true, reason: "stale backend stopped", listeners };
}

module.exports = {
  evaluatePackagedStaleCleanup,
  listPortListeners,
  stopStaleBackendOnPort,
  waitForPortFree,
};
