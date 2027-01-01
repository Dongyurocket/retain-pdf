const crypto = require("crypto");
const fs = require("fs");
const http = require("http");
const path = require("path");

const BACKEND_LOCK_FILENAME = ".retainpdf-backend.lock";

function normalizeDataRootPath(dataRoot, platform = process.platform) {
  let raw = typeof dataRoot === "string" ? dataRoot.trim() : "";
  if (!raw) {
    return "";
  }
  if (raw.startsWith("\\\\?\\UNC\\")) {
    raw = `\\\\${raw.slice("\\\\?\\UNC\\".length)}`;
  } else if (raw.startsWith("\\\\?\\")) {
    raw = raw.slice("\\\\?\\".length);
  }
  let resolved = raw;
  const looksLikeWindowsPath = /^[a-zA-Z]:[\\/]/.test(raw) || raw.startsWith("\\\\");
  try {
    resolved = typeof fs.realpathSync.native === "function"
      ? fs.realpathSync.native(raw)
      : fs.realpathSync(raw);
  } catch (_err) {
    resolved = (process.platform !== "win32" && looksLikeWindowsPath)
      ? raw
      : path.resolve(raw);
  }
  if (resolved.startsWith("\\\\?\\UNC\\")) {
    resolved = `\\\\${resolved.slice("\\\\?\\UNC\\".length)}`;
  } else if (resolved.startsWith("\\\\?\\")) {
    resolved = resolved.slice("\\\\?\\".length);
  }
  let normalized = resolved.replace(/\\/g, "/");
  while (
    normalized.length > 1
    && normalized.endsWith("/")
    && !/^[a-zA-Z]:\/$/.test(normalized)
  ) {
    normalized = normalized.slice(0, -1);
  }
  if (platform === "win32") {
    normalized = normalized.toLowerCase();
  }
  return normalized;
}

function computeDataRootId(dataRoot, platform = process.platform) {
  const normalized = normalizeDataRootPath(dataRoot, platform);
  if (!normalized) {
    return "";
  }
  return crypto.createHash("sha256").update(normalized, "utf8").digest("hex");
}

function computeInstanceId(dataRoot, edition = "lite", platform = process.platform) {
  const dataRootId = computeDataRootId(dataRoot, platform);
  if (!dataRootId) {
    return "";
  }
  const normalizedEdition = typeof edition === "string" && edition.trim()
    ? edition.trim().toLowerCase()
    : "lite";
  return `${normalizedEdition}:${dataRootId.slice(0, 16)}`;
}

function readBackendLockFile(dataRoot) {
  const root = typeof dataRoot === "string" ? dataRoot.trim() : "";
  if (!root) {
    return null;
  }
  const lockPath = path.join(root, BACKEND_LOCK_FILENAME);
  try {
    const raw = JSON.parse(fs.readFileSync(lockPath, "utf8"));
    if (!raw || typeof raw !== "object") {
      return null;
    }
    const pid = Number(raw.pid);
    return {
      pid: Number.isInteger(pid) && pid > 0 ? pid : null,
      edition: typeof raw.edition === "string" ? raw.edition.trim().toLowerCase() : "",
      instanceId: typeof raw.instance_id === "string" ? raw.instance_id.trim() : "",
      dataRootId: typeof raw.data_root_id === "string" ? raw.data_root_id.trim().toLowerCase() : "",
      runtimeId: typeof raw.runtime_id === "string" ? raw.runtime_id.trim().toLowerCase() : "",
      startedAt: typeof raw.started_at === "string" ? raw.started_at : "",
    };
  } catch (_err) {
    return null;
  }
}

