/**
 * Domain G: Documents, direct re-translation, source/cover media, library books, deletions, and collections.
 * Mirrors mcp/retainpdf_mcp/tools/library.py 100%.
 */

import { RetainPdfApiError, encodePathSegment } from "../client.mjs";
import { downloadJobArtifact, normalizeArtifactName, registerTool } from "../helpers.mjs";
import {
  PermissionTier,
  confirmationRequiredResponse,
  requirePermission,
} from "../permissions.mjs";
import { waitForJobImpl } from "./jobs.mjs";

export function registerLibraryTools(server, client, registry) {
  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_list_documents",
      description:
        "List documents in the local library, filtered by reading_status, tag, collection_id, or job_id. When query is non-empty, applies a client-side case-insensitive substring filter over title, source_filename, doi, and tags.",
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
      description: "Read a document record and its active_job_id metadata.",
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
      name: "retainpdf_update_document",
      description:
        "Update document title, reading_status ('unread'|'reading'|'done'), or replace tags.",
      inputSchema: {
        type: "object",
        properties: {
          document_id: { type: "string" },
          title: { type: ["string", "null"], default: null },
          reading_status: { type: ["string", "null"], default: null },
          tags: { type: ["array", "null"], items: { type: "string" }, default: null },
          idempotency_key: { type: "string", default: "" },
        },
        required: ["document_id"],
      },
      tier: PermissionTier.WRITE,
      readOnly: false,
      idempotent: true,
    },
    async ({
      document_id,
      title = null,
      reading_status = null,
      tags = null,
      idempotency_key = "",
    } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.WRITE,
        "retainpdf_update_document",
      );
      const normalizedId = String(document_id || "").trim();
      if (!normalizedId) {
        throw new RetainPdfApiError("document_id is required", { errorCode: "invalid_argument" });
      }
      const body = {};
      if (title !== null && title !== undefined) {
        body.title = title;
      }
      if (reading_status !== null && reading_status !== undefined) {
        const normStatus = String(reading_status).trim().toLowerCase();
        if (!["unread", "reading", "done"].includes(normStatus)) {
          throw new RetainPdfApiError(
            `Invalid reading_status '${reading_status}'; expected 'unread', 'reading', or 'done'.`,
            { errorCode: "invalid_argument" },
          );
        }
        body.reading_status = normStatus;
      }
      if (tags !== null && tags !== undefined) {
        body.tags = (Array.isArray(tags) ? tags : []).map((t) => String(t).trim()).filter(Boolean);
      }
      if (Object.keys(body).length === 0) {
        throw new RetainPdfApiError(
          "At least one of title, reading_status, or tags must be provided.",
          { errorCode: "invalid_argument" },
        );
      }
      return await client.json("PATCH", `/api/v1/documents/${encodePathSegment(normalizedId)}`, {
        json: body,
        idempotencyKey: idempotency_key,
      });
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_translate_document",
      description:
        "Start a new translation job directly for an existing library document without re-uploading its PDF.",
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
      description: "Download a library document's source PDF ('source.pdf'), 'cover', or 'thumbnail'.",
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

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_delete_document_or_books",
      description:
        "Permanently delete a document (with all its jobs/uploads) or one/more library book jobs. Requires confirm=true. When confirm=false, inspects favorites protection and returns a dry-run preview.",
      inputSchema: {
        type: "object",
        properties: {
          document_id: { type: "string", default: "" },
          job_id: { type: "string", default: "" },
          job_ids: { type: ["array", "null"], items: { type: "string" }, default: null },
          force: { type: "boolean", default: false },
          confirm: { type: "boolean", default: false },
        },
      },
      tier: PermissionTier.DESTRUCTIVE,
      readOnly: false,
      destructive: true,
    },
    async ({ document_id = "", job_id = "", job_ids = null, force = false, confirm = false } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.DESTRUCTIVE,
        "retainpdf_delete_document_or_books",
      );
      const docId = String(document_id || "").trim();
      const singleJob = String(job_id || "").trim();
      const batchJobs = (Array.isArray(job_ids) ? job_ids : [])
        .map((j) => String(j).trim())
        .filter(Boolean);

      const provided = [Boolean(docId), Boolean(singleJob), batchJobs.length > 0].filter(Boolean).length;
      if (provided !== 1) {
        throw new RetainPdfApiError("Provide exactly one of document_id, job_id, or job_ids.", {
          errorCode: "invalid_argument",
        });
      }

      if (!confirm) {
        const warnings = [];
        const target = { force: Boolean(force) };
        let impact;
        if (docId) {
          target.document_id = docId;
          try {
            const favs = await client.json("GET", "/api/v1/favorites", {
              params: { document_id: docId },
            });
            const favList = favs && typeof favs === "object" && Array.isArray(favs.favorites) ? favs.favorites : [];
            target.favorites_count = favList.length;
            if (favList.length > 0) {
              warnings.push(
                `Document has ${favList.length} favorite(s); server will reject deletion with HTTP 409 unless favorites are removed first.`,
              );
            }
          } catch {
            // Best-effort favorites check.
          }
          impact = "Permanently deletes the document record, its associated jobs, uploads, and disk files.";
        } else if (batchJobs.length > 0) {
          target.job_ids = batchJobs;
          impact = `Permanently deletes ${batchJobs.length} library book job(s) and their disk artifacts.`;
        } else {
          target.job_id = singleJob;
          impact = "Permanently deletes this library book job, child OCR jobs, and disk artifacts.";
        }

        if (force) {
          warnings.push("force=true will cancel/remove running jobs immediately.");
        }
        return confirmationRequiredResponse({
          operation: "delete_document_or_books",
          target,
          impact,
          warnings: warnings.length > 0 ? warnings : null,
        });
      }

      if (docId) {
        return await client.json("DELETE", `/api/v1/documents/${encodePathSegment(docId)}`, {
          params: force ? { force: "true" } : null,
        });
      }
      if (batchJobs.length > 0) {
        return await client.json("POST", "/api/v1/library/books/delete", {
          json: { ids: batchJobs, force: Boolean(force) },
        });
      }
      return await client.json("DELETE", `/api/v1/library/books/${encodePathSegment(singleJob)}`, {
        params: force ? { force: "true" } : null,
      });
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_list_library_books",
      description: "List processed library books or inspect a single book when job_id is given.",
      inputSchema: {
        type: "object",
        properties: {
          limit: { type: "integer", default: 20 },
          offset: { type: "integer", default: 0 },
          query: { type: "string", default: "" },
          status: { type: "string", default: "" },
          provider: { type: "string", default: "" },
          job_ids: {
            anyOf: [{ type: "array", items: { type: "string" } }, { type: "string" }, { type: "null" }],
            default: null,
          },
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
      status = "",
      provider = "",
      job_ids = null,
      job_id = "",
    } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.READ,
        "retainpdf_list_library_books",
      );
      const single = String(job_id || "").trim();
      if (single) {
        return await client.json("GET", `/api/v1/library/books/${encodePathSegment(single)}`);
      }
      const params = {
        limit: Math.max(1, Math.min(Math.trunc(Number(limit)), 100)),
        offset: Math.max(0, Math.trunc(Number(offset))),
      };
      for (const [k, v] of [
        ["q", query],
        ["status", status],
        ["provider", provider],
      ]) {
        if (String(v || "").trim()) {
          params[k] = String(v).trim();
        }
      }
      if (Array.isArray(job_ids)) {
        const joined = job_ids.map((j) => String(j).trim()).filter(Boolean).join(",");
        if (joined) {
          params.job_ids = joined;
        }
      } else if (typeof job_ids === "string" && job_ids.trim()) {
        params.job_ids = job_ids.trim();
      }
      return await client.json("GET", "/api/v1/library/books", { params });
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_manage_collections",
      description:
        "Manage library collections (folders). action: 'list' [R], 'create' [W], 'update' [W], 'delete' [D, requires confirm=true], 'add_documents' [W], or 'remove_document' [W].",
      inputSchema: {
        type: "object",
        properties: {
          action: { type: "string" },
          collection_id: { type: "string", default: "" },
          name: { type: "string", default: "" },
          parent_id: { type: ["string", "null"], default: null },
          sort_order: { type: ["integer", "null"], default: null },
          document_id: { type: "string", default: "" },
          document_ids: { type: ["array", "null"], items: { type: "string" }, default: null },
          confirm: { type: "boolean", default: false },
        },
        required: ["action"],
      },
      tier: PermissionTier.DESTRUCTIVE,
      readOnly: false,
      destructive: true,
      hasReadActions: true,
    },
    async ({
      action,
      collection_id = "",
      name = "",
      parent_id = null,
      sort_order = null,
      document_id = "",
      document_ids = null,
      confirm = false,
    } = {}) => {
      const act = String(action || "").trim().toLowerCase();
      const profile = client.getSettings().permissionProfile;

      if (act === "list") {
        requirePermission(profile, PermissionTier.READ, "retainpdf_manage_collections", {
          action: "list",
        });
        return await client.json("GET", "/api/v1/collections");
      }

      if (act === "create") {
        requirePermission(profile, PermissionTier.WRITE, "retainpdf_manage_collections", {
          action: "create",
        });
        const normName = String(name || "").trim();
        if (!normName) {
          throw new RetainPdfApiError("name is required for action='create'", {
            errorCode: "invalid_argument",
          });
        }
        const body = { name: normName };
        if (parent_id !== null && parent_id !== undefined) {
          body.parent_id = parent_id;
        }
        return await client.json("POST", "/api/v1/collections", { json: body });
      }

      const cid = String(collection_id || "").trim();
      if (!cid) {
        throw new RetainPdfApiError(`collection_id is required for action='${act}'`, {
          errorCode: "invalid_argument",
        });
      }
      const encodedCid = encodePathSegment(cid);

      if (act === "update") {
        requirePermission(profile, PermissionTier.WRITE, "retainpdf_manage_collections", {
          action: "update",
        });
        const body = {};
        if (String(name || "").trim()) {
          body.name = String(name).trim();
        }
        if (sort_order !== null && sort_order !== undefined) {
          body.sort_order = Math.trunc(Number(sort_order));
        }
        if (Object.keys(body).length === 0) {
          throw new RetainPdfApiError("Provide name and/or sort_order for action='update'.", {
            errorCode: "invalid_argument",
          });
        }
        return await client.json("PATCH", `/api/v1/collections/${encodedCid}`, { json: body });
      }

      if (act === "delete") {
        requirePermission(profile, PermissionTier.DESTRUCTIVE, "retainpdf_manage_collections", {
          action: "delete",
        });
        if (!confirm) {
          return confirmationRequiredResponse({
            operation: "delete_collection",
            target: { collection_id: cid },
            impact: "Deletes the collection folder (documents inside are NOT deleted).",
          });
        }
        return await client.json("DELETE", `/api/v1/collections/${encodedCid}`);
      }

      if (act === "add_documents") {
        requirePermission(profile, PermissionTier.WRITE, "retainpdf_manage_collections", {
          action: "add_documents",
        });
        const ids = (Array.isArray(document_ids) ? document_ids : [])
          .map((d) => String(d).trim())
          .filter(Boolean);
        if (String(document_id || "").trim()) {
          ids.push(String(document_id).trim());
        }
        if (ids.length === 0) {
          throw new RetainPdfApiError(
            "document_ids (or document_id) is required for action='add_documents'.",
            { errorCode: "invalid_argument" },
          );
        }
        return await client.json("POST", `/api/v1/collections/${encodedCid}/documents`, {
          json: { document_ids: ids },
        });
      }

      if (act === "remove_document") {
        requirePermission(profile, PermissionTier.WRITE, "retainpdf_manage_collections", {
          action: "remove_document",
        });
        const did = String(document_id || "").trim();
        if (!did) {
          throw new RetainPdfApiError("document_id is required for action='remove_document'.", {
            errorCode: "invalid_argument",
          });
        }
        return await client.json(
          "DELETE",
          `/api/v1/collections/${encodedCid}/documents/${encodePathSegment(did)}`,
        );
      }

      throw new RetainPdfApiError(
        `Unsupported collection action '${action}'; expected list, create, update, delete, add_documents, or remove_document.`,
        { errorCode: "invalid_action" },
      );
    },
  );
}
