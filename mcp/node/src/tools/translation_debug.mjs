/**
 * Domain C: Job diagnostics, translation item inspection, and single-block replay.
 * Mirrors mcp/retainpdf_mcp/tools/translation_debug.py 100%.
 */

import { RetainPdfApiError, encodePathSegment } from "../client.mjs";
import { registerTool } from "../helpers.mjs";
import { PermissionTier, requirePermission } from "../permissions.mjs";

export function registerTranslationDebugTools(server, client, registry) {
  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_get_job_diagnostics",
      description:
        "Fetch structured failure/render diagnostics and translation quality diagnostics for a job.",
      inputSchema: {
        type: "object",
        properties: {
          job_id: { type: "string" },
        },
        required: ["job_id"],
      },
      tier: PermissionTier.READ,
      readOnly: true,
      idempotent: true,
    },
    async ({ job_id } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.READ,
        "retainpdf_get_job_diagnostics",
      );
      const normalizedJobId = String(job_id || "").trim();
      if (!normalizedJobId) {
        throw new RetainPdfApiError("job_id is required", { errorCode: "invalid_argument" });
      }
      const encoded = encodePathSegment(normalizedJobId);
      const jobDiag = await client.json("GET", `/api/v1/jobs/${encoded}/diagnostics`);
      let translationDiag = null;
      let translationDiagError = null;
      try {
        translationDiag = await client.json("GET", `/api/v1/jobs/${encoded}/translation/diagnostics`);
      } catch (err) {
        if (err instanceof RetainPdfApiError && err.statusCode === 404) {
          translationDiagError = "not_available_yet";
        } else {
          translationDiagError = String(err?.message || err);
        }
      }
      const result = {
        job_id: normalizedJobId,
        job_diagnostics: jobDiag,
        translation_diagnostics: translationDiag,
      };
      if (translationDiagError) {
        result.translation_diagnostics_status = translationDiagError;
      }
      return result;
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_list_translation_items",
      description:
        "List paginated translation debug items for a job, optionally filtered by page/status/error_type/route/q.",
      inputSchema: {
        type: "object",
        properties: {
          job_id: { type: "string" },
          limit: { type: "integer", default: 20 },
          offset: { type: "integer", default: 0 },
          page: { type: ["integer", "null"], default: null },
          final_status: { type: "string", default: "" },
          error_type: { type: "string", default: "" },
          route: { type: "string", default: "" },
          query: { type: "string", default: "" },
        },
        required: ["job_id"],
      },
      tier: PermissionTier.READ,
      readOnly: true,
      idempotent: true,
    },
    async ({
      job_id,
      limit = 20,
      offset = 0,
      page = null,
      final_status = "",
      error_type = "",
      route = "",
      query = "",
    } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.READ,
        "retainpdf_list_translation_items",
      );
      const normalizedJobId = String(job_id || "").trim();
      if (!normalizedJobId) {
        throw new RetainPdfApiError("job_id is required", { errorCode: "invalid_argument" });
      }
      const params = {
        limit: Math.max(1, Math.min(Math.trunc(Number(limit)), 200)),
        offset: Math.max(0, Math.trunc(Number(offset))),
      };
      if (page !== null && page !== undefined) {
        params.page = Math.trunc(Number(page));
      }
      for (const [k, v] of [
        ["final_status", final_status],
        ["error_type", error_type],
        ["route", route],
        ["q", query],
      ]) {
        if (String(v || "").trim()) {
          params[k] = String(v).trim();
        }
      }
      return await client.json(
        "GET",
        `/api/v1/jobs/${encodePathSegment(normalizedJobId)}/translation/items`,
        { params },
      );
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_get_translation_item",
      description:
        "Read full source, translated text, routing trace, and repair metadata for one translation item.",
      inputSchema: {
        type: "object",
        properties: {
          job_id: { type: "string" },
          item_id: { type: "string" },
        },
        required: ["job_id", "item_id"],
      },
      tier: PermissionTier.READ,
      readOnly: true,
      idempotent: true,
    },
    async ({ job_id, item_id } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.READ,
        "retainpdf_get_translation_item",
      );
      const normalizedJobId = String(job_id || "").trim();
      const normalizedItemId = String(item_id || "").trim();
      if (!normalizedJobId || !normalizedItemId) {
        throw new RetainPdfApiError("job_id and item_id are required", {
          errorCode: "invalid_argument",
        });
      }
      return await client.json(
        "GET",
        `/api/v1/jobs/${encodePathSegment(normalizedJobId)}/translation/items/${encodePathSegment(normalizedItemId)}`,
      );
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_replay_translation_item",
      description:
        "Surgically replay translation for a single untranslated or broken block without retranslating the whole document.",
      inputSchema: {
        type: "object",
        properties: {
          job_id: { type: "string" },
          item_id: { type: "string" },
        },
        required: ["job_id", "item_id"],
      },
      tier: PermissionTier.WRITE,
      readOnly: false,
    },
    async ({ job_id, item_id } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.WRITE,
        "retainpdf_replay_translation_item",
      );
      const normalizedJobId = String(job_id || "").trim();
      const normalizedItemId = String(item_id || "").trim();
      if (!normalizedJobId || !normalizedItemId) {
        throw new RetainPdfApiError("job_id and item_id are required", {
          errorCode: "invalid_argument",
        });
      }
      return await client.json(
        "POST",
        `/api/v1/jobs/${encodePathSegment(normalizedJobId)}/translation/items/${encodePathSegment(normalizedItemId)}/replay`,
      );
    },
  );
}
