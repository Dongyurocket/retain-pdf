import sys
from pathlib import Path

import pytest


REPO_SCRIPTS_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_SCRIPTS_ROOT))


from services.translation.services.quality import review_translation_batch
from services.translation.services.quality import review_translation_item
from services.translation.services.terms import GlossaryEntry
from services.translation.workflow.phases.repair import _fast_agent_repair_limit


def _body_item(item_id: str, source_text: str, **overrides) -> dict:
    item = {
        "item_id": item_id,
        "block_type": "text",
        "metadata": {"structure_role": "body"},
        "translation_unit_protected_source_text": source_text,
    }
    item.update(overrides)
    return item


def test_quality_checks_collect_placeholder_and_english_issues() -> None:
    item = _body_item(
        "p001-b001",
        (
            "The self-consistent field procedure computes the molecular orbitals <f1-abc/> before "
            "the final energy is evaluated for the system."
        ),
    )

    report = review_translation_batch(
        [item],
        {
            "p001-b001": {
                "decision": "translate",
                "translated_text": (
                    "The self-consistent field procedure computes the molecular orbitals <f2-def/> before "
                    "the final energy is evaluated for the system."
                ),
            }
        },
    )

    kinds = {issue.kind for issue in report.issues}
    assert report.has_errors
    assert "english_residue" in kinds
    assert "unexpected_placeholder" in kinds
    assert "placeholder_inventory_mismatch" in kinds


def test_quality_checks_collect_glossary_issues() -> None:
    item = _body_item(
        "p002-b003",
        "The SCF cycle is initialized from Hartree-Fock orbitals and then iterated.",
    )

    report = review_translation_item(
        item,
        {
            "decision": "translate",
            "translated_text": "该循环由轨道初始化，然后迭代。",
        },
        glossary_entries=[
            GlossaryEntry(source="SCF", target="自洽场", level="preferred"),
            GlossaryEntry(source="Hartree-Fock", target="Hartree-Fock", level="preserve", match_mode="case_insensitive"),
        ],
    )

    glossary_issues = [issue for issue in report.issues if issue.kind == "glossary_term_missing"]
    assert [issue.details["source"] for issue in glossary_issues] == ["Hartree-Fock", "SCF"]


def test_quality_allows_fast_path_short_non_body_empty_translation() -> None:
    item = {
        "item_id": "p004-b002",
        "block_type": "text",
        "block_kind": "text",
        "layout_role": "caption",
        "semantic_role": "metadata",
        "raw_block_type": "figure_title",
        "normalized_sub_type": "figure_caption",
        "policy_translate": True,
        "translation_unit_protected_source_text": "A",
    }

    report = review_translation_item(
        item,
        {
            "decision": "keep_origin",
            "translated_text": "",
            "final_status": "kept_origin",
            "translation_diagnostics": {
                "route_path": ["block_level", "fast_path_keep_origin"],
                "fallback_to": "keep_origin",
                "degradation_reason": "short_non_body_label",
                "final_status": "kept_origin",
            },
        },
    )

    assert not report.has_errors
    assert report.issues == []


def test_quality_still_blocks_body_empty_translation() -> None:
    item = _body_item(
        "p002-b005",
        "To enhance ROS generation, various strategies have been developed to mitigate hypoxia.",
    )

    report = review_translation_item(
        item,
        {
            "decision": "translate",
            "translated_text": "",
        },
    )

    assert report.has_errors
    assert [issue.kind for issue in report.issues] == ["empty_translation"]


