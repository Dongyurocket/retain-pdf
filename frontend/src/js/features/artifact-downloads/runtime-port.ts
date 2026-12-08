import { defaultArtifactRuntimePort } from "../../job/artifact-runtime-port.js";

export function createArtifactDownloadsRuntimePort({
  currentJobId = () => "",
  currentJobSnapshot = (state) => defaultArtifactRuntimePort.currentJobSnapshot(state),
}: any = {}) {
  return Object.freeze({
    currentJobId(state) {
      return `${currentJobId(state) || ""}`.trim();
    },
    currentJobSnapshot(state) {
      return currentJobSnapshot(state) || null;
    },
  });
}
