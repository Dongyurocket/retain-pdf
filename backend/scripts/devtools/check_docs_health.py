#!/usr/bin/env python3
"""Read-only documentation health check for RetainPDF.

Checks:
1. Relative Markdown link existence across all governed .md files (0 broken links).
2. Disallowed hardcoded absolute paths (e.g. /home/..., C:\\...) in Markdown links,
   allowing only the documented Proma memory links inside AGENTS.md.
3. AGENTS.md non-whitespace character budget (<= 4000).
4. Mandatory `> Status: Archived` first-line header in historical archive directories.
5. Duplicate numeric prefixes (e.g. two `01-*.md`) in numbered doc directories.
6. Code-path existence check on backticked repository paths in key entry/canonical docs.

Usage:
    python backend/scripts/devtools/check_docs_health.py
    python backend/scripts/devtools/check_docs_health.py --repo-root .
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import defaultdict
from pathlib import Path
from urllib.parse import unquote

EXCLUDE_PARTS = {
    ".git",
    "node_modules",
    "target",
    "dist",
    "build",
    ".venv",
    "venv",
    "__pycache__",
    "data",
    "secrets",
    ".context",
    ".proma",
    ".pytest_cache",
    ".claude",
}

EXCLUDE_PREFIXES = (
    "backend/python/",
    "backend/typst-win32/",
    "desktop/dist/",
    "desktop/release/",
    "desktop/out/",
    "frontend/dist/",
    "desktop/app/frontend/",
)

ARCHIVE_REQUIRED_PREFIXES = (
    "doc/ops/",
    "doc/problem/",
    "experiments/",
    "doc/core/rust_api/archive/",
)
PLAN_STATUS_PREFIXES = (
    "doc/plans/",
)

NUMBERED_DIRS = (
    "doc/core/rust_api",
    "doc/adr",
    "doc/api/00-约定",
    "doc/api/01-任务",
    "doc/api/02-进度事件",
    "doc/api/03-OCR",
    "doc/api/04-翻译",
    "doc/api/05-渲染",
    "doc/api/06-阶段操作",
    "doc/api/07-产物下载",
    "doc/api/08-调试诊断",
)

KEY_CODEPATH_DOCS = (
    "AGENTS.md",
    "README.md",
    "CONTRIBUTING.md",
    "desktop/README.md",
    "frontend/README.md",
    "backend/README.md",
    "backend/rust_api/README.md",
    "backend/scripts/README.md",
    "doc/README.md",
    "doc/core/README.md",
    "doc/core/api/README.md",
    "doc/core/python/dependency_source_of_truth.md",
    "doc/core/contributing/testing.md",
)

AGENTS_BUDGET_HARD = 4000
AGENTS_BUDGET_WARN = 3500

LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)\r\n]+)\)")
CODE_SPAN_RE = re.compile(r"`([^`\r\n]+)`")
REPO_PATH_RE = re.compile(
    r"^(?:backend|frontend|desktop|doc|docker|mcp|resources)/[A-Za-z0-9_.\-/]+$"
)
IGNORED_DYNAMIC_PATH_PREFIXES = (
    "backend/rust_api/target",
    "backend/python",
    "backend/typst-win32",
    "backend/scripts/.env/",
    "backend/rust_api/auth.local.json",
    "desktop/app/frontend",
    "frontend/dist/",
)


def iter_governed_md(root: Path) -> list[tuple[str, Path]]:
    result: list[tuple[str, Path]] = []
    for p in sorted(root.rglob("*.md")):
        rel = p.relative_to(root).as_posix()
        if rel == "CHANGELOG.md":
            continue
        if set(p.relative_to(root).parts) & EXCLUDE_PARTS:
            continue
        if any(rel.startswith(pref) for pref in EXCLUDE_PREFIXES):
            continue
        result.append((rel, p))
    return result


def check_links_and_abs(root: Path, md_files: list[tuple[str, Path]]) -> tuple[list[str], list[str]]:
    broken: list[str] = []
    bad_abs: list[str] = []
    for rel, p in md_files:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        in_fence = False
        for idx, line in enumerate(lines, 1):
            if re.match(r"^\s*```", line):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            cleaned = CODE_SPAN_RE.sub("", line)
            for m in LINK_RE.finditer(cleaned):
                raw = m.group(1).strip()
                if raw.startswith("<") and raw.endswith(">"):
                    raw = raw[1:-1].strip()
                else:
                    raw = raw.split(' "')[0].strip()
                if re.match(r"^(https?://|mailto:|#|data:|sidecar://|file://)", raw, re.I):
                    continue
                path_part = raw.split("#", 1)[0].strip()
                if not path_part or path_part in ("URL", "url"):
                    continue
                decoded = unquote(path_part)
                if re.match(r"^(/|[A-Za-z]:[/\\])", decoded):
                    if rel == "AGENTS.md" and ".proma" in decoded:
                        continue
                    bad_abs.append(f"{rel}:{idx} -> {raw}")
                    continue
                target = (p.parent / decoded).resolve()
                if not target.exists():
                    broken.append(f"{rel}:{idx} -> {raw}")
    return broken, bad_abs


def check_agents_budget(root: Path) -> tuple[int, list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    p = root / "AGENTS.md"
    if not p.exists():
        return 0, ["AGENTS.md is missing"], []
    text = p.read_text(encoding="utf-8")
    non_ws = len(re.sub(r"\s+", "", text))
    if non_ws > AGENTS_BUDGET_HARD:
        errors.append(f"AGENTS.md non-whitespace chars {non_ws} > hard cap {AGENTS_BUDGET_HARD}")
    elif non_ws > AGENTS_BUDGET_WARN:
        warnings.append(f"AGENTS.md non-whitespace chars {non_ws} > warn threshold {AGENTS_BUDGET_WARN}")
    return non_ws, errors, warnings


def check_archive_headers(md_files: list[tuple[str, Path]]) -> tuple[int, list[str]]:
    checked = 0
    missing: list[str] = []
    for rel, p in md_files:
        if any(rel.startswith(pref) for pref in PLAN_STATUS_PREFIXES):
            checked += 1
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
            first = lines[0] if lines else ""
            if not re.match(r"^>\s*Status:\s*(?:Archived|Active|Draft)\b", first):
                missing.append(f"{rel} (line 1: {first[:60]!r})")
        elif any(rel.startswith(pref) for pref in ARCHIVE_REQUIRED_PREFIXES):
            checked += 1
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
            first = lines[0] if lines else ""
            if not re.match(r"^>\s*Status:\s*Archived\b", first):
                missing.append(f"{rel} (line 1: {first[:60]!r})")
    return checked, missing


def check_duplicate_numbers(root: Path) -> list[str]:
    dups: list[str] = []
    for rel_dir in NUMBERED_DIRS:
        d = root / rel_dir
        if not d.is_dir():
            continue
        by_num: dict[str, list[str]] = defaultdict(list)
        for p in sorted(d.glob("*.md")):
            m = re.match(r"^(\d+)[-_]", p.name)
            if m:
                by_num[m.group(1)].append(p.name)
        for num, names in sorted(by_num.items()):
            if len(names) > 1:
                dups.append(f"{rel_dir}: duplicate prefix {num} -> {names}")
    return dups


def check_key_code_paths(root: Path) -> tuple[int, list[str]]:
    checked = 0
    missing: list[str] = []
    for rel in KEY_CODEPATH_DOCS:
        p = root / rel
        if not p.exists():
            continue
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        in_fence = False
        for idx, line in enumerate(lines, 1):
            if re.match(r"^\s*```", line):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            for m in CODE_SPAN_RE.finditer(line):
                token = m.group(1).strip()
                if "*" in token or "<" in token or ">" in token or "{" in token or " " in token:
                    continue
                if not REPO_PATH_RE.match(token):
                    continue
                if any(token.startswith(pref) for pref in IGNORED_DYNAMIC_PATH_PREFIXES):
                    continue
                checked += 1
                if not (root / token).exists():
                    missing.append(f"{rel}:{idx} -> `{token}`")
    return checked, missing


def main() -> int:
    parser = argparse.ArgumentParser(description="Check RetainPDF documentation health.")
    parser.add_argument("--repo-root", default=".", help="Repository root directory (default: .)")
    args = parser.parse_args()

    root = Path(args.repo_root).resolve()
    md_files = iter_governed_md(root)

    broken, bad_abs = check_links_and_abs(root, md_files)
    agents_non_ws, agents_errs, agents_warns = check_agents_budget(root)
    archived_checked, archived_missing = check_archive_headers(md_files)
    dup_nums = check_duplicate_numbers(root)
    paths_checked, paths_missing = check_key_code_paths(root)

    print(f"Governed Markdown files : {len(md_files)}")
    print(f"AGENTS.md non-ws chars  : {agents_non_ws} / {AGENTS_BUDGET_HARD}")
    print(f"Broken relative links   : {len(broken)}")
    print(f"Hardcoded absolute links: {len(bad_abs)}")
    print(f"Archive header coverage : {archived_checked - len(archived_missing)} / {archived_checked}")
    print(f"Duplicate numbered docs : {len(dup_nums)}")
    print(f"Key code-path checks    : {paths_checked - len(paths_missing)} / {paths_checked}")

    for w in agents_warns:
        print(f"WARN: {w}")

    failures: list[tuple[str, list[str]]] = [
        ("AGENTS.md budget", agents_errs),
        ("Broken relative links", broken),
        ("Hardcoded absolute links", bad_abs),
        ("Missing Archived headers", archived_missing),
        ("Duplicate numeric prefixes", dup_nums),
        ("Missing referenced code paths", paths_missing),
    ]
    exit_code = 0
    for title, items in failures:
        if items:
            exit_code = 1
            print(f"\nFAIL [{title}] ({len(items)}):")
            for item in items:
                print(f"  - {item}")

    if exit_code == 0:
        print("\nOK: all documentation health checks passed.")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
