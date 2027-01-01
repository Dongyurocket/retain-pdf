/**
 * Zero-config desktop discovery, CLI/env settings, ADR-0008 credential guards, and redaction.
 * Mirrors mcp/retainpdf_mcp/config.py with zero external dependencies.
 */

import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawn } from "node:child_process";

export const DEFAULT_API_BASE = "http://127.0.0.1:41000";
export const DEFAULT_DESKTOP_API_KEY = "retain-pdf-desktop";
export const SAFE_STORAGE_PREFIX = "safe:v1:";

export const ALLOWLISTED_OCR_CREDENTIAL_REFS = Object.freeze({
  paddle: "env:RETAIN_PADDLE_API_TOKEN",
  mineru: "env:RETAIN_MINERU_API_TOKEN",
});
export const ALLOWLISTED_TRANSLATION_CREDENTIAL_REF = "env:RETAIN_TRANSLATION_API_KEY";

export const VALID_PERMISSION_PROFILES = Object.freeze(["full", "standard", "readonly"]);

// Prefer RetainPDF Lite userData first, falling back to Classic RetainPDF for backward compatibility.
const USERDATA_DIR_NAMES = ["retain-pdf-lite-desktop", "RetainPDF Lite", "retain-pdf-desktop", "RetainPDF"];

const SECRET_KEY_SUBSTRINGS = [
  "api_key",
  "apikey",
  "token",
  "secret",
  "password",
  "authorization",
  "x-api-key",
  "credential",
];

const SAFE_KEY_NAMES = new Set([
  "credential_ref",
  "ocr_env_refs",
  "translation_env_ref",
  "supports_desktop_credential_ref",
  "has_paddle_token",
  "has_mineru_token",
  "has_translation_api_key",
  "max_tokens",
  "max_completion_tokens",
  "prompt_tokens",
  "completion_tokens",
  "total_tokens",
  "tokens",
  "token_count",
]);

const SECRET_VALUE_PATTERNS = [
  /safe:v1:[A-Za-z0-9+/=_-]+/g,
  /\bsk-[A-Za-z0-9_-]{12,}\b/g,
  /\bBearer\s+[A-Za-z0-9._~+/=-]{8,}/gi,
];

export function logStderr(level, message) {
  try {
    process.stderr.write(`${level} retainpdf-mcp: ${message}\n`);
  } catch {
    // Ignore stderr write errors when parent closed stderr.
  }
}

export function parseBool(value, defaultValue = false) {
  if (typeof value === "boolean") {
    return value;
  }
  if (value === null || value === undefined) {
    return defaultValue;
  }
  const text = String(value).trim().toLowerCase();
  if (text === "1" || text === "true" || text === "yes" || text === "on") {
    return true;
  }
  if (text === "0" || text === "false" || text === "no" || text === "off" || text === "") {
    return false;
  }
  return defaultValue;
}

export function expandUserPath(rawPath) {
  const text = String(rawPath || "").trim();
  if (!text) {
    return "";
  }
  if (text === "~") {
    return path.resolve(os.homedir());
  }
  if (text.startsWith("~/") || text.startsWith("~\\")) {
    return path.resolve(path.join(os.homedir(), text.slice(2)));
  }
  return path.resolve(text);
}

export function containsSafeStorageCiphertext(value) {
  if (typeof value === "string") {
    return value.trim().startsWith(SAFE_STORAGE_PREFIX) ? "<value>" : null;
  }
  if (Array.isArray(value)) {
    for (let idx = 0; idx < value.length; idx += 1) {
      const hit = containsSafeStorageCiphertext(value[idx]);
      if (hit !== null) {
        return hit === "<value>" ? `[${idx}]` : `[${idx}].${hit}`;
      }
    }
    return null;
  }
  if (value && typeof value === "object") {
    for (const [k, v] of Object.entries(value)) {
      const hit = containsSafeStorageCiphertext(v);
      if (hit !== null) {
        return hit === "<value>" ? `${k}` : `${k}.${hit}`;
      }
    }
    return null;
  }
  return null;
}

export function rejectSafeStorageValue(value, fieldName = "payload") {
  const hit = containsSafeStorageCiphertext(value);
  if (hit !== null) {
    const where = hit === "<value>" ? fieldName : `${fieldName}.${hit}`;
    const err = new Error(
      `encrypted_credential_rejected: ${where} contains a desktop safe:v1: encrypted value. ` +
        "Never pass ciphertext from desktop-config.json; omit the token to use desktop credential_ref " +
        "or pass a plaintext token explicitly.",
    );
    err.code = "encrypted_credential_rejected";
    throw err;
  }
}

