/**
 * Permission profiles, MCP ToolAnnotations helpers, and destructive confirmation guards.
 * Mirrors mcp/retainpdf_mcp/permissions.py 100%.
 */

export const PermissionProfile = Object.freeze({
  READONLY: "readonly",
  STANDARD: "standard",
  FULL: "full",
});

export const PermissionTier = Object.freeze({
  READ: "R",
  WRITE: "W",
  DESTRUCTIVE: "D",
});

const VALID_PROFILES = new Set(Object.values(PermissionProfile));

export class PermissionDeniedError extends Error {
  constructor(message) {
    super(message);
    this.name = "PermissionDeniedError";
    this.code = "permission_denied";
  }
}

export function normalizeProfile(profile) {
  const text = String(profile || "full").trim().toLowerCase();
  if (!VALID_PROFILES.has(text)) {
    throw new Error(`invalid permission profile '${text}'`);
  }
  return text;
}

export function isToolAllowed(
  profile,
  tier,
  { isRawApi = false, allowRawApi = false, hasReadActions = false } = {},
) {
  const prof = normalizeProfile(profile);
  if (isRawApi) {
    return prof === PermissionProfile.FULL && Boolean(allowRawApi);
  }
  if (prof === PermissionProfile.FULL) {
    return true;
  }
  if (prof === PermissionProfile.STANDARD) {
    return tier === PermissionTier.READ || tier === PermissionTier.WRITE || Boolean(hasReadActions);
  }
  // readonly
  return tier === PermissionTier.READ || Boolean(hasReadActions);
}

export function requirePermission(
  profile,
  requiredTier,
  toolName,
  { action = "", isRawApi = false, allowRawApi = false } = {},
) {
  const prof = normalizeProfile(profile);
  let allowed = false;
  if (isRawApi) {
    allowed = prof === PermissionProfile.FULL && Boolean(allowRawApi);
  } else if (prof === PermissionProfile.FULL) {
    allowed = true;
  } else if (prof === PermissionProfile.STANDARD) {
    allowed = requiredTier === PermissionTier.READ || requiredTier === PermissionTier.WRITE;
  } else if (prof === PermissionProfile.READONLY) {
    allowed = requiredTier === PermissionTier.READ;
  }

  if (!allowed) {
    const suffix = action ? ` (action=${action})` : "";
    if (isRawApi) {
      throw new PermissionDeniedError(
        `permission_denied: ${toolName} requires --permission-profile=full AND --allow-raw-api / RETAINPDF_MCP_ALLOW_RAW_API=1.`,
      );
    }
    throw new PermissionDeniedError(
      `permission_denied: ${toolName}${suffix} requires tier ${requiredTier} ` +
        `which is disabled under permission profile '${prof}'.`,
    );
  }
}

export function makeAnnotations({
  readOnly = false,
  destructive = false,
  idempotent = false,
  openWorld = false,
  title = null,
} = {}) {
  const ann = {
    readOnlyHint: Boolean(readOnly),
    destructiveHint: Boolean(destructive),
    idempotentHint: Boolean(idempotent),
    openWorldHint: Boolean(openWorld),
  };
  if (title) {
    ann.title = String(title);
  }
  return ann;
}

export function confirmationRequiredResponse({
  operation,
  target,
  impact,
  warnings = null,
  hint = "",
}) {
  const result = {
    confirmation_required: true,
    dry_run: true,
    operation,
    target,
    impact,
    hint: hint || "Re-run this tool with confirm=true to permanently execute the deletion.",
  };
  if (warnings && warnings.length > 0) {
    result.warnings = warnings;
  }
  return result;
}