def test_quality_flags_abnormally_short_translation() -> None:
    """Tail-only model outputs (e.g. p010-b007) must not pass as translated."""
    source = (
        "The corresponding one-pot borylation precursors were synthesised from the commercially "
        "available 1-bromo-2,3-dichlorobenzene by Buchwald–Hartwig coupling. The reaction of this "
        "starting material with diphenylamine (2.2 equiv.) afforded the key borylation precursor in "
        "66% yield (Scheme 6, left). The chlorine atom for the subsequent lithium–halogen exchange "
        "was retained because of its sterically hindered environment. A non-symmetric intermediate "
        "could be synthesised by the sequential coupling based on the difference in reactivity "
        "between bromine and chlorine atoms (Scheme 6, right). The final one-pot borylation afforded "
        "N,B,N-embedded compounds DABNA-1 and DABNA-2 in yields of 32% and 31%, respectively. In the "
        "case of DABNA-2, tandem electrophilic C–H borylation occurred at the para-position relative "
        "to the diphenylamine group, probably because of its electron-donating nature and bulkiness. "
        "These processes were robust and scalable, as confirmed by the synthesis of the target "
        "compounds in amounts of 6.0 g."
    )
    item = _body_item("p010-b007", source, math_mode="direct_typst")
    short_zh = (
        "相应的二苯胺基团的对位发生了串联亲电C–H硼化，这可能是由于其给电子性质和体积位阻所致。"
        "这些过程稳健且可放大，通过以6.0 g的量合成目标化合物得到了验证。"
    )

    report = review_translation_item(
        item,
        {"decision": "translate", "translated_text": short_zh},
    )

    kinds = [issue.kind for issue in report.issues]
    assert report.has_errors
    assert "truncated_translation" in kinds
    trunc = next(issue for issue in report.issues if issue.kind == "truncated_translation")
    assert trunc.details is not None
    assert trunc.details["ratio"] < 0.15


def test_quality_allows_normal_length_chinese_translation() -> None:
    source = (
        "Commercially available 2-bromo-1,3-difluorobenzene is one of the most promising starting "
        "materials for one-pot borylation via lithium–halogen exchange. The first example of such "
        "synthesis was reported together with the first directed ortho-lithiation method."
    )
    item = _body_item("p007-b012", source, math_mode="direct_typst")
    translated = (
        "市售2-溴-1,3-二氟苯是通过锂-卤交换进行一锅硼基化最常用的起始原料之一。"
        "这类合成的首个实例与首次导向邻位锂化方法同时被报道。"
    )

    report = review_translation_item(
        item,
        {"decision": "translate", "translated_text": translated},
    )

    assert "truncated_translation" not in {issue.kind for issue in report.issues}


def test_long_english_residue_span_skips_data_dense_nmr_segments() -> None:
    from services.translation.llm.validation.english_residue import _has_long_english_residue_span

    # NMR 谱线数据数字密集,是合法保留的数据而非未译散文
    nmr = (
        "NMR (CDCl3, 400 MHz): delta = 7.90 (s, 1H), 7.55 (d, J=8.5 Hz, 1H), "
        "7.49 (t, J=8.0 Hz, 1H), 6.64 (d, J=7.5 Hz, 1H), 4.20 (s, 2H), 3.03 (s, 3H)"
    )
    assert not _has_long_english_residue_span(nmr)
    # 真正的英文散文残留仍然要抓
    prose = "the reaction mixture was stirred at room temperature for several hours before the product was isolated by filtration"
    assert _has_long_english_residue_span(prose)


def test_agent_repair_skips_items_already_repaired_in_flight() -> None:
    from services.translation.services.agents.repair_pipeline import _already_repaired_in_flight

    repaired = {
        "item_id": "p009-b008",
        "translated_text": "已修复的译文",
        "translation_diagnostics": {"degradation_reason": "typst_math_repaired"},
    }
    assert _already_repaired_in_flight(repaired)
    fresh = {"item_id": "p001-b001", "translated_text": "正常译文", "translation_diagnostics": {}}
    assert not _already_repaired_in_flight(fresh)


def test_fast_agent_repair_only_runs_with_blocking_items() -> None:
    # 任务干净时不再按篇幅跑警告级候选
    assert _fast_agent_repair_limit(payload_size=5000, blocking_untranslated_count=0) == 0
    assert _fast_agent_repair_limit(payload_size=5000, blocking_untranslated_count=3) == 3


@pytest.mark.parametrize(
    "translated",
    [
        "这是译文。Wait— actually translate it as a heading.",
        "等等，按要求我应该翻译为“有效载荷”。",
        "系统提示要求我只输出译文：有效载荷。",
    ],
)
def test_quality_rejects_self_correction_and_prompt_role_leaks(translated: str) -> None:
    item = _body_item("p021-b004", "The component carries the payload.")

    report = review_translation_item(item, {"decision": "translate", "translated_text": translated})

    assert "self_correction_leak" in {issue.kind for issue in report.issues}


