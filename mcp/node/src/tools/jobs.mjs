/**
 * Domain B: PDF upload, translation/render job creation, batch submission, polling, and stage control.
 * Mirrors mcp/retainpdf_mcp/tools/jobs.py 100%.
 */

import fs from "node:fs";
import path from "node:path";

import { RetainPdfApiError, encodePathSegment } from "../client.mjs";
import { expandUserPath, rejectSafeStorageValue } from "../config.mjs";
import {
  compactJobView,
  downloadJobArtifact,
  listMatchingFiles,
  normalizeArtifactName,
  registerTool,
} from "../helpers.mjs";
import { PermissionTier, requirePermission } from "../permissions.mjs";

const TERMINAL_STATUSES = new Set(["succeeded", "failed", "canceled", "cancelled"]);

export async function waitForJobImpl(
  client,
  jobId,
  { timeoutSeconds = 180, pollIntervalSeconds = 5.0, compact = true, ctx = null } = {},
) {
  const normalizedJobId = String(jobId || "").trim();
  if (!normalizedJobId) {
    throw new RetainPdfApiError("job_id is required", { errorCode: "invalid_argument" });
  }
  const boundedTimeout = Math.max(1, Math.min(Math.trunc(Number(timeoutSeconds)), 86400));
  const intervalMs = Math.max(500, Math.round(Number(pollIntervalSeconds) * 1000));
  const deadline = Date.now() + boundedTimeout * 1000;
  const encoded = encodePathSegment(normalizedJobId);

  let last = null;
  let lastReportedKey = "";

  while (true) {
    last = await client.json("GET", `/api/v1/jobs/${encoded}`);
    const status = last && typeof last === "object" ? String(last.status || "").toLowerCase() : "";
    const snapshot =
      last && typeof last === "object" && last.stage_snapshot && typeof last.stage_snapshot === "object"
        ? last.stage_snapshot
        : {};
    const stageLabel = String(snapshot.display_stage || snapshot.stage || status || "running");
    const progressObj =
      snapshot.progress && typeof snapshot.progress === "object" ? snapshot.progress : {};
    const percent = progressObj.percent;

    if (ctx && typeof ctx.reportProgress === "function") {
      const progVal = typeof percent === "number" ? percent : 0;
      const msg = `${stageLabel} (${status})`;
      const key = `${progVal}|${msg}`;
      if (key !== lastReportedKey) {
        try {
          await ctx.reportProgress({ progress: progVal, total: 100, message: msg });
          lastReportedKey = key;
        } catch {
          // Ignore progress reporting transport failures.
        }
      }
    }

    if (TERMINAL_STATUSES.has(status)) {
      return compact ? compactJobView(last) : last;
    }

    if (Date.now() >= deadline) {
      const view = compact ? compactJobView(last) : last;
      return {
        timed_out: true,
        job_id: normalizedJobId,
        status,
        display_stage: snapshot.display_stage || snapshot.stage || null,
        progress: Object.keys(progressObj).length > 0 ? progressObj : null,
        job: view,
        hint: "Job is still running. Call retainpdf_wait_for_job again to continue segmented polling.",
      };
    }

    await new Promise((resolve) => setTimeout(resolve, intervalMs));
  }
}

function normalizeRetryStage(stage) {
  const raw = String(stage || "").trim().toLowerCase();
  if (raw === "translate" || raw === "translation") {
    return "translation";
  }
  if (raw === "ocr" || raw === "render") {
    return raw;
  }
  throw new RetainPdfApiError(
    `Invalid stage '${stage}'; expected 'ocr', 'translation' (or 'translate'), or 'render'.`,
    { errorCode: "invalid_stage" },
  );
}

const SHARED_JOB_PARAM_PROPS = {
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
};

