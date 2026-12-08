from services.translation.core.reading_order import continuation_reading_order
from services.translation.services.continuation.rules import bbox
from services.translation.services.continuation.rules import normalize_text


def candidate_continuation_pairs(payload: list[dict]) -> list[dict]:
    item_by_id = {item.get("item_id", ""): item for item in payload}
    pairs: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for item in payload:
        next_id = item.get("continuation_candidate_next_id", "") or ""
        item_id = item.get("item_id", "") or ""
        if not item_id or not next_id:
            continue
        pair_key = (item_id, next_id)
        if pair_key in seen:
            continue
        next_item = item_by_id.get(next_id)
        if not next_item:
            continue
        seen.add(pair_key)
        pairs.append(
            {
                "prev_item_id": item_id,
                "next_item_id": next_id,
                "prev_text": normalize_text(item.get("protected_source_text", "")),
                "next_text": normalize_text(next_item.get("protected_source_text", "")),
                "prev_page_idx": item.get("page_idx", -1),
                "next_page_idx": next_item.get("page_idx", -1),
                "prev_bbox": bbox(item),
                "next_bbox": bbox(next_item),
            }
        )
    return pairs


def apply_candidate_pair_joins(payload: list[dict], approved_pairs: list[tuple[str, str]]) -> int:
    if not approved_pairs:
        return 0
    ordered_payload = continuation_reading_order(payload)
    order = {str(item.get("item_id", "")): index for index, item in enumerate(ordered_payload)}
    item_by_id = {str(item.get("item_id", "")): item for item in ordered_payload}
    parent: dict[str, str] = {}

    def find(item_id: str) -> str:
        parent.setdefault(item_id, item_id)
        while parent[item_id] != item_id:
            parent[item_id] = parent[parent[item_id]]
            item_id = parent[item_id]
        return item_id

    def union(left_id: str, right_id: str) -> None:
        parent[find(left_id)] = find(right_id)

    approved = [
        (str(prev_id), str(next_id))
        for prev_id, next_id in approved_pairs
        if str(prev_id) in item_by_id and str(next_id) in item_by_id
    ]
    for prev_id, next_id in approved:
        union(prev_id, next_id)

    existing_groups: dict[str, list[str]] = {}
    for item in ordered_payload:
        group_id = str(item.get("continuation_group") or "")
        item_id = str(item.get("item_id", "") or "")
        if group_id and item_id:
            existing_groups.setdefault(group_id, []).append(item_id)
    touched = {find(item_id) for pair in approved for item_id in pair}
    for members in existing_groups.values():
        if any(member in parent and find(member) in touched for member in members):
            for member in members[1:]:
                union(members[0], member)

    components: dict[str, list[str]] = {}
    for item_id in parent:
        components.setdefault(find(item_id), []).append(item_id)

    group_index = 1000
    annotated = 0

    for member_ids in sorted(components.values(), key=lambda ids: min(order[item_id] for item_id in ids)):
        if len(member_ids) < 2:
            continue
        chain = [item_by_id[item_id] for item_id in sorted(member_ids, key=order.__getitem__)]
        group_index += 1
        group_id = f"cg-review-{group_index:04d}"
        for pos, item in enumerate(chain):
            annotated += 1
            item["continuation_group"] = group_id
            item["continuation_decision"] = "review_joined"
            item["continuation_candidate_prev_id"] = ""
            item["continuation_candidate_next_id"] = ""
            item["continuation_prev_text"] = normalize_text(chain[pos - 1].get("protected_source_text", "")) if pos > 0 else ""
            item["continuation_next_text"] = normalize_text(chain[pos + 1].get("protected_source_text", "")) if pos < len(chain) - 1 else ""

    return annotated

