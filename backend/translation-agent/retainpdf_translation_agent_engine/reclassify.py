"""Reclassify failed payload items that contain nothing to translate."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

SCRIPTS_ROOT = Path(__file__).resolve().parents[2] / "scripts"
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

from services.translation.core.item_reader import item_source_text
from services.translation.core.payload import load_translations
from services.translation.core.payload import save_translations
from services.translation.core.payload.parts.policy_state import mark_policy_skip
from retainpdf_translation_agent.checks import nothing_to_translate


def _reclassify_items(items: list[dict], *, apply: bool) -> list[dict]:
    changes: list[dict] = []
    for item in items:
        if not isinstance(item, dict) or str(item.get("final_status") or "") != "failed":
            continue
        if len(item.get("translation_unit_member_ids") or []) > 1:
            continue
        source = str(item_source_text(item) or "").strip()
        reason = nothing_to_translate(source)
        if not reason:
            continue
        changes.append({"item_id": str(item.get("item_id") or ""), "reason": reason, "source": source[:80]})
        if apply:
            mark_policy_skip(item, reason)
    return changes


def reclassify_failed_blocks(translated_dir: Path, *, apply: bool) -> list[dict]:
    """List or update failed blocks that should be preserved as source text."""
    translated_dir = Path(translated_dir)
    changes: list[dict] = []
    for path in sorted(translated_dir.glob("page-*.json")):
        items = load_translations(path, strict_contract=False)
        page_changes = _reclassify_items(items, apply=apply)
        if apply and page_changes:
            save_translations(path, items)
        changes.extend(page_changes)
    return changes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job_dir", type=Path, help="任务目录（里面有 translated/）")
    parser.add_argument("--apply", action="store_true", help="改写记录；不加只列出来")
    args = parser.parse_args(argv)
    translated = args.job_dir / "translated"
    if not translated.is_dir():
        parser.error(f"没有译文目录：{translated}")
    changes = reclassify_failed_blocks(translated, apply=args.apply)
    for change in changes:
        print(f"{change['item_id']}\t{change['reason']}\t{change['source']}")
    print(f"{'改记' if args.apply else '可以改记'} {len(changes)} 块为保留原文")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())