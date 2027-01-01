/**
 * Async HTTP client using Node 20+ native fetch/FormData/Blob, dynamic port rediscovery,
 * capabilities cache, ADR-0008 credential_ref auto-fill, and streaming SHA-256 downloads.
 * Mirrors mcp/retainpdf_mcp/client.py 100%.
 */

import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";

import {
  ALLOWLISTED_OCR_CREDENTIAL_REFS,
  ALLOWLISTED_TRANSLATION_CREDENTIAL_REF,
  DEFAULT_API_BASE,
  createSettings,
  discoverApiBase,
  expandUserPath,
  redactText,
  rejectSafeStorageValue,
  tryLaunchDesktopApp,
} from "./config.mjs";

const CAPABILITIES_CACHE_TTL_MS = 60_000;

const OCR_INPUT_TOP_FIELDS = new Set([
  "provider",
  "mineru_token",
  "model_version",
  "paddle_token",
  "credential_ref",
  "paddle_api_url",
  "paddle_model",
  "is_ocr",
  "disable_formula",
  "disable_table",
  "language",
  "page_ranges",
  "data_id",
  "no_cache",
  "cache_tolerance",
  "extra_formats",
  "poll_interval",
  "poll_timeout",
  "options",
]);

const TRANSLATION_INPUT_TOP_FIELDS = new Set([
  "mode",
  "math_mode",
  "skip_title_translation",
  "classify_batch_size",
  "rule_profile_name",
  "custom_rules_text",
  "glossary_id",
  "glossary_entries",
  "context_mode",
  "glossary_mode",
  "memory_mode",
  "api_key",
  "credential_ref",
  "model",
  "base_url",
  "url",
  "temperature",
  "top_p",
  "timeout_seconds",
  "max_retries",
  "reasoning_effort",
  "options",
  "start_page",
  "end_page",
  "batch_size",
  "workers",
]);

const RENDER_INPUT_TOP_FIELDS = new Set([
  "toc_mode",
  "symbol_replace",
  "rpr_font_weight",
  "engine",
  "render_mode",
  "compile_workers",
  "typst_font_family",
  "pdf_compress_dpi",
  "translated_pdf_name",
  "body_font_size_factor",
  "body_leading_factor",
  "inner_bbox_shrink_x",
  "inner_bbox_shrink_y",
  "inner_bbox_dense_shrink_x",
  "inner_bbox_dense_shrink_y",
  "font_unify_mode",
  "source_cleanup_strategy",
]);

const GLOSSARY_ENTRY_FIELDS = new Set([
  "source",
  "target",
  "note",
  "level",
  "match_mode",
  "context",
]);

const MIME_BY_EXT = {
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".gif": "image/gif",
  ".webp": "image/webp",
  ".svg": "image/svg+xml",
  ".bmp": "image/bmp",
  ".pdf": "application/pdf",
  ".json": "application/json",
  ".csv": "text/csv",
  ".txt": "text/plain",
};

export function guessMimeType(fileName) {
  const ext = path.extname(String(fileName || "")).toLowerCase();
  return MIME_BY_EXT[ext] || "application/octet-stream";
}

export function encodePathSegment(value) {
  return encodeURIComponent(String(value));
}

export class RetainPdfApiError extends Error {
  constructor(
    message,
    {
      statusCode = null,
      errorCode = "api_error",
      details = null,
      retryable = false,
      hint = "",
    } = {},
  ) {
    let fullMsg = String(message || "RetainPDF API error");
    if (errorCode && !fullMsg.includes(errorCode)) {
      fullMsg = `[${errorCode}] ${fullMsg}`;
    }
    if (hint && !fullMsg.includes(hint)) {
      fullMsg = `${fullMsg} | Hint: ${hint}`;
    }
    super(fullMsg);
    this.name = "RetainPdfApiError";
    this.statusCode = statusCode;
    this.errorCode = errorCode;
    this.details = details;
    this.retryable = Boolean(retryable);
    this.hint = hint;
  }

