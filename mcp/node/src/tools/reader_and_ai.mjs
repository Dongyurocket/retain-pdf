/**
 * Domain H: Cross-book FTS5 search, favorites + image assets, reader AI Q&A, and conversations.
 * Mirrors mcp/retainpdf_mcp/tools/reader_and_ai.py 100%.
 */

import fs from "node:fs";

import { RetainPdfApiError, encodePathSegment, guessMimeType } from "../client.mjs";
import { expandUserPath, rejectSafeStorageValue } from "../config.mjs";
import { registerTool } from "../helpers.mjs";
import {
  PermissionTier,
  confirmationRequiredResponse,
  requirePermission,
} from "../permissions.mjs";

async function uploadAsset(client, assetFilePath) {
  const source = expandUserPath(assetFilePath);
  if (!source || !fs.existsSync(source) || !fs.statSync(source).isFile()) {
    throw new RetainPdfApiError(`Asset file does not exist: ${source || assetFilePath}`, {
      errorCode: "file_not_found",
    });
  }
  return await client.uploadMultipart("/api/v1/assets", {
    fileField: "file",
    filePath: source,
    contentType: guessMimeType(source),
    fields: {},
  });
}

export function registerReaderAndAiTools(server, client, registry) {
  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_search",
      description:
        "Full-text FTS5 bilingual search across the library (or one document_id), returning anchored snippets.",
      inputSchema: {
        type: "object",
        properties: {
          query: { type: "string" },
          limit: { type: "integer", default: 20 },
          document_id: { type: "string", default: "" },
        },
        required: ["query"],
      },
      tier: PermissionTier.READ,
      readOnly: true,
      idempotent: true,
    },
    async ({ query, limit = 20, document_id = "" } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.READ,
        "retainpdf_search",
      );
      const q = String(query || "").trim();
      if (!q) {
        throw new RetainPdfApiError("query is required", { errorCode: "invalid_argument" });
      }
      const params = {
        q,
        limit: Math.max(1, Math.min(Math.trunc(Number(limit)), 100)),
      };
      if (String(document_id || "").trim()) {
        params.document_id = String(document_id).trim();
      }
      return await client.json("GET", "/api/v1/search", { params });
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_manage_favorites",
      description:
        "Manage anchored favorites/excerpts and content-addressed screenshot assets. action: 'list' [R], 'create' [W], 'update' [W], 'delete' [D, confirm=true], 'upload_asset' [W], or 'download_asset' [R].",
      inputSchema: {
        type: "object",
        properties: {
          action: { type: "string" },
          favorite_id: { type: "string", default: "" },
          document_id: { type: "string", default: "" },
          job_id: { type: "string", default: "" },
          page_idx: { type: ["integer", "null"], default: null },
          block_id: { type: "string", default: "" },
          char_start: { type: ["integer", "null"], default: null },
          char_end: { type: ["integer", "null"], default: null },
          kind: { type: "string", default: "" },
          quote_text: { type: "string", default: "" },
          translated_quote_text: { type: "string", default: "" },
          note: { type: ["string", "null"], default: null },
          asset_id: { type: "string", default: "" },
          asset_file_path: { type: "string", default: "" },
          rect_json: { type: "string", default: "" },
          output_path: { type: "string", default: "" },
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
      favorite_id = "",
      document_id = "",
      job_id = "",
      page_idx = null,
      block_id = "",
      char_start = null,
      char_end = null,
      kind = "",
      quote_text = "",
      translated_quote_text = "",
      note = null,
      asset_id = "",
      asset_file_path = "",
      rect_json = "",
      output_path = "",
      confirm = false,
    } = {}) => {
      const act = String(action || "").trim().toLowerCase();
      const profile = client.getSettings().permissionProfile;

      if (act === "list") {
        requirePermission(profile, PermissionTier.READ, "retainpdf_manage_favorites", {
          action: "list",
        });
        const params = String(document_id || "").trim()
          ? { document_id: String(document_id).trim() }
          : null;
        return await client.json("GET", "/api/v1/favorites", { params });
      }

      if (act === "upload_asset") {
        requirePermission(profile, PermissionTier.WRITE, "retainpdf_manage_favorites", {
          action: "upload_asset",
        });
        if (!String(asset_file_path || "").trim()) {
          throw new RetainPdfApiError(
            "asset_file_path is required for action='upload_asset'.",
            { errorCode: "invalid_argument" },
          );
        }
        return await uploadAsset(client, asset_file_path);
      }

      if (act === "download_asset") {
        requirePermission(profile, PermissionTier.READ, "retainpdf_manage_favorites", {
          action: "download_asset",
        });
        const aid = String(asset_id || "").trim();
        if (!aid) {
          throw new RetainPdfApiError("asset_id is required for action='download_asset'.", {
            errorCode: "invalid_argument",
          });
        }
        const dl = await client.downloadStream(`/api/v1/assets/${encodePathSegment(aid)}`, {
          outputPath: output_path,
          defaultFilename: `asset-${aid}`,
        });
        return { asset_id: aid, ...dl };
      }

      if (act === "create") {
        requirePermission(profile, PermissionTier.WRITE, "retainpdf_manage_favorites", {
          action: "create",
        });
        const normDocId = String(document_id || "").trim();
        const normJobId = String(job_id || "").trim();
        if (!normDocId && !normJobId) {
          throw new RetainPdfApiError(
            "Either document_id or job_id is required for action='create'.",
            { errorCode: "invalid_argument" },
          );
        }
        if (page_idx === null || page_idx === undefined || !String(quote_text || "").trim()) {
          throw new RetainPdfApiError(
            "page_idx and non-empty quote_text are required for action='create'.",
            { errorCode: "invalid_argument" },
          );
        }
        let resolvedAssetId = String(asset_id || "").trim();
        if (!resolvedAssetId && String(asset_file_path || "").trim()) {
          const uploaded = await uploadAsset(client, asset_file_path);
          if (uploaded && typeof uploaded === "object") {
            resolvedAssetId = String(uploaded.asset_id || "").trim();
          }
        }

        const body = {
          document_id: normDocId,
          page_idx: Math.trunc(Number(page_idx)),
          block_id: String(block_id || "").trim(),
          quote_text,
        };
        if (normJobId) {
          body.job_id = normJobId;
        }
        if (char_start !== null && char_start !== undefined) {
          body.char_start = Math.trunc(Number(char_start));
        }
        if (char_end !== null && char_end !== undefined) {
          body.char_end = Math.trunc(Number(char_end));
        }
        if (String(kind || "").trim()) {
          body.kind = String(kind).trim();
        }
        if (String(translated_quote_text || "").trim()) {
          body.translated_quote_text = translated_quote_text;
        }
        if (note !== null && note !== undefined) {
          body.note = note;
        }
        if (resolvedAssetId) {
          body.asset_id = resolvedAssetId;
        }
        if (String(rect_json || "").trim()) {
          body.rect_json = rect_json;
        }
        return await client.json("POST", "/api/v1/favorites", { json: body });
      }

      const fid = String(favorite_id || "").trim();
      if (!fid) {
        throw new RetainPdfApiError(`favorite_id is required for action='${act}'.`, {
          errorCode: "invalid_argument",
        });
      }
      const encodedFid = encodePathSegment(fid);

      if (act === "update") {
        requirePermission(profile, PermissionTier.WRITE, "retainpdf_manage_favorites", {
          action: "update",
        });
        if (note === null || note === undefined) {
          throw new RetainPdfApiError(
            "note is required for action='update' (pass empty string '' to clear the note).",
            { errorCode: "invalid_argument" },
          );
        }
        return await client.json("PATCH", `/api/v1/favorites/${encodedFid}`, { json: { note } });
      }

      if (act === "delete") {
        requirePermission(profile, PermissionTier.DESTRUCTIVE, "retainpdf_manage_favorites", {
          action: "delete",
        });
        if (!confirm) {
          return confirmationRequiredResponse({
            operation: "delete_favorite",
            target: { favorite_id: fid },
            impact: "Permanently deletes this saved favorite/excerpt.",
          });
        }
        return await client.json("DELETE", `/api/v1/favorites/${encodedFid}`);
      }

      throw new RetainPdfApiError(
        `Unsupported favorites action '${action}'; expected list, create, update, delete, upload_asset, or download_asset.`,
        { errorCode: "invalid_action" },
      );
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_reader_chat",
      description:
        "Ask a grounded question about a translated document (or the full library) via POST /api/v1/ai/ask. When no explicit llm_api_key is configured, omits it so the local retainpdf-ai service reuses desktop credentials.",
      inputSchema: {
        type: "object",
        properties: {
          job_id: { type: "string", default: "" },
          message: { type: "string", default: "" },
          page: { type: ["integer", "null"], default: null },
          history: { type: ["array", "null"], items: { type: "object" }, default: null },
          document_id: { type: "string", default: "" },
          conversation_id: { type: "string", default: "" },
          force_compress: { type: "boolean", default: false },
          llm_model: { type: "string", default: "" },
          llm_base_url: { type: "string", default: "" },
          llm_url: { type: "string", default: "" },
          llm_api_key: { type: "string", default: "" },
          parent_id: { type: "string", default: "" },
          regenerate: { type: "boolean", default: false },
        },
      },
      tier: PermissionTier.READ,
      readOnly: true,
      openWorld: true,
    },
    async ({
      job_id = "",
      message = "",
      page = null,
      document_id = "",
      conversation_id = "",
      force_compress = false,
      llm_model = "",
      llm_base_url = "",
      llm_url = "",
      llm_api_key = "",
      parent_id = "",
      regenerate = false,
    } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.READ,
        "retainpdf_reader_chat",
      );
      rejectSafeStorageValue(llm_api_key, "llm_api_key");

      const s = client.getSettings();
      let question = String(message || "").trim();
      if (!question) {
        throw new RetainPdfApiError("message is required", { errorCode: "invalid_argument" });
      }
      if (page !== null && page !== undefined && Math.trunc(Number(page)) > 0) {
        question = `（参考第 ${Math.trunc(Number(page))} 页）\n${question}`;
      }

      const body = {
        question,
        stream: false,
      };
      if (force_compress) {
        body.force_compress = true;
      }
      if (regenerate) {
        body.regenerate = true;
      }
      if (String(parent_id || "").trim()) {
        body.parent_id = String(parent_id).trim();
      }

      const effModel = String(llm_model || "").trim() || s.deepseekModel;
      const effKey = String(llm_api_key || "").trim() || s.deepseekApiKey;
      const effBase = String(llm_base_url || "").trim() || s.deepseekBaseUrl;
      const effUrl = String(llm_url || "").trim();
      if (effModel) {
        body.llm_model = effModel;
      }
      if (effKey) {
        body.llm_api_key = effKey;
      }
      if (effBase) {
        body.llm_base_url = effBase.replace(/\/+$/, "");
      }
      if (effUrl) {
        body.llm_url = effUrl;
      }

      if (String(job_id || "").trim()) {
        body.job_id = String(job_id).trim();
      }
      if (String(document_id || "").trim()) {
        body.document_id = String(document_id).trim();
      }
      if (String(conversation_id || "").trim()) {
        body.conversation_id = String(conversation_id).trim();
      }

      return await client.json("POST", "/api/v1/ai/ask", { json: body });
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_manage_conversations",
      description:
        "Manage AI Q&A conversation threads and message history. action: 'list' [R], 'create' [W], 'get' [R], 'update' [W], 'delete' [D, confirm=true], or 'append_message' [W].",
      inputSchema: {
        type: "object",
        properties: {
          action: { type: "string" },
          conversation_id: { type: "string", default: "" },
          document_id: { type: "string", default: "" },
          title: { type: "string", default: "" },
          head_id: { type: "string", default: "" },
          limit: { type: "integer", default: 50 },
          offset: { type: "integer", default: 0 },
          role: { type: "string", default: "" },
          content: { type: "string", default: "" },
          citations_json: { type: "string", default: "" },
          tool_trace_json: { type: "string", default: "" },
          model: { type: "string", default: "" },
          parent_id: { type: "string", default: "" },
          message_id: { type: "string", default: "" },
          set_head: { type: "boolean", default: true },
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
      conversation_id = "",
      document_id = "",
      title = "",
      head_id = "",
      limit = 50,
      offset = 0,
      role = "",
      content = "",
      citations_json = "",
      tool_trace_json = "",
      model = "",
      parent_id = "",
      message_id = "",
      set_head = true,
      confirm = false,
    } = {}) => {
      const act = String(action || "").trim().toLowerCase();
      const profile = client.getSettings().permissionProfile;

      if (act === "list") {
        requirePermission(profile, PermissionTier.READ, "retainpdf_manage_conversations", {
          action: "list",
        });
        const params = {
          limit: Math.max(1, Math.min(Math.trunc(Number(limit)), 200)),
          offset: Math.max(0, Math.trunc(Number(offset))),
        };
        if (String(document_id || "").trim()) {
          params.document_id = String(document_id).trim();
        }
        return await client.json("GET", "/api/v1/ai/conversations", { params });
      }

      if (act === "create") {
        requirePermission(profile, PermissionTier.WRITE, "retainpdf_manage_conversations", {
          action: "create",
        });
        const body = {
          title: String(title || "").trim(),
          document_id: String(document_id || "").trim(),
        };
        return await client.json("POST", "/api/v1/ai/conversations", { json: body });
      }

      const cid = String(conversation_id || "").trim();
      if (!cid) {
        throw new RetainPdfApiError(`conversation_id is required for action='${act}'.`, {
          errorCode: "invalid_argument",
        });
      }
      const encodedCid = encodePathSegment(cid);

      if (act === "get") {
        requirePermission(profile, PermissionTier.READ, "retainpdf_manage_conversations", {
          action: "get",
        });
        return await client.json("GET", `/api/v1/ai/conversations/${encodedCid}`);
      }

      if (act === "update") {
        requirePermission(profile, PermissionTier.WRITE, "retainpdf_manage_conversations", {
          action: "update",
        });
        const body = {};
        if (String(title || "").trim()) {
          body.title = String(title).trim();
        }
        if (String(head_id || "").trim()) {
          body.head_id = String(head_id).trim();
        }
        if (Object.keys(body).length === 0) {
          throw new RetainPdfApiError("Provide title and/or head_id for action='update'.", {
            errorCode: "invalid_argument",
          });
        }
        return await client.json("PATCH", `/api/v1/ai/conversations/${encodedCid}`, { json: body });
      }

      if (act === "delete") {
        requirePermission(profile, PermissionTier.DESTRUCTIVE, "retainpdf_manage_conversations", {
          action: "delete",
        });
        if (!confirm) {
          return confirmationRequiredResponse({
            operation: "delete_conversation",
            target: { conversation_id: cid },
            impact: "Permanently deletes this AI conversation and all its messages.",
          });
        }
        return await client.json("DELETE", `/api/v1/ai/conversations/${encodedCid}`);
      }

      if (act === "append_message") {
        requirePermission(profile, PermissionTier.WRITE, "retainpdf_manage_conversations", {
          action: "append_message",
        });
        const normRole = String(role || "").trim();
        if (!normRole || !String(content || "").trim()) {
          throw new RetainPdfApiError("role and content are required for action='append_message'.", {
            errorCode: "invalid_argument",
          });
        }
        const body = {
          role: normRole,
          content,
          set_head: Boolean(set_head),
        };
        for (const [k, v] of [
          ["citations_json", citations_json],
          ["tool_trace_json", tool_trace_json],
          ["model", model],
          ["parent_id", parent_id],
          ["message_id", message_id],
        ]) {
          if (String(v || "").trim()) {
            body[k] = v;
          }
        }
        return await client.json("POST", `/api/v1/ai/conversations/${encodedCid}/messages`, {
          json: body,
        });
      }

      throw new RetainPdfApiError(
        `Unsupported conversation action '${action}'; expected list, create, get, update, delete, or append_message.`,
        { errorCode: "invalid_action" },
      );
    },
  );
}
