/**
 * Domain D: Standalone OCR-only pipeline jobs (document.v1.json extraction).
 * Mirrors mcp/retainpdf_mcp/tools/ocr.py 100%.
 */

import fs from "node:fs";
import path from "node:path";

import { RetainPdfApiError, encodePathSegment } from "../client.mjs";
import { expandUserPath, rejectSafeStorageValue } from "../config.mjs";
import { compactJobView, registerTool } from "../helpers.mjs";
import { PermissionTier, requirePermission } from "../permissions.mjs";

export function registerOcrTools(server, client, registry) {
  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_create_ocr_job",
      description:
        "Create an OCR-only job (POST /api/v1/ocr/jobs multipart) to produce normalized document.v1.json.",
      inputSchema: {
        type: "object",
        properties: {
          file_path: { type: "string", default: "" },
          source_url: { type: "string", default: "" },
          provider: { type: "string", default: "paddle" },
          language: { type: "string", default: "ch" },
          page_ranges: { type: "string", default: "" },
          is_ocr: { type: "boolean", default: false },
          disable_formula: { type: "boolean", default: false },
          disable_table: { type: "boolean", default: false },
          no_cache: { type: "boolean", default: false },
          paddle_model: { type: "string", default: "" },
          paddle_api_url: { type: "string", default: "" },
          model_version: { type: "string", default: "" },
          paddle_token: { type: "string", default: "" },
          mineru_token: { type: "string", default: "" },
          ocr_options: { type: ["object", "null"], default: null },
          timeout_seconds: { type: "integer", default: 1800 },
          developer_mode: { type: "boolean", default: false },
        },
      },
      tier: PermissionTier.WRITE,
      readOnly: false,
    },
    async ({
      file_path = "",
      source_url = "",
      provider = "paddle",
      language = "ch",
      page_ranges = "",
      is_ocr = false,
      disable_formula = false,
      disable_table = false,
      no_cache = false,
      paddle_model = "",
      paddle_api_url = "",
      model_version = "",
      paddle_token = "",
      mineru_token = "",
      ocr_options = null,
      timeout_seconds = 1800,
      developer_mode = false,
    } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.WRITE,
        "retainpdf_create_ocr_job",
      );
      rejectSafeStorageValue(paddle_token, "paddle_token");
      rejectSafeStorageValue(mineru_token, "mineru_token");
      rejectSafeStorageValue(ocr_options, "ocr_options");

      const hasFile = Boolean(String(file_path || "").trim());
      const hasUrl = Boolean(String(source_url || "").trim());
      if (!hasFile && !hasUrl) {
        throw new RetainPdfApiError(
          "Either file_path or source_url is required for retainpdf_create_ocr_job.",
          { errorCode: "invalid_argument" },
        );
      }

      const s = client.getSettings();
      const prov = String(provider || "paddle").trim();
      const provLower = prov.toLowerCase();

      const fields = {
        provider: prov,
        language: String(language || "ch").trim(),
        timeout_seconds: String(Math.trunc(Number(timeout_seconds))),
        developer_mode: String(Boolean(developer_mode)).toLowerCase(),
      };
      if (hasUrl) {
        fields.source_url = String(source_url).trim();
      }
      if (String(page_ranges || "").trim()) {
        fields.page_ranges = String(page_ranges).trim();
      }
      if (is_ocr) {
        fields.is_ocr = "true";
      }
      if (disable_formula) {
        fields.disable_formula = "true";
      }
      if (disable_table) {
        fields.disable_table = "true";
      }
      if (no_cache) {
        fields.no_cache = "true";
      }
      if (String(paddle_model || "").trim()) {
        fields.paddle_model = String(paddle_model).trim();
      }
      // Never send empty paddle_api_url (preserves auto-chunking).
      if (String(paddle_api_url || "").trim()) {
        fields.paddle_api_url = String(paddle_api_url).trim();
      }
      if (String(model_version || "").trim()) {
        fields.model_version = String(model_version).trim();
      }

      if (provLower === "paddle") {
        const effToken =
          String(paddle_token || "").trim() ||
          s.paddleToken ||
          String(process.env.RETAIN_PADDLE_API_TOKEN || "").trim();
        if (effToken) {
          fields.paddle_token = effToken;
        }
      } else if (provLower === "mineru") {
        const effToken =
          String(mineru_token || "").trim() ||
          s.mineruToken ||
          String(process.env.RETAIN_MINERU_API_TOKEN || "").trim();
        if (effToken) {
          fields.mineru_token = effToken;
        }
      }

      if (ocr_options && typeof ocr_options === "object" && Object.keys(ocr_options).length > 0) {
        fields.ocr_options = JSON.stringify(ocr_options);
      }

      if (hasFile) {
        const source = expandUserPath(file_path);
        if (!fs.existsSync(source) || !fs.statSync(source).isFile()) {
          throw new RetainPdfApiError(`PDF file does not exist: ${source}`, {
            errorCode: "file_not_found",
          });
        }
        if (path.extname(source).toLowerCase() !== ".pdf") {
          throw new RetainPdfApiError(`RetainPDF expects a .pdf file: ${source}`, {
            errorCode: "invalid_file_type",
          });
        }
        return await client.uploadMultipart("/api/v1/ocr/jobs", {
          fileField: "file",
          filePath: source,
          contentType: "application/pdf",
          fields,
        });
      }

      // source_url only: still send multipart/form-data since Rust route uses axum Multipart extractor.
      return await client.uploadMultipart("/api/v1/ocr/jobs", { fields });
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_list_ocr_jobs",
      description: "List standalone OCR-only jobs.",
      inputSchema: {
        type: "object",
        properties: {
          limit: { type: "integer", default: 20 },
          offset: { type: "integer", default: 0 },
          status: { type: "string", default: "" },
          provider: { type: "string", default: "" },
          query: { type: "string", default: "" },
        },
      },
      tier: PermissionTier.READ,
      readOnly: true,
      idempotent: true,
    },
    async ({ limit = 20, offset = 0, status = "", provider = "", query = "" } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.READ,
        "retainpdf_list_ocr_jobs",
      );
      const params = {
        limit: Math.max(1, Math.min(Math.trunc(Number(limit)), 100)),
        offset: Math.max(0, Math.trunc(Number(offset))),
      };
      for (const [k, v] of [
        ["status", status],
        ["provider", provider],
        ["q", query],
      ]) {
        if (String(v || "").trim()) {
          params[k] = String(v).trim();
        }
      }
      return await client.json("GET", "/api/v1/ocr/jobs", { params });
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_get_ocr_job",
      description:
        "Read status for an OCR-only job, optionally including its event stream and artifacts manifest.",
      inputSchema: {
        type: "object",
        properties: {
          job_id: { type: "string" },
          compact: { type: "boolean", default: true },
          include_events: { type: "boolean", default: false },
          include_manifest: { type: "boolean", default: false },
          events_limit: { type: "integer", default: 100 },
        },
        required: ["job_id"],
      },
      tier: PermissionTier.READ,
      readOnly: true,
      idempotent: true,
    },
    async ({
      job_id,
      compact = true,
      include_events = false,
      include_manifest = false,
      events_limit = 100,
    } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.READ,
        "retainpdf_get_ocr_job",
      );
      const normalizedJobId = String(job_id || "").trim();
      if (!normalizedJobId) {
        throw new RetainPdfApiError("job_id is required", { errorCode: "invalid_argument" });
      }
      const encoded = encodePathSegment(normalizedJobId);
      const detail = await client.json("GET", `/api/v1/ocr/jobs/${encoded}`);
      const view = compact ? compactJobView(detail) : detail;
      if (!include_events && !include_manifest) {
        return view;
      }
      const result = { job: view };
      if (include_events) {
        result.events = await client.json("GET", `/api/v1/ocr/jobs/${encoded}/events`, {
          params: {
            limit: Math.max(1, Math.min(Math.trunc(Number(events_limit)), 1000)),
            offset: 0,
          },
        });
      }
      if (include_manifest) {
        result.artifacts_manifest = await client.json(
          "GET",
          `/api/v1/ocr/jobs/${encoded}/artifacts-manifest`,
        );
      }
      return result;
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_manage_ocr_job",
      description:
        "Manage an OCR-only job: cancel or download normalized outputs. action: 'cancel' [W], 'list_artifacts' [R], 'download_normalized_document' [R], 'download_normalization_report' [R], 'download_artifact' [R].",
      inputSchema: {
        type: "object",
        properties: {
          job_id: { type: "string" },
          action: { type: "string" },
          artifact_key: { type: "string", default: "" },
          output_path: { type: "string", default: "" },
          include_job_dir: { type: "boolean", default: false },
        },
        required: ["job_id", "action"],
      },
      tier: PermissionTier.WRITE,
      readOnly: false,
      hasReadActions: true,
    },
    async ({
      job_id,
      action,
      artifact_key = "",
      output_path = "",
      include_job_dir = false,
    } = {}) => {
      const normalizedJobId = String(job_id || "").trim();
      if (!normalizedJobId) {
        throw new RetainPdfApiError("job_id is required", { errorCode: "invalid_argument" });
      }
      const act = String(action || "").trim().toLowerCase();
      const encoded = encodePathSegment(normalizedJobId);
      const profile = client.getSettings().permissionProfile;

      if (act === "cancel") {
        requirePermission(profile, PermissionTier.WRITE, "retainpdf_manage_ocr_job", {
          action: "cancel",
        });
        return await client.json("POST", `/api/v1/ocr/jobs/${encoded}/cancel`);
      }

      requirePermission(profile, PermissionTier.READ, "retainpdf_manage_ocr_job", {
        action: act || "read",
      });
      if (act === "list_artifacts") {
        const [artifacts, manifest] = await Promise.all([
          client.json("GET", `/api/v1/ocr/jobs/${encoded}/artifacts`),
          client.json("GET", `/api/v1/ocr/jobs/${encoded}/artifacts-manifest`),
        ]);
        return { job_id: normalizedJobId, artifacts, artifacts_manifest: manifest };
      }
      if (act === "download_normalized_document") {
        const dl = await client.downloadStream(`/api/v1/ocr/jobs/${encoded}/normalized-document`, {
          outputPath: output_path,
          defaultFilename: `${normalizedJobId}-normalized-document.json`,
        });
        return { job_id: normalizedJobId, artifact: "normalized-document", ...dl };
      }
      if (act === "download_normalization_report") {
        const dl = await client.downloadStream(`/api/v1/ocr/jobs/${encoded}/normalization-report`, {
          outputPath: output_path,
          defaultFilename: `${normalizedJobId}-normalization-report.json`,
        });
        return { job_id: normalizedJobId, artifact: "normalization-report", ...dl };
      }
      if (act === "download_artifact") {
        const key = String(artifact_key || "").trim();
        if (!key) {
          throw new RetainPdfApiError(
            "artifact_key is required when action='download_artifact'.",
            { errorCode: "invalid_argument" },
          );
        }
        const params = include_job_dir ? { include_job_dir: "true" } : null;
        const dl = await client.downloadStream(
          `/api/v1/ocr/jobs/${encoded}/artifacts/${encodePathSegment(key)}`,
          {
            outputPath: output_path,
            defaultFilename: `${normalizedJobId}-${key.replace(/\//g, "_")}`,
            params,
          },
        );
        return { job_id: normalizedJobId, artifact: key, ...dl };
      }

      throw new RetainPdfApiError(
        `Unsupported OCR job action '${action}'; expected one of: cancel, list_artifacts, download_normalized_document, download_normalization_report, download_artifact.`,
        { errorCode: "invalid_action" },
      );
    },
  );
}