  toDict() {
    return {
      error: {
        code: this.errorCode,
        message: this.message,
        status_code: this.statusCode,
        retryable: this.retryable,
        hint: this.hint,
        details: this.details,
      },
    };
  }
}

function isTransportError(err) {
  if (!err) {
    return false;
  }
  if (err instanceof RetainPdfApiError) {
    return false;
  }
  if (err.name === "TypeError") {
    return true;
  }
  const code = String(err.code || err.cause?.code || "");
  if (
    code === "ECONNREFUSED" ||
    code === "ECONNRESET" ||
    code === "EPIPE" ||
    code === "ENOTFOUND" ||
    code === "EHOSTUNREACH" ||
    code === "UND_ERR_CONNECT_TIMEOUT" ||
    code === "UND_ERR_SOCKET" ||
    code === "UND_ERR_HEADERS_TIMEOUT"
  ) {
    return true;
  }
  const msg = String(err.message || "").toLowerCase();
  return msg.includes("fetch failed") || msg.includes("econnrefused") || msg.includes("socket");
}

function buildUrl(base, urlPath, params = null) {
  const cleanBase = String(base || DEFAULT_API_BASE).replace(/\/+$/, "");
  const cleanPath = String(urlPath || "").startsWith("/") ? urlPath : `/${urlPath}`;
  const url = new URL(`${cleanBase}${cleanPath}`);
  if (params && typeof params === "object") {
    for (const [k, v] of Object.entries(params)) {
      if (v === undefined || v === null) {
        continue;
      }
      url.searchParams.set(k, String(v));
    }
  }
  return url.toString();
}

export class RetainPdfClient {
  constructor(settings = null, { fetchFn = null, discoverFn = null, env = process.env } = {}) {
    this._settings = settings ? createSettings(settings) : null;
    this._activeApiBase = this._settings ? this._settings.apiBase.replace(/\/+$/, "") : "";
    this._capabilitiesCache = null;
    this._capabilitiesCachedAt = 0;
    this._fetchFn = fetchFn || ((...args) => globalThis.fetch(...args));
    this._discoverFn = discoverFn || ((apiKey) => discoverApiBase(apiKey, { fetchFn: this._fetchFn, env }));
    this._env = env;
  }

  reset(settings) {
    this._settings = settings ? createSettings(settings) : null;
    this._activeApiBase = this._settings ? this._settings.apiBase.replace(/\/+$/, "") : "";
    this._capabilitiesCache = null;
    this._capabilitiesCachedAt = 0;
  }

  getSettings() {
    if (!this._settings) {
      this._settings = createSettings();
      this._activeApiBase = this._settings.apiBase;
    }
    return this._settings;
  }

  get activeApiBase() {
    const s = this.getSettings();
    if (s.apiBaseAuto) {
      return (this._activeApiBase || "").replace(/\/+$/, "");
    }
    return (this._activeApiBase || s.apiBase || DEFAULT_API_BASE).replace(/\/+$/, "");
  }

  _invalidateConnectionState() {
    const s = this.getSettings();
    if (s.apiBaseAuto) {
      this._activeApiBase = "";
    }
    this._capabilitiesCache = null;
    this._capabilitiesCachedAt = 0;
  }

  _headers(current = null, { idempotencyKey = "", extraHeaders = null } = {}) {
    const s = current || this.getSettings();
    const headers = { "X-API-Key": s.apiKey };
    if (extraHeaders && typeof extraHeaders === "object") {
      Object.assign(headers, extraHeaders);
    }
    const key = String(idempotencyKey || "").trim();
    if (key) {
      headers["Idempotency-Key"] = key;
    }
    return headers;
  }

  async rediscoverApiBase() {
    const s = this.getSettings();
    if (!s.apiBaseAuto) {
      return false;
    }
    let discovered = await this._discoverFn(s.apiKey);
    if (!discovered && s.autoLaunchDesktop) {
      discovered = await tryLaunchDesktopApp(s.apiKey, {
        fetchFn: this._fetchFn,
        env: this._env,
      });
    }
    if (!discovered) {
      return false;
    }
    this._activeApiBase = String(discovered).replace(/\/+$/, "");
    this._capabilitiesCache = null;
    this._capabilitiesCachedAt = 0;
    return true;
  }

