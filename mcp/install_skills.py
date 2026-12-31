#!/usr/bin/env python3
"""Install and verify RetainPDF Lite external Agent Skills.

Stdlib-only CLI supporting:
- Copying or symlinking the 3 active RetainPDF Lite skills (`retainpdf-translate`,
  `retainpdf-quality-and-rerender`, `retainpdf-ops-and-glossary`) into Antigravity,
  Claude Code, Codex, or custom paths.
- Explicit RetainPDF-only skill-ID allowlist and retired-skill list (`retainpdf-library-and-qa`)
  so installation and optional `--prune-retired` migration NEVER touch PaperQuay skills,
  third-party skills, symlinks, or user-modified directories.
- `--dry-run` preview mode.
- `--verify` static + live bidirectional cross-check of the active skill roster, YAML frontmatter,
  relative reference links, and 100% alignment between `retainpdf_*` tool names referenced in
  `skills/retainpdf-*/**/*.md` and the live RetainPDF Lite MCP tool registry under `mcp/retainpdf_mcp`.
"""

from __future__ import annotations

import argparse
import ast
import asyncio
import hashlib
import inspect
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any

SKILL_PREFIX = "retainpdf-"
ACTIVE_SKILL_IDS: tuple[str, ...] = (
    "retainpdf-translate",
    "retainpdf-quality-and-rerender",
    "retainpdf-ops-and-glossary",
)
RETIRED_SKILL_IDS: tuple[str, ...] = ("retainpdf-library-and-qa",)
OWNED_SKILL_IDS: frozenset[str] = frozenset((*ACTIVE_SKILL_IDS, *RETIRED_SKILL_IDS))

# LF-normalized SHA-256 fingerprints of official shipped retired SKILL.md files.
RETIRED_SKILL_OFFICIAL_SHA256: dict[str, frozenset[str]] = {
    "retainpdf-library-and-qa": frozenset(
        {
            "de45f9025d44c39d8cea60c17338e8b87105b06f37580cef38ee24c97c850db6",
        }
    ),
}

TOOL_NAME_RE = re.compile(r"\bretainpdf_[a-z0-9_]+\b")
MD_LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#]+)(?:#[^)]*)?\)")
KEBAB_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
MAX_DESCRIPTION_CHARS = 1024

TARGET_DIRS = {
    "antigravity": lambda: Path.home() / ".agents" / "skills",
    "claude": lambda: Path.home() / ".claude" / "skills",
    "codex": lambda: Path.home() / ".codex" / "skills",
}


def default_repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _lf_sha256(file_path: Path) -> str:
    raw = file_path.read_bytes().replace(b"\r\n", b"\n")
    return hashlib.sha256(raw).hexdigest()


def discover_skill_dirs(skills_root: Path, requested: list[str] | None = None) -> list[Path]:
    """Discover active RetainPDF Lite skill directories restricted to ACTIVE_SKILL_IDS."""
    if not skills_root.is_dir():
        raise FileNotFoundError(f"Skills directory not found: {skills_root}")
    found = sorted(
        (
            p
            for p in skills_root.iterdir()
            if p.is_dir() and p.name in ACTIVE_SKILL_IDS
        ),
        key=lambda p: ACTIVE_SKILL_IDS.index(p.name),
    )
    if not requested:
        return found
    by_name = {p.name: p for p in found}
    retired_req = [name for name in requested if name in RETIRED_SKILL_IDS]
    if retired_req:
        raise ValueError(
            f"Retired skill(s) cannot be installed in RetainPDF Lite: {', '.join(retired_req)}. "
            f"Active skills: {', '.join(ACTIVE_SKILL_IDS)}"
        )
    missing = [name for name in requested if name not in by_name]
    if missing:
        raise ValueError(
            f"Unknown skill(s): {', '.join(missing)}. Available: {', '.join(sorted(by_name))}"
        )
    return [by_name[name] for name in requested]