export function redactText(text, extraSecrets = []) {
  let result = String(text ?? "");
  for (const secret of extraSecrets || []) {
    const s = String(secret || "").trim();
    if (s.length >= 6) {
      result = result.split(s).join("[REDACTED]");
    }
  }
  for (const pattern of SECRET_VALUE_PATTERNS) {
    result = result.replace(pattern, "[REDACTED]");
  }
  return result;
}

export function redactSecrets(data, extraSecrets = []) {
  if (typeof data === "string") {
    return redactText(data, extraSecrets);
  }
  if (Array.isArray(data)) {
    return data.map((item) => redactSecrets(item, extraSecrets));
  }
  if (data && typeof data === "object") {
    const cleaned = {};
    for (const [key, val] of Object.entries(data)) {
      const keyLower = String(key).toLowerCase();
      const isSensitive =
        !SAFE_KEY_NAMES.has(keyLower) &&
        SECRET_KEY_SUBSTRINGS.some((tok) => keyLower.includes(tok));
      if (isSensitive) {
        if (typeof val === "string" && val.trim()) {
          cleaned[key] = "[REDACTED]";
        } else if (val && typeof val === "object") {
          cleaned[key] = redactSecrets(val, extraSecrets);
        } else {
          cleaned[key] = val;
        }
      } else {
        cleaned[key] = redactSecrets(val, extraSecrets);
      }
    }
    return cleaned;
  }
  return data;
}

export function runtimePortsFiles(env = process.env, platform = process.platform) {
  const paths = [];
  const override = String(env.RETAINPDF_RUNTIME_PORTS_FILE || "").trim();
  if (override) {
    paths.push(expandUserPath(override));
  }
  if (platform === "win32") {
    const appdata = String(env.APPDATA || "").trim();
    if (appdata) {
      for (const name of USERDATA_DIR_NAMES) {
        paths.push(path.join(appdata, name, "runtime-ports.json"));
      }
    }
  } else if (platform === "darwin") {
    for (const name of USERDATA_DIR_NAMES) {
      paths.push(path.join(os.homedir(), "Library", "Application Support", name, "runtime-ports.json"));
    }
  } else {
    const configHome = String(env.XDG_CONFIG_HOME || "").trim();
    const base = configHome || path.join(os.homedir(), ".config");
    for (const name of USERDATA_DIR_NAMES) {
      paths.push(path.join(base, name, "runtime-ports.json"));
    }
  }
  return paths;
}

export function readRuntimePortsEntries(env = process.env, platform = process.platform) {
  const entries = [];
  for (const filePath of runtimePortsFiles(env, platform)) {
    try {
      const raw = fs.readFileSync(filePath, "utf8");
      const data = JSON.parse(raw);
      if (data && typeof data === "object" && !Array.isArray(data)) {
        entries.push({ ...data, _source_file: filePath });
      }
    } catch {
      continue;
    }
  }
  return entries;
}

export function isLoopbackApiBase(rawBase) {
  try {
    const parsed = new URL(String(rawBase || "").trim());
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
      return false;
    }
    const host = parsed.hostname.replace(/^\[|\]$/g, "").toLowerCase();
    return host === "127.0.0.1" || host === "localhost" || host === "::1";
  } catch {
    return false;
  }
}

export function isPidAlive(pid) {
  const num = Number(pid);
  if (!Number.isInteger(num) || num <= 0) {
    return false;
  }
  try {
    process.kill(num, 0);
    return true;
  } catch (err) {
    return err?.code === "EPERM";
  }
}

function entryCandidateBase(data) {
  const base = String(data?.api_base || "").trim().replace(/\/+$/, "");
  if (base) {
    return base;
  }
  if (Number.isInteger(data?.api_port) && data.api_port > 0 && data.api_port < 65536) {
    return `http://127.0.0.1:${data.api_port}`;
  }
  return "";
}

function candidateDiscoveryTargets(env = process.env, platform = process.platform) {
  const targets = [];
  const seen = new Set();
  for (const data of readRuntimePortsEntries(env, platform)) {
    const base = entryCandidateBase(data);
    if (!base || seen.has(base)) {
      continue;
    }
    if (!isLoopbackApiBase(base)) {
      logStderr("WARNING", `Skipping non-loopback runtime-ports candidate: ${base}`);
      continue;
    }
    const entryPid = data.backend_pid ?? data.api_pid ?? data.pid;
    if (Number.isInteger(entryPid) && entryPid > 0 && !isPidAlive(entryPid)) {
      logStderr("WARNING", `Skipping stale runtime-ports candidate ${base} (dead pid=${entryPid})`);
      continue;
    }
    seen.add(base);
    targets.push({
      base,
      expectedEdition: typeof data.edition === "string" ? data.edition.trim().toLowerCase() : "",
    });
  }
  if (!seen.has(DEFAULT_API_BASE)) {
    targets.push({ base: DEFAULT_API_BASE, expectedEdition: "" });
  }
  return targets;
}