@pytest.mark.parametrize(
    "translated",
    [
        "包括旋翼、机翼等等。",
        "等待结构达到稳定状态后再测量。",
    ],
)
def test_quality_does_not_mistake_normal_chinese_for_self_correction(translated: str) -> None:
    item = _body_item("p021-b005", "The rotor and wing are examples.")

    report = review_translation_item(item, {"decision": "translate", "translated_text": translated})

    assert "self_correction_leak" not in {issue.kind for issue in report.issues}


@pytest.mark.parametrize(
    ("source", "translated", "script_name"),
    [
        ("The result is stable.", "结果稳定，лишний текст。", "Cyrillic"),
        ("The result is stable.", "结果稳定，번역 결과。", "Hangul"),
        ("The result is stable.", "结果稳定，これは翻訳です。", "Kana"),
    ],
)
def test_quality_rejects_foreign_scripts_absent_from_source(source, translated, script_name) -> None:
    item = _body_item("p022-b001", source)

    report = review_translation_item(item, {"decision": "translate", "translated_text": translated})

    issue = next(issue for issue in report.issues if issue.kind == "foreign_script_hallucination")
    assert issue.details["scripts"][0]["name"] == script_name


@pytest.mark.parametrize(
    ("source", "translated"),
    [
        ("Иван Петров described the result.", "作者 Иван Петров 描述了结果。"),
        ("서울대학교 published the result.", "서울대학교发布了结果。"),
        ("山田たろう described the result.", "作者山田たろう介绍了结果。"),
    ],
)
def test_quality_allows_foreign_scripts_present_in_source(source, translated) -> None:
    item = _body_item("p022-b002", source)

    report = review_translation_item(item, {"decision": "translate", "translated_text": translated})

    assert "foreign_script_hallucination" not in {issue.kind for issue in report.issues}


def test_quality_leak_errors_are_enforced_by_batch_validation() -> None:
    from services.translation.llm.result_validator import validate_batch_result
    from services.translation.llm.validation.errors import TranslationProtocolError

    item = _body_item("p023-b001", "The result is stable.")
    result = {"p023-b001": {"decision": "translate", "translated_text": "结果稳定，лишний текст。"}}

    with pytest.raises(TranslationProtocolError):
        validate_batch_result([item], result)


def test_split_member_review_checks_the_whole_unit_once():
    from services.translation.services.agents.review_artifact import build_translation_review

    items = [_body_item("a", "Short phrase.", math_mode="direct_typst"),
             _body_item("b", "A longer sentence. " * 30, math_mode="direct_typst")]
    for item, text in zip(items, ["短句。", "一段较长的译文。" * 30]):
        item["protected_source_text"] = item["translation_unit_protected_source_text"]
        item.update(translation_unit_member_ids=["a", "b"], translation_unit_id="ab",
                    translation_unit_protected_source_text="Short phrase. " + "A longer sentence. " * 30,
                    translated_text=text)
    assert "truncated_translation" not in build_translation_review(translated_pages_map={0: items})["issue_summary"]
    items[1]["translated_text"] = "残句。"
    assert build_translation_review(translated_pages_map={0: items})["issue_summary"]["truncated_translation"] == 1


def test_formula_length_cannot_mask_lost_prose():
    item = _body_item("a", "A normal sentence. " * 30, math_mode="direct_typst")
    report = review_translation_item(item, {"translated_text": "$" + "x+" * 180 + "y$"})
    assert "truncated_translation" in {issue.kind for issue in report.issues}


def test_caption_warning_preserves_number_object_and_condition():
    from services.translation.services.agents.review_artifact import build_translation_review

    item = dict(item_id="c", structure_role="figure_caption", source_text="Figure 10. Propeller B at 300 rpm",
                translated_text="图1 螺旋桨 A")
    report = build_translation_review(translated_pages_map={0: [item]})
    issue = next(i for i in report["issues"] if i["kind"] == "caption_integrity")
    assert issue["details"]["reasons"] == ["caption_number", "condition_or_unit", "object_label"]
    item["translated_text"] = "图10 螺旋桨 B，300 rpm"
    assert "caption_integrity" not in build_translation_review(translated_pages_map={0: [item]})["issue_summary"]