def inspect_retired_install(dest_root: Path, skill_id: str) -> str:
    """Classify an installed retired RetainPDF skill directory safely.

    Returns one of: 'absent', 'symlink', 'official', 'user_modified'.
    Strictly rejects any skill_id outside RETIRED_SKILL_IDS.
    """
    if skill_id not in RETIRED_SKILL_IDS:
        raise ValueError(
            f"Refusing to inspect non-retired or non-RetainPDF skill {skill_id!r}; "
            f"allowed retired IDs: {', '.join(RETIRED_SKILL_IDS)}"
        )
    dst = dest_root / skill_id
    if dst.is_symlink():
        return "symlink"
    if not dst.exists():
        return "absent"
    if not dst.is_dir():
        return "user_modified"

    expected_hashes = RETIRED_SKILL_OFFICIAL_SHA256.get(skill_id, frozenset())
    entries = list(dst.iterdir())
    if len(entries) != 1 or entries[0].name != "SKILL.md" or entries[0].is_symlink() or not entries[0].is_file():
        return "user_modified"

    try:
        actual_hash = _lf_sha256(entries[0])
    except OSError:
        return "user_modified"
    return "official" if actual_hash in expected_hashes else "user_modified"


def parse_yaml_frontmatter(text: str) -> tuple[dict[str, str], list[str]]:
    """Minimal stdlib YAML frontmatter parser for SKILL.md (`name`, `description`, etc.)."""
    errors: list[str] = []
    normalized = text.replace("\r\n", "\n")
    if not normalized.startswith("---\n"):
        return {}, ["Missing opening YAML frontmatter delimiter '---' on line 1."]

    end_idx = normalized.find("\n---", 4)
    if end_idx == -1:
        return {}, ["Missing closing YAML frontmatter delimiter '---'."]

    after_close = normalized[end_idx + 4 :]
    if after_close and not after_close.startswith("\n"):
        errors.append("Closing YAML frontmatter delimiter '---' must be on its own line.")

    block = normalized[4:end_idx]
    lines = block.split("\n")
    data: dict[str, str] = {}
    i = 0
    while i < len(lines):
        raw_line = lines[i]
        if not raw_line.strip() or raw_line.lstrip().startswith("#"):
            i += 1
            continue
        if "\t" in raw_line:
            errors.append(f"Tab character found in frontmatter line {i + 2}.")
        if ":" not in raw_line or raw_line.startswith(" "):
            errors.append(f"Malformed frontmatter line {i + 2}: {raw_line!r}")
            i += 1
            continue

        key, rest = raw_line.split(":", 1)
        key = key.strip()
        value = rest.strip()
        if not key:
            errors.append(f"Empty key in frontmatter line {i + 2}.")
            i += 1
            continue

        if value in {">", "|", ">-", "|-"}:
            folded = value.startswith(">")
            buf: list[str] = []
            i += 1
            while i < len(lines) and (lines[i].startswith(" ") or not lines[i].strip()):
                buf.append(lines[i].strip())
                i += 1
            data[key] = (" ".join(part for part in buf if part) if folded else "\n".join(buf)).strip()
            continue

        if (len(value) >= 2) and (
            (value[0] == '"' and value[-1] == '"') or (value[0] == "'" and value[-1] == "'")
        ):
            value = value[1:-1]
        data[key] = value
        i += 1

    return data, errors


def _extract_tools_from_fastmcp(server: Any) -> set[str]:
    names: set[str] = set()
    if server is None:
        return names
    if isinstance(server, tuple) and server:
        server = server[0]

    # FastMCP v1/v2 async list_tools()
    list_tools = getattr(server, "list_tools", None)
    if callable(list_tools):
        try:
            res = list_tools()
            if inspect.isawaitable(res):
                res = asyncio.run(res)
            for item in res or []:
                name = getattr(item, "name", None) or (item.get("name") if isinstance(item, dict) else None)
                if isinstance(name, str) and name.startswith(SKILL_PREFIX.replace("-", "_")):
                    names.add(name)
            if names:
                return names
        except Exception:
            pass

    # Fallback: internal tool manager inspection
    tm = getattr(server, "_tool_manager", None)
    if tm is not None:
        tools_dict = getattr(tm, "_tools", None)
        if isinstance(tools_dict, dict):
            for key in tools_dict:
                if isinstance(key, str) and key.startswith("retainpdf_"):
                    names.add(key)
    return names