  _unreachableError(err) {
    const s = this.getSettings();
    const base = this.activeApiBase;
    const causeMsg = err?.cause?.message ? `${err.message} (${err.cause.message})` : String(err?.message || err);
    const hint =
      "Start the RetainPDF desktop application (or local Rust API server) and retry. " +
      "If using a non-default URL or key, set RETAINPDF_API_BASE / RETAINPDF_API_KEY or pass --config. " +
      "For unattended Windows setups, pass --auto-launch-desktop or RETAINPDF_MCP_AUTO_LAUNCH_DESKTOP=1.";
    const targetLabel = base
      ? `at ${base}`
      : "(auto-discovery failed; no verified RetainPDF backend found)";
    return new RetainPdfApiError(
      `RetainPDF API unreachable ${targetLabel}: ${redactText(causeMsg, s.secretValues())}`,
      {
        errorCode: "desktop_unreachable",
        retryable: true,
        hint,
        details: { api_base: base, api_base_auto: s.apiBaseAuto, verified: Boolean(base) },
      },
    );
  }

  async unwrap(response) {
    const s = this.getSettings();
    const secrets = s.secretValues();
    const rawText = await response.text();
    let payload;
    try {
      payload = JSON.parse(rawText);
    } catch {
      const detail = redactText(rawText.slice(0, 300).replace(/\n/g, " "), secrets);
      throw new RetainPdfApiError(
        `RetainPDF returned non-JSON HTTP ${response.status}: ${detail}`,
        { statusCode: response.status, errorCode: "invalid_json_response" },
      );
    }

    if (response.status >= 400) {
      let message = "request failed";
      let errorCode = `http_${response.status}`;
      let details = null;
      if (payload && typeof payload === "object" && !Array.isArray(payload)) {
        const rawMsg = payload.message || payload.detail || "request failed";
        message = redactText(String(rawMsg), secrets);
        const errObj = payload.error;
        if (errObj && typeof errObj === "object") {
          if (errObj.code) {
            errorCode = String(errObj.code);
          }
          details = errObj.details ?? null;
        }
      }
      throw new RetainPdfApiError(`RetainPDF HTTP ${response.status}: ${message}`, {
        statusCode: response.status,
        errorCode,
        details,
        retryable: response.status === 429 || response.status === 502 || response.status === 503 || response.status === 504,
      });
    }

    if (payload && typeof payload === "object" && !Array.isArray(payload) && "code" in payload) {
      const code = payload.code;
      if (code !== 0 && code !== "0" && code !== null && code !== undefined) {
        const msg = redactText(String(payload.message || "request failed"), secrets);
        throw new RetainPdfApiError(`RetainPDF API error ${code}: ${msg}`, {
          statusCode: response.status,
          errorCode: String(code),
        });
      }
      return "data" in payload ? payload.data : payload;
    }
    return payload;
  }

  async request(
    method,
    urlPath,
    { params = null, json = undefined, body = undefined, headers = null, idempotencyKey = "", buildBody = null } = {},
  ) {
    const s = this.getSettings();
    const timeoutMs = Math.max(1000, Math.round(s.timeoutSeconds * 1000));

    // In auto-discovery mode, never transmit X-API-Key to any unverified base URL.
    if (s.apiBaseAuto && !this.activeApiBase) {
      if (!(await this.rediscoverApiBase())) {
        throw this._unreachableError(new Error("no verified RetainPDF backend discovered"));
      }
    }

    const doFetch = async () => {
      const url = buildUrl(this.activeApiBase, urlPath, params);
      const reqHeaders = this._headers(s, { idempotencyKey, extraHeaders: headers });
      let reqBody = buildBody ? buildBody() : body;
      if (json !== undefined) {
        reqHeaders["Content-Type"] = "application/json";
        reqBody = JSON.stringify(json);
      }
      return await this._fetchFn(url, {
        method,
        headers: reqHeaders,
        body: reqBody,
        signal: AbortSignal.timeout(timeoutMs),
      });
    };

    try {
      return await doFetch();
    } catch (err) {
      if (!isTransportError(err)) {
        throw err;
      }
      this._invalidateConnectionState();
      if (!(await this.rediscoverApiBase())) {
        throw this._unreachableError(err);
      }
      try {
        return await doFetch();
      } catch (retryErr) {
        if (isTransportError(retryErr)) {
          this._invalidateConnectionState();
          throw this._unreachableError(retryErr);
        }
        throw retryErr;
      }
    }
  }

