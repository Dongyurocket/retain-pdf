// runtime-ports.json：桌面端把本次实际绑定的端口写到 userData 下，
// 供 MCP 桥与 PaperQuay 等外部进程发现真实端口（端口已动态化，硬编码 41000 不可靠）。
//
// 文件只作为"发现线索"：消费者必须自行 health-check 验证可用性，
// 因为桌面端异常退出时文件可能残留。

const crypto = require("crypto");
const fs = require("fs");
const path = require("path");

const RUNTIME_PORTS_FILENAME = "runtime-ports.json";
const DEFAULT_EDITION = "lite";

function generateRuntimeId() {
  return crypto.randomBytes(16).toString("hex");
}

function resolveRuntimePortsPath(app) {
  return path.join(app.getPath("userData"), RUNTIME_PORTS_FILENAME);
}

function normalizePort(value) {
  const parsed = Number(value);
  if (Number.isInteger(parsed) && parsed > 0 && parsed < 65536) {
    return parsed;
  }
  return null;
}

function normalizeOptionalString(value) {
  return typeof value === "string" && value.trim() ? value.trim() : "";
}

// 读取上一次运行记录的端口；文件缺失、损坏或字段非法时一律返回 null。
function readRuntimePorts(filePath) {
  let raw;
  try {
    raw = JSON.parse(fs.readFileSync(filePath, "utf8"));
  } catch (_error) {
    return null;
  }
  if (!raw || typeof raw !== "object") {
    return null;
  }
  const apiPort = normalizePort(raw.api_port);
  if (apiPort === null) {
    return null;
  }
  return {
    apiPort,
    simplePort: normalizePort(raw.simple_port),
    apiBase: typeof raw.api_base === "string" ? raw.api_base : "",
    pid: Number.isInteger(raw.pid) ? raw.pid : null,
    updatedAt: typeof raw.updated_at === "string" ? raw.updated_at : "",
    appVersion: typeof raw.app_version === "string" ? raw.app_version : "",
    dataRoot: typeof raw.data_root === "string" ? raw.data_root : "",
    mcpCompatible: typeof raw.mcp_compatible === "boolean" ? raw.mcp_compatible : false,
    edition: normalizeOptionalString(raw.edition),
    instanceId: normalizeOptionalString(raw.instance_id),
    dataRootId: normalizeOptionalString(raw.data_root_id),
    runtimeId: normalizeOptionalString(raw.runtime_id),
  };
}

// 原子写：先写临时文件再 rename，避免消费者读到写了一半的 JSON。
// 只落盘白名单非敏感元信息，绝不写入任何第三方密钥。
function writeRuntimePorts(filePath, payload = {}) {
  const apiPort = normalizePort(payload.apiPort);
  if (apiPort === null) {
    throw new Error(`writeRuntimePorts requires a valid apiPort, got: ${payload.apiPort}`);
  }
  const appVersion = normalizeOptionalString(payload.appVersion ?? payload.app_version);
  const dataRoot = normalizeOptionalString(payload.dataRoot ?? payload.data_root);
  const edition = normalizeOptionalString(payload.edition) || DEFAULT_EDITION;
  const instanceId = normalizeOptionalString(payload.instanceId ?? payload.instance_id);
  const dataRootId = normalizeOptionalString(payload.dataRootId ?? payload.data_root_id);
  const runtimeId = normalizeOptionalString(payload.runtimeId ?? payload.runtime_id) || generateRuntimeId();
  const mcpCompatible = typeof payload.mcpCompatible === "boolean"
    ? payload.mcpCompatible
    : typeof payload.mcp_compatible === "boolean"
      ? payload.mcp_compatible
      : true;
  const ownerPid = Number.isInteger(payload.pid) && payload.pid > 0 ? payload.pid : process.pid;
  const body = {
    version: 1,
    pid: ownerPid,
    runtime_id: runtimeId,
    updated_at: new Date().toISOString(),
    api_port: apiPort,
    simple_port: normalizePort(payload.simplePort),
    api_base:
      typeof payload.apiBase === "string" && payload.apiBase.trim()
        ? payload.apiBase.trim()
        : `http://127.0.0.1:${apiPort}`,
    ...(appVersion ? { app_version: appVersion } : {}),
    ...(dataRoot ? { data_root: dataRoot } : {}),
    ...(instanceId ? { instance_id: instanceId } : {}),
    ...(dataRootId ? { data_root_id: dataRootId } : {}),
    mcp_compatible: mcpCompatible,
    edition,
  };
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  const tmpPath = `${filePath}.${ownerPid}.tmp`;
  fs.writeFileSync(tmpPath, `${JSON.stringify(body, null, 2)}\n`, "utf8");
  fs.renameSync(tmpPath, filePath);
  return body;
}

// 退出时按所有权校验清理：指定 expectedPid / expectedRuntimeId 时，必须同时校验
// pid 与本次启动唯一随机 runtime_id 双重匹配（文件缺 runtime_id 时绝不盲删），
// 避免第二实例或旧进程退出误删其他实例正在使用的 runtime-ports.json。
function removeRuntimePorts(filePath, options = {}) {
  const expectedPid = Number.isInteger(options?.expectedPid) ? options.expectedPid : null;
  const expectedRuntimeId = normalizeOptionalString(options?.expectedRuntimeId);
  const expectedInstanceId = normalizeOptionalString(options?.expectedInstanceId);
  if (expectedPid !== null || expectedRuntimeId || expectedInstanceId) {
    const existing = readRuntimePorts(filePath);
    if (!existing) {
      return { removed: false, reason: "missing_or_unreadable" };
    }
    if (expectedPid !== null && existing.pid !== expectedPid) {
      return { removed: false, reason: "pid_mismatch" };
    }
    if (expectedRuntimeId) {
      if (!existing.runtimeId) {
        return { removed: false, reason: "runtime_id_missing" };
      }
      if (existing.runtimeId !== expectedRuntimeId) {
        return { removed: false, reason: "runtime_id_mismatch" };
      }
    }
    if (expectedInstanceId && (!existing.instanceId || existing.instanceId !== expectedInstanceId)) {
      return { removed: false, reason: "instance_mismatch" };
    }
  }
  try {
    fs.unlinkSync(filePath);
    return { removed: true, reason: "removed" };
  } catch (_error) {
    // 文件不存在或暂时不可删都不影响退出流程。
    return { removed: false, reason: "unlink_skipped" };
  }
}

module.exports = {
  DEFAULT_EDITION,
  RUNTIME_PORTS_FILENAME,
  generateRuntimeId,
  readRuntimePorts,
  removeRuntimePorts,
  resolveRuntimePortsPath,
  writeRuntimePorts,
};