def load_live_mcp_tools(mcp_dir: Path) -> tuple[set[str], str | None]:
    """Attempt to load live registered tools from `mcp/retainpdf_mcp` (full + allow_raw_api)."""
    prev_env = os.environ.get("RETAINPDF_MCP_ALLOW_RAW_API")
    prev_profile = os.environ.get("RETAINPDF_MCP_PROFILE")
    added_path = False
    mcp_dir_str = str(mcp_dir)
    if mcp_dir_str not in sys.path:
        sys.path.insert(0, mcp_dir_str)
        added_path = True

    try:
        os.environ["RETAINPDF_MCP_ALLOW_RAW_API"] = "1"
        os.environ["RETAINPDF_MCP_PROFILE"] = "full"

        candidates: list[Any] = []
        try:
            cfg_mod = __import__("retainpdf_mcp.config", fromlist=["Settings"])
            srv_mod = __import__("retainpdf_mcp.server", fromlist=["create_server"])
            settings_cls = getattr(cfg_mod, "Settings", None)
            create_srv = getattr(srv_mod, "create_server", None)
            if callable(settings_cls) and callable(create_srv):
                settings = settings_cls(
                    api_base="http://127.0.0.1:41000",
                    api_key="verify-only",
                    permission_profile="full",
                    allow_raw_api=True,
                )
                candidates.append(create_srv(settings=settings))
        except Exception:
            pass

        for mod_name in ("retainpdf_mcp.server", "retainpdf_mcp"):
            try:
                mod = __import__(mod_name, fromlist=["*"])
            except Exception:
                continue
            for attr_name in ("mcp", "server"):
                obj = getattr(mod, attr_name, None)
                if obj is not None:
                    candidates.append(obj)

        for candidate in candidates:
            tools = _extract_tools_from_fastmcp(candidate)
            if tools:
                return tools, "live"
        return set(), None
    finally:
        if prev_env is None:
            os.environ.pop("RETAINPDF_MCP_ALLOW_RAW_API", None)
        else:
            os.environ["RETAINPDF_MCP_ALLOW_RAW_API"] = prev_env
        if prev_profile is None:
            os.environ.pop("RETAINPDF_MCP_PROFILE", None)
        else:
            os.environ["RETAINPDF_MCP_PROFILE"] = prev_profile
        if added_path:
            try:
                sys.path.remove(mcp_dir_str)
            except ValueError:
                pass


def load_ast_mcp_tools(mcp_dir: Path) -> tuple[set[str], list[Path]]:
    """Statically parse Python AST under `mcp/retainpdf_mcp/` (or `mcp/retainpdf_mcp.py`)."""
    pkg_dir = mcp_dir / "retainpdf_mcp"
    py_files: list[Path] = []
    if pkg_dir.is_dir():
        py_files = sorted(pkg_dir.rglob("*.py"))
    entry_file = mcp_dir / "retainpdf_mcp.py"
    if entry_file.is_file() and not py_files:
        py_files = [entry_file]

    tools: set[str] = set()
    for py_file in py_files:
        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.name.startswith("retainpdf_"):
                    tools.add(node.name)
                for dec in node.decorator_list:
                    if isinstance(dec, ast.Call):
                        for kw in dec.keywords:
                            if (
                                kw.arg == "name"
                                and isinstance(kw.value, ast.Constant)
                                and isinstance(kw.value.value, str)
                                and kw.value.value.startswith("retainpdf_")
                            ):
                                tools.add(kw.value.value)
            elif isinstance(node, ast.Call):
                for kw in node.keywords:
                    if (
                        kw.arg == "name"
                        and isinstance(kw.value, ast.Constant)
                        and isinstance(kw.value.value, str)
                        and kw.value.value.startswith("retainpdf_")
                    ):
                        tools.add(kw.value.value)
    return tools, py_files


