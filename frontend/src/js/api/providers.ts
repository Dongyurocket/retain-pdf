import { isMockMode } from "../config/runtime.js";
import { buildApiEndpoint, submitJson, fetchProtected } from "./http.js";
import { API_PREFIX } from "../config/api-constants.js";
import { unwrapEnvelope } from "../job/core.js";

export async function fetchOcrProviders(apiPrefix = API_PREFIX): Promise<any[]> {
  if (isMockMode()) return [{ key: "paddle" }, { key: "mineru" }, { key: "local", display_name: "Local OCR", provider_kind: "local_command" }];
  const response = await fetchProtected(buildApiEndpoint(apiPrefix, "providers/ocr"));
  if (!response.ok) throw new Error(`读取 OCR Provider 失败 (${response.status})`);
  const payload = unwrapEnvelope(await response.json()) as any;
  return Array.isArray(payload) ? payload : Array.isArray(payload?.items) ? payload.items : Array.isArray(payload?.providers) ? payload.providers : [];
}

export async function validatePaddleToken(apiPrefix, payload) {
  if (isMockMode()) {
    void apiPrefix;
    void payload;
    return {
      ok: true,
      valid: true,
      summary: "mock mode: token validation skipped",
    };
  }
  return submitJson(buildApiEndpoint(apiPrefix, "providers/paddle/validate-token"), payload);
}

export async function validateMineruToken(apiPrefix, payload) {
  if (isMockMode()) {
    void apiPrefix;
    void payload;
    return {
      ok: true,
      valid: true,
      summary: "mock mode: token validation skipped",
    };
  }
  return submitJson(buildApiEndpoint(apiPrefix, "providers/mineru/validate-token"), payload);
}

export async function validateDeepSeekToken(apiPrefix, payload) {
  if (isMockMode()) {
    void apiPrefix;
    void payload;
    return {
      ok: true,
      valid: true,
      summary: "mock mode: token validation skipped",
    };
  }
  return submitJson(buildApiEndpoint(apiPrefix, "providers/deepseek/validate-token"), payload);
}

export async function queryDeepSeekBalance(apiPrefix, payload) {
  if (isMockMode()) {
    void apiPrefix;
    void payload;
    return {
      ok: true,
      status: "available",
      summary: "mock mode: DeepSeek 余额可用：CNY 100.00",
      is_available: true,
      balance_infos: [
        {
          currency: "CNY",
          total_balance: "100.00",
          granted_balance: "0.00",
          topped_up_balance: "100.00",
        },
      ],
    };
  }
  return submitJson(buildApiEndpoint(apiPrefix, "providers/deepseek/balance"), payload);
}
