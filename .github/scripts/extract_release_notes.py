from __future__ import annotations

import argparse
import re
from pathlib import Path

SECTION_HEADING_RE = re.compile(r"^##\s+\[?([^\]\s]+)\]?(?:\s|$)")
REFERENCE_LINK_RE = re.compile(r"^\[[^\]]+\]:\s+https?://\S+\s*$")
CLASSIC_RELEASE_TAG = "v5.2.0"
DEFAULT_REPO_SLUG = "Dongyurocket/retain-pdf"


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
        help="Git release tag (for example lite-v1.0.0 or v5.2.0)",
    )
    parser.add_argument(
        "--edition",
        choices=("auto", "lite", "classic"),
        default="auto",
        help="Release edition track (auto detects lite-v* vs v*).",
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
        help="GitHub repository slug (owner/repo) for links",
    )
    return parser.parse_args()


def _detect_edition(tag: str, explicit: str = "auto") -> str:
    if explicit in {"lite", "classic"}:
        return explicit
    return "lite" if tag.strip().lower().startswith("lite-v") else "classic"


def _strip_tag_version(value: str) -> str:
    cleaned = value.strip()
    lower = cleaned.lower()
    if lower.startswith("lite-v"):
        return cleaned[6:]
    return cleaned.lstrip("vV")


def _extract_by_matchers(changelog_text: str, matcher_keys: list[str]) -> str:
    lines = changelog_text.splitlines()
    for target in matcher_keys:
        if not target:
            continue
        collecting = False
        collected: list[str] = []
        for line in lines:
            heading_match = SECTION_HEADING_RE.match(line)
            if heading_match:
                if collecting:
                    break
                heading_token = heading_match.group(1).strip()
                candidates = {
                    heading_token.lower(),
                    heading_token.lstrip("vV").lower(),
                    _strip_tag_version(heading_token).lower(),
                }
                if target.lower() in candidates:
                    collecting = True
                continue
            if collecting:
                collected.append(line)

        if not collected:
            continue

        while collected and (not collected[-1].strip() or REFERENCE_LINK_RE.match(collected[-1].strip())):
            collected.pop()
        while collected and not collected[0].strip():
            collected.pop(0)
        return "\n".join(collected).strip()
    return ""


def extract_section(changelog_text: str, tag: str) -> str:
    raw = tag.strip()
    stripped = _strip_tag_version(raw)
    keys = [raw]
    if stripped and stripped.lower() != raw.lower():
        keys.append(stripped)
    return _extract_by_matchers(changelog_text, keys)


def build_lite_banner(repo: str = "") -> str:
    slug = repo.strip() or DEFAULT_REPO_SLUG
    classic_release_url = f"https://github.com/{slug}/releases/tag/{CLASSIC_RELEASE_TAG}"
    classic_setup_url = (
        f"https://github.com/{slug}/releases/download/{CLASSIC_RELEASE_TAG}/"
        f"RetainPDF-Windows-{CLASSIC_RELEASE_TAG.lstrip('v')}-Setup.exe"
    )
    return "\n".join(
        [
            "> [!IMPORTANT]",
            "> **关于 RetainPDF Lite（纯翻译精简版）**",
            ">",
            "> - **功能定位**：本版本专注 PDF OCR、保留排版翻译、公式/表格/目录渲染、质检重试与 MCP 集成，**已移除内置知识库与 AI 问答**（长期文献管理、跨文献检索与问答推荐搭配 PaperQuay）。",
            "> - **独立安装、零覆盖老版**：本安装包使用独立应用身份（`RetainPDF Lite` / `com.dongyurocket.retainpdf.lite`）与独立数据目录（`%APPDATA%\\retain-pdf-lite-desktop`），**不会覆盖或修改老版 `RetainPDF v5.2.0` 的程序与任何本地数据**，两版支持同机并存，且更新通道完全隔离。",
            f"> - **需要内置知识库与 AI 问答？** 请继续使用或下载经典完整版 **RetainPDF Classic {CLASSIC_RELEASE_TAG}**：[查看 {CLASSIC_RELEASE_TAG} Release]({classic_release_url}) ｜ [直达下载 RetainPDF-Windows-5.2.0-Setup.exe]({classic_setup_url})",
        ]
    )


def build_release_notes(
    changelog_text: str,
    *,
    tag: str,
    repo: str = "",
    edition: str = "auto",
) -> str:
    normalized_tag = tag.strip()
    resolved_edition = _detect_edition(normalized_tag, edition)
    version = _strip_tag_version(normalized_tag)
    body = extract_section(changelog_text, normalized_tag)

    parts: list[str] = []
    if resolved_edition == "lite":
        parts.append(build_lite_banner(repo))
        parts.append(f"## RetainPDF Lite v{version}（纯翻译精简版｜不含知识库与 AI 问答）")
    else:
        parts.append(f"## RetainPDF {normalized_tag}")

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
    notes = build_release_notes(
        changelog_text,
        tag=args.tag,
        repo=args.repo,
        edition=args.edition,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(notes, encoding="utf-8", newline="\n")
    print(f"extracted release notes for {args.tag} (edition={args.edition}): {args.output} ({len(notes)} chars)")


if __name__ == "__main__":
    main()