export function candidateApiBases(env = process.env, platform = process.platform) {
  return candidateDiscoveryTargets(env, platform).map((item) => item.base);
}

export async function isValidHealthResponse(resp, { expectedEdition = "" } = {}) {
  if (!resp || resp.status !== 200) {
    return false;
  }
  let body;
  try {
    body = await resp.json();
  } catch {
    return false;
  }
  if (!body || typeof body !== "object" || Array.isArray(body)) {
    return false;
  }
  const data =
    body.data && typeof body.data === "object" && !Array.isArray(body.data) ? body.data : body;
  const status = typeof data.status === "string" ? data.status.trim().toLowerCase() : "";
  if (status !== "up" && status !== "degraded") {
    return false;
  }
  let hasValidEdition = false;
  if (data.edition !== undefined && data.edition !== null && String(data.edition).trim() !== "") {
    const edition = String(data.edition).trim().toLowerCase();
    if (!["lite", "classic"].includes(edition)) {
      return false;
    }
    if (expectedEdition && edition !== expectedEdition) {
      return false;
    }
    hasValidEdition = true;
  }
  const hasValidDb =
    typeof data.db === "string" && ["ok", "error"].includes(data.db.trim().toLowerCase());
  const hasValidQueueDepth = Number.isInteger(data.queue_depth) && data.queue_depth >= 0;
  const hasValidRunningJobs = Number.isInteger(data.running_jobs) && data.running_jobs >= 0;
  const hasFullRuntimeStats = hasValidDb && hasValidQueueDepth && hasValidRunningJobs;
  if (!hasValidEdition && !hasFullRuntimeStats) {
    return false;
  }
  return true;
}

export async function discoverApiBase(
  _apiKey,
  { fetchFn = globalThis.fetch, env = process.env, platform = process.platform } = {},
) {
  for (const target of candidateDiscoveryTargets(env, platform)) {
    try {
      // Probe auth-exempt /health WITHOUT X-API-Key first so credentials are
      // never sent to an unverified local listener.
      const resp = await fetchFn(`${target.base}/health`, {
        method: "GET",
        signal: AbortSignal.timeout(2000),
      });
      if (await isValidHealthResponse(resp, { expectedEdition: target.expectedEdition })) {
        return target.base;
      }
    } catch {
      continue;
    }
  }
  return null;
}

function candidateDesktopExecutables(env = process.env, platform = process.platform) {
  const candidates = [];
  const explicit = String(env.RETAINPDF_DESKTOP_EXE || "").trim();
  if (explicit) {
    candidates.push(expandUserPath(explicit));
  }
  if (platform === "win32") {
    for (const root of [env.LOCALAPPDATA, env.ProgramFiles, env["ProgramFiles(x86)"]]) {
      const clean = String(root || "").trim();
      if (!clean) {
        continue;
      }
      candidates.push(
        path.join(clean, "Programs", "RetainPDF Lite", "RetainPDF Lite.exe"),
        path.join(clean, "Programs", "retain-pdf-lite-desktop", "RetainPDF Lite.exe"),
        path.join(clean, "RetainPDF Lite", "RetainPDF Lite.exe"),
        path.join(clean, "Programs", "RetainPDF", "RetainPDF.exe"),
        path.join(clean, "Programs", "retain-pdf-desktop", "RetainPDF.exe"),
        path.join(clean, "RetainPDF", "RetainPDF.exe"),
      );
    }
  }
  return candidates;
}

