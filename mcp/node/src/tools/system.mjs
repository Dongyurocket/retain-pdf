/**
 * Domain A: System health, capabilities, OCR providers, credential validation, and runtime assets.
 * Mirrors mcp/retainpdf_mcp/tools/system.py 100%.
 */

import { RetainPdfApiError } from "../client.mjs";
import { readRuntimePortsEntries, redactSecrets, rejectSafeStorageValue } from "../config.mjs";
import { registerTool } from "../helpers.mjs";
import { PermissionTier, requirePermission } from "../permissions.mjs";

async function probeAiServiceSummary(fetchFn = globalThis.fetch) {
  let aiPort = null;
  for (const entry of readRuntimePortsEntries()) {
    const port = entry.ai_port;
    if (Number.isInteger(port) && port > 0 && port < 65536) {
      aiPort = port;
      break;
    }
  }
  if (aiPort === null) {
    return { known: false, status: "unknown" };
  }
  const aiBase = `http://127.0.0.1:${aiPort}`;
  try {
    const resp = await fetchFn(`${aiBase}/healthz`, {
      method: "GET",
      signal: AbortSignal.timeout(1500),
    });
    if (resp.status === 200) {
      return { known: true, reachable: true, ai_base: aiBase, detail: await resp.json() };
    }
    return { known: true, reachable: false, ai_base: aiBase, status_code: resp.status };
  } catch {
    return { known: true, reachable: false, ai_base: aiBase };
  }
}

