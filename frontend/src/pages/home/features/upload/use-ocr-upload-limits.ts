import { useEffect, useState } from "react";
import {
  defaultPaddleApiUrl,
  fetchCapabilities,
  resolveOcrUploadLimits,
  type ResolvedOcrUploadLimits,
} from "../../composition/external.js";
import { useHomeServices } from "../../home-services-context.js";
import { useStoreSnapshot } from "../../../../shared/react/use-store.js";

export interface UseOcrUploadLimitsOptions {
  workflow?: string;
  isRemoteUrl?: boolean;
  hasPageRanges?: boolean;
  enabled?: boolean;
}

export function useOcrUploadLimits(options: UseOcrUploadLimitsOptions = {}): ResolvedOcrUploadLimits {
  const { workflow: explicitWorkflow, isRemoteUrl, hasPageRanges, enabled = true } = options;
  const services = useHomeServices();
  const state = useStoreSnapshot(services.ports.credentialsStatePort.store);
  useStoreSnapshot(services.stores.workflowView);
  const credentials = state.credentials;
  const provider = credentials.ocrProvider;
  const paddleApiUrl = `${credentials.ocrOptions?.paddle?.paddleApiUrl ?? ""}`.trim()
    || `${defaultPaddleApiUrl?.() || ""}`.trim();
  const transport = `${credentials.ocrOptions?.paddle?.transport ?? ""}`.trim();
  const workflow = explicitWorkflow
    ?? services.features.workflowFeature?.currentWorkflow?.()
    ?? "book";
  const [caps, setCaps] = useState<any>(null);
  useEffect(() => {
    if (!enabled) return;
    let live = true;
    fetchCapabilities().then((value) => { if (live) setCaps(value); }).catch(() => { if (live) setCaps(null); });
    return () => { live = false; };
  }, [provider, enabled]);
  return resolveOcrUploadLimits(provider, caps, {
    workflow,
    paddleApiUrl,
    isRemoteUrl,
    hasPageRanges,
    transport,
  });
}