function classifyHealthPayload(payload, options = {}) {
  const expectedEdition = typeof options.expectedEdition === "string" && options.expectedEdition.trim()
    ? options.expectedEdition.trim().toLowerCase()
    : "lite";
  const expectedDataRootId = typeof options.expectedDataRootId === "string"
    ? options.expectedDataRootId.trim().toLowerCase()
    : "";
  const expectedInstanceId = typeof options.expectedInstanceId === "string"
    ? options.expectedInstanceId.trim().toLowerCase()
    : "";
  const expectedRuntimeId = typeof options.expectedRuntimeId === "string"
    ? options.expectedRuntimeId.trim().toLowerCase()
    : "";
  const requireRuntimeId = options.requireRuntimeId === true;

  const data = payload && typeof payload === "object" ? payload.data : null;
  const db = typeof data?.db === "string" ? data.db.trim().toLowerCase() : "";
  const countsValid = typeof data?.counts_valid === "boolean" ? data.counts_valid : null;
  const runtimeId = typeof data?.runtime_id === "string" ? data.runtime_id.trim().toLowerCase() : "";

  if (!data || typeof data !== "object" || data.status !== "up") {
    return {
      kind: "other",
      reason: "not_up",
      edition: "",
      dataRootId: "",
      instanceId: "",
      runtimeId,
      db,
      countsValid,
      runningJobs: null,
      queueDepth: null,
    };
  }

  const runningJobs = typeof data.running_jobs === "number" && Number.isFinite(data.running_jobs)
    ? data.running_jobs
    : null;
  const queueDepth = typeof data.queue_depth === "number" && Number.isFinite(data.queue_depth)
    ? data.queue_depth
    : null;
  const edition = typeof data.edition === "string" ? data.edition.trim().toLowerCase() : "";
  const dataRootId = typeof data.data_root_id === "string" ? data.data_root_id.trim().toLowerCase() : "";
  const instanceId = typeof data.instance_id === "string" ? data.instance_id.trim().toLowerCase() : "";

  const base = {
    edition,
    dataRootId,
    instanceId,
    runtimeId,
    db,
    countsValid,
    runningJobs,
    queueDepth,
  };

  if (!edition) {
    return {
      kind: "classic_or_legacy",
      reason: "missing_edition",
      ...base,
    };
  }

  if (edition !== expectedEdition) {
    return {
      kind: "other_edition",
      reason: `edition_mismatch:${edition}`,
      ...base,
    };
  }

  if (expectedDataRootId || expectedInstanceId || expectedRuntimeId || requireRuntimeId) {
    if (expectedDataRootId) {
      if (!dataRootId) {
        return {
          kind: "unknown_identity",
          reason: "missing_data_root_id",
          ...base,
        };
      }
      if (dataRootId !== expectedDataRootId) {
        return {
          kind: "other_instance",
          reason: "data_root_mismatch",
          ...base,
        };
      }
    }
    // 即使 data_root_id 一致，也必须继续核对 instance_id（以及存在或强制要求时的 runtime_id）。
    if (expectedInstanceId) {
      if (!instanceId) {
        return {
          kind: "unknown_identity",
          reason: "missing_instance_id",
          ...base,
        };
      }
      if (instanceId !== expectedInstanceId) {
        return {
          kind: "other_instance",
          reason: "instance_mismatch",
          ...base,
        };
      }
    }
    if (expectedRuntimeId || requireRuntimeId) {
      if (!expectedRuntimeId) {
        return {
          kind: "unknown_identity",
          reason: "missing_expected_runtime_id",
          ...base,
        };
      }
      if (!runtimeId) {
        return {
          kind: "unknown_identity",
          reason: "missing_runtime_id",
          ...base,
        };
      }
      if (runtimeId !== expectedRuntimeId) {
        return {
          kind: "other_instance",
          reason: "runtime_id_mismatch",
          ...base,
        };
      }
    }
  }

  return {
    kind: "same_instance",
    reason: "matched",
    ...base,
  };
}