  async json(method, urlPath, options = {}) {
    const response = await this.request(method, urlPath, options);
    return await this.unwrap(response);
  }

  async getCapabilities({ refresh = false } = {}) {
    const now = Date.now();
    if (
      !refresh &&
      this._capabilitiesCache !== null &&
      now - this._capabilitiesCachedAt < CAPABILITIES_CACHE_TTL_MS
    ) {
      return this._capabilitiesCache;
    }
    const data = await this.json("GET", "/api/v1/capabilities");
    if (data && typeof data === "object" && !Array.isArray(data)) {
      this._capabilitiesCache = data;
      this._capabilitiesCachedAt = now;
      return data;
    }
    return {};
  }

  async getCapabilitiesBestEffort() {
    try {
      return await this.getCapabilities({ refresh: false });
    } catch {
      return null;
    }
  }

  async uploadMultipart(urlPath, { fileField = "file", filePath = "", contentType = "", fields = {} } = {}) {
    let fileBuf = null;
    let fileName = "";
    let resolvedType = contentType;
    if (filePath) {
      const source = expandUserPath(filePath);
      if (!fs.existsSync(source) || !fs.statSync(source).isFile()) {
        throw new RetainPdfApiError(`File does not exist: ${source}`, { errorCode: "file_not_found" });
      }
      fileBuf = fs.readFileSync(source);
      fileName = path.basename(source);
      if (!resolvedType) {
        resolvedType = guessMimeType(fileName);
      }
    }

    const buildBody = () => {
      const form = new FormData();
      for (const [k, v] of Object.entries(fields || {})) {
        if (v !== undefined && v !== null) {
          form.append(k, String(v));
        }
      }
      if (fileBuf !== null) {
        form.append(fileField, new Blob([fileBuf], { type: resolvedType }), fileName);
      }
      return form;
    };

    const response = await this.request("POST", urlPath, { buildBody });
    return await this.unwrap(response);
  }

  async uploadPdf(filePath, developerMode = false) {
    const source = expandUserPath(filePath);
    if (!source || !fs.existsSync(source) || !fs.statSync(source).isFile()) {
      throw new RetainPdfApiError(`PDF file does not exist: ${source || filePath}`, {
        errorCode: "file_not_found",
      });
    }
    if (path.extname(source).toLowerCase() !== ".pdf") {
      throw new RetainPdfApiError(`RetainPDF expects a .pdf file: ${source}`, {
        errorCode: "invalid_file_type",
      });
    }
    return await this.uploadMultipart("/api/v1/uploads", {
      fileField: "file",
      filePath: source,
      contentType: "application/pdf",
      fields: { developer_mode: String(Boolean(developerMode)).toLowerCase() },
    });
  }

