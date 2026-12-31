import {
  APP_EDITION,
  APP_VERSION,
  GITHUB_REPO,
  RELEASE_TAG_PREFIX,
} from "../../generated/app-version.js";

const GITHUB_RELEASES_URL = `https://api.github.com/repos/${GITHUB_REPO}/releases`;

function stripReleaseTagPrefix(value = "") {
  const trimmed = `${value || ""}`.trim();
  const escaped = RELEASE_TAG_PREFIX.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return trimmed.replace(new RegExp(`^${escaped}`, "i"), "");
}

function normalizeVersion(value = "") {
  return stripReleaseTagPrefix(value).replace(/^v/i, "");
}

export function isLiteReleaseTag(tagName = "") {
  return `${tagName || ""}`.trim().toLowerCase().startsWith(RELEASE_TAG_PREFIX.toLowerCase());
}

function numericPart(value = "") {
  const match = `${value || ""}`.match(/\d+/);
  const num = Number.parseInt(match?.[0] || "0", 10);
  return Number.isFinite(num) ? num : 0;
}

function betaNumber(value = "") {
  const match = `${value || ""}`.trim().match(/^beta(?:[.+-]?(\d+))?$/i);
  if (!match) {
    return null;
  }
  return numericPart(match[1] || "0");
}

function versionParts(value = "") {
  const [withoutBuild = ""] = normalizeVersion(value).split("+");
  const prereleaseIndex = withoutBuild.indexOf("-");
  const core = prereleaseIndex >= 0 ? withoutBuild.slice(0, prereleaseIndex) : withoutBuild;
  const prerelease = prereleaseIndex >= 0 ? withoutBuild.slice(prereleaseIndex + 1) : "";
  return {
    core: core.split(".").map(numericPart),
    beta: betaNumber(prerelease),
    stable: !prerelease,
  };
}

function compareCoreVersion(latestParts, currentParts) {
  const length = Math.max(latestParts.length, currentParts.length);
  for (let index = 0; index < length; index += 1) {
    const latestPart = latestParts[index] || 0;
    const currentPart = currentParts[index] || 0;
    if (latestPart > currentPart) {
      return 1;
    }
    if (latestPart < currentPart) {
      return -1;
    }
  }
  return 0;
}

function compareBetaVersion(latestParts, currentParts) {
  const latestIsBeta = latestParts.beta !== null;
  const currentIsBeta = currentParts.beta !== null;
  if (latestParts.stable && currentIsBeta) {
    return 1;
  }
  if (latestIsBeta && currentParts.stable) {
    return -1;
  }
  if (!latestIsBeta || !currentIsBeta) {
    return 0;
  }
  return latestParts.beta - currentParts.beta;
}

function compareVersions(latest, current) {
  const latestParts = versionParts(latest);
  const currentParts = versionParts(current);
  const coreResult = compareCoreVersion(latestParts.core, currentParts.core);
  if (coreResult !== 0) {
    return coreResult;
  }
  return compareBetaVersion(latestParts, currentParts);
}

export function isNewerVersion(latest = "", current = APP_VERSION) {
  if (!normalizeVersion(latest)) {
    return false;
  }
  return compareVersions(latest, current) > 0;
}

export function selectLatestLiteRelease(releases: any[] = []) {
  if (!Array.isArray(releases)) {
    return null;
  }
  let best: any = null;
  for (const item of releases) {
    if (!item || item.draft) {
      continue;
    }
    if (!isLiteReleaseTag(item.tag_name)) {
      continue;
    }
    if (!best || compareVersions(item.tag_name, best.tag_name) > 0) {
      best = item;
    }
  }
  return best;
}

export async function fetchLatestGithubRelease() {
  const resp = await fetch(GITHUB_RELEASES_URL, {
    headers: {
      Accept: "application/vnd.github+json",
    },
  });
  if (!resp.ok) {
    throw new Error(`检查更新失败: GitHub ${resp.status}`);
  }
  const payload = await resp.json();
  const selected = Array.isArray(payload)
    ? selectLatestLiteRelease(payload)
    : (payload && !payload.draft && isLiteReleaseTag(payload.tag_name) ? payload : null);
  if (!selected) {
    return {
      tag_name: "",
      name: "RetainPDF Lite",
      body: "当前尚未发布新的 RetainPDF Lite 版本。",
      html_url: `https://github.com/${GITHUB_REPO}/releases`,
      published_at: "",
    };
  }
  return selected;
}

export function normalizeReleaseInfo(release: any = {}) {
  const rawTag = `${release?.tag_name || release?.name || ""}`.trim();
  const latestVersion = stripReleaseTagPrefix(rawTag);
  return {
    edition: APP_EDITION,
    tagName: rawTag,
    currentVersion: APP_VERSION,
    latestVersion,
    hasUpdate: isNewerVersion(rawTag, APP_VERSION),
    title: release?.name || (latestVersion ? `RetainPDF Lite ${latestVersion}` : "RetainPDF Lite 更新"),
    body: release?.body || "",
    htmlUrl: release?.html_url || `https://github.com/${GITHUB_REPO}/releases`,
    publishedAt: release?.published_at || "",
  };
}