def verify_skills(skills_root: Path, mcp_dir: Path) -> int:
    """Validate active Lite skills, frontmatter, links, and 100% alignment with live Lite MCP tools."""
    if not skills_root.is_dir():
        print(f"[ERROR] Skills directory not found: {skills_root}", file=sys.stderr)
        return 1

    errors: list[str] = []

    present_retainpdf_dirs = sorted(
        p.name for p in skills_root.iterdir() if p.is_dir() and p.name.startswith(SKILL_PREFIX)
    )
    for retired in RETIRED_SKILL_IDS:
        if retired in present_retainpdf_dirs:
            errors.append(
                f"Retired skill directory '{retired}' is still present in {skills_root}; remove it for RetainPDF Lite."
            )
    unexpected = sorted(set(present_retainpdf_dirs) - set(ACTIVE_SKILL_IDS) - set(RETIRED_SKILL_IDS))
    if unexpected:
        errors.append(
            f"Unexpected '{SKILL_PREFIX}*' skill directories not in ACTIVE_SKILL_IDS: {', '.join(unexpected)}"
        )
    missing_active = [sid for sid in ACTIVE_SKILL_IDS if sid not in present_retainpdf_dirs]
    if missing_active:
        errors.append(f"Missing active RetainPDF Lite skill(s): {', '.join(missing_active)}")

    skill_dirs = discover_skill_dirs(skills_root)
    if not skill_dirs:
        print(f"[ERROR] No active '{SKILL_PREFIX}*' skill directories found in {skills_root}", file=sys.stderr)
        return 1

    referenced_tools: dict[str, set[Path]] = {}

    for skill_dir in skill_dirs:
        skill_md = skill_dir / "SKILL.md"
        if not skill_md.is_file():
            errors.append(f"{skill_dir.name}: missing SKILL.md")
            continue

        content = skill_md.read_text(encoding="utf-8")
        fm, fm_errors = parse_yaml_frontmatter(content)
        for err in fm_errors:
            errors.append(f"{skill_md.relative_to(skills_root)}: {err}")

        name = fm.get("name", "")
        desc = fm.get("description", "")
        if not name:
            errors.append(f"{skill_md.relative_to(skills_root)}: missing required frontmatter key 'name'")
        else:
            if name != skill_dir.name:
                errors.append(
                    f"{skill_md.relative_to(skills_root)}: frontmatter name '{name}' != directory '{skill_dir.name}'"
                )
            if not KEBAB_NAME_RE.match(name):
                errors.append(
                    f"{skill_md.relative_to(skills_root)}: invalid frontmatter name '{name}' (must be lowercase kebab-case)"
                )

        if not desc:
            errors.append(
                f"{skill_md.relative_to(skills_root)}: missing required frontmatter key 'description'"
            )
        elif len(desc) > MAX_DESCRIPTION_CHARS:
            errors.append(
                f"{skill_md.relative_to(skills_root)}: description length {len(desc)} exceeds {MAX_DESCRIPTION_CHARS} chars"
            )

        for md_file in sorted(skill_dir.rglob("*.md")):
            md_text = md_file.read_text(encoding="utf-8")
            rel_path = md_file.relative_to(skills_root)

            # Verify relative markdown links
            for match in MD_LINK_RE.finditer(md_text):
                href = match.group(1).strip()
                if not href or "://" in href or href.startswith("mailto:"):
                    continue
                target_path = (md_file.parent / href).resolve()
                if not target_path.exists():
                    errors.append(f"{rel_path}: broken relative link -> {href}")

            # Collect retainpdf_* tool references
            for tool_match in TOOL_NAME_RE.finditer(md_text):
                tool_name = tool_match.group(0)
                referenced_tools.setdefault(tool_name, set()).add(rel_path)

    # Load MCP tool registry (live preferred, AST fallback)
    live_tools, _ = load_live_mcp_tools(mcp_dir)
    ast_tools, ast_files = load_ast_mcp_tools(mcp_dir)

    if live_tools:
        registry_tools = live_tools
        registry_source = f"live MCP server ({len(live_tools)} tools)"
    elif ast_tools:
        registry_tools = ast_tools
        registry_source = f"AST static scan of {len(ast_files)} file(s) ({len(ast_tools)} tools)"
    else:
        registry_tools = set()
        registry_source = "none"
        errors.append(f"No retainpdf_* tools discovered in {mcp_dir}")

    unknown_tools = sorted(set(referenced_tools) - registry_tools)
    for tool_name in unknown_tools:
        files_str = ", ".join(str(p) for p in sorted(referenced_tools[tool_name]))
        errors.append(f"Unknown or retired MCP tool '{tool_name}' referenced in: {files_str}")

    uncovered_tools = sorted(registry_tools - set(referenced_tools))
    for tool_name in uncovered_tools:
        errors.append(f"Live Lite MCP tool '{tool_name}' is not documented in any active skill")

    print(f"Verified {len(skill_dirs)} active Lite skill(s) in {skills_root}: {', '.join(d.name for d in skill_dirs)}")
    print(f"MCP tool registry source: {registry_source}")
    print(f"Distinct retainpdf_* tools referenced in skills: {len(referenced_tools)}")

    if errors:
        print("\nVerification FAILED:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print("Verification PASSED: active skills, frontmatter, links, and 100% of live Lite MCP tools align.")
    return 0


def resolve_destination(target: str, dest: str | None) -> Path:
    if target == "path":
        if not dest:
            raise ValueError("--dest is required when --target path is specified.")
        return Path(dest).expanduser().resolve()
    if dest:
        raise ValueError(f"--dest can only be used with --target path (got --target {target}).")
    return TARGET_DIRS[target]().resolve()


def remove_existing(dst: Path) -> None:
    if dst.is_symlink() or dst.is_file():
        dst.unlink()
    elif dst.is_dir():
        shutil.rmtree(dst)


def migrate_retired_skills(
    dest_root: Path,
    *,
    prune_retired: bool = False,
    dry_run: bool = False,
) -> dict[str, str]:
    """Safely report or prune ONLY unmodified official retired RetainPDF skills in dest_root.

    Never touches non-RetainPDF skills (e.g. paperquay-*), symlinks, or user-modified directories.
    """
    prefix = "[DRY-RUN] " if dry_run else ""
    statuses: dict[str, str] = {}
    for retired_id in RETIRED_SKILL_IDS:
        state = inspect_retired_install(dest_root, retired_id)
        statuses[retired_id] = state
        dst = dest_root / retired_id
        if state == "absent":
            continue
        if state == "symlink":
            print(
                f"{prefix}SKIP RETIRED {retired_id}: symlink at {dst} (never removed automatically; remove manually if desired)"
            )
            continue
        if state == "user_modified":
            print(
                f"{prefix}SKIP RETIRED {retired_id}: user-modified directory at {dst} (preserved for manual review)"
            )
            continue
        if prune_retired:
            print(f"{prefix}PRUNE RETIRED {retired_id}: removing unmodified official retired copy at {dst}")
            if not dry_run:
                shutil.rmtree(dst)
        else:
            print(
                f"{prefix}NOTICE RETIRED {retired_id}: unmodified official retired copy found at {dst} "
                "(pass --prune-retired to remove safely)"
            )
    return statuses


def install_skills(
    skills_root: Path,
    dest_root: Path,
    mode: str,
    requested_skills: list[str] | None,
    force: bool,
    dry_run: bool,
    prune_retired: bool = False,
) -> int:
    skill_dirs = discover_skill_dirs(skills_root, requested_skills)
    if not skill_dirs:
        print(f"[ERROR] No active '{SKILL_PREFIX}*' skills found in {skills_root}", file=sys.stderr)
        return 1

    prefix = "[DRY-RUN] " if dry_run else ""
    print(f"{prefix}Target directory: {dest_root} (mode={mode}, skills={len(skill_dirs)})")

    if not dry_run:
        dest_root.mkdir(parents=True, exist_ok=True)

    for src in skill_dirs:
        if src.name not in ACTIVE_SKILL_IDS:
            continue
        dst = dest_root / src.name
        exists = dst.exists() or dst.is_symlink()
        if exists and not force:
            print(f"{prefix}SKIP {src.name} (already exists at {dst}; pass --force to replace)")
            continue

        action = "REPLACE" if exists else "INSTALL"
        print(f"{prefix}{action} {src.name}: {src} -> {dst} ({mode})")
        if dry_run:
            continue

        if exists:
            remove_existing(dst)

        if mode == "copy":
            shutil.copytree(src, dst)
        elif mode == "symlink":
            try:
                os.symlink(src, dst, target_is_directory=True)
            except OSError as exc:
                print(
                    f"[ERROR] Failed to create symlink for {src.name}: {exc}\n"
                    "Hint: On Windows, enable Developer Mode, run elevated, or use --mode copy.",
                    file=sys.stderr,
                )
                return 1
        else:
            raise ValueError(f"Unsupported mode: {mode}")

    if dest_root.exists():
        migrate_retired_skills(dest_root, prune_retired=prune_retired, dry_run=dry_run)

    print(f"{prefix}Done.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Install or verify RetainPDF Lite external Agent Skills."
    )
    parser.add_argument(
        "--target",
        choices=("antigravity", "claude", "codex", "path"),
        help="Destination client preset (or 'path' with --dest).",
    )
    parser.add_argument(
        "--dest",
        help="Custom destination skills directory (required when --target path).",
    )
    parser.add_argument(
        "--mode",
        choices=("copy", "symlink"),
        default="copy",
        help="Install mode: copy (default, safe on Windows) or symlink.",
    )
    parser.add_argument(
        "--skill",
        action="append",
        dest="skills",
        help="Install only specific active RetainPDF Lite skill name(s); repeatable.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite existing installed RetainPDF Lite skill directories/symlinks.",
    )
    parser.add_argument(
        "--prune-retired",
        action="store_true",
        help=(
            "Safely remove unmodified official copies of retired RetainPDF skills "
            "(retainpdf-library-and-qa) in the destination directory; never touches symlinks, "
            "user-modified directories, or non-RetainPDF skills."
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print planned install operations without writing to disk.",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Validate active Lite skills, SKILL.md frontmatter, links, and 100% alignment with live Lite MCP tools.",
    )
    parser.add_argument(
        "--skills-dir",
        type=Path,
        default=None,
        help="Override repo skills/ directory path.",
    )
    parser.add_argument(
        "--mcp-dir",
        type=Path,
        default=None,
        help="Override repo mcp/ directory path.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    repo_root = default_repo_root()
    skills_root = (args.skills_dir or (repo_root / "skills")).resolve()
    mcp_dir = (args.mcp_dir or (repo_root / "mcp")).resolve()

    if not args.verify and not args.target:
        parser.error("Specify --verify, --target <antigravity|claude|codex|path>, or both.")

    rc = 0
    if args.verify:
        rc = verify_skills(skills_root, mcp_dir)
        if rc != 0:
            return rc

    if args.target:
        try:
            dest_root = resolve_destination(args.target, args.dest)
            rc = install_skills(
                skills_root=skills_root,
                dest_root=dest_root,
                mode=args.mode,
                requested_skills=args.skills,
                force=args.force,
                dry_run=args.dry_run,
                prune_retired=args.prune_retired,
            )
        except (FileNotFoundError, ValueError) as exc:
            print(f"[ERROR] {exc}", file=sys.stderr)
            return 1

    return rc


if __name__ == "__main__":
    raise SystemExit(main())