  async downloadStream(endpoint, { outputPath = "", defaultFilename, params = null } = {}) {
    const s = this.getSettings();
    const destination = outputPath
      ? expandUserPath(outputPath)
      : expandUserPath(path.join(s.downloadDir, defaultFilename));
    fs.mkdirSync(path.dirname(destination), { recursive: true });

    const streamOnce = async () => {
      const response = await this.request("GET", endpoint, { params });
      if (response.status >= 400) {
        const rawBody = (await response.text()).slice(0, 300);
        const body = redactText(rawBody, s.secretValues());
        throw new RetainPdfApiError(`RetainPDF download HTTP ${response.status}: ${body}`, {
          statusCode: response.status,
          errorCode: `http_${response.status}`,
        });
      }

      const hash = crypto.createHash("sha256");
      let written = 0;

      if (response.body && typeof response.body.getReader === "function") {
        const reader = response.body.getReader();
        const out = fs.createWriteStream(destination);
        try {
          while (true) {
            const { done, value } = await reader.read();
            if (done) {
              break;
            }
            const chunk = Buffer.from(value);
            hash.update(chunk);
            written += chunk.length;
            if (!out.write(chunk)) {
              await new Promise((resolve, reject) => {
                out.once("drain", resolve);
                out.once("error", reject);
              });
            }
          }
          await new Promise((resolve, reject) => {
            out.end((err) => (err ? reject(err) : resolve()));
          });
        } catch (err) {
          out.destroy();
          throw err;
        }
      } else {
        const buf = Buffer.from(await response.arrayBuffer());
        hash.update(buf);
        written = buf.length;
        fs.writeFileSync(destination, buf);
      }

      return { bytes: written, sha256: hash.digest("hex") };
    };

    const { bytes, sha256 } = await streamOnce();
    return { path: destination, bytes, sha256 };
  }

