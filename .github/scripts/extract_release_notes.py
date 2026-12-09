from __future__ import annotations

import argparse
import re
from pathlib import Path

SECTION_HEADING_RE = re.compile(r"^##\s+\[?v?([^\]\s]+)\]?(?:\s|$)")
REFERENCE_LINK_RE = re.compile(r"^\[[^\]]+\]:\s+https?://\S+\s*$")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Extract release notes for a tag from CHANGELOG.md.",
    )
    parser.add_argument(
        "--changelog",
        type=Path,
        required=True,
        help="Path to CHANGELOG.md",
    )
    parser.add_argument(
        "--tag",
        required=True,
        help="Git release tag (for example v4.4.0)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="Output Markdown file path for action-gh-release body_path",
    )
    parser.add_argument(
        "--repo",
        default="",
        help="GitHub repository slug (owner/repo) for the full changelog link",
    )
    return parser.parse_args()


def _normalize_version(value: str) -> str:
    return value.strip().lstrip("vV")


def extract_section(changelog_text: str, tag: str) -> str:
    target = _normalize_version(tag)
    if not target:
        return ""

    lines = changelog_text.splitlines()
    collecting = False
    collected: list[str] = []

    for line in lines:
        heading_match = SECTION_HEADING_RE.match(line)
        if heading_match:
            if collecting:
                break
            if _normalize_version(heading_match.group(1)) == target:
                collecting = True
            continue
        if collecting:
            collected.append(line)

    if not collected:
        return ""

    while collected and (not collected[-1].strip() or REFERENCE_LINK_RE.match(collected[-1].strip())):
        collected.pop()
    while collected and not collected[0].strip():
        collected.pop(0)

    return "\n".join(collected).strip()


def build_release_notes(changelog_text: str, *, tag: str, repo: str = "") -> str:
    normalized_tag = tag.strip()
    body = extract_section(changelog_text, normalized_tag)
    parts = [f"## RetainPDF {normalized_tag}"]
    if body:
        parts.append(body)
    if repo.strip():
        parts.append(
            f"完整变更日志见 [CHANGELOG.md](https://github.com/{repo.strip()}/blob/{normalized_tag}/CHANGELOG.md)。"
        )
    return "\n\n".join(parts) + "\n"


def main() -> None:
    args = parse_args()
    changelog_text = (
        args.changelog.read_text(encoding="utf-8-sig")
        if args.changelog.is_file()
        else ""
    )
    notes = build_release_notes(changelog_text, tag=args.tag, repo=args.repo)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(notes, encoding="utf-8", newline="\n")
    print(f"extracted release notes for {args.tag}: {args.output} ({len(notes)} chars)")


if __name__ == "__main__":
    main()
