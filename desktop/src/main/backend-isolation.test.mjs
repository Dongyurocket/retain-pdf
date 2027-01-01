import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { existsSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const __dirname = dirname(fileURLToPath(import.meta.url));
const repoRoot = join(__dirname, "..", "..", "..");

const {
  checkBackendIdle,
  classifyHealthPayload,
  computeDataRootId,
  computeInstanceId,
  createBackendHttp,
  normalizeDataRootPath,
  readBackendLockFile,
} = require("./backend-http.js");
const {
  evaluatePackagedStaleCleanup,
  stopStaleBackendOnPort,
} = require("./stale-backend-cleanup.js");
const { readRuntimePorts, removeRuntimePorts, writeRuntimePorts } = require("./runtime-ports.js");
const { createDesktopConfigStore, snapshotCredentialEnv, syncCredentialBackend } = require("./desktop-config.js");
const { createBackendRestarter } = require("./backend-restart.js");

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

test("P0-B3: normalizeDataRootPath and computeDataRootId normalize Windows prefixes, slashes, and case", () => {
  const dir = mkdtempSync(join(tmpdir(), "retainpdf-norm-"));
  try {
    const id1 = computeDataRootId(dir, "win32");
    const id2 = computeDataRootId(`${dir}\\`, "win32");
    const id3 = computeDataRootId(`\\\\?\\${dir}`, "win32");
    assert.equal(id1.length, 64);
    assert.match(id1, /^[0-9a-f]{64}$/);
    assert.equal(id1, id2);
    assert.equal(id1, id3);

    const instanceId = computeInstanceId(dir, "lite", "win32");
    assert.equal(instanceId, `lite:${id1.slice(0, 16)}`);

    assert.equal(
      normalizeDataRootPath("\\\\?\\C:\\Users\\Demo\\Data\\", "win32"),
      "c:/users/demo/data",
    );
    assert.equal(
      normalizeDataRootPath("\\\\?\\UNC\\server\\share\\data\\", "win32"),
      "//server/share/data",
    );
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("P0-B3: classifyHealthPayload and canReuseExistingBackend isolate Classic and other instances", async () => {
  const expectedDataRootId = "a".repeat(64);
  const expectedInstanceId = `lite:${"a".repeat(16)}`;
  const expected = {
    expectedEdition: "lite",
    expectedDataRootId,
    expectedInstanceId,
  };

  // Classic backend (no edition field) -> never same_instance
  const classic = classifyHealthPayload(
    { data: { status: "up", running_jobs: 0, queue_depth: 0 } },
    expected,
  );
  assert.equal(classic.kind, "classic_or_legacy");

  // Other edition -> rejected
  const otherEd = classifyHealthPayload(
    { data: { status: "up", edition: "classic", data_root_id: expectedDataRootId, running_jobs: 0, queue_depth: 0 } },
    expected,
  );
  assert.equal(otherEd.kind, "other_edition");

  // Other Lite instance (different data_root_id) -> rejected
  const otherInst = classifyHealthPayload(
    { data: { status: "up", edition: "lite", data_root_id: "b".repeat(64), instance_id: `lite:${"b".repeat(16)}`, running_jobs: 0, queue_depth: 0 } },
    expected,
  );
  assert.equal(otherInst.kind, "other_instance");

  // Missing instance identity -> unknown_identity (never auto-kill)
  const unknown = classifyHealthPayload(
    { data: { status: "up", edition: "lite", running_jobs: 0, queue_depth: 0 } },
    expected,
  );
  assert.equal(unknown.kind, "unknown_identity");

  // Matching data_root_id BUT mismatched instance_id -> MUST reject (never same_instance!)
  const mismatchInst = classifyHealthPayload(
    {
      data: {
        status: "up",
        db: "ok",
        counts_valid: true,
        edition: "lite",
        data_root_id: expectedDataRootId,
        instance_id: `lite:${"b".repeat(16)}`,
        running_jobs: 0,
        queue_depth: 0,
      },
    },
    expected,
  );
  assert.equal(mismatchInst.kind, "other_instance");
  assert.equal(mismatchInst.reason, "instance_mismatch");

  // Matching data_root_id & instance_id BUT mismatched runtime_id -> MUST reject
  const mismatchRuntime = classifyHealthPayload(
    {
      data: {
        status: "up",
        db: "ok",
        counts_valid: true,
        edition: "lite",
        data_root_id: expectedDataRootId,
        instance_id: expectedInstanceId,
        runtime_id: "11111111111111111111111111111111",
        running_jobs: 0,
        queue_depth: 0,
      },
    },
    { ...expected, expectedRuntimeId: "22222222222222222222222222222222" },
  );
  assert.equal(mismatchRuntime.kind, "other_instance");
  assert.equal(mismatchRuntime.reason, "runtime_id_mismatch");

  // Matching Lite instance -> same_instance
  const matched = classifyHealthPayload(
    {
      data: {
        status: "up",
        db: "ok",
        counts_valid: true,
        edition: "lite",
        data_root_id: expectedDataRootId,
        instance_id: expectedInstanceId,
        runtime_id: "22222222222222222222222222222222",
        running_jobs: 1,
        queue_depth: 2,
      },
    },
    { ...expected, expectedRuntimeId: "22222222222222222222222222222222" },
  );
  assert.equal(matched.kind, "same_instance");
  assert.equal(matched.runningJobs, 1);
  assert.equal(matched.queueDepth, 2);
  assert.equal(matched.countsValid, true);
  assert.equal(matched.runtimeId, "22222222222222222222222222222222");

  // canReuseExistingBackend rejects Classic without even querying jobs
  const requestedUrls = [];
  const classicHttp = createBackendHttp({
    desktopApiKey: "key",
    logger: { warn() {} },
    requestJson: async (url) => {
      requestedUrls.push(url);
      return { data: { status: "up", running_jobs: 0, queue_depth: 0 } };
    },
  });
  assert.equal(await classicHttp.canReuseExistingBackend(41000, expected), false);
  assert.equal(requestedUrls.length, 1);
  assert.match(requestedUrls[0], /\/health$/);

  // canReuseExistingBackend accepts matching Lite instance with valid jobs response
  const liteHttp = createBackendHttp({
    desktopApiKey: "key",
    logger: { warn() {} },
    requestJson: async (url) => {
      if (url.endsWith("/health")) {
        return {
          data: {
            status: "up",
            edition: "lite",
            data_root_id: expectedDataRootId,
            instance_id: expectedInstanceId,
            running_jobs: 0,
            queue_depth: 0,
          },
        };
      }
      return { data: { items: [] } };
    },
  });
  assert.equal(await liteHttp.canReuseExistingBackend(41200, expected), true);
});

test("P0-B3: readBackendLockFile parses valid lock metadata and tolerates missing/corrupt files", () => {
  const dir = mkdtempSync(join(tmpdir(), "retainpdf-lock-"));
  try {
    assert.equal(readBackendLockFile(dir), null);
    writeFileSync(
      join(dir, ".retainpdf-backend.lock"),
      JSON.stringify({
        pid: 4321,
        edition: "lite",
        instance_id: "lite:0123456789abcdef",
        data_root_id: "0123456789abcdef".repeat(4),
        runtime_id: "abcdef0123456789abcdef0123456789",
        started_at: "2027-01-01T00:00:00Z",
      }),
      "utf8",
    );
    const lock = readBackendLockFile(dir);
    assert.equal(lock.pid, 4321);
    assert.equal(lock.edition, "lite");
    assert.equal(lock.instanceId, "lite:0123456789abcdef");
    assert.equal(lock.dataRootId, "0123456789abcdef".repeat(4));
    assert.equal(lock.runtimeId, "abcdef0123456789abcdef0123456789");
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("P0-B3: stopStaleBackendOnPort never kills unverified, mismatched-PID, or mismatched-path processes", async () => {
  const killed = [];
  const baseOpts = {
    canConnectToPort: async () => false,
    logger: { log() {}, warn() {} },
    listListeners: async () => [{ pid: 8888, name: "rust_api.exe", path: "C:\\Program Files\\RetainPDF Classic\\rust_api.exe" }],
    killPid: async (pid) => { killed.push(pid); return true; },
    platform: "win32",
  };

  // Without identityVerified -> refuses to kill
  const unverified = await stopStaleBackendOnPort(41000, baseOpts);
  assert.equal(unverified.cleaned, false);
  assert.equal(killed.length, 0);

  // Mismatched expectedPid -> refuses to kill
  const wrongPid = await stopStaleBackendOnPort(41000, {
    ...baseOpts,
    identityVerified: true,
    expectedPid: 9999,
  });
  assert.equal(wrongPid.cleaned, false);
  assert.equal(killed.length, 0);

  // Mismatched executable path (Classic vs Lite) -> refuses to kill EVEN WHEN PID MATCHES
  const wrongExeWithMatchingPid = await stopStaleBackendOnPort(41000, {
    ...baseOpts,
    identityVerified: true,
    expectedPid: 8888,
    expectedExePath: "C:\\Program Files\\RetainPDF Lite\\rust_api.exe",
  });
  assert.equal(wrongExeWithMatchingPid.cleaned, false);
  assert.equal(killed.length, 0);

  // Missing expectedExePath even when PID matches -> refuses to kill
  const missingExpectedExe = await stopStaleBackendOnPort(41000, {
    ...baseOpts,
    identityVerified: true,
    expectedPid: 8888,
  });
  assert.equal(missingExpectedExe.cleaned, false);
  assert.equal(killed.length, 0);

  // Missing expectedPid even when exe path matches -> refuses to kill
  const missingExpectedPid = await stopStaleBackendOnPort(41000, {
    ...baseOpts,
    identityVerified: true,
    expectedPid: null,
    expectedExePath: "C:\\Program Files\\RetainPDF Classic\\rust_api.exe",
  });
  assert.equal(missingExpectedPid.cleaned, false);
  assert.equal(missingExpectedPid.reason, "expected pid missing");
  assert.equal(killed.length, 0);

  // Matching identity + matching PID + matching executable path -> safely stops stale backend
  const matched = await stopStaleBackendOnPort(41000, {
    ...baseOpts,
    identityVerified: true,
    expectedPid: 8888,
    expectedExePath: "C:\\Program Files\\RetainPDF Classic\\rust_api.exe",
  });
  assert.equal(matched.cleaned, true);
  assert.deepEqual(killed, [8888]);
});

test("P0-04 Codex counterexamples: missing lock file or incomplete health identity/counts triggers 0 kill calls in packaged auto-cleanup", async () => {
  const expectedDataRootId = "a".repeat(64);
  const expectedInstanceId = `lite:${"a".repeat(16)}`;
  const runtimeId = "deadbeef0123456789abcdef01234567";
  const expectedExePath = "C:\\Program Files\\RetainPDF Lite\\backend\\rust_api.exe";
  const validLock = {
    pid: 8888,
    edition: "lite",
    dataRootId: expectedDataRootId,
    instanceId: expectedInstanceId,
    runtimeId,
  };

  async function runProductionAutoCleanupFlow({ lockInfo, healthPayload }) {
    let killCalls = 0;
    const expectedIdentity = {
      expectedEdition: "lite",
      expectedDataRootId,
      expectedInstanceId,
      expectedRuntimeId: lockInfo?.runtimeId || "",
      requireRuntimeId: true,
    };
    const health = classifyHealthPayload(healthPayload, expectedIdentity);
    if (health.kind !== "same_instance") {
      return { action: "backoff", reason: health.reason, killCalls };
    }
    const decision = evaluatePackagedStaleCleanup({
      health,
      lockInfo,
      expected: expectedIdentity,
    });
    if (decision.action !== "cleanup") {
      return { action: decision.action, reason: decision.reason, killCalls };
    }
    const cleanup = await stopStaleBackendOnPort(41200, {
      canConnectToPort: async () => false,
      logger: { log() {}, warn() {} },
      identityVerified: true,
      expectedPid: decision.expectedPid,
      expectedExePath,
      platform: "win32",
      listListeners: async () => [{ pid: 8888, name: "rust_api.exe", path: expectedExePath }],
      killPid: async () => {
        killCalls += 1;
        return true;
      },
    });
    return { action: cleanup.cleaned ? "cleaned" : "backoff", reason: cleanup.reason, killCalls };
  }

  // Counterexample 1: lock file missing -> 0 kill calls
  const missingLockResult = await runProductionAutoCleanupFlow({
    lockInfo: null,
    healthPayload: {
      data: {
        status: "up",
        edition: "lite",
        data_root_id: expectedDataRootId,
        instance_id: expectedInstanceId,
        running_jobs: 0,
        queue_depth: 0,
      },
    },
  });
  assert.equal(missingLockResult.action, "backoff");
  assert.equal(missingLockResult.killCalls, 0);

  // Even if evaluatePackagedStaleCleanup is called directly with complete health but missing lock -> backoff
  const directMissingLock = evaluatePackagedStaleCleanup({
    health: {
      kind: "same_instance",
      edition: "lite",
      dataRootId: expectedDataRootId,
      instanceId: expectedInstanceId,
      runtimeId,
      db: "ok",
      countsValid: true,
      runningJobs: 0,
      queueDepth: 0,
    },
    lockInfo: null,
    expected: { expectedEdition: "lite", expectedDataRootId, expectedInstanceId },
  });
  assert.equal(directMissingLock.action, "backoff");

  // Counterexample 2a: lock exists, but /health lacks runtime_id, counts_valid, and db -> 0 kill calls
  const incompleteAllThree = await runProductionAutoCleanupFlow({
    lockInfo: validLock,
    healthPayload: {
      data: {
        status: "up",
        edition: "lite",
        data_root_id: expectedDataRootId,
        instance_id: expectedInstanceId,
        running_jobs: 0,
        queue_depth: 0,
      },
    },
  });
  assert.equal(incompleteAllThree.action, "backoff");
  assert.equal(incompleteAllThree.reason, "missing_runtime_id");
  assert.equal(incompleteAllThree.killCalls, 0);

  // Counterexample 2b: lock exists, runtime_id matches, but counts_valid missing -> 0 kill calls
  const missingCountsValid = await runProductionAutoCleanupFlow({
    lockInfo: validLock,
    healthPayload: {
      data: {
        status: "up",
        db: "ok",
        edition: "lite",
        data_root_id: expectedDataRootId,
        instance_id: expectedInstanceId,
        runtime_id: runtimeId,
        running_jobs: 0,
        queue_depth: 0,
      },
    },
  });
  assert.equal(missingCountsValid.action, "backoff");
  assert.equal(missingCountsValid.killCalls, 0);

  // Counterexample 2c: lock exists, runtime_id & counts_valid match, but db missing -> 0 kill calls
  const missingDb = await runProductionAutoCleanupFlow({
    lockInfo: validLock,
    healthPayload: {
      data: {
        status: "up",
        counts_valid: true,
        edition: "lite",
        data_root_id: expectedDataRootId,
        instance_id: expectedInstanceId,
        runtime_id: runtimeId,
        running_jobs: 0,
        queue_depth: 0,
      },
    },
  });
  assert.equal(missingDb.action, "backoff");
  assert.equal(missingDb.killCalls, 0);

  // Counterexample 2d: lock edition or dataRootId or instanceId missing/mismatched -> 0 kill calls
  for (const badLock of [
    { ...validLock, pid: null },
    { ...validLock, edition: "classic" },
    { ...validLock, dataRootId: "b".repeat(64) },
    { ...validLock, instanceId: `lite:${"b".repeat(16)}` },
  ]) {
    const res = await runProductionAutoCleanupFlow({
      lockInfo: badLock,
      healthPayload: {
        data: {
          status: "up",
          db: "ok",
          counts_valid: true,
          edition: "lite",
          data_root_id: expectedDataRootId,
          instance_id: expectedInstanceId,
          runtime_id: runtimeId,
          running_jobs: 0,
          queue_depth: 0,
        },
      },
    });
    assert.equal(res.action, "backoff");
    assert.equal(res.killCalls, 0);
  }

  // Positive control: complete trusted lock + complete healthy zero-job response -> cleans up once
  const validCleanup = await runProductionAutoCleanupFlow({
    lockInfo: validLock,
    healthPayload: {
      data: {
        status: "up",
        db: "ok",
        counts_valid: true,
        edition: "lite",
        data_root_id: expectedDataRootId,
        instance_id: expectedInstanceId,
        runtime_id: runtimeId,
        running_jobs: 0,
        queue_depth: 0,
      },
    },
  });
  assert.equal(validCleanup.action, "cleaned");
  assert.equal(validCleanup.killCalls, 1);

  // Verify desktop/main.js wires expectedRuntimeId and evaluatePackagedStaleCleanup in production startup
  const mainSource = readFileSync(join(repoRoot, "desktop", "main.js"), "utf8");
  assert.match(mainSource, /expectedRuntimeId:\s*lockInfo\?\.runtimeId/);
  assert.match(mainSource, /evaluatePackagedStaleCleanup\(/);
});

test("P0-B3: checkBackendIdle and createBackendRestarter share fail-closed health/db/counts_valid checks", async () => {
  assert.equal(
    (await checkBackendIdle(async () => ({
      data: { status: "up", db: "ok", counts_valid: true, running_jobs: 0, queue_depth: 0 },
    }))).idle,
    true,
  );
  // Codex P0-04反例：degraded + db=error + 0/0 绝不可判为空闲
  assert.equal(
    (await checkBackendIdle(async () => ({
      data: { status: "degraded", db: "error", counts_valid: false, running_jobs: 0, queue_depth: 0 },
    }))).idle,
    false,
  );
  assert.equal(
    (await checkBackendIdle(async () => ({
      data: { status: "up", db: "error", running_jobs: 0, queue_depth: 0 },
    }))).idle,
    false,
  );
  assert.equal(
    (await checkBackendIdle(async () => ({
      data: { status: "up", db: "ok", counts_valid: false, running_jobs: 0, queue_depth: 0 },
    }))).idle,
    false,
  );
  assert.equal(
    (await checkBackendIdle(async () => ({
      data: { running_jobs: 0, queue_depth: 0 },
    }))).idle,
    false,
  );
  assert.equal(
    (await checkBackendIdle(async () => ({
      data: { status: "up", db: "ok", counts_valid: true, running_jobs: 1, queue_depth: 0 },
    }))).reason,
    "busy",
  );
  assert.equal(
    (await checkBackendIdle(async () => ({
      data: { status: "up", db: "ok", counts_valid: true, running_jobs: 0, queue_depth: 2 },
    }))).reason,
    "busy",
  );
  assert.equal((await checkBackendIdle(async () => ({ data: {} }))).idle, false);
  assert.equal((await checkBackendIdle(async () => { throw new Error("timeout"); })).reason, "health_unavailable");

  let stoppedCount = 0;
  const blockedRestart = createBackendRestarter({
    isExternal: () => false,
    getChildren: () => [{ pid: 1 }],
    setStopping: () => {},
    checkCanRestart: async () => {
      const check = await checkBackendIdle(async () => ({
        data: { status: "up", db: "ok", counts_valid: true, running_jobs: 1, queue_depth: 0 },
      }));
      if (!check.idle) throw new Error("busy");
    },
    stop: async () => { stoppedCount += 1; },
    start: async () => ({ apiPort: 41200, apiBase: "http://127.0.0.1:41200" }),
  });
  await assert.rejects(blockedRestart(), /busy/);
  assert.equal(stoppedCount, 0);

  const okRestart = createBackendRestarter({
    isExternal: () => false,
    getChildren: () => [],
    setStopping: () => {},
    checkCanRestart: async () => {
      const check = await checkBackendIdle(async () => ({
        data: { status: "up", db: "ok", counts_valid: true, running_jobs: 0, queue_depth: 0 },
      }));
      if (!check.idle) throw new Error("busy");
    },
    stop: async () => {},
    start: async () => ({ apiPort: 41200, apiBase: "http://127.0.0.1:41200" }),
  });
  assert.deepEqual(await okRestart(), { ok: true, apiPort: 41200, apiBase: "http://127.0.0.1:41200" });
});

test("P1-B0: removeRuntimePorts enforces dual pid + runtime_id match and refuses to delete files missing runtime_id", () => {
  const dir = mkdtempSync(join(tmpdir(), "retainpdf-ports-owner-"));
  const filePath = join(dir, "runtime-ports.json");
  try {
    const written = writeRuntimePorts(filePath, {
      apiPort: 41200,
      simplePort: 42000,
      pid: 11111,
      instanceId: "lite:aaaa1111bbbb2222",
    });
    assert.match(written.runtime_id, /^[0-9a-f]{32}$/);

    // Second instance with a different PID tries to remove -> MUST keep file intact
    const secondInstanceAttempt = removeRuntimePorts(filePath, {
      expectedPid: 22222,
      expectedRuntimeId: written.runtime_id,
      expectedInstanceId: "lite:aaaa1111bbbb2222",
    });
    assert.equal(secondInstanceAttempt.removed, false);
    assert.equal(secondInstanceAttempt.reason, "pid_mismatch");
    assert.equal(existsSync(filePath), true);
    assert.equal(readRuntimePorts(filePath).pid, 11111);

    // Same PID but mismatched runtime_id -> MUST keep file intact
    const wrongRuntimeAttempt = removeRuntimePorts(filePath, {
      expectedPid: 11111,
      expectedRuntimeId: "ffffffffffffffffffffffffffffffff",
      expectedInstanceId: "lite:aaaa1111bbbb2222",
    });
    assert.equal(wrongRuntimeAttempt.removed, false);
    assert.equal(wrongRuntimeAttempt.reason, "runtime_id_mismatch");
    assert.equal(existsSync(filePath), true);

    // Legacy file missing runtime_id -> MUST NOT blindly delete when expectedRuntimeId is provided
    writeFileSync(
      filePath,
      JSON.stringify({
        version: 1,
        pid: 11111,
        api_port: 41200,
        instance_id: "lite:aaaa1111bbbb2222",
      }),
      "utf8",
    );
    const missingRuntimeAttempt = removeRuntimePorts(filePath, {
      expectedPid: 11111,
      expectedRuntimeId: written.runtime_id,
      expectedInstanceId: "lite:aaaa1111bbbb2222",
    });
    assert.equal(missingRuntimeAttempt.removed, false);
    assert.equal(missingRuntimeAttempt.reason, "runtime_id_missing");
    assert.equal(existsSync(filePath), true);

    // Rewrite with matching runtime_id -> owner instance removes cleanly
    writeRuntimePorts(filePath, {
      apiPort: 41200,
      simplePort: 42000,
      pid: 11111,
      runtimeId: written.runtime_id,
      instanceId: "lite:aaaa1111bbbb2222",
    });
    const ownerAttempt = removeRuntimePorts(filePath, {
      expectedPid: 11111,
      expectedRuntimeId: written.runtime_id,
      expectedInstanceId: "lite:aaaa1111bbbb2222",
    });
    assert.equal(ownerAttempt.removed, true);
    assert.equal(existsSync(filePath), false);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("P1-B9: desktop-config writes atomically, preserves undecryptable safe:v1: ciphertext, and detects RETAIN_DEFAULT_* & 6 runtime settings", async () => {
  const root = mkdtempSync(join(tmpdir(), "retainpdf-p1b9-"));
  const trackedEnv = [
    "RETAIN_PADDLE_API_TOKEN",
    "RETAIN_MINERU_API_TOKEN",
    "RETAIN_TRANSLATION_API_KEY",
    "RETAIN_DEFAULT_OCR_PROVIDER",
    "RETAIN_DEFAULT_TRANSLATION_MODEL",
    "RETAIN_DEFAULT_TRANSLATION_BASE_URL",
    "RETAIN_DEFAULT_RENDER_ENGINE",
  ];
  const savedEnv = Object.fromEntries(trackedEnv.map((k) => [k, process.env[k]]));
  try {
    // 1. Undecryptable safe:v1: ciphertext survives unrelated saves (e.g., closeToTrayHintShown / desktopRuntimeConfig)
    const configPath = join(root, "desktop-config.json");
    writeFileSync(
      configPath,
      JSON.stringify({
        firstRunCompleted: true,
        paddleToken: "safe:v1:cGFkZGxlLWNpcGhlcg==",
        modelApiKey: "safe:v1:a2V5LWNpcGhlcg==",
      }),
      "utf8",
    );
    const brokenStore = createDesktopConfigStore(
      { getPath: () => root },
      { safeStorage: createFakeSafeStorage({ failDecrypt: true }) },
    );
    const loaded = brokenStore.loadDesktopConfig();
    assert.equal(loaded.paddleToken, "");
    assert.equal(loaded.modelApiKey, "");

    // Unrelated save (and even spreading loaded empty fields) must NOT erase disk ciphertext
    brokenStore.saveDesktopConfig({ closeToTrayHintShown: true });
    let raw = JSON.parse(readFileSync(configPath, "utf8"));
    assert.equal(raw.closeToTrayHintShown, true);
    assert.equal(raw.paddleToken, "safe:v1:cGFkZGxlLWNpcGhlcg==");
    assert.equal(raw.modelApiKey, "safe:v1:a2V5LWNpcGhlcg==");

    brokenStore.saveDesktopConfig({ ...loaded, desktopRuntimeConfig: { maxRunningJobs: 6 } });
    raw = JSON.parse(readFileSync(configPath, "utf8"));
    assert.equal(raw.desktopRuntimeConfig.maxRunningJobs, 6);
    assert.equal(raw.paddleToken, "safe:v1:cGFkZGxlLWNpcGhlcg==");
    assert.equal(raw.modelApiKey, "safe:v1:a2V5LWNpcGhlcg==");

    // Atomic write leaves no leftover .tmp files
    const siblings = readdirSync(root);
    assert.deepEqual(siblings, ["desktop-config.json"]);

    // 2. Restart detection covers RETAIN_DEFAULT_* and all 6 desktopRuntimeConfig fields
    const healthyStore = createDesktopConfigStore(
      { getPath: () => root },
      { safeStorage: createFakeSafeStorage() },
    );
    const baseCfg = healthyStore.saveDesktopConfig({
      paddleToken: "new-paddle",
      modelApiKey: "new-key",
      ocrProvider: "paddle",
      model: "deepseek-flash",
      baseUrl: "https://api.deepseek.com/v1",
      renderConfig: { engine: "typst" },
      desktopRuntimeConfig: {
        trustEnvProxy: true,
        deepseekStream: true,
        allowPrivateProviderUrls: false,
        maxRunningJobs: 4,
        derivedCacheRetentionDays: 14,
        translationCacheTtlDays: 90,
      },
    });
    const baseSnap = snapshotCredentialEnv(process.env, baseCfg);

    // Changing RETAIN_DEFAULT_TRANSLATION_MODEL triggers restart detection
    const afterModel = healthyStore.saveDesktopConfig({ model: "deepseek-chat" });
    const modelSnap = snapshotCredentialEnv(process.env, afterModel);
    assert.notDeepEqual(baseSnap, modelSnap);

    // Changing any of the 6 desktopRuntimeConfig fields triggers restart detection
    const runtimeChanges = [
      { trustEnvProxy: false },
      { deepseekStream: false },
      { allowPrivateProviderUrls: true },
      { maxRunningJobs: 8 },
      { derivedCacheRetentionDays: 30 },
      { translationCacheTtlDays: 365 },
    ];
    for (const patch of runtimeChanges) {
      const prev = healthyStore.loadDesktopConfig();
      const before = snapshotCredentialEnv(process.env, prev);
      const next = healthyStore.saveDesktopConfig({ desktopRuntimeConfig: patch });
      const after = snapshotCredentialEnv(process.env, next);
      assert.notDeepEqual(before, after, `change ${JSON.stringify(patch)} must be detected`);
      let restarted = 0;
      const syncResult = await syncCredentialBackend({
        before,
        after,
        external: false,
        running: true,
        health: async () => ({ data: { status: "up", db: "ok", counts_valid: true, running_jobs: 0, queue_depth: 0 } }),
        restart: async () => { restarted += 1; },
      });
      assert.equal(syncResult.backendRestarted, true);
      assert.equal(restarted, 1);
    }
  } finally {
    for (const k of trackedEnv) {
      if (savedEnv[k] === undefined) delete process.env[k];
      else process.env[k] = savedEnv[k];
    }
    rmSync(root, { recursive: true, force: true });
  }
});

test("P1-REL1: release-desktop.yml validates tag track against desktop/package.json identity and make_latest", () => {
  const workflowPath = join(repoRoot, ".github", "workflows", "release-desktop.yml");
  const pkgPath = join(repoRoot, "desktop", "package.json");
  const workflow = readFileSync(workflowPath, "utf8");
  const pkg = JSON.parse(readFileSync(pkgPath, "utf8"));

  // Current repo is Lite
  assert.equal(pkg.build.appId, "com.dongyurocket.retainpdf.lite");
  assert.equal(pkg.build.productName, "RetainPDF Lite");
  assert.equal(pkg.build.nsis.artifactName, "RetainPDF-Lite-Windows-${version}-Setup.${ext}");
  assert.equal(pkg.build.win.artifactName, "RetainPDF-Lite-Windows-${version}.${ext}");

  // Workflow must enforce both Lite and Classic identity checks + make_latest + post-build artifact presence
  assert.match(workflow, /com\.dongyurocket\.retainpdf\.lite/);
  assert.match(workflow, /Refusing to publish Classic tag/);
  assert.match(workflow, /Lite release track must never set make_latest=true/);
  assert.match(workflow, /Verify built installer artifact identity/);
});
