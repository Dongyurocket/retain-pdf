from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from services.translation.core.payload.parts.apply import apply_group_translated_entry
from services.translation.core.payload.parts.units import join_member_sources
from services.translation.core.payload.parts.units import pending_translation_items
from services.translation.services.continuation import pairs
from services.translation.services.continuation import state


def _item(
    item_id: str,
    page_idx: int,
    text: str,
    *,
    bbox: list[float] | None = None,
    block_type: str = "text",
    subtype: str = "body",
    layout_mode: str = "single",
    layout_zone: str = "single_column",
    boundary_role: str = "",
    zone_rank: int = -1,
    zone_size: int = 0,
    continuation_group: str = "",
    math_mode: str = "direct_typst",
) -> dict:
    return {
        "item_id": item_id,
        "page_idx": page_idx,
        "block_idx": zone_rank if zone_rank >= 0 else 0,
        "block_type": block_type,
        "block_kind": block_type,
        "layout_role": "paragraph" if subtype == "body" else subtype,
        "semantic_role": "body" if subtype == "body" else "metadata",
        "structure_role": "body" if subtype == "body" else subtype,
        "policy_translate": subtype == "body" and block_type == "text",
        "raw_block_type": block_type,
        "normalized_sub_type": subtype,
        "bbox": bbox or [40.0, 100.0, 280.0, 140.0],
        "protected_source_text": text,
        "source_text": text,
        "layout_mode": layout_mode,
        "layout_zone": layout_zone,
        "layout_boundary_role": boundary_role,
        "layout_zone_rank": zone_rank,
        "layout_zone_size": zone_size,
        "continuation_group": continuation_group,
        "should_translate": subtype == "body" and block_type == "text",
        "math_mode": math_mode,
        "formula_map": [],
        "protected_map": [],
    }


def test_top_caption_does_not_hide_the_first_body_block_on_next_page() -> None:
    previous = _item(
        "p1-body",
        0,
        "The tracked response ended with a carefully measured value, and as macro-",
        boundary_role="single",
        zone_rank=0,
        zone_size=1,
    )
    caption = _item(
        "p2-caption",
        1,
        "Figure 2. Experimental response after exposure.",
        subtype="figure_caption",
        boundary_role="head",
        zone_rank=0,
        zone_size=2,
    )
    body = _item(
        "p2-body",
        1,
        "phages are the primary immune-clearance cells in this tissue.",
        boundary_role="tail",
        zone_rank=1,
        zone_size=2,
    )

    state.annotate_continuation_context([previous, caption, body])

    assert previous["continuation_group"]
    assert previous["continuation_group"] == body["continuation_group"]
    assert caption["continuation_group"] == ""


def test_cross_page_middle_body_block_is_not_treated_as_the_page_head() -> None:
    previous = _item("p1-body", 0, "The preceding paragraph continues with", boundary_role="tail")
    caption = _item(
        "p2-caption",
        1,
        "Figure 2. A caption at the page top.",
        subtype="figure_caption",
        boundary_role="head",
        zone_rank=0,
        zone_size=3,
    )
    first_body = _item(
        "p2-first",
        1,
        "A separate body paragraph begins before the continuation.",
        boundary_role="middle",
        zone_rank=1,
        zone_size=3,
    )
    middle_body = _item(
        "p2-middle",
        1,
        "the continuation text is physically lower on the page.",
        boundary_role="tail",
        zone_rank=2,
        zone_size=3,
    )
    roles = state._body_boundary_roles([caption, first_body, middle_body])

    assert roles["p2-first"] == "head"
    assert roles["p2-middle"] == "tail"
    assert not state._cross_page_body_transition_is_usable(previous, middle_body, roles)


def test_interleaved_columns_follow_column_order_without_reordering_payload() -> None:
    left_top = _item(
        "left-top",
        0,
        "A completed paragraph introduces the experiment.",
        bbox=[20.0, 20.0, 260.0, 60.0],
        layout_mode="double",
        layout_zone="left_column",
    )
    right_top = _item(
        "right-top",
        0,
        "the descriptors are then applied to the loss function.",
        bbox=[300.0, 20.0, 540.0, 60.0],
        layout_mode="double",
        layout_zone="right_column",
    )
    left_bottom = _item(
        "left-bottom",
        0,
        "The coefficients determine the effects of",
        bbox=[20.0, 500.0, 260.0, 540.0],
        layout_mode="double",
        layout_zone="left_column",
    )
    right_bottom = _item(
        "right-bottom",
        0,
        "A separate paragraph closes the right column.",
        bbox=[300.0, 500.0, 540.0, 540.0],
        layout_mode="double",
        layout_zone="right_column",
    )
    payload = [left_top, right_top, left_bottom, right_bottom]

    state.annotate_continuation_context(payload)
    grouped = pending_translation_items(payload)
    group = next(unit for unit in grouped if unit["item_id"].startswith("__cg__:"))

    assert [item["item_id"] for item in payload] == ["left-top", "right-top", "left-bottom", "right-bottom"]
    assert left_bottom["translation_unit_member_ids"] == ["left-bottom", "right-top"]
    assert "effects of the descriptors" in group["protected_source_text"]
    assert left_top["continuation_group"] != right_top["continuation_group"]