export function registerSystemTools(server, client, registry) {
  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_health",
      description:
        "Check whether the local RetainPDF Rust API is healthy and return active connection info.",
      inputSchema: {
        type: "object",
        properties: {
          include_ai_probe: { type: "boolean", default: false },
        },
      },
      tier: PermissionTier.READ,
      readOnly: true,
      idempotent: true,
    },
    async ({ include_ai_probe = false } = {}) => {
      requirePermission(client.getSettings().permissionProfile, PermissionTier.READ, "retainpdf_health");
      const data = await client.json("GET", "/health");
      if (data && typeof data === "object" && !Array.isArray(data)) {
        const result = { ...data };
        if (!("active_api_base" in result)) {
          result.active_api_base = client.activeApiBase;
        }
        if (include_ai_probe) {
          result.ai_service = await probeAiServiceSummary(client._fetchFn);
        }
        return result;
      }
      return { health: data, active_api_base: client.activeApiBase };
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_get_capabilities",
      description:
        "Inspect local RetainPDF capabilities: desktop_credentials readiness, rpr_fit/scan_ocr, provider limits, and runtime assets.",
      inputSchema: {
        type: "object",
        properties: {
          refresh: { type: "boolean", default: false },
        },
      },
      tier: PermissionTier.READ,
      readOnly: true,
      idempotent: true,
    },
    async ({ refresh = false } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.READ,
        "retainpdf_get_capabilities",
      );
      return await client.getCapabilities({ refresh: Boolean(refresh) });
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_list_ocr_providers",
      description: "List OCR providers supported by the connected local RetainPDF service.",
      inputSchema: {
        type: "object",
        properties: {},
      },
      tier: PermissionTier.READ,
      readOnly: true,
      idempotent: true,
    },
    async () => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.READ,
        "retainpdf_list_ocr_providers",
      );
      return await client.json("GET", "/api/v1/providers/ocr");
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_validate_provider",
      description:
        "Validate a Paddle/MinerU/DeepSeek provider credential or query DeepSeek account balance. provider: 'paddle', 'mineru', or 'deepseek'; action: 'validate' or 'balance' (deepseek only).",
      inputSchema: {
        type: "object",
        properties: {
          provider: { type: "string" },
          action: { type: "string", default: "validate" },
          token: { type: "string", default: "" },
          api_key: { type: "string", default: "" },
          base_url: { type: "string", default: "" },
          model: { type: "string", default: "" },
          model_version: { type: "string", default: "" },
          api_protocol: { type: "string", default: "openai" },
        },
        required: ["provider"],
      },
      tier: PermissionTier.READ,
      readOnly: true,
      idempotent: true,
      openWorld: true,
    },
    async ({
      provider,
      action = "validate",
      token = "",
      api_key = "",
      base_url = "",
      model = "",
      model_version = "",
      api_protocol = "openai",
    } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.READ,
        "retainpdf_validate_provider",
      );
      const prov = String(provider || "").trim().toLowerCase();
      const act = String(action || "validate").trim().toLowerCase();
      if (prov !== "paddle" && prov !== "mineru" && prov !== "deepseek") {
        throw new RetainPdfApiError(
          `Unsupported provider '${provider}'; expected 'paddle', 'mineru', or 'deepseek'.`,
          { errorCode: "invalid_provider" },
        );
      }
      if (act !== "validate" && act !== "balance") {
        throw new RetainPdfApiError(
          `Unsupported action '${action}'; expected 'validate' or 'balance'.`,
          { errorCode: "invalid_action" },
        );
      }
      if (act === "balance" && prov !== "deepseek") {
        throw new RetainPdfApiError(
          "action='balance' is only supported when provider='deepseek'.",
          { errorCode: "invalid_action" },
        );
      }

      rejectSafeStorageValue(token, "token");
      rejectSafeStorageValue(api_key, "api_key");

      const s = client.getSettings();
      let supplied = String(token || api_key || "").trim();
      if (!supplied) {
        if (prov === "paddle") {
          supplied = s.paddleToken || String(process.env.RETAIN_PADDLE_API_TOKEN || "").trim();
        } else if (prov === "mineru") {
          supplied = s.mineruToken || String(process.env.RETAIN_MINERU_API_TOKEN || "").trim();
        } else if (prov === "deepseek") {
          supplied = s.deepseekApiKey || String(process.env.RETAIN_TRANSLATION_API_KEY || "").trim();
        }
      }

      if (!supplied) {
        const caps = (await client.getCapabilitiesBestEffort()) || {};
        const creds =
          caps.desktop_credentials && typeof caps.desktop_credentials === "object"
            ? caps.desktop_credentials
            : {};
        const readyFlag = {
          paddle: Boolean(creds.has_paddle_token),
          mineru: Boolean(creds.has_mineru_token),
          deepseek: Boolean(creds.has_translation_api_key),
        }[prov];
        return {
          ok: false,
          status: "credential_required_for_probe",
          provider: prov,
          action: act,
          desktop_credential_configured: readyFlag,
          message:
            `The Rust ${prov} probe endpoint requires an explicit credential in the request body. ` +
            (readyFlag
              ? "Desktop backend already reports this credential ready for jobs via credential_ref."
              : "No credential was found in MCP settings/env or desktop backend."),
        };
      }

      let body;
      let endpoint;
      if (prov === "paddle") {
        body = { paddle_token: supplied };
        if (String(base_url || "").trim()) {
          body.base_url = String(base_url).trim();
        }
        endpoint = "/api/v1/providers/paddle/validate-token";
      } else if (prov === "mineru") {
        body = { mineru_token: supplied };
        if (String(base_url || "").trim()) {
          body.base_url = String(base_url).trim();
        }
        if (String(model_version || "").trim()) {
          body.model_version = String(model_version).trim();
        }
        endpoint = "/api/v1/providers/mineru/validate-token";
      } else {
        body = { api_key: supplied };
        const effectiveBase = String(base_url || "").trim() || s.deepseekBaseUrl;
        const effectiveModel = String(model || "").trim() || s.deepseekModel;
        if (effectiveBase) {
          body.base_url = effectiveBase;
        }
        if (act === "validate") {
          if (effectiveModel) {
            body.model = effectiveModel;
          }
          if (String(api_protocol || "").trim()) {
            body.api_protocol = String(api_protocol).trim();
          }
          endpoint = "/api/v1/providers/deepseek/validate-token";
        } else {
          endpoint = "/api/v1/providers/deepseek/balance";
        }
      }

      const resp = await client.json("POST", endpoint, { json: body });
      return redactSecrets(resp, [supplied, ...s.secretValues()]);
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_list_runtime_assets",
      description:
        "List local runtime assets (fonts, typst, rpr_fit, scan_ocr) and their readiness state.",
      inputSchema: {
        type: "object",
        properties: {},
      },
      tier: PermissionTier.READ,
      readOnly: true,
      idempotent: true,
    },
    async () => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.READ,
        "retainpdf_list_runtime_assets",
      );
      return await client.json("GET", "/api/v1/runtime-assets");
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_download_runtime_assets",
      description:
        "Trigger server-side download of optional runtime assets (e.g. ['rpr_fit', 'scan_ocr']).",
      inputSchema: {
        type: "object",
        properties: {
          asset_ids: {
            type: ["array", "null"],
            items: { type: "string" },
            default: null,
          },
        },
      },
      tier: PermissionTier.WRITE,
      readOnly: false,
      idempotent: true,
      openWorld: true,
    },
    async ({ asset_ids = null } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.WRITE,
        "retainpdf_download_runtime_assets",
      );
      const body = {};
      if (Array.isArray(asset_ids)) {
        body.asset_ids = asset_ids.map((a) => String(a).trim()).filter(Boolean);
      }
      return await client.json("POST", "/api/v1/runtime-assets/download", { json: body });
    },
  );
}
