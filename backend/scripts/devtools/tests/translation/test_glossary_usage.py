import sys
from pathlib import Path


REPO_SCRIPTS_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_SCRIPTS_ROOT))


from services.translation.services.terms.usage import summarize_glossary_usage


def test_summarize_glossary_usage_counts_hits_and_unapplied_terms() -> None:
    summary = summarize_glossary_usage(
        entries=[
            {"source": "band gap", "target": "带隙", "note": ""},
            {"source": "density of states", "target": "态密度", "note": "physics", "level": "preferred"},
            {"source": "photocatalyst", "target": "光催化剂", "note": "", "level": "canonical"},
        ],
        translated_pages_map={
            0: [
                {
                    "source_text": "The band gap and density of states were calculated.",
                    "translated_text": "计算了带隙和 DOS。",
                }
            ],
            1: [
                {
                    "translation_unit_protected_source_text": "The sample is a photocatalyst.",
                    "translated_text": "该样品是一种催化剂。",
                }
            ],
        },
        glossary_id="glossary-123",
        glossary_name="materials",
        resource_entry_count=2,
        inline_entry_count=1,
        overridden_entry_count=1,
    )

    assert summary["enabled"] is True
    assert summary["glossary_id"] == "glossary-123"
    assert summary["glossary_name"] == "materials"
    assert summary["entry_count"] == 3
    assert summary["resource_entry_count"] == 2
    assert summary["inline_entry_count"] == 1
    assert summary["overridden_entry_count"] == 1
    assert summary["source_hit_entry_count"] == 3
    assert summary["target_hit_entry_count"] == 1
    assert summary["unused_entry_count"] == 0
    assert summary["unapplied_source_hit_entry_count"] == 2
    assert summary["level_counts"] == {"preserve": 0, "canonical": 1, "preferred": 2}
    assert summary["preferred_hit_entry_count"] == 1
    assert summary["preferred_adoption_rate"] == 0.5
    assert summary["applicable_unit_count"] == 3
    assert summary["adopted_unit_count"] == 1
    assert summary["invalid_entry_count"] == 0
    assert len(summary["unapplied_samples"]) == 2


def test_glossary_usage_prevents_cross_page_false_positives_and_respects_context_and_regex() -> None:
    import pytest
    from services.translation.core.terms.glossary import normalize_glossary_entries
    from services.translation.core.terms.glossary import validate_glossary_entries

    # 1. Cross-page coincidence: "cell" on page 1 was NOT translated as "电池",
    #    while "电池" appears coincidentally on page 2 -> must NOT count as adopted!
    cross_page = summarize_glossary_usage(
        entries=[
            {"source": "cell", "target": "电池", "level": "preferred", "context": "battery"},
            {"source": "cell", "target": "细胞", "level": "preferred", "context": "biology"},
            {"source": "rates?", "target": "速率", "level": "preferred", "match_mode": "regex"},
            {"source": "rate(", "target": "错误正则", "level": "preferred", "match_mode": "regex"},
            {"source": "rate(", "target": "字面括号", "level": "preferred", "match_mode": "exact"},
        ],
        translated_pages_map={
            0: [
                {
                    "item_id": "p1-b1",
                    "source_text": "The battery cell voltage dropped rapidly.",
                    "translated_text": "蓄电单元电压迅速下降。",
                },
                {
                    "item_id": "p1-b2",
                    "source_text": "In biology, each cell divides independently.",
                    "translated_text": "在生物学中，每个细胞独立分裂。",
                },
            ],
            1: [
                {
                    "item_id": "p2-b1",
                    "source_text": "Reaction rates increased while rate( remained literal.",
                    "translated_text": "电池反应速率加快，而字面括号保持原样。",
                }
            ],
        },
    )

    # battery cell: 1 applicable, 0 adopted (page 2's "电池" must not cross-credit page 1!)
    # biology cell: 1 applicable, 1 adopted
    # regex rates?: 1 applicable (matched "rates"), 1 adopted ("速率")
    # invalid regex rate(: explicitly reported in invalid_entries, NOT silently ignored
    # exact literal rate(: 1 applicable, 1 adopted ("字面括号")
    assert cross_page["applicable_unit_count"] == 4
    assert cross_page["adopted_unit_count"] == 3
    assert cross_page["source_hit_entry_count"] == 4
    assert cross_page["target_hit_entry_count"] == 3
    assert cross_page["unapplied_source_hit_entry_count"] == 1
    assert cross_page["unapplied_samples"][0]["source"] == "cell"
    assert cross_page["unapplied_samples"][0]["context"] == "battery"
    assert cross_page["invalid_entry_count"] == 1
    assert cross_page["invalid_entries"][0]["source"] == "rate("
    assert cross_page["invalid_entries"][0]["match_mode"] == "regex"

    # Direct validation helper & strict normalization expose broken regex explicitly
    issues = validate_glossary_entries(
        [
            {"source": "rates?", "target": "速率", "match_mode": "regex"},
            {"source": "rate(", "target": "速率", "match_mode": "regex"},
            {"source": "rate(", "target": "字面", "match_mode": "exact"},
        ]
    )
    assert len(issues) == 1
    assert issues[0]["entry_number"] == 2
    assert issues[0]["source"] == "rate("
    assert issues[0]["error"]

    loaded = normalize_glossary_entries([{"source": "rate(", "target": "速率", "match_mode": "regex"}])
    assert loaded[0].pattern_error is not None

    with pytest.raises(ValueError, match="Invalid glossary regex"):
        normalize_glossary_entries([{"source": "rate(", "target": "速率", "match_mode": "regex"}], strict=True)