def test_review_join_merges_existing_groups_and_leaves_unrelated_group_alone() -> None:
    payload = [
        _item("a", 0, "The first part of the paragraph continues"),
        _item("b", 0, "through the next block and", continuation_group="existing-one"),
        _item("c", 0, "finishes in the third block.", continuation_group="existing-one"),
        _item("unrelated", 0, "An unrelated paragraph."),
    ]

    changed = pairs.apply_candidate_pair_joins(payload, [("a", "b")])

    assert changed == 3
    assert len({item["continuation_group"] for item in payload[:3]}) == 1
    assert payload[0]["continuation_group"].startswith("cg-review-")
    assert payload[3]["continuation_group"] == ""
    assert payload[2]["continuation_prev_text"] == payload[1]["protected_source_text"]


def test_review_rejected_chain_extension_keeps_the_later_pair_for_review() -> None:
    payload = [
        _item("a", 0, "The measurements were collected under", boundary_role="tail", zone_rank=-1, zone_size=-1),
        _item("b", 1, "the observed conditions, and the resulting profile", boundary_role="head", zone_rank=-1, zone_size=-1),
        _item("c", 2, "therefore this later body fragment cannot be silently dropped.", boundary_role="middle", zone_rank=-1, zone_size=-1),
    ]

    state.annotate_continuation_context(payload)
    candidate_pairs = pairs.candidate_continuation_pairs(payload)

    assert payload[0]["continuation_group"]
    assert payload[0]["continuation_group"] == payload[1]["continuation_group"]
    assert payload[2]["continuation_group"] == ""
    assert any(pair["prev_item_id"] == "b" and pair["next_item_id"] == "c" for pair in candidate_pairs)


def test_display_formula_between_members_is_bridged_then_removed_at_the_split() -> None:
    head_text = r"The moment has a component $x$ whose value is"
    formula_text = r"$$ \mu_x=\sum_i Q_i x_i $$"
    tail_text = r"and the remaining components are defined similarly."
    payload = [
        _item("head", 0, head_text, continuation_group="formula-bridge"),
        _item("equation", 0, formula_text, block_type="formula", subtype="display_formula"),
        _item("tail", 0, tail_text, continuation_group="formula-bridge"),
    ]

    (unit,) = pending_translation_items(payload)

    assert unit["protected_source_text"] == f"{head_text}\n{formula_text}\n{tail_text}"
    translation = (
        r"该力矩的 $x$ 分量为"
        "\n"
        + formula_text
        + "\n"
        + r"，其余分量以相同方式定义 $y$。"
    )
    apply_group_translated_entry([payload[0], payload[2]], {"decision": "translate", "translated_text": translation})

    assert payload[0]["translated_text"].endswith("分量为")
    assert payload[2]["translated_text"].startswith("其余分量")
    assert "$$" not in payload[0]["translated_text"] + payload[2]["translated_text"]
    assert payload[0]["translated_text"].count("$") % 2 == 0
    assert payload[2]["translated_text"].count("$") % 2 == 0


def test_unrequested_multiline_display_formula_is_atomic_and_balanced_when_split() -> None:
    members = [
        _item("a", 0, "The first half of a body paragraph"),
        _item("b", 0, "continues after an inline formula."),
    ]
    translation = "第一段译文开始\n\n$$\n\\alpha + \\beta = 1\n$$\n\n后半段译文结束。"
    apply_group_translated_entry(members, {"decision": "translate", "translated_text": translation})
    chunks = [item["translated_text"] for item in members]

    assert "$$" not in "".join(chunks)
    assert all(chunk.count("$") % 2 == 0 for chunk in chunks)
    assert r"$\alpha + \beta = 1$" in "".join(chunks)


def test_ocr_word_break_is_repaired_but_compound_hyphen_is_preserved() -> None:
    assert join_member_sources(["The calcula-", "tions were independently checked."]) == (
        "The calculations were independently checked."
    )
    assert join_member_sources(["A well-", "known baseline was retained."]) == (
        "A well-known baseline was retained."
    )


def test_placeholder_mode_does_not_insert_display_formula_gaps() -> None:
    payload = [
        _item("head", 0, "The measured value is", continuation_group="placeholder", math_mode="placeholder"),
        _item("equation", 0, r"$$E=mc^2$$", block_type="formula", subtype="display_formula", math_mode="placeholder"),
        _item("tail", 0, "for this experiment.", continuation_group="placeholder", math_mode="placeholder"),
    ]

    (unit,) = pending_translation_items(payload)

    assert "$$" not in unit["protected_source_text"]
