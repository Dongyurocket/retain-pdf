import { buildApiHeaders, isMockMode } from "../config/runtime.js";
import { unwrapEnvelope } from "../job/core.js";
import { currentMockScenario } from "../mock/scenario.js";
import {
  buildLiveMockJobPayload,
  registerLiveMockJob,
} from "../mock/live-jobs.js";
import {
  bindMockDocumentActiveJob,
  getMockDocumentByJobId,
} from "../mock/documents.js";
import { buildJobDetailEndpoint, submitJson } from "./http.js";
import { ensureRenderEngineAvailable } from "./capabilities.js";
import { fetchJobPayload } from "./jobs-query.js";

export async function fetchJobDiagnostics(jobId, apiPrefix) {
  if (isMockMode()) {
    if (new URLSearchParams(window.location.search).get("diagnostics") === "render") {
      return { job_id: jobId, render_diagnostics: {
        render_engine_metadata: { requested: "rpr_fit", effective: "typst",
          fallback_reason: "node_unavailable", fallback_message: "本机 Node 版本低于 22.8，已使用 Typst" },
        typst_cover_fallback_pages: { count: 2, head: [2, 5], tail: [] },
        typst_cover_fallback_items: { count: 3, head: ["p002-b002", "p005-b004", "p005-b007"], tail: [] },
        toc_replace: { replaced_pages: 2, replaced_items: 8 },
        symbol_replace: { replaced_pages: 1, replaced_items: 3 },
      } };
    }
    // 与 mock/job.js 的 failure 字段保持同源,避免详情弹窗(读 job.failure)
    // 与 detail 页(读本端点)在 mock 下显示不一致
    if (currentMockScenario() !== "failed") {
      return null;
    }
    return {
      job_id: jobId,
      summary: "任务失败，但这是前端 mock 场景。",
      category: "mock_render_failure",
      failed_stage: "render",
      root_cause: "用于 UI 调试的模拟失败。",
      suggestion: "切换 ?mock=succeeded 查看成功态。",
      detail: "",
      retryable: true,
      resume_available: true,
    };
  }
  const resp = await fetch(`${buildJobDetailEndpoint(jobId, apiPrefix)}/diagnostics`, {
    headers: buildApiHeaders(),
  });
  if (!resp.ok) {
    if (resp.status === 404) {
      return null;
    }
    throw new Error(`读取失败诊断失败，请稍后重试。(${resp.status})`);
  }
  return unwrapEnvelope(await resp.json());
}

export async function fetchResumePlan(jobId, apiPrefix) {
  if (isMockMode()) {
    return {
      job_id: jobId,
      can_resume: true,
      from_stage: "render",
      resume_workflow: "render",
      reuses_artifacts: ["translations_dir", "source_pdf"],
      reruns_stages: ["render"],
      reason: "mock resume plan",
    };
  }
  const resp = await fetch(`${buildJobDetailEndpoint(jobId, apiPrefix)}/resume-plan`, {
    headers: buildApiHeaders(),
  });
  if (!resp.ok) {
    if (resp.status === 404) {
      return null;
    }
    throw new Error(`读取恢复计划失败，请稍后重试。(${resp.status})`);
  }
  return unwrapEnvelope(await resp.json());
}

export async function resumeJob(
  jobId,
  apiPrefix,
  options: { headers?: HeadersInit; idempotencyScope?: string } = {},
) {
  if (isMockMode()) {
    return {
      job_id: `mock-resume-${Date.now()}`,
      status: "queued",
    };
  }
  const url = `${buildJobDetailEndpoint(jobId, apiPrefix)}/resume`;
  return submitJson(url, {}, {
    ...options,
    idempotencyScope: options.idempotencyScope || `resume:${url}`,
  });
}

export async function fetchJobStageActions(jobId, apiPrefix) {
  if (isMockMode()) {
    return {
      job_id: jobId,
      stages: [
        { stage: "ocr", label: "重新 OCR", can_retry: true, disabled_reason: "" },
        { stage: "translation", label: "重新翻译", can_retry: true, disabled_reason: "" },
        { stage: "render", label: "重新渲染", can_retry: true, disabled_reason: "" },
      ],
    };
  }
  const resp = await fetch(`${buildJobDetailEndpoint(jobId, apiPrefix)}/stage-actions`, {
    headers: buildApiHeaders(),
  });
  if (!resp.ok) {
    if (resp.status === 404) {
      return null;
    }
    throw new Error(`读取阶段操作失败，请稍后重试。(${resp.status})`);
  }
  return unwrapEnvelope(await resp.json());
}

