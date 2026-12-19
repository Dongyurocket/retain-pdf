"""Inspect OCR gaps after rescaling to PDF points."""
from difflib import SequenceMatcher
import re
import unicodedata

from services.document_schema.pdf_text_recovery import _replace_block_text


def _compact(text: str) -> str:
    text = re.sub(r"(?<=\w)-\s*\n(?=\w)", "", text)
    return "".join(unicodedata.normalize("NFKC", text).split())


def _read(page, block):
    box = block.get("bbox") or []
    if len(box) != 4:
        return [], []
    groups = page.get_text("dict", clip=box).get("blocks", [])
    lines = [line for group in groups for line in group.get("lines", [])]
    strings = ["".join(span["text"] for span in line["spans"]) for line in lines]
    return lines, strings


def _coverage(expected, actual):
    if not expected:
        return 0
    matches = SequenceMatcher(None, expected, actual, autojunk=False).get_matching_blocks()
    return sum(match.size for match in matches) / len(expected)


def _shares_fragment(fragments, text):
    return any(text[i:i+12] in fragments for i in range(len(text) - 11))


def inspect_empty_body(document, pdf):
    """Only independent, unambiguous prose may be restored without paired replay evidence."""
    records = []
    pages = document.get("pages", [])
    for index, page in enumerate(pages):
        for block in page.get("blocks", []):
            if block.get("sub_type") != "body" or (block.get("text") or "").strip():
                continue
            if (block.get("content") or {}).get("text") or (block.get("policy") or {}).get("translate") is False:
                continue
            record = {"page_index": index, "block_id": block.get("block_id"), "status": "no_text_layer"}
            records.append(record)
            if index >= len(pdf):
                continue
            lines, strings = _read(pdf[index], block)
            target = _compact("\n".join(strings))
            if not target:
                continue
            record["status"] = "uncertain"
            peers = [(i, peer) for i in range(max(0, index - 1), min(len(pages), index + 2))
                     for peer in pages[i].get("blocks", []) if peer is not block and peer.get("text")]
            absorbed = [(i, peer) for i, peer in peers if target in _compact(peer["text"])]
            if absorbed:
                record.update(status="possible_duplicate", candidates=[b.get("block_id") for _, b in absorbed])
                if len(absorbed) == 1 and absorbed[0][0] == index - 1:
                    previous = absorbed[0][1]
                    _, previous_lines = _read(pdf[index - 1], previous)
                    prefix = _compact("\n".join(previous_lines))
                    combined = _compact(previous["text"])
                    record.update(prefix_coverage=_coverage(prefix, combined[:len(prefix)]),
                                  suffix_coverage=_coverage(target, combined[-len(target):]))
                    if prefix and combined == prefix + target and combined.count(target) == 1:
                        record.update(status="paired_review_required", normalized_cut=len(prefix))
                continue
            # Short matches, multi-column regions, rotated text and embedded
            # mathematics require evidence beyond plain PDF text extraction.
            x0, _, x1, _ = block["bbox"]
            if len(target) < 48 or x1 - x0 < .6 * pdf[index].rect.width:
                continue
            if not target[0].isalpha() or not target.endswith((".", "!", "?", "。", "！", "？")):
                continue
            if any(target[::-1] in _compact(peer["text"]) for _, peer in peers):
                continue
            if not re.fullmatch(r"[\w\s,.!?;:'’“”‘、，。！？：；—-]+", " ".join(strings)):
                continue
            if any(line.get("dir") != (1.0, 0.0) for line in lines):
                continue
            if any(a["bbox"][3] > b["bbox"][1] + 3 for a, b in zip(lines, lines[1:])):
                continue
            fragments = {target[i:i+12] for i in range(len(target) - 11)}
            if any(_shares_fragment(fragments, _compact(peer["text"])) for _, peer in peers):
                continue
            if any(segment.get("type") != "text" or segment.get("text") for segment in block.get("segments", [])):
                continue
            _replace_block_text(block, lines, strings)
            block["line_texts"] = strings
            block["text_flow"] = "flow"
            block.setdefault("content", {}).update(text=block["text"], text_flow="flow", line_texts=strings)
            block.setdefault("geometry", {})["bbox"] = list(block["bbox"])
            block.setdefault("metadata", {})["pdf_text_recovered"] = True
            block.setdefault("policy", {}).update(translate=True, translate_reason="independent_pdf_prose")
            record["status"] = "independent_recovered"
    if records:
        document.setdefault("derived", {})["empty_body_review"] = records
    return records