  buildJobPayload({
    upload_id = "",
    source_url = "",
    artifact_job_id = "",
    workflow = "book",
    provider = "paddle",
    paddle_token = "",
    mineru_token = "",
    ocr_credential_ref = "",
    translation_api_key = "",
    translation_credential_ref = "",
    model = "",
    base_url = "",
    mode = "sci",
    math_mode = "direct_typst",
    language = "ch",
    page_ranges = "",
    render_mode = "auto",
    render_engine = "",
    translation_engine = "",
    glossary_id = "",
    glossary_entries = null,
    rule_profile_name = "",
    custom_rules_text = "",
    skip_title_translation = false,
    reasoning_effort = "",
    context_mode = "",
    glossary_mode = "",
    memory_mode = "",
    temperature = null,
    top_p = null,
    max_retries = null,
    start_page = null,
    end_page = null,
    workers = 0,
    batch_size = 1,
    compile_workers = 0,
    timeout_seconds = 1800,
    ocr_options = null,
    translation_options = null,
    render_options = null,
    capabilities = null,
  } = {}) {
    const s = this.getSettings();

    // Reject Electron safe:v1: ciphertext up front (ADR-0008).
    rejectSafeStorageValue(paddle_token, "paddle_token");
    rejectSafeStorageValue(mineru_token, "mineru_token");
    rejectSafeStorageValue(translation_api_key, "translation_api_key");
    rejectSafeStorageValue(ocr_options, "ocr_options");
    rejectSafeStorageValue(translation_options, "translation_options");
    rejectSafeStorageValue(render_options, "render_options");

    const caps = capabilities && typeof capabilities === "object" ? capabilities : {};
    const desktopCreds =
      caps.desktop_credentials && typeof caps.desktop_credentials === "object"
        ? caps.desktop_credentials
        : {};
    const capDefaults = caps.defaults && typeof caps.defaults === "object" ? caps.defaults : {};

    const resolvedProvider = String(provider || capDefaults.ocr_provider || "paddle").trim();
    const providerLower = resolvedProvider.toLowerCase();

    // --- OCR section ---
    const ocr = { provider: resolvedProvider, language };
    if (page_ranges) {
      ocr.page_ranges = page_ranges;
    }

    const nestedOcrOpts = {};
    if (ocr_options && typeof ocr_options === "object" && !Array.isArray(ocr_options)) {
      for (const [k, v] of Object.entries(ocr_options)) {
        if (v === null || v === undefined) {
          continue;
        }
        if (k === "options" && v && typeof v === "object" && !Array.isArray(v)) {
          Object.assign(nestedOcrOpts, v);
        } else if (OCR_INPUT_TOP_FIELDS.has(k)) {
          if (k === "paddle_api_url" && !String(v).trim()) {
            continue;
          }
          ocr[k] = v;
        } else {
          nestedOcrOpts[k] = v;
        }
      }
    }
    if (Object.keys(nestedOcrOpts).length > 0) {
      ocr.options = nestedOcrOpts;
    }

    // OCR credentials: explicit token/ref > desktop credential_ref > local config token.
    const explicitOcrRef = String(ocr_credential_ref || ocr.credential_ref || "").trim();
    if (providerLower === "paddle") {
      const explicitToken = String(paddle_token || ocr.paddle_token || "").trim();
      if (explicitToken) {
        ocr.paddle_token = explicitToken;
      } else if (explicitOcrRef) {
        ocr.credential_ref = explicitOcrRef;
      } else if (desktopCreds.has_paddle_token) {
        const ocrEnvRefs = desktopCreds.ocr_env_refs || {};
        ocr.credential_ref = String(ocrEnvRefs.paddle || ALLOWLISTED_OCR_CREDENTIAL_REFS.paddle);
      } else if (s.paddleToken) {
        ocr.paddle_token = s.paddleToken;
      } else if (!("paddle_token" in ocr)) {
        ocr.paddle_token = "";
      }
      delete ocr.mineru_token;
    } else if (providerLower === "mineru") {
      const explicitToken = String(mineru_token || ocr.mineru_token || "").trim();
      if (explicitToken) {
        ocr.mineru_token = explicitToken;
      } else if (explicitOcrRef) {
        ocr.credential_ref = explicitOcrRef;
      } else if (desktopCreds.has_mineru_token) {
        const ocrEnvRefs = desktopCreds.ocr_env_refs || {};
        ocr.credential_ref = String(ocrEnvRefs.mineru || ALLOWLISTED_OCR_CREDENTIAL_REFS.mineru);
      } else if (s.mineruToken) {
        ocr.mineru_token = s.mineruToken;
      } else if (!("mineru_token" in ocr)) {
        ocr.mineru_token = "";
      }
      delete ocr.paddle_token;
    } else if (explicitOcrRef) {
      ocr.credential_ref = explicitOcrRef;
    }

    // Never leave empty paddle_api_url in payload.
    if ("paddle_api_url" in ocr && !String(ocr.paddle_api_url || "").trim()) {
      delete ocr.paddle_api_url;
    }

    // --- Translation section ---
    const resolvedModel =
      String(model || "").trim() ||
      String(s.deepseekModel || "").trim() ||
      String(capDefaults.translation_model || "").trim();
    const resolvedBaseUrl = (
      String(base_url || "").trim() ||
      String(s.deepseekBaseUrl || "").trim() ||
      String(capDefaults.translation_base_url || "").trim()
    ).replace(/\/+$/, "");

    const translation = {
      mode,
      math_mode,
      batch_size: Number(batch_size),
      workers: Number(workers),
    };
    if (resolvedModel) {
      translation.model = resolvedModel;
    }
    if (resolvedBaseUrl) {
      translation.base_url = resolvedBaseUrl;
    }
    if (glossary_id) {
      translation.glossary_id = glossary_id;
    }
    if (Array.isArray(glossary_entries) && glossary_entries.length > 0) {
      const sanitized = [];
      for (const entry of glossary_entries) {
        if (!entry || typeof entry !== "object") {
          continue;
        }
        const cleanEntry = {};
        for (const [k, v] of Object.entries(entry)) {
          if (GLOSSARY_ENTRY_FIELDS.has(k) && v !== null && v !== undefined) {
            cleanEntry[k] = String(v);
          }
        }
        if (cleanEntry.source) {
          sanitized.push(cleanEntry);
        }
      }
      if (sanitized.length > 0) {
        translation.glossary_entries = sanitized;
      }
    }
    if (rule_profile_name) {
      translation.rule_profile_name = rule_profile_name;
    }
    if (custom_rules_text) {
      translation.custom_rules_text = custom_rules_text;
    }
    if (skip_title_translation) {
      translation.skip_title_translation = true;
    }
    if (reasoning_effort) {
      translation.reasoning_effort = reasoning_effort;
    }
    if (context_mode) {
      translation.context_mode = context_mode;
    }
    if (glossary_mode) {
      translation.glossary_mode = glossary_mode;
    }
    if (memory_mode) {
      translation.memory_mode = memory_mode;
    }
    if (temperature !== null && temperature !== undefined) {
      translation.temperature = Number(temperature);
    }
    if (top_p !== null && top_p !== undefined) {
      translation.top_p = Number(top_p);
    }
    if (max_retries !== null && max_retries !== undefined) {
      translation.max_retries = Math.trunc(Number(max_retries));
    }
    if (start_page !== null && start_page !== undefined) {
      translation.start_page = Math.trunc(Number(start_page));
    }
    if (end_page !== null && end_page !== undefined) {
      translation.end_page = Math.trunc(Number(end_page));
    }

    const nestedTransOpts = {};
    if (translation_options && typeof translation_options === "object" && !Array.isArray(translation_options)) {
      for (const [k, v] of Object.entries(translation_options)) {
        if (v === null || v === undefined) {
          continue;
        }
        if (k === "options" && v && typeof v === "object" && !Array.isArray(v)) {
          Object.assign(nestedTransOpts, v);
        } else if (TRANSLATION_INPUT_TOP_FIELDS.has(k)) {
          translation[k] = v;
        } else {
          nestedTransOpts[k] = v;
        }
      }
    }
    if (translation_engine) {
      nestedTransOpts.engine = String(translation_engine).trim();
    }
    if (Object.keys(nestedTransOpts).length > 0) {
      translation.options = nestedTransOpts;
    }

    const explicitTransKey = String(translation_api_key || translation.api_key || "").trim();
    const explicitTransRef = String(translation_credential_ref || translation.credential_ref || "").trim();
    if (explicitTransKey) {
      translation.api_key = explicitTransKey;
    } else if (explicitTransRef) {
      translation.credential_ref = explicitTransRef;
    } else if (desktopCreds.has_translation_api_key) {
      translation.credential_ref = String(
        desktopCreds.translation_env_ref || ALLOWLISTED_TRANSLATION_CREDENTIAL_REF,
      );
      delete translation.api_key;
    } else if (s.deepseekApiKey) {
      translation.api_key = s.deepseekApiKey;
    }

    // --- Source section ---
    const source = {};
    if (upload_id) {
      source.upload_id = upload_id;
    }
    if (source_url) {
      source.source_url = source_url;
    }
    if (artifact_job_id) {
      source.artifact_job_id = artifact_job_id;
    }

    const payload = { workflow, source, ocr };
    if (workflow !== "render") {
      payload.translation = translation;
    }

    // --- Render section ---
    if (workflow === "book" || workflow === "render") {
      const render = { render_mode };
      const resolvedEngine =
        String(render_engine || "").trim() || String(capDefaults.render_engine || "").trim();
      if (resolvedEngine) {
        render.engine = resolvedEngine;
      }
      if (compile_workers && Number(compile_workers) > 0) {
        render.compile_workers = Math.trunc(Number(compile_workers));
      }
      if (render_options && typeof render_options === "object" && !Array.isArray(render_options)) {
        for (const [k, v] of Object.entries(render_options)) {
          if (v === null || v === undefined) {
            continue;
          }
          if (!RENDER_INPUT_TOP_FIELDS.has(k)) {
            throw new RetainPdfApiError(
              `Unknown render_options field: '${k}'. Allowed fields: ${[...RENDER_INPUT_TOP_FIELDS].sort().join(", ")}`,
              { errorCode: "invalid_render_option" },
            );
          }
          if (k === "compile_workers" && Number(v) <= 0) {
            continue;
          }
          render[k] = v;
        }
      }
      payload.render = render;
    }

    payload.runtime = { timeout_seconds: Math.trunc(Number(timeout_seconds)) };
    return payload;
  }
}
