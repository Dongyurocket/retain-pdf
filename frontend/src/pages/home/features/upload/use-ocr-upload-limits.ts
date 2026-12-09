import { useEffect, useState } from "react";
import { fetchCapabilities, resolveOcrUploadLimits } from "../../composition/external.js";
import { useHomeServices } from "../../home-services-context.js";
import { useStoreSnapshot } from "../../../../shared/react/use-store.js";

export function useOcrUploadLimits() {
  const services = useHomeServices();
  const state = useStoreSnapshot(services.ports.credentialsStatePort.store);
  const provider = state.credentials.ocrProvider;
  const [caps, setCaps] = useState<any>(null);
  useEffect(() => {
    let live = true;
    fetchCapabilities().then((value) => { if (live) setCaps(value); }).catch(() => { if (live) setCaps(null); });
    return () => { live = false; };
  }, [provider]);
  return resolveOcrUploadLimits(provider, caps);
}
