/**
 * Shared helpers for artifact downloads, compact job views, glob matching, and tool registration.
 * Mirrors mcp/retainpdf_mcp/tools/__init__.py 100%.
 */

import fs from "node:fs";
import path from "node:path";

import { RetainPdfApiError, encodePathSegment } from "./client.mjs";
import { parseBool } from "./config.mjs";
import { isToolAllowed, makeAnnotations } from "./permissions.mjs";

export const ARTIFACT_ALIASES = Object.freeze({
  side_by_side: "side-by-side",
  side_by_side_pdf: "side-by-side",
  bilingual: "side-by-side",
  bilingual_pdf: "side-by-side",
  bundle: "download",
  zip: "download",
  normalized_document: "normalized-document",
  normalization_report: "normalization-report",
});

export function normalizeArtifactName(artifact) {
  const raw = String(artifact || "download").trim();
  return ARTIFACT_ALIASES[raw.toLowerCase()] || raw;
}

export async function downloadJobArtifact(
  client,
  jobId,
  artifact = "download",
  outputPath = "",
  { includeJobDir = false } = {},
) {
  const normalizedJobId = String(jobId || "").trim();
  if (!normalizedJobId) {
    throw new RetainPdfApiError("job_id is required", { errorCode: "invalid_argument" });
  }
  const normArtifact = normalizeArtifactName(artifact);
  const encodedJob = encodePathSegment(normalizedJobId);

  const endpoints = {
    pdf: [`/api/v1/jobs/${encodedJob}/pdf`, ".pdf", null],
    "side-by-side": [`/api/v1/jobs/${encodedJob}/pdf/side-by-side`, "-side-by-side.pdf", null],
    markdown: [`/api/v1/jobs/${encodedJob}/markdown`, ".md", { raw: "true" }],
    download: [`/api/v1/jobs/${encodedJob}/download`, ".zip", null],
    "normalized-document": [`/api/v1/jobs/${encodedJob}/normalized-document`, ".json", null],
    "normalization-report": [`/api/v1/jobs/${encodedJob}/normalization-report`, ".json", null],
    cover: [`/api/v1/jobs/${encodedJob}/cover`, ".jpg", null],
    thumbnail: [`/api/v1/jobs/${encodedJob}/thumbnail`, ".jpg", null],
  };

  let endpoint;
  let suffix;
  let params;
  if (normArtifact in endpoints) {
    [endpoint, suffix, params] = endpoints[normArtifact];
  } else {
    endpoint = `/api/v1/jobs/${encodedJob}/artifacts/${encodePathSegment(normArtifact)}`;
    suffix = "";
    params = includeJobDir ? { include_job_dir: "true" } : null;
  }

  const safeName = normArtifact.replace(/[/\\]/g, "_");
  const defaultFilename = `${normalizedJobId}-${safeName}${suffix}`;
  const downloaded = await client.downloadStream(endpoint, {
    outputPath,
    defaultFilename,
    params,
  });

  return {
    job_id: normalizedJobId,
    artifact: normArtifact,
    path: downloaded.path,
    bytes: downloaded.bytes,
    sha256: downloaded.sha256,
  };
}

export function compactJobView(job) {
  if (!job || typeof job !== "object" || Array.isArray(job)) {
    return job;
  }
  const snapshot =
    job.stage_snapshot && typeof job.stage_snapshot === "object" ? job.stage_snapshot : {};
  const compact = {
    job_id: job.job_id ?? null,
    workflow: job.workflow ?? null,
    status: job.status ?? null,
    display_stage: snapshot.display_stage || snapshot.stage || null,
    stage: snapshot.stage ?? null,
    substage: snapshot.substage ?? null,
    stage_detail: snapshot.stage_detail ?? null,
    progress: snapshot.progress ?? null,
    stages: job.stages ?? null,
    timestamps: job.timestamps ?? null,
    actions: job.actions ?? null,
    artifacts_display: job.artifacts_display ?? null,
    book_summary: job.book_summary ?? null,
    failure_diagnostic: job.failure_diagnostic ?? null,
    error: job.error ?? null,
    compact: true,
  };
  for (const optionalKey of [
    "trace_id",
    "provider_trace_id",
    "ocr_job",
    "glossary_summary",
    "normalization_summary",
  ]) {
    if (job[optionalKey] !== null && job[optionalKey] !== undefined) {
      compact[optionalKey] = job[optionalKey];
    }
  }
  return compact;
}

export function registerTool(
  server,
  client,
  registry,
  {
    name,
    description,
    inputSchema,
    tier,
    readOnly = false,
    destructive = false,
    idempotent = false,
    openWorld = false,
    isRawApi = false,
    hasReadActions = false,
  },
  handler,
) {
  const s = client._settings;
  const profile = s
    ? s.permissionProfile
    : String(process.env.RETAINPDF_MCP_PROFILE || "full").trim().toLowerCase() || "full";
  const allowRaw = s
    ? s.allowRawApi
    : parseBool(process.env.RETAINPDF_MCP_ALLOW_RAW_API || "", false);

  const allowed = isToolAllowed(profile, tier, {
    isRawApi,
    allowRawApi: allowRaw,
    hasReadActions,
  });

  const annotations = makeAnnotations({
    readOnly,
    destructive,
    idempotent,
    openWorld,
  });

  registry[name] = handler;

  if (allowed) {
    server.addTool({
      name,
      description,
      inputSchema: inputSchema || { type: "object", properties: {} },
      annotations,
      handler,
    });
  }
  return handler;
}

function globToRegExp(globPattern) {
  const escaped = String(globPattern || "*.pdf")
    .replace(/[.+^${}()|[\]\\]/g, "\\$&")
    .replace(/\*/g, "[^/\\\\]*")
    .replace(/\?/g, "[^/\\\\]");
  return new RegExp(`^${escaped}$`, process.platform === "win32" ? "i" : "");
}

export function listMatchingFiles(rootDir, globPattern = "*.pdf") {
  const normalized = String(globPattern || "*.pdf").replace(/\\/g, "/");
  const results = [];

  if (normalized.includes("**")) {
    const suffixPattern = normalized.split("/").pop() || "*.pdf";
    const matcher = globToRegExp(suffixPattern);
    const walk = (dir) => {
      for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
        const full = path.join(dir, entry.name);
        if (entry.isDirectory()) {
          walk(full);
        } else if (entry.isFile() && matcher.test(entry.name)) {
          results.push(full);
        }
      }
    };
    walk(rootDir);
  } else {
    const matcher = globToRegExp(normalized);
    for (const entry of fs.readdirSync(rootDir, { withFileTypes: true })) {
      const full = path.join(rootDir, entry.name);
      if (entry.isFile() && matcher.test(entry.name)) {
        results.push(full);
      }
    }
  }
  return results.sort();
}