export async function tryLaunchDesktopApp(
  _apiKey,
  { waitSeconds = 45, fetchFn = globalThis.fetch, env = process.env, platform = process.platform } = {},
) {
  if (platform !== "win32") {
    return null;
  }
  let exePath = null;
  for (const candidate of candidateDesktopExecutables(env, platform)) {
    try {
      if (fs.statSync(candidate).isFile()) {
        exePath = candidate;
        break;
      }
    } catch {
      continue;
    }
  }
  if (!exePath) {
    return null;
  }
  try {
    const child = spawn(exePath, [], {
      detached: true,
      stdio: "ignore",
      windowsHide: false,
    });
    child.unref();
  } catch (err) {
    logStderr("WARNING", `Failed to auto-launch RetainPDF desktop executable ${exePath}: ${err?.message || err}`);
    return null;
  }

  const deadline = Date.now() + Math.max(1, Number(waitSeconds)) * 1000;
  while (Date.now() < deadline) {
    for (const target of candidateDiscoveryTargets(env, platform)) {
      try {
        const resp = await fetchFn(`${target.base}/health`, {
          method: "GET",
          signal: AbortSignal.timeout(1500),
        });
        if (await isValidHealthResponse(resp, { expectedEdition: target.expectedEdition })) {
          return target.base;
        }
      } catch {
        continue;
      }
    }
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
  return null;
}

export function parseCliArgs(argv = process.argv.slice(2)) {
  const result = {
    config: null,
    permissionProfile: null,
    allowRawApi: null,
    autoLaunchDesktop: null,
  };
  const args = Array.isArray(argv) ? argv : [];
  for (let i = 0; i < args.length; i += 1) {
    const arg = String(args[i] ?? "");
    if (arg === "--config" && i + 1 < args.length) {
      result.config = String(args[i + 1]);
      i += 1;
    } else if (arg.startsWith("--config=")) {
      result.config = arg.slice("--config=".length);
    } else if (arg === "--permission-profile" && i + 1 < args.length) {
      result.permissionProfile = String(args[i + 1]);
      i += 1;
    } else if (arg.startsWith("--permission-profile=")) {
      result.permissionProfile = arg.slice("--permission-profile=".length);
    } else if (arg === "--allow-raw-api") {
      result.allowRawApi = true;
    } else if (arg === "--auto-launch-desktop") {
      result.autoLaunchDesktop = true;
    }
  }
  return result;
}

export function createSettings(overrides = {}) {
  const apiBaseAuto = Boolean(overrides.apiBaseAuto ?? overrides.api_base_auto ?? true);
  const rawApiBase = overrides.apiBase ?? overrides.api_base;
  const apiBase =
    rawApiBase !== undefined && rawApiBase !== null
      ? String(rawApiBase).replace(/\/+$/, "")
      : apiBaseAuto
        ? ""
        : DEFAULT_API_BASE;
  const apiKey = String(overrides.apiKey ?? overrides.api_key ?? DEFAULT_DESKTOP_API_KEY);
  const paddleToken = String(overrides.paddleToken ?? overrides.paddle_token ?? "");
  const mineruToken = String(overrides.mineruToken ?? overrides.mineru_token ?? "");
  const deepseekApiKey = String(overrides.deepseekApiKey ?? overrides.deepseek_api_key ?? "");
  const deepseekModel = String(overrides.deepseekModel ?? overrides.deepseek_model ?? "");
  const deepseekBaseUrl = String(overrides.deepseekBaseUrl ?? overrides.deepseek_base_url ?? "").replace(/\/+$/, "");
  const downloadDir = String(overrides.downloadDir ?? overrides.download_dir ?? "./output/mcp-downloads");
  const timeoutSeconds = Number(overrides.timeoutSeconds ?? overrides.timeout_seconds ?? 120);
  const pollIntervalSeconds = Number(overrides.pollIntervalSeconds ?? overrides.poll_interval_seconds ?? 5);
  const permissionProfile = String(overrides.permissionProfile ?? overrides.permission_profile ?? "full")
    .trim()
    .toLowerCase();
  const allowRawApi = Boolean(overrides.allowRawApi ?? overrides.allow_raw_api ?? false);
  const autoLaunchDesktop = Boolean(overrides.autoLaunchDesktop ?? overrides.auto_launch_desktop ?? false);
  const configPath = overrides.configPath ?? overrides.config_path ?? null;

  const settings = {
    apiBase,
    apiKey,
    paddleToken,
    mineruToken,
    deepseekApiKey,
    deepseekModel,
    deepseekBaseUrl,
    downloadDir,
    timeoutSeconds: Number.isFinite(timeoutSeconds) && timeoutSeconds > 0 ? timeoutSeconds : 120,
    pollIntervalSeconds: Number.isFinite(pollIntervalSeconds) && pollIntervalSeconds > 0 ? pollIntervalSeconds : 5,
    apiBaseAuto,
    permissionProfile,
    allowRawApi,
    autoLaunchDesktop,
    configPath,
    secretValues() {
      return [this.apiKey, this.paddleToken, this.mineruToken, this.deepseekApiKey].filter(
        (v) => v && v !== DEFAULT_DESKTOP_API_KEY,
      );
    },
  };
  return Object.freeze(settings);
}

export async function loadSettings(
  argv = process.argv.slice(2),
  { discoverNow = true, env = process.env, fetchFn = globalThis.fetch } = {},
) {
  const args = parseCliArgs(argv);
  const configValue = args.config || String(env.RETAINPDF_MCP_CONFIG || "").trim();
  let raw = {};
  let resolvedConfigPath = null;

  if (configValue) {
    resolvedConfigPath = expandUserPath(configValue);
    let rawText;
    try {
      rawText = fs.readFileSync(resolvedConfigPath, "utf8");
    } catch (err) {
      throw new Error(`cannot read MCP config: ${resolvedConfigPath} (${err?.message || err})`);
    }
    let parsed;
    try {
      parsed = JSON.parse(rawText);
    } catch (err) {
      throw new Error(`invalid MCP config JSON: ${resolvedConfigPath} (${err?.message || err})`);
    }
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      throw new Error(`MCP config must be a JSON object: ${resolvedConfigPath}`);
    }
    raw = parsed;
    rejectSafeStorageValue(raw, "config");
  }

  function value(name, envName, fallback = "") {
    const rawVal = raw[name];
    if (rawVal !== undefined && rawVal !== null && String(rawVal).trim()) {
      return String(rawVal).trim();
    }
    const envVal = String(env[envName] || "").trim();
    if (envVal) {
      return envVal;
    }
    return fallback;
  }

  const profileRaw = String(
    args.permissionProfile || value("permission_profile", "RETAINPDF_MCP_PROFILE", "full"),
  )
    .trim()
    .toLowerCase();
  if (!VALID_PERMISSION_PROFILES.includes(profileRaw)) {
    throw new Error(
      `invalid permission profile '${profileRaw}'; expected one of ${VALID_PERMISSION_PROFILES.join(", ")}`,
    );
  }

  const allowRawApi =
    args.allowRawApi === true
      ? true
      : parseBool(raw.allow_raw_api ?? env.RETAINPDF_MCP_ALLOW_RAW_API ?? "", false);

  const autoLaunchDesktop =
    args.autoLaunchDesktop === true
      ? true
      : parseBool(raw.auto_launch_desktop ?? env.RETAINPDF_MCP_AUTO_LAUNCH_DESKTOP ?? "", false);

  const apiKey = value("api_key", "RETAINPDF_API_KEY", DEFAULT_DESKTOP_API_KEY);
  const configuredBase = value("api_base", "RETAINPDF_API_BASE", "").replace(/\/+$/, "");
  const apiBaseAuto = !configuredBase || configuredBase.toLowerCase() === "auto";

  let apiBase;
  if (apiBaseAuto) {
    // Stay in unverified ("") state when discovery fails so authenticated
    // business requests are NEVER sent to an unverified default port (41000).
    apiBase = discoverNow ? (await discoverApiBase(apiKey, { fetchFn, env })) || "" : "";
  } else {
    apiBase = configuredBase;
  }

  const paddleToken = value("paddle_token", "PADDLE_API_KEY", "");
  const mineruToken = value("mineru_token", "MINERU_API_TOKEN", "");
  const deepseekApiKey = value("deepseek_api_key", "DEEPSEEK_API_KEY", "");

  rejectSafeStorageValue(paddleToken, "paddle_token");
  rejectSafeStorageValue(mineruToken, "mineru_token");
  rejectSafeStorageValue(deepseekApiKey, "deepseek_api_key");

  const downloadDir = value("download_dir", "RETAINPDF_MCP_DOWNLOAD_DIR", "./output/mcp-downloads");
  const timeoutSeconds = Number(raw.timeout_seconds ?? env.RETAINPDF_MCP_TIMEOUT ?? 120);
  const pollIntervalSeconds = Number(raw.poll_interval_seconds ?? 5);

  return createSettings({
    apiBase,
    apiKey,
    paddleToken,
    mineruToken,
    deepseekApiKey,
    deepseekModel: value("deepseek_model", "RETAINPDF_AI_MODEL", ""),
    deepseekBaseUrl: value("deepseek_base_url", "RETAINPDF_AI_BASE_URL", "").replace(/\/+$/, ""),
    downloadDir,
    timeoutSeconds,
    pollIntervalSeconds,
    apiBaseAuto,
    permissionProfile: profileRaw,
    allowRawApi,
    autoLaunchDesktop,
    configPath: resolvedConfigPath,
  });
}
