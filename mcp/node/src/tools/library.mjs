/**
 * Domain G (Lite): Minimal source-document lookup, direct re-translation, and source/cover media.
 * Mirrors mcp/retainpdf_mcp/tools/library.py 100%.
 */

import { RetainPdfApiError, encodePathSegment } from "../client.mjs";
import { downloadJobArtifact, normalizeArtifactName, registerTool } from "../helpers.mjs";
import { PermissionTier, requirePermission } from "../permissions.mjs";
import { waitForJobImpl } from "./jobs.mjs";

export function registerLibraryTools(server, client, registry) {
  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_list_documents",
      description:
        "List source documents in the local RetainPDF catalog, optionally filtered by job_id or client-side query over title, source_filename, doi, and tags.",
      inputSchema: {
        type: "object",
        properties: {
          limit: { type: "integer", default: 20 },
          offset: { type: "integer", default: 0 },
          query: { type: "string", default: "" },
          reading_status: { type: "string", default: "" },
          tag: { type: "string", default: "" },
          collection_id: { type: "string", default: "" },
          job_id: { type: "string", default: "" },
        },
      },
      tier: PermissionTier.READ,
      readOnly: true,
      idempotent: true,
    },
    async ({
      limit = 20,
      offset = 0,
      query = "",
      reading_status = "",
      tag = "",
      collection_id = "",
      job_id = "",
    } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.READ,
        "retainpdf_list_documents",
      );
      const normQuery = String(query || "").trim().toLowerCase();
      const pageLimit = Math.max(1, Math.min(Math.trunc(Number(limit)), 100));
      const pageOffset = Math.max(0, Math.trunc(Number(offset)));

      const params = {
        limit: normQuery ? 100 : pageLimit,
        offset: normQuery ? 0 : pageOffset,
      };
      for (const [k, v] of [
        ["reading_status", reading_status],
        ["tag", tag],
        ["collection_id", collection_id],
        ["job_id", job_id],
      ]) {
        if (String(v || "").trim()) {
          params[k] = String(v).trim();
        }
      }

      const data = await client.json("GET", "/api/v1/documents", { params });
      if (!normQuery || !data || typeof data !== "object" || !Array.isArray(data.documents)) {
        return data;
      }

      const matches = (doc) => {
        if (!doc || typeof doc !== "object") {
          return false;
        }
        const fields = [
          String(doc.title || ""),
          String(doc.source_filename || ""),
          String(doc.doi || ""),
        ];
        if (Array.isArray(doc.tags)) {
          for (const t of doc.tags) {
            fields.push(String(t));
          }
        }
        return fields.some((f) => f.toLowerCase().includes(normQuery));
      };

      const matched = data.documents.filter(matches);
      return {
        ...data,
        documents: matched.slice(pageOffset, pageOffset + pageLimit),
        total: matched.length,
        filtered_by_query: String(query).trim(),
      };
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_get_document",
      description: "Read a source document record and its active_job_id metadata.",
      inputSchema: {
        type: "object",
        properties: {
          document_id: { type: "string" },
        },
        required: ["document_id"],
      },
      tier: PermissionTier.READ,
      readOnly: true,
      idempotent: true,
    },
    async ({ document_id } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.READ,
        "retainpdf_get_document",
      );
      const normalizedId = String(document_id || "").trim();
      if (!normalizedId) {
        throw new RetainPdfApiError("document_id is required", { errorCode: "invalid_argument" });
      }
      return await client.json("GET", `/api/v1/documents/${encodePathSegment(normalizedId)}`);
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_translate_document",
      description:
        "Start a new translation job directly for an existing source document without re-uploading its PDF.",
      inputSchema: {
        type: "object",
        properties: {
          document_id: { type: "string" },
          workflow: { type: "string", default: "book" },
          provider: { type: "string", default: "paddle" },
          model: { type: "string", default: "" },
          base_url: { type: "string", default: "" },
          mode: { type: "string", default: "sci" },
          math_mode: { type: "string", default: "direct_typst" },
          language: { type: "string", default: "ch" },
          page_ranges: { type: "string", default: "" },
          render_mode: { type: "string", default: "auto" },
          render_engine: { type: "string", default: "" },
          translation_engine: { type: "string", default: "" },
          glossary_id: { type: "string", default: "" },
          glossary_entries: { type: ["array", "null"], items: { type: "object" }, default: null },
          rule_profile_name: { type: "string", default: "" },
          custom_rules_text: { type: "string", default: "" },
          skip_title_translation: { type: "boolean", default: false },
          reasoning_effort: { type: "string", default: "" },
          context_mode: { type: "string", default: "" },
          glossary_mode: { type: "string", default: "" },
          memory_mode: { type: "string", default: "" },
          temperature: { type: ["number", "null"], default: null },
          top_p: { type: ["number", "null"], default: null },
          max_retries: { type: ["integer", "null"], default: null },
          start_page: { type: ["integer", "null"], default: null },
          end_page: { type: ["integer", "null"], default: null },
          workers: { type: "integer", default: 0 },
          batch_size: { type: "integer", default: 1 },
          compile_workers: { type: "integer", default: 0 },
          timeout_seconds: { type: "integer", default: 1800 },
          ocr_options: { type: ["object", "null"], default: null },
          translation_options: { type: ["object", "null"], default: null },
          render_options: { type: ["object", "null"], default: null },
          idempotency_key: { type: "string", default: "" },
          wait_for_completion: { type: "boolean", default: false },
          wait_timeout_seconds: { type: "integer", default: 180 },
          download_artifacts: { type: ["array", "null"], items: { type: "string" }, default: null },
        },
        required: ["document_id"],
      },
      tier: PermissionTier.WRITE,
      readOnly: false,
      idempotent: true,
    },
    async (args = {}, ctx = null) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.WRITE,
        "retainpdf_translate_document",
      );
      const normalizedId = String(args.document_id || "").trim();
      if (!normalizedId) {
        throw new RetainPdfApiError("document_id is required", { errorCode: "invalid_argument" });
      }
      const caps = await client.getCapabilitiesBestEffort();
      const payload = client.buildJobPayload({
        ...args,
        upload_id: "",
        source_url: "",
        artifact_job_id: "",
        capabilities: caps,
      });
      const job = await client.json(
        "POST",
        `/api/v1/documents/${encodePathSegment(normalizedId)}/translate`,
        { json: payload, idempotencyKey: args.idempotency_key || "" },
      );
      if (!args.wait_for_completion) {
        return job;
      }
      const s = client.getSettings();
      const jobId = job && typeof job === "object" ? String(job.job_id || "") : "";
      const result = { document_id: normalizedId, job };
      if (jobId) {
        const waitTimeout = Number(args.wait_timeout_seconds ?? 180);
        const timeoutSecs = Number(args.timeout_seconds ?? 1800);
        const final = await waitForJobImpl(client, jobId, {
          timeoutSeconds: waitTimeout > 0 ? waitTimeout : timeoutSecs,
          pollIntervalSeconds: s.pollIntervalSeconds,
          compact: true,
          ctx,
        });
        result.final = final;
        if (
          Array.isArray(args.download_artifacts) &&
          args.download_artifacts.length > 0 &&
          final &&
          typeof final === "object" &&
          final.status === "succeeded"
        ) {
          const downloads = [];
          for (const art of args.download_artifacts) {
            downloads.push(await downloadJobArtifact(client, jobId, normalizeArtifactName(art)));
          }
          result.downloads = downloads;
        }
      }
      return result;
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_download_document_media",
      description: "Download a source document's original PDF ('source.pdf'), 'cover', or 'thumbnail'.",
      inputSchema: {
        type: "object",
        properties: {
          document_id: { type: "string" },
          media: { type: "string", default: "source.pdf" },
          output_path: { type: "string", default: "" },
        },
        required: ["document_id"],
      },
      tier: PermissionTier.READ,
      readOnly: true,
      idempotent: true,
    },
    async ({ document_id, media = "source.pdf", output_path = "" } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.READ,
        "retainpdf_download_document_media",
      );
      const normalizedId = String(document_id || "").trim();
      if (!normalizedId) {
        throw new RetainPdfApiError("document_id is required", { errorCode: "invalid_argument" });
      }
      const normMedia = String(media || "source.pdf").trim().toLowerCase();
      const mediaMap = {
        source: ["source.pdf", ".pdf"],
        "source.pdf": ["source.pdf", ".pdf"],
        cover: ["cover", "-cover.jpg"],
        thumbnail: ["thumbnail", "-thumbnail.jpg"],
      };
      if (!(normMedia in mediaMap)) {
        throw new RetainPdfApiError(
          `Invalid media '${media}'; expected 'source.pdf', 'cover', or 'thumbnail'.`,
          { errorCode: "invalid_argument" },
        );
      }
      const [routeLeaf, suffix] = mediaMap[normMedia];
      const dl = await client.downloadStream(
        `/api/v1/documents/${encodePathSegment(normalizedId)}/${routeLeaf}`,
        {
          outputPath: output_path,
          defaultFilename: `${normalizedId}${suffix}`,
        },
      );
      return { document_id: normalizedId, media: routeLeaf, ...dl };
    },
  );
}
