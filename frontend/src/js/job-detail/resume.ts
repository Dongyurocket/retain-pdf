import { $ } from "../dom/query.js";
import { firstJobIdFromPayload, firstNonEmptyText, buildDetailPageUrl } from "./routing.js";
import { activeDerivedJobId } from "../api/http.js";

export function summarizeResumePlan(plan) {
  if (!plan) {
    return "当前任务暂不可恢复。";
  }
  if (!plan.can_resume) {
    return plan.reason || "当前任务暂不可恢复。";
  }
  const fromStage = firstNonEmptyText(plan.from_stage, plan.resume_from, "checkpoint");
  const workflow = firstNonEmptyText(plan.resume_workflow, plan.workflow);
  const reruns = Array.isArray(plan.reruns_stages) ? plan.reruns_stages.join("、") : "";
  const bits = [`可从 ${fromStage} 恢复`];
  if (workflow) {
    bits.push(`workflow=${workflow}`);
  }
  if (reruns) {
    bits.push(`重跑 ${reruns}`);
  }
  return bits.join("，");
}

export function bindRerunButton({
  detailPageState,
  getJobId,
  resumePort,
  setText,
}) {
  $("detail-rerun-btn")?.addEventListener("click", async () => {
    const button = $("detail-rerun-btn") as any;
    const jobId = detailPageState.job?.job_id || getJobId();
    const actionUrl = `${detailPageState.rerunActionUrl || ""}`.trim();
    if (!button || (!jobId && !actionUrl)) {
      setText("detail-rerun-status", "当前任务暂不可从断点恢复。");
      return;
    }
    button.disabled = true;
    setText("detail-rerun-status", "正在提交恢复任务...");
    try {
      const payload = await resumePort.submit({ actionUrl, jobId });
      const nextJobId = firstJobIdFromPayload(payload);
      if (!nextJobId) {
        setText("detail-rerun-status", "恢复任务已提交，但响应中没有 job_id。");
        return;
      }
      setText("detail-rerun-status", `已创建恢复任务 ${nextJobId}，正在跳转...`);
      window.location.href = buildDetailPageUrl(nextJobId);
    } catch (error) {
      const activeJobId = activeDerivedJobId(error);
      if (activeJobId) {
        setText("detail-rerun-status", `已有恢复任务 ${activeJobId} 正在运行，正在切换...`);
        window.location.href = buildDetailPageUrl(activeJobId);
        return;
      }
      setText("detail-rerun-status", error.message || String(error));
      button.disabled = false;
    }
  });
}
