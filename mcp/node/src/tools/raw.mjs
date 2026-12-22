/**
 * Optional gated escape hatch: retainpdf_api_request (strictly /api/v1/*, profile=full + allow_raw_api=true).
 * Mirrors mcp/retainpdf_mcp/tools/raw.py 100%.
 */

import { RetainPdfApiError } from "../client.mjs";
import { redactSecrets, rejectSafeStorageValue } from "../config.mjs";
import { registerTool } from "../helpers.mjs";
import {
  PermissionTier,
  confirmationRequiredResponse,
  requirePermission,
} from "../permissions.mjs";

const ALLOWED_METHODS = new Set(["GET", "POST", "PUT", "PATCH", "DELETE"]);

function safeDecodeUri(raw) {
  try {
    return decodeURIComponent(raw);
  } catch {
    return raw;
  }
}

function validateApiV1Path(rawPath) {
  const raw = String(rawPath || "").trim();
  if (!raw.startsWith("/api/v1/")) {
    throw new RetainPdfApiError(
      `Path '${rawPath}' rejected: retainpdf_api_request strictly allows paths starting with '/api/v1/'.`,
      { errorCode: "invalid_raw_api_path" },
    );
  }
  if (raw.includes("://") || raw.includes("\\") || raw.includes("\r") || raw.includes("\n")) {
    throw new RetainPdfApiError(`Path '${rawPath}' contains forbidden characters.`, {
      errorCode: "invalid_raw_api_path",
    });
  }
  const decoded = safeDecodeUri(raw);
  for (const candidate of [raw, decoded]) {
    const pathOnly = candidate.split("?", 1)[0];
    if (pathOnly.includes("\\")) {
      throw new RetainPdfApiError(`Path '${rawPath}' contains forbidden backslash.`, {
        errorCode: "invalid_raw_api_path",
      });
    }
    const segments = pathOnly.split("/");
    if (segments.some((seg) => seg === "..")) {
      throw new RetainPdfApiError(
        `Path '${rawPath}' rejected: '..' traversal is not permitted.`,
        { errorCode: "path_traversal_rejected" },
      );
    }
    if (!pathOnly.startsWith("/api/v1/")) {
      throw new RetainPdfApiError(`Decoded path '${rawPath}' must stay under '/api/v1/'.`, {
        errorCode: "invalid_raw_api_path",
      });
    }
  }
  return raw;
}

export function registerRawApiTools(server, client, registry) {
  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_api_request",
      description:
        "Gated raw escape hatch for experimental /api/v1/* endpoints. Only available when permission_profile='full' AND allow_raw_api=true (RETAINPDF_MCP_ALLOW_RAW_API=1). Enforces /api/v1/* prefix, blocks '..' traversal and safe:v1: ciphertext, requires confirm=true on DELETE, and redacts secrets in output/errors.",
      inputSchema: {
        type: "object",
        properties: {
          method: { type: "string" },
          path: { type: "string" },
          params: { type: ["object", "null"], default: null },
          body: { default: null },
          idempotency_key: { type: "string", default: "" },
          confirm: { type: "boolean", default: false },
        },
        required: ["method", "path"],
      },
      tier: PermissionTier.DESTRUCTIVE,
      readOnly: false,
      destructive: true,
      isRawApi: true,
    },
    async ({
      method,
      path: reqPath,
      params = null,
      body = null,
      idempotency_key = "",
      confirm = false,
    } = {}) => {
      const s = client.getSettings();
      requirePermission(s.permissionProfile, PermissionTier.DESTRUCTIVE, "retainpdf_api_request", {
        isRawApi: true,
        allowRawApi: s.allowRawApi,
      });

      const normMethod = String(method || "").trim().toUpperCase();
      if (!ALLOWED_METHODS.has(normMethod)) {
        throw new RetainPdfApiError(
          `Unsupported HTTP method '${method}'; expected one of ${[...ALLOWED_METHODS].sort().join(", ")}.`,
          { errorCode: "invalid_method" },
        );
      }

      const cleanPath = validateApiV1Path(reqPath);
      rejectSafeStorageValue(params, "params");
      rejectSafeStorageValue(body, "body");

      if (normMethod === "DELETE" && !confirm) {
        return confirmationRequiredResponse({
          operation: "raw_api_delete",
          target: { method: normMethod, path: cleanPath, params },
          impact: "Executes a raw HTTP DELETE against the local RetainPDF API.",
        });
      }

      const opts = { idempotencyKey: idempotency_key };
      if (params !== null && params !== undefined) {
        opts.params = params;
      }
      if (body !== null && body !== undefined) {
        opts.json = body;
      }

      const response = await client.request(normMethod, cleanPath, opts);
      const contentType = response.headers.get("content-type") || "";
      if (contentType.toLowerCase().includes("application/json")) {
        const data = await client.unwrap(response);
        return redactSecrets(data, s.secretValues());
      }
      if (response.status >= 400) {
        await client.unwrap(response);
      }
      const rawText = await response.text();
      const text = rawText.slice(0, 50000);
      return {
        status_code: response.status,
        content_type: contentType,
        body: redactSecrets(text, s.secretValues()),
        truncated: rawText.length > 50000,
      };
    },
  );
}