async function checkBackendIdle(healthFn) {
  try {
    const state = await healthFn();
    const data = state && typeof state === "object" ? state.data : null;
    if (!data || typeof data !== "object") {
      return {
        idle: false,
        runningJobs: null,
        queueDepth: null,
        reason: "health_unavailable",
      };
    }
    const status = typeof data.status === "string" ? data.status.trim().toLowerCase() : "";
    const db = typeof data.db === "string" ? data.db.trim().toLowerCase() : "";
    if (status !== "up" || db !== "ok") {
      return {
        idle: false,
        runningJobs: null,
        queueDepth: null,
        reason: "health_degraded",
      };
    }
    if (data.counts_valid !== true) {
      return {
        idle: false,
        runningJobs: null,
        queueDepth: null,
        reason: "counts_invalid",
      };
    }
    const runningJobs = data.running_jobs;
    const queueDepth = data.queue_depth;
    if (
      typeof runningJobs !== "number"
      || !Number.isFinite(runningJobs)
      || runningJobs < 0
      || typeof queueDepth !== "number"
      || !Number.isFinite(queueDepth)
      || queueDepth < 0
    ) {
      return {
        idle: false,
        runningJobs: null,
        queueDepth: null,
        reason: "health_unavailable",
      };
    }
    if (runningJobs !== 0 || queueDepth !== 0) {
      return {
        idle: false,
        runningJobs,
        queueDepth,
        reason: "busy",
      };
    }
    return {
      idle: true,
      runningJobs: 0,
      queueDepth: 0,
      reason: "idle",
    };
  } catch (error) {
    return {
      idle: false,
      runningJobs: null,
      queueDepth: null,
      reason: "health_unavailable",
      error,
    };
  }
}

function createBackendHttp(options = {}) {
  const desktopApiKey = options.desktopApiKey || "";
  const logger = options.logger || console;
  const request = typeof options.requestJson === "function" ? options.requestJson : requestJson;

  async function inspectBackendHealth(apiPort, identityOptions = {}) {
    const healthUrl = `http://127.0.0.1:${apiPort}/health`;
    try {
      const payload = await request(healthUrl, {}, 2000);
      return classifyHealthPayload(payload, identityOptions);
    } catch (error) {
      return {
        kind: "unreachable",
        reason: error?.message || "health_request_failed",
        edition: "",
        dataRootId: "",
        instanceId: "",
        runningJobs: null,
        queueDepth: null,
        error,
      };
    }
  }

  async function canReuseExistingBackend(apiPort, identityOptions = {}) {
    const jobsUrl = `http://127.0.0.1:${apiPort}/api/v1/jobs?limit=1&offset=0`;
    try {
      const health = await inspectBackendHealth(apiPort, identityOptions);
      if (health.kind !== "same_instance") {
        logger.warn?.(
          `[desktop] existing backend on :${apiPort} identity rejected (${health.kind}: ${health.reason})`,
        );
        return false;
      }
      const jobsPayload = await request(jobsUrl, {
        "x-api-key": desktopApiKey,
      }, 3000);
      return Array.isArray(jobsPayload?.data?.items);
    } catch (error) {
      logger.warn?.(
        `[desktop] existing backend on :${apiPort} is not reusable: ${error?.message || error}`,
      );
      return false;
    }
  }

  return {
    canReuseExistingBackend,
    inspectBackendHealth,
    requestJson: request,
  };
}

function requestJson(url, headers = {}, timeoutMs = 2000) {
  return new Promise((resolve, reject) => {
    const request = http.get(
      url,
      {
        headers,
        timeout: timeoutMs,
      },
      (response) => {
        let body = "";
        response.setEncoding("utf8");
        response.on("data", (chunk) => {
          body += chunk;
        });
        response.on("end", () => {
          if (response.statusCode && response.statusCode >= 400) {
            reject(new Error(`http ${response.statusCode}`));
            return;
          }
          try {
            resolve(JSON.parse(body));
          } catch (error) {
            reject(error);
          }
        });
      },
    );
    request.on("timeout", () => {
      request.destroy(new Error("request timeout"));
    });
    request.on("error", reject);
  });
}

module.exports = {
  BACKEND_LOCK_FILENAME,
  checkBackendIdle,
  classifyHealthPayload,
  computeDataRootId,
  computeInstanceId,
  createBackendHttp,
  normalizeDataRootPath,
  readBackendLockFile,
  requestJson,
};
