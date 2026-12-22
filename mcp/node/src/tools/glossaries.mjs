/**
 * Domain F: Translation glossary CRUD, CSV/XLSX import parsing, and CSV export.
 * Mirrors mcp/retainpdf_mcp/tools/glossaries.py 100%.
 */

import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";

import { RetainPdfApiError, encodePathSegment } from "../client.mjs";
import { expandUserPath } from "../config.mjs";
import { registerTool } from "../helpers.mjs";
import {
  PermissionTier,
  confirmationRequiredResponse,
  requirePermission,
} from "../permissions.mjs";

function sanitizeGlossaryEntries(entries) {
  const cleaned = [];
  if (!Array.isArray(entries)) {
    return cleaned;
  }
  for (const entry of entries) {
    if (!entry || typeof entry !== "object") {
      continue;
    }
    const source = String(entry.source || "").trim();
    if (!source) {
      continue;
    }
    const item = { source };
    for (const key of ["target", "note", "level", "match_mode", "context"]) {
      if (key in entry && entry[key] !== null && entry[key] !== undefined) {
        item[key] = String(entry[key]);
      }
    }
    cleaned.push(item);
  }
  return cleaned;
}

export function registerGlossaryTools(server, client, registry) {
  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_list_glossaries",
      description: "List translation glossaries stored by the local RetainPDF service.",
      inputSchema: {
        type: "object",
        properties: {
          enabled: { type: ["boolean", "null"], default: null },
          source_lang: { type: "string", default: "" },
          target_lang: { type: "string", default: "" },
          query: { type: "string", default: "" },
        },
      },
      tier: PermissionTier.READ,
      readOnly: true,
      idempotent: true,
    },
    async ({ enabled = null, source_lang = "", target_lang = "", query = "" } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.READ,
        "retainpdf_list_glossaries",
      );
      const params = {};
      if (enabled !== null && enabled !== undefined) {
        params.enabled = String(Boolean(enabled)).toLowerCase();
      }
      for (const [k, v] of [
        ["source_lang", source_lang],
        ["target_lang", target_lang],
        ["q", query],
      ]) {
        if (String(v || "").trim()) {
          params[k] = String(v).trim();
        }
      }
      return await client.json("GET", "/api/v1/glossaries", {
        params: Object.keys(params).length > 0 ? params : null,
      });
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_get_glossary",
      description: "Read one translation glossary and all its entries.",
      inputSchema: {
        type: "object",
        properties: {
          glossary_id: { type: "string" },
        },
        required: ["glossary_id"],
      },
      tier: PermissionTier.READ,
      readOnly: true,
      idempotent: true,
    },
    async ({ glossary_id } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.READ,
        "retainpdf_get_glossary",
      );
      const normalizedId = String(glossary_id || "").trim();
      if (!normalizedId) {
        throw new RetainPdfApiError("glossary_id is required", { errorCode: "invalid_argument" });
      }
      return await client.json("GET", `/api/v1/glossaries/${encodePathSegment(normalizedId)}`);
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_upsert_glossary",
      description:
        "Create, update, or import a translation glossary. Supports inline entries, csv_text, or local csv_file_path / xlsx_file_path (parsed via server parse endpoints). mode: 'auto' (update if glossary_id else create), 'create', 'update', or 'import'.",
      inputSchema: {
        type: "object",
        properties: {
          name: { type: "string" },
          entries: { type: ["array", "null"], items: { type: "object" }, default: null },
          glossary_id: { type: "string", default: "" },
          mode: { type: "string", default: "auto" },
          description: { type: ["string", "null"], default: null },
          source_lang: { type: ["string", "null"], default: null },
          target_lang: { type: ["string", "null"], default: null },
          enabled: { type: ["boolean", "null"], default: null },
          expected_updated_at: { type: ["string", "null"], default: null },
          csv_text: { type: "string", default: "" },
          csv_file_path: { type: "string", default: "" },
          xlsx_file_path: { type: "string", default: "" },
          idempotency_key: { type: "string", default: "" },
        },
        required: ["name"],
      },
      tier: PermissionTier.WRITE,
      readOnly: false,
      idempotent: true,
    },
    async ({
      name,
      entries = null,
      glossary_id = "",
      mode = "auto",
      description = null,
      source_lang = null,
      target_lang = null,
      enabled = null,
      expected_updated_at = null,
      csv_text = "",
      csv_file_path = "",
      xlsx_file_path = "",
      idempotency_key = "",
    } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.WRITE,
        "retainpdf_upsert_glossary",
      );
      const normName = String(name || "").trim();
      if (!normName) {
        throw new RetainPdfApiError("name is required", { errorCode: "invalid_argument" });
      }
      const normMode = String(mode || "auto").trim().toLowerCase();
      if (!["auto", "create", "update", "import"].includes(normMode)) {
        throw new RetainPdfApiError(
          `Invalid mode '${mode}'; expected 'auto', 'create', 'update', or 'import'.`,
          { errorCode: "invalid_argument" },
        );
      }

      const parsedEntries = [];
      if (String(csv_file_path || "").trim()) {
        const src = expandUserPath(csv_file_path);
        if (!fs.existsSync(src) || !fs.statSync(src).isFile()) {
          throw new RetainPdfApiError(`CSV file does not exist: ${src}`, {
            errorCode: "file_not_found",
          });
        }
        const text = fs.readFileSync(src, "utf8").replace(/^\uFEFF/, "");
        const parsed = await client.json("POST", "/api/v1/glossaries/parse-csv", {
          json: { csv_text: text },
        });
        if (parsed && typeof parsed === "object" && Array.isArray(parsed.entries)) {
          parsedEntries.push(...parsed.entries);
        }
      } else if (String(xlsx_file_path || "").trim()) {
        const src = expandUserPath(xlsx_file_path);
        if (!fs.existsSync(src) || !fs.statSync(src).isFile()) {
          throw new RetainPdfApiError(`XLSX file does not exist: ${src}`, {
            errorCode: "file_not_found",
          });
        }
        const encodedB64 = fs.readFileSync(src).toString("base64");
        const parsed = await client.json("POST", "/api/v1/glossaries/parse-xlsx", {
          json: { file_name: path.basename(src), content_base64: encodedB64 },
        });
        if (parsed && typeof parsed === "object" && Array.isArray(parsed.entries)) {
          parsedEntries.push(...parsed.entries);
        }
      } else if (String(csv_text || "").trim()) {
        const parsed = await client.json("POST", "/api/v1/glossaries/parse-csv", {
          json: { csv_text },
        });
        if (parsed && typeof parsed === "object" && Array.isArray(parsed.entries)) {
          parsedEntries.push(...parsed.entries);
        }
      }

      if (Array.isArray(entries) && entries.length > 0) {
        parsedEntries.push(...entries);
      }

      const finalEntries = sanitizeGlossaryEntries(parsedEntries);
      const normId = String(glossary_id || "").trim();

      const body = {
        name: normName,
        entries: finalEntries,
      };
      if (normId) {
        body.glossary_id = normId;
      }
      if (description !== null && description !== undefined) {
        body.description = description;
      }
      if (source_lang !== null && source_lang !== undefined) {
        body.source_lang = source_lang;
      }
      if (target_lang !== null && target_lang !== undefined) {
        body.target_lang = target_lang;
      }
      if (enabled !== null && enabled !== undefined) {
        body.enabled = Boolean(enabled);
      }
      if (expected_updated_at !== null && expected_updated_at !== undefined) {
        body.expected_updated_at = expected_updated_at;
      }

      if (normMode === "import") {
        return await client.json("POST", "/api/v1/glossaries/import", {
          json: body,
          idempotencyKey: idempotency_key,
        });
      }
      if (normMode === "update" || (normMode === "auto" && normId)) {
        if (!normId) {
          throw new RetainPdfApiError("glossary_id is required when mode='update'.", {
            errorCode: "invalid_argument",
          });
        }
        return await client.json("PUT", `/api/v1/glossaries/${encodePathSegment(normId)}`, {
          json: body,
          idempotencyKey: idempotency_key,
        });
      }
      return await client.json("POST", "/api/v1/glossaries", {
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
      name: "retainpdf_export_glossary",
      description: "Export a glossary as UTF-8 CSV text or save it to output_path.",
      inputSchema: {
        type: "object",
        properties: {
          glossary_id: { type: "string" },
          output_path: { type: "string", default: "" },
        },
        required: ["glossary_id"],
      },
      tier: PermissionTier.READ,
      readOnly: true,
      idempotent: true,
    },
    async ({ glossary_id, output_path = "" } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.READ,
        "retainpdf_export_glossary",
      );
      const normalizedId = String(glossary_id || "").trim();
      if (!normalizedId) {
        throw new RetainPdfApiError("glossary_id is required", { errorCode: "invalid_argument" });
      }
      const response = await client.request(
        "GET",
        `/api/v1/glossaries/${encodePathSegment(normalizedId)}/export.csv`,
      );
      if (response.status >= 400) {
        await client.unwrap(response);
      }
      const csvBytes = Buffer.from(await response.arrayBuffer());
      if (String(output_path || "").trim()) {
        const dest = expandUserPath(output_path);
        fs.mkdirSync(path.dirname(dest), { recursive: true });
        fs.writeFileSync(dest, csvBytes);
        return {
          glossary_id: normalizedId,
          path: dest,
          bytes: csvBytes.length,
          sha256: crypto.createHash("sha256").update(csvBytes).digest("hex"),
        };
      }
      const text = csvBytes.toString("utf8").replace(/^\uFEFF/, "");
      return {
        glossary_id: normalizedId,
        csv_text: text,
        characters: text.length,
      };
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_delete_glossary",
      description:
        "Permanently delete a glossary. Requires confirm=true; confirm=false returns a dry-run preview.",
      inputSchema: {
        type: "object",
        properties: {
          glossary_id: { type: "string" },
          confirm: { type: "boolean", default: false },
        },
        required: ["glossary_id"],
      },
      tier: PermissionTier.DESTRUCTIVE,
      readOnly: false,
      destructive: true,
    },
    async ({ glossary_id, confirm = false } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.DESTRUCTIVE,
        "retainpdf_delete_glossary",
      );
      const normalizedId = String(glossary_id || "").trim();
      if (!normalizedId) {
        throw new RetainPdfApiError("glossary_id is required", { errorCode: "invalid_argument" });
      }

      if (!confirm) {
        const preview = { glossary_id: normalizedId };
        try {
          const detail = await client.json(
            "GET",
            `/api/v1/glossaries/${encodePathSegment(normalizedId)}`,
          );
          if (detail && typeof detail === "object") {
            preview.name = detail.name ?? null;
            preview.entry_count = detail.entry_count ?? null;
          }
        } catch {
          // Best-effort preview metadata.
        }
        return confirmationRequiredResponse({
          operation: "delete_glossary",
          target: preview,
          impact: "Permanently deletes this glossary and all its entries from the local database.",
        });
      }

      return await client.json("DELETE", `/api/v1/glossaries/${encodePathSegment(normalizedId)}`);
    },
  );
}