export async function retryJobStage(
  jobId: string,
  apiPrefix?: string,
  stage?: string,
  payload: Record<string, any> = {},
  options: { headers?: HeadersInit; idempotencyScope?: string } = {},
) {
  const normalizedStage = `${stage || ""}`.trim();
  if (!normalizedStage) {
    throw new Error("阶段重试失败: 缺少 stage");
  }
  if (isMockMode()) {
    // 从指定阶段起跑；务必绑回原 document，否则书架会多一张「job_id 空壳卡」
    const bookMeta = (payload && typeof payload === "object" ? payload : {}) as Record<string, any>;
    // snapshot 常缺 document_id：用源 job → 文档表反查
    const linkedDoc = getMockDocumentByJobId(jobId);
    const documentId = `${bookMeta.document_id || linkedDoc?.document_id || ""}`.trim();
    const bookTitle = `${bookMeta.title || bookMeta.display_name || linkedDoc?.title || ""}`.trim();
    const live = registerLiveMockJob({
      jobId: `mock-${normalizedStage}-retry-${Date.now()}`,
      documentId: documentId || undefined,
      title: bookTitle || undefined,
      pageCount: Number(bookMeta.page_count || linkedDoc?.page_count) || undefined,
      fromStage: normalizedStage,
    });
    const docBound = documentId
      ? bindMockDocumentActiveJob(documentId, live.jobId, { previousJobId: jobId })
      : null;
    const snapshot = (buildLiveMockJobPayload(live.jobId) || {}) as Record<string, any>;
    return {
      job_id: live.jobId,
      source_job_id: jobId,
      document_id: documentId || snapshot.document_id,
      title: bookTitle || docBound?.title || snapshot.title,
      display_name: bookTitle || docBound?.title || snapshot.display_name,
      cover_url: bookMeta.cover_url || linkedDoc?.cover_url || docBound?.cover_url,
      thumbnail_url: bookMeta.thumbnail_url || linkedDoc?.thumbnail_url || docBound?.thumbnail_url,
      page_count: bookMeta.page_count ?? linkedDoc?.page_count ?? docBound?.page_count ?? snapshot.page_count,
      status: snapshot.status || "running",
      stage: snapshot.stage || normalizedStage,
      display_stage: snapshot.display_stage,
      stage_detail: snapshot.stage_detail,
      progress: snapshot.progress,
      runtime: snapshot.runtime,
      timestamps: snapshot.timestamps,
      library_only: false,
      active_job_id: live.jobId,
      rerun_from_stage: normalizedStage,
    };
  }
  const url = `${buildJobDetailEndpoint(jobId, apiPrefix)}/retry-stage`;
  let retryRender = payload?.overrides?.render;
  if (!retryRender?.engine) {
    const source = await fetchJobPayload(jobId, apiPrefix) as Record<string, any>;
    retryRender = { ...source?.request_payload?.render, ...retryRender };
  }
  await ensureRenderEngineAvailable(retryRender);
  const request = {
    stage: normalizedStage,
    ...payload,
  };
  const result = (await submitJson(url, request, {
    ...options,
    idempotencyScope: options.idempotencyScope || `retry-stage:${url}`,
  })) as Record<string, any>;
  // 真实后端不回书目字段：补上 source/document/标题，避免书架插 job_id 空壳卡
  const bookMeta = (payload && typeof payload === "object" ? payload : {}) as Record<string, any>;
  const nextJobId = `${result?.job_id || result?.id || jobId}`.trim();
  return {
    ...result,
    job_id: nextJobId,
    source_job_id: jobId,
    document_id: result?.document_id || bookMeta.document_id,
    title: bookMeta.title || bookMeta.display_name || result?.title,
    display_name: bookMeta.display_name || bookMeta.title || result?.display_name,
    cover_url: bookMeta.cover_url || result?.cover_url,
    thumbnail_url: bookMeta.thumbnail_url || result?.thumbnail_url,
    page_count: bookMeta.page_count ?? result?.page_count,
    library_only: false,
    active_job_id: nextJobId,
  };
}

export async function rerunJob(
  actionUrl,
  options: { headers?: HeadersInit; idempotencyScope?: string } = {},
) {
  if (isMockMode()) {
    void actionUrl;
    return {
      job_id: `mock-rerun-${Date.now()}`,
      status: "queued",
    };
  }
  return submitJson(actionUrl, {}, {
    ...options,
    idempotencyScope: options.idempotencyScope || `rerun:${actionUrl}`,
  });
}
