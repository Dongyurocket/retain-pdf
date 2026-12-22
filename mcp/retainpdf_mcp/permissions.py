"""Permission profiles, MCP ToolAnnotations helpers, and destructive confirmation guards."""

from __future__ import annotations

from enum import Enum
from typing import Any

from mcp.types import ToolAnnotations


class PermissionProfile(str, Enum):
    READONLY = "readonly"
    STANDARD = "standard"
    FULL = "full"


class PermissionTier(str, Enum):
    READ = "R"
    WRITE = "W"
    DESTRUCTIVE = "D"


def normalize_profile(profile: str | PermissionProfile) -> PermissionProfile:
    if isinstance(profile, PermissionProfile):
        return profile
    text = str(profile or "full").strip().lower()
    return PermissionProfile(text)


def is_tool_allowed(
    profile: str | PermissionProfile,
    tier: PermissionTier | str,
    *,
    is_raw_api: bool = False,
    allow_raw_api: bool = False,
    has_read_actions: bool = False,
) -> bool:
    """Decide whether a tool should be registered under the active permission profile."""
    prof = normalize_profile(profile)
    tier_enum = tier if isinstance(tier, PermissionTier) else PermissionTier(tier)
    if is_raw_api:
        return prof == PermissionProfile.FULL and bool(allow_raw_api)
    if prof == PermissionProfile.FULL:
        return True
    if prof == PermissionProfile.STANDARD:
        return tier_enum in (PermissionTier.READ, PermissionTier.WRITE) or has_read_actions
    # readonly
    return tier_enum == PermissionTier.READ or has_read_actions


def require_permission(
    profile: str | PermissionProfile,
    required_tier: PermissionTier | str,
    tool_name: str,
    *,
    action: str = "",
    is_raw_api: bool = False,
    allow_raw_api: bool = False,
) -> None:
    """Enforce runtime permission checks (including per-action guards on mixed tools)."""
    prof = normalize_profile(profile)
    tier_enum = required_tier if isinstance(required_tier, PermissionTier) else PermissionTier(required_tier)
    allowed = False
    if is_raw_api:
        allowed = prof == PermissionProfile.FULL and bool(allow_raw_api)
    elif prof == PermissionProfile.FULL:
        allowed = True
    elif prof == PermissionProfile.STANDARD:
        allowed = tier_enum in (PermissionTier.READ, PermissionTier.WRITE)
    elif prof == PermissionProfile.READONLY:
        allowed = tier_enum == PermissionTier.READ

    if not allowed:
        suffix = f" (action={action})" if action else ""
        if is_raw_api:
            raise PermissionError(
                f"permission_denied: {tool_name} requires --permission-profile=full AND --allow-raw-api / RETAINPDF_MCP_ALLOW_RAW_API=1."
            )
        raise PermissionError(
            f"permission_denied: {tool_name}{suffix} requires tier {tier_enum.value} "
            f"which is disabled under permission profile '{prof.value}'."
        )


def make_annotations(
    *,
    read_only: bool = False,
    destructive: bool = False,
    idempotent: bool = False,
    open_world: bool = False,
    title: str | None = None,
) -> ToolAnnotations:
    kwargs: dict[str, Any] = {
        "readOnlyHint": read_only,
        "destructiveHint": destructive,
        "idempotentHint": idempotent,
        "openWorldHint": open_world,
    }
    if title:
        kwargs["title"] = title
    return ToolAnnotations(**kwargs)


def confirmation_required_response(
    *,
    operation: str,
    target: dict[str, Any],
    impact: str,
    warnings: list[str] | None = None,
    hint: str = "",
) -> dict[str, Any]:
    """Return a structured dry-run preview when confirm=False on a destructive operation."""
    result: dict[str, Any] = {
        "confirmation_required": True,
        "dry_run": True,
        "operation": operation,
        "target": target,
        "impact": impact,
        "hint": hint or "Re-run this tool with confirm=True to permanently execute the deletion.",
    }
    if warnings:
        result["warnings"] = warnings
    return result
