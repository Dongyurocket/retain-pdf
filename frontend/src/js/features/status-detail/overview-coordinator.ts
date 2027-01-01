export function createStatusDetailOverviewCoordinator({
  runtimePort,
  apiPrefix = "",
  fetchJobPayload,
  fetchJobEvents,
  fetchJobDiagnostics,
  fetchResumePlan,
  renderJob,
  renderOverviewSnapshot,
  setErrorText,
}: any = {}) {
  const state = {
    loadingPromise: null as Promise<void> | null,
    loadingJobId: "",
  };

  function cachedContextFor(jobId) {
    const previousContext = runtimePort.currentRenderContext(jobId);
    if (previousContext?.job) {
      return previousContext;
    }
    const fallbackJob = runtimePort.currentJobSnapshot?.();
    const fallbackJobId = `${fallbackJob?.job_id || ""}`.trim();
    return {
      ...(previousContext || {}),
      jobId,
      job: fallbackJob && (!fallbackJobId || fallbackJobId === jobId)
        ? fallbackJob
        : { job_id: jobId },
    };
  }

  async function loadFreshContext(jobId, previousContext) {
    const [payload, eventsPayload, diagnosticsPayload, resumePlan] = await Promise.all([
      fetchJobPayload ? fetchJobPayload(jobId, apiPrefix) : Promise.resolve(previousContext?.job),
      fetchJobEvents ? fetchJobEvents(jobId, apiPrefix, 200, 0).catch(() => previousContext?.events ?? null) : Promise.resolve(previousContext?.events ?? null),
      fetchJobDiagnostics ? fetchJobDiagnostics(jobId, apiPrefix).catch(() => null) : Promise.resolve(null),
      fetchResumePlan ? fetchResumePlan(jobId, apiPrefix).catch(() => null) : Promise.resolve(null),
    ]);
    if (!runtimePort.isCurrentJob(jobId)) {
      return null;
    }
    return runtimePort.applyOverviewPayload({
      payload,
      eventsPayload,
      diagnosticsPayload,
      resumePlan,
      fallbackJobId: jobId,
    });
  }

  async function ensureLoaded({ force = false }: any = {}) {
    const jobId = `${runtimePort.currentJobId() || ""}`.trim();
    if (!jobId) {
      return;
    }
    if (state.loadingPromise && state.loadingJobId === jobId && !force) {
      await state.loadingPromise;
      return;
    }
    const previousContext = runtimePort.currentRenderContext(jobId);
    renderOverviewSnapshot(cachedContextFor(jobId));
    const currentPromise = (async () => {
      try {
        const renderContext = await loadFreshContext(jobId, previousContext);
        if (!renderContext || !runtimePort.isCurrentJob(jobId)) {
          return;
        }
        const shouldRenderGlobal = typeof runtimePort.isGlobalJob === "function"
          ? runtimePort.isGlobalJob(jobId)
          : true;
        if (shouldRenderGlobal) {
          renderJob?.(renderContext);
        }
        renderOverviewSnapshot(renderContext);
      } catch (error) {
        if (runtimePort.isCurrentJob(jobId)) {
          setErrorText?.(error.message || String(error));
        }
      } finally {
        if (state.loadingPromise === currentPromise) {
          state.loadingPromise = null;
          state.loadingJobId = "";
        }
      }
    })();
    state.loadingPromise = currentPromise;
    state.loadingJobId = jobId;
    await currentPromise;
  }

  return {
    ensureLoaded,
    cachedContextFor,
  };
}