export function registerJobTools(server, client, registry) {
  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_upload_pdf",
      description:
        "Upload a local PDF and return its RetainPDF upload metadata (upload_id, page_count, bytes).",
      inputSchema: {
        type: "object",
        properties: {
          file_path: { type: "string" },
          developer_mode: { type: "boolean", default: false },
        },
        required: ["file_path"],
      },
      tier: PermissionTier.WRITE,
      readOnly: false,
    },
    async ({ file_path, developer_mode = false } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.WRITE,
        "retainpdf_upload_pdf",
      );
      return await client.uploadPdf(file_path, Boolean(developer_mode));
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_create_job",
      description:
        "Create a book/translate/render job from an existing upload_id, source_url, or artifact_job_id.",
      inputSchema: {
        type: "object",
        properties: {
          upload_id: { type: "string", default: "" },
          ...SHARED_JOB_PARAM_PROPS,
          artifact_job_id: { type: "string", default: "" },
          source_url: { type: "string", default: "" },
        },
      },
      tier: PermissionTier.WRITE,
      readOnly: false,
      idempotent: true,
    },
    async (args = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.WRITE,
        "retainpdf_create_job",
      );
      const caps = await client.getCapabilitiesBestEffort();
      const payload = client.buildJobPayload({
        ...args,
        capabilities: caps,
      });
      return await client.json("POST", "/api/v1/jobs", {
        json: payload,
        idempotencyKey: args.idempotency_key || "",
      });
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_translate_pdf",
      description:
        "Upload a local PDF and submit a RetainPDF OCR/translation/render job. Defaults to asynchronous submission (wait_for_completion=false) and auto concurrency (workers=0). Automatically uses desktop allowlisted credential_ref when available.",
      inputSchema: {
        type: "object",
        properties: {
          file_path: { type: "string" },
          ...SHARED_JOB_PARAM_PROPS,
          wait_for_completion: { type: "boolean", default: false },
          wait_timeout_seconds: { type: "integer", default: 0 },
          output_path: { type: "string", default: "" },
          download_artifacts: { type: ["array", "null"], items: { type: "string" }, default: null },
          output_dir: { type: "string", default: "" },
        },
        required: ["file_path"],
      },
      tier: PermissionTier.WRITE,
      readOnly: false,
      idempotent: true,
    },
    async (args = {}, ctx = null) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.WRITE,
        "retainpdf_translate_pdf",
      );
      const s = client.getSettings();
      const upload = await client.uploadPdf(args.file_path);
      const uploadId = upload && typeof upload === "object" ? String(upload.upload_id || "") : "";
      if (!uploadId) {
        throw new RetainPdfApiError("RetainPDF upload response did not contain upload_id", {
          errorCode: "missing_upload_id",
        });
      }

      const caps = await client.getCapabilitiesBestEffort();
      const payload = client.buildJobPayload({
        ...args,
        upload_id: uploadId,
        capabilities: caps,
      });
      const job = await client.json("POST", "/api/v1/jobs", {
        json: payload,
        idempotencyKey: args.idempotency_key || "",
      });
      const result = { upload, job };
      const jobId = job && typeof job === "object" ? String(job.job_id || "") : "";

      if (args.wait_for_completion && jobId) {
        const waitTimeout = Number(args.wait_timeout_seconds || 0);
        const timeoutSecs = Number(args.timeout_seconds ?? 1800);
        const waitLimit = waitTimeout > 0 ? waitTimeout : timeoutSecs;
        const final = await waitForJobImpl(client, jobId, {
          timeoutSeconds: waitLimit,
          pollIntervalSeconds: s.pollIntervalSeconds,
          compact: true,
          ctx,
        });
        result.final = final;

        if (final && typeof final === "object" && final.status === "succeeded") {
          if (Array.isArray(args.download_artifacts) && args.download_artifacts.length > 0) {
            const downloads = [];
            const baseDir = args.output_dir ? expandUserPath(args.output_dir) : null;
            const stem = path.parse(String(args.file_path || "")).name;
            const extMap = {
              pdf: ".pdf",
              "side-by-side": "-side-by-side.pdf",
              markdown: ".md",
              download: ".zip",
              "normalized-document": ".normalized.json",
              "normalization-report": ".report.json",
              cover: ".cover.jpg",
              thumbnail: ".thumb.jpg",
            };
            for (const art of args.download_artifacts) {
              const normArt = normalizeArtifactName(art);
              let targetPath = "";
              if (baseDir) {
                const ext = extMap[normArt] || `-${normArt}`;
                targetPath = path.join(baseDir, `${stem}${ext}`);
              }
              downloads.push(await downloadJobArtifact(client, jobId, normArt, targetPath));
            }
            result.downloads = downloads;
          } else if (args.output_path) {
            result.download = await downloadJobArtifact(client, jobId, "download", args.output_path);
          }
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
      name: "retainpdf_batch_translate_pdfs",
      description:
        "Batch-upload and submit translation jobs for multiple local PDFs or a directory glob.",
      inputSchema: {
        type: "object",
        properties: {
          file_paths: { type: ["array", "null"], items: { type: "string" }, default: null },
          directory: { type: "string", default: "" },
          glob_pattern: { type: "string", default: "*.pdf" },
          workflow: { type: "string", default: "book" },
          provider: { type: "string", default: "paddle" },
          model: { type: "string", default: "" },
          base_url: { type: "string", default: "" },
          mode: { type: "string", default: "sci" },
          math_mode: { type: "string", default: "direct_typst" },
          language: { type: "string", default: "ch" },
          render_mode: { type: "string", default: "auto" },
          render_engine: { type: "string", default: "" },
          translation_engine: { type: "string", default: "" },
          glossary_id: { type: "string", default: "" },
          glossary_entries: { type: ["array", "null"], items: { type: "object" }, default: null },
          rule_profile_name: { type: "string", default: "" },
          custom_rules_text: { type: "string", default: "" },
          skip_title_translation: { type: "boolean", default: false },
          reasoning_effort: { type: "string", default: "" },
          workers: { type: "integer", default: 0 },
          batch_size: { type: "integer", default: 1 },
          timeout_seconds: { type: "integer", default: 1800 },
          ocr_options: { type: ["object", "null"], default: null },
          translation_options: { type: ["object", "null"], default: null },
          render_options: { type: ["object", "null"], default: null },
          idempotency_key_prefix: { type: "string", default: "" },
        },
      },
      tier: PermissionTier.WRITE,
      readOnly: false,
      idempotent: true,
    },
    async (args = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.WRITE,
        "retainpdf_batch_translate_pdfs",
      );
      const targets = [];
      if (Array.isArray(args.file_paths)) {
        for (const item of args.file_paths) {
          if (String(item || "").trim()) {
            targets.push(expandUserPath(item));
          }
        }
      }
      if (String(args.directory || "").trim()) {
        const root = expandUserPath(args.directory);
        if (!fs.existsSync(root) || !fs.statSync(root).isDirectory()) {
          throw new RetainPdfApiError(`Directory does not exist: ${root}`, {
            errorCode: "directory_not_found",
          });
        }
        targets.push(...listMatchingFiles(root, args.glob_pattern || "*.pdf"));
      }

      const uniqueTargets = [];
      const seen = new Set();
      for (const t of targets) {
        if (!seen.has(t)) {
          seen.add(t);
          uniqueTargets.push(t);
        }
      }

      if (uniqueTargets.length === 0) {
        throw new RetainPdfApiError(
          "Provide non-empty file_paths or a directory matching PDF files.",
          { errorCode: "no_files_matched" },
        );
      }

      const caps = await client.getCapabilitiesBestEffort();
      const results = [];
      let succeeded = 0;
      let failed = 0;
      const prefix = String(args.idempotency_key_prefix || "").trim();

      for (let i = 0; i < uniqueTargets.length; i += 1) {
        const pdfPath = uniqueTargets[i];
        const idem = prefix ? `${prefix}-${i + 1}` : "";
        try {
          const upload = await client.uploadPdf(pdfPath);
          const uploadId = upload && typeof upload === "object" ? String(upload.upload_id || "") : "";
          const payload = client.buildJobPayload({
            ...args,
            upload_id: uploadId,
            capabilities: caps,
          });
          const job = await client.json("POST", "/api/v1/jobs", {
            json: payload,
            idempotencyKey: idem,
          });
          results.push({
            file_path: pdfPath,
            upload_id: uploadId,
            job_id: job && typeof job === "object" ? job.job_id || "" : "",
            status: job && typeof job === "object" ? job.status || "" : "",
            error: null,
          });
          succeeded += 1;
        } catch (err) {
          results.push({
            file_path: pdfPath,
            upload_id: "",
            job_id: "",
            status: "error",
            error: String(err?.message || err),
          });
          failed += 1;
        }
      }

      return {
        total: uniqueTargets.length,
        submitted: succeeded,
        failed,
        items: results,
      };
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_list_jobs",
      description:
        "List recent RetainPDF jobs, optionally filtered by status, workflow, provider, query, or job_ids.",
      inputSchema: {
        type: "object",
        properties: {
          limit: { type: "integer", default: 20 },
          offset: { type: "integer", default: 0 },
          status: { type: "string", default: "" },
          workflow: { type: "string", default: "" },
          provider: { type: "string", default: "" },
          query: { type: "string", default: "" },
          job_ids: { type: ["array", "null"], items: { type: "string" }, default: null },
        },
      },
      tier: PermissionTier.READ,
      readOnly: true,
      idempotent: true,
    },
    async ({
      limit = 20,
      offset = 0,
      status = "",
      workflow = "",
      provider = "",
      query = "",
      job_ids = null,
    } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.READ,
        "retainpdf_list_jobs",
      );
      const params = {
        limit: Math.max(1, Math.min(Math.trunc(Number(limit)), 100)),
        offset: Math.max(0, Math.trunc(Number(offset))),
      };
      for (const [k, v] of [
        ["status", status],
        ["workflow", workflow],
        ["provider", provider],
        ["q", query],
      ]) {
        if (String(v || "").trim()) {
          params[k] = String(v).trim();
        }
      }
      if (Array.isArray(job_ids) && job_ids.length > 0) {
        const joined = job_ids.map((j) => String(j).trim()).filter(Boolean).join(",");
        if (joined) {
          params.job_ids = joined;
        }
      }
      return await client.json("GET", "/api/v1/jobs", { params });
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_get_job",
      description:
        "Read status and runtime details for a job. Defaults to compact=true to protect LLM context.",
      inputSchema: {
        type: "object",
        properties: {
          job_id: { type: "string" },
          compact: { type: "boolean", default: true },
        },
        required: ["job_id"],
      },
      tier: PermissionTier.READ,
      readOnly: true,
      idempotent: true,
    },
    async ({ job_id, compact = true } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.READ,
        "retainpdf_get_job",
      );
      const normalizedJobId = String(job_id || "").trim();
      if (!normalizedJobId) {
        throw new RetainPdfApiError("job_id is required", { errorCode: "invalid_argument" });
      }
      const detail = await client.json("GET", `/api/v1/jobs/${encodePathSegment(normalizedJobId)}`);
      return compact ? compactJobView(detail) : detail;
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_wait_for_job",
      description:
        "Poll a job until terminal state or timeout_seconds (default 180s for safe segmented polling, max 86400s).",
      inputSchema: {
        type: "object",
        properties: {
          job_id: { type: "string" },
          timeout_seconds: { type: "integer", default: 180 },
          poll_interval_seconds: { type: "number", default: 5.0 },
          compact: { type: "boolean", default: true },
        },
        required: ["job_id"],
      },
      tier: PermissionTier.READ,
      readOnly: true,
      idempotent: true,
    },
    async ({ job_id, timeout_seconds = 180, poll_interval_seconds = 5.0, compact = true } = {}, ctx = null) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.READ,
        "retainpdf_wait_for_job",
      );
      return await waitForJobImpl(client, job_id, {
        timeoutSeconds: timeout_seconds,
        pollIntervalSeconds: poll_interval_seconds,
        compact,
        ctx,
      });
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_get_job_events",
      description:
        "Read the canonical event stream for a job, with optional lane filtering (e.g. 'main').",
      inputSchema: {
        type: "object",
        properties: {
          job_id: { type: "string" },
          limit: { type: "integer", default: 200 },
          offset: { type: "integer", default: 0 },
          lane: { type: "string", default: "" },
        },
        required: ["job_id"],
      },
      tier: PermissionTier.READ,
      readOnly: true,
      idempotent: true,
    },
    async ({ job_id, limit = 200, offset = 0, lane = "" } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.READ,
        "retainpdf_get_job_events",
      );
      const normalizedJobId = String(job_id || "").trim();
      if (!normalizedJobId) {
        throw new RetainPdfApiError("job_id is required", { errorCode: "invalid_argument" });
      }
      const data = await client.json(
        "GET",
        `/api/v1/jobs/${encodePathSegment(normalizedJobId)}/events`,
        {
          params: {
            limit: Math.max(1, Math.min(Math.trunc(Number(limit)), 1000)),
            offset: Math.max(0, Math.trunc(Number(offset))),
          },
        },
      );
      const laneFilter = String(lane || "").trim().toLowerCase();
      if (laneFilter && data && typeof data === "object" && Array.isArray(data.items)) {
        const filtered = data.items.filter(
          (ev) => ev && typeof ev === "object" && String(ev.lane || "").trim().toLowerCase() === laneFilter,
        );
        return {
          ...data,
          items: filtered,
          lane_filter: laneFilter,
          total_fetched: data.items.length,
        };
      }
      return data;
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_cancel_job",
      description:
        "Cancel a queued or running RetainPDF job (and propagate cancellation to any child OCR job).",
      inputSchema: {
        type: "object",
        properties: {
          job_id: { type: "string" },
        },
        required: ["job_id"],
      },
      tier: PermissionTier.WRITE,
      readOnly: false,
      idempotent: true,
    },
    async ({ job_id } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.WRITE,
        "retainpdf_cancel_job",
      );
      const normalizedJobId = String(job_id || "").trim();
      if (!normalizedJobId) {
        throw new RetainPdfApiError("job_id is required", { errorCode: "invalid_argument" });
      }
      return await client.json("POST", `/api/v1/jobs/${encodePathSegment(normalizedJobId)}/cancel`);
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_get_stage_actions",
      description: "Inspect available stage-retry actions and the resume plan for a job.",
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
        "retainpdf_get_stage_actions",
      );
      const normalizedJobId = String(job_id || "").trim();
      if (!normalizedJobId) {
        throw new RetainPdfApiError("job_id is required", { errorCode: "invalid_argument" });
      }
      const encoded = encodePathSegment(normalizedJobId);
      const [stageActions, resumePlan] = await Promise.all([
        client.json("GET", `/api/v1/jobs/${encoded}/stage-actions`),
        client.json("GET", `/api/v1/jobs/${encoded}/resume-plan`),
      ]);
      return {
        job_id: normalizedJobId,
        stage_actions: stageActions,
        resume_plan: resumePlan,
      };
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_retry_stage",
      description:
        "Retry a job from a specific stage ('ocr', 'translation'/'translate', or 'render'). For zero-cost in-place layout tuning, call with stage='render', create_new_job=false, and overrides={'render': {...}} (automatically backs up .previous.pdf).",
      inputSchema: {
        type: "object",
        properties: {
          job_id: { type: "string" },
          stage: { type: "string" },
          mode: { type: "string", default: "from_stage" },
          create_new_job: { type: "boolean", default: true },
          force_full_reprocess: { type: "boolean", default: false },
          bypass_cache: { type: "boolean", default: false },
          overrides: { type: ["object", "null"], default: null },
          idempotency_key: { type: "string", default: "" },
        },
        required: ["job_id", "stage"],
      },
      tier: PermissionTier.WRITE,
      readOnly: false,
      idempotent: true,
    },
    async ({
      job_id,
      stage,
      mode = "from_stage",
      create_new_job = true,
      force_full_reprocess = false,
      bypass_cache = false,
      overrides = null,
      idempotency_key = "",
    } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.WRITE,
        "retainpdf_retry_stage",
      );
      const normalizedJobId = String(job_id || "").trim();
      if (!normalizedJobId) {
        throw new RetainPdfApiError("job_id is required", { errorCode: "invalid_argument" });
      }
      const normalizedStage = normalizeRetryStage(stage);
      rejectSafeStorageValue(overrides, "overrides");

      const body = {
        stage: normalizedStage,
        mode: String(mode || "from_stage").trim() || "from_stage",
        create_new_job: Boolean(create_new_job),
        force_full_reprocess: Boolean(force_full_reprocess),
        bypass_cache: Boolean(bypass_cache),
        overrides: overrides && typeof overrides === "object" && !Array.isArray(overrides) ? overrides : {},
      };
      return await client.json(
        "POST",
        `/api/v1/jobs/${encodePathSegment(normalizedJobId)}/retry-stage`,
        { json: body, idempotencyKey: idempotency_key },
      );
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_resume_or_rerun_job",
      description:
        "Resume a failed/interrupted job from reusable artifacts (action='resume') or rerun from the latest reusable checkpoint — e.g. in-place rerender when translations exist, or derived resume from normalized OCR (action='rerun'). For a full from-scratch rerun bypassing OCR and translation caches, call retainpdf_retry_stage with stage='ocr', create_new_job=true, force_full_reprocess=true.",
      inputSchema: {
        type: "object",
        properties: {
          job_id: { type: "string" },
          action: { type: "string", default: "resume" },
          idempotency_key: { type: "string", default: "" },
        },
        required: ["job_id"],
      },
      tier: PermissionTier.WRITE,
      readOnly: false,
      idempotent: true,
    },
    async ({ job_id, action = "resume", idempotency_key = "" } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.WRITE,
        "retainpdf_resume_or_rerun_job",
      );
      const normalizedJobId = String(job_id || "").trim();
      if (!normalizedJobId) {
        throw new RetainPdfApiError("job_id is required", { errorCode: "invalid_argument" });
      }
      const act = String(action || "resume").trim().toLowerCase();
      if (act !== "resume" && act !== "rerun") {
        throw new RetainPdfApiError(
          `Invalid action '${action}'; expected 'resume' or 'rerun'.`,
          { errorCode: "invalid_action" },
        );
      }
      return await client.json(
        "POST",
        `/api/v1/jobs/${encodePathSegment(normalizedJobId)}/${act}`,
        { idempotencyKey: idempotency_key },
      );
    },
  );
}
