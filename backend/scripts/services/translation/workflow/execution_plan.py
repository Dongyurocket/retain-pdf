from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field
import logging
from typing import TYPE_CHECKING

from services.translation.artifacts import TranslationRunDiagnostics
from services.translation.artifacts import classify_provider_family
from services.translation.llm.shared.control_context import TranslationControlContext
from services.translation.core.ocr.json_extractor import extract_text_items
from services.translation.core.ocr.json_extractor import get_page_count
from services.translation.core.ocr.json_extractor import load_ocr_json_with_migration_report
from services.translation.services.policy import TranslationPolicyConfig
from services.translation.services.policy import build_book_translation_policy_config
from services.translation.services.context.session_context import build_translation_context_from_policy
from services.translation.services.terms import AbbreviationEntry
from services.translation.services.terms import GlossaryEntry
from services.translation.services.terms import extract_abbreviation_entries_from_texts
from services.translation.services.terms import normalize_glossary_entries
from services.translation.workflow.scheduling.allocation import adaptive_floor_limit
from services.translation.workflow.scheduling.allocation import prefix_cache_warmup_enabled
from services.translation.workflow.scheduling.allocation import provider_adaptive_initial_limit
from services.translation.workflow.page_range import resolve_page_range
from services.translation.workflow.batching.plan import effective_translation_batch_size

_LOG = logging.getLogger(__name__)

if TYPE_CHECKING:
    from services.translation.workflow.execution import TranslationExecutionRequest


@dataclass(frozen=True)
class TranslationExecutionPlan:
    data: dict
    start: int
    stop: int
    page_indices: range
    policy_config: TranslationPolicyConfig
    translation_context: TranslationControlContext
    run_diagnostics: TranslationRunDiagnostics
    glossary_entries: list[GlossaryEntry]
    fixed_translations: dict[str, str]
    agent_book_terms: list[GlossaryEntry]
    agent_summary: dict
    geometry_migration_report: dict = field(default_factory=dict)


def _extract_document_abbreviations(data: dict, page_indices: range) -> list[AbbreviationEntry]:
    texts: list[str] = []
    for page_idx in page_indices:
        for item in extract_text_items(data, page_idx=page_idx):
            text = str(item.text or "").strip()
            if text:
                texts.append(text)
    return extract_abbreviation_entries_from_texts(texts)


def build_translation_execution_plan(request: TranslationExecutionRequest) -> TranslationExecutionPlan:
    data, geometry_migration_report = load_ocr_json_with_migration_report(request.source_json_path)
    page_count = get_page_count(data)
    if not page_count:
        raise RuntimeError("No pages found in OCR JSON.")

    start, stop = resolve_page_range(page_count, request.start_page, request.end_page)
    options = request.options if isinstance(request.options, dict) else {}
    engine = str(options.get("engine", "classic") or "classic").strip().lower()
    is_agent_engine = engine == "agent"
    policy_config = build_book_translation_policy_config(
        data=data,
        mode=request.mode,
        math_mode=request.math_mode,
        skip_title_translation=request.skip_title_translation,
        source_pdf_path=request.source_pdf_path,
        api_key=request.api_key,
        model=request.model,
        base_url=request.base_url,
        output_dir=request.output_dir,
        rule_profile_name=request.rule_profile_name,
        custom_rules_text=request.custom_rules_text,
        enable_domain_inference=False if is_agent_engine else None,
        force_full_reprocess=request.force_full_reprocess,
    )
    if policy_config.domain_context.get("domain") or policy_config.domain_context.get("translation_guidance"):
        print(
            f"sci domain: {policy_config.domain_context.get('domain', '').strip() or 'unknown'}",
            flush=True,
        )
    print(f"rule profile: {policy_config.rule_profile_name}", flush=True)

    glossary_entries = normalize_glossary_entries(request.glossary_entries or [])
    fixed_translations: dict[str, str] = {}
    agent_book_terms: list[GlossaryEntry] = []
    agent_summary: dict = {}
    if str(options.get("toc", "off") or "off").strip().lower() == "agent":
        try:
            from services.translation.services.agents.toc_stage import annotate_document_with_fixed_translations
            from services.translation.services.agents.toc_stage import prepare_toc_agent

            preparation = prepare_toc_agent(
                data,
                output_dir=request.output_dir,
                model=request.model,
                base_url=request.base_url,
                api_key=request.api_key,
                glossary_entries=glossary_entries,
                skip_titles=request.skip_title_translation,
                mode="agent",
                source_pdf_path=request.source_pdf_path,
                context_mode=options.get("toc_context"),
            )
            fixed_translations = preparation.fixed_translations
            agent_book_terms = preparation.book_terms
            agent_summary = preparation.summary
            annotate_document_with_fixed_translations(data, fixed_translations)
        except Exception as error:  # noqa: BLE001 - opt-in agent setup must not block classic translation.
            _LOG.warning("toc-agent setup failed; continuing with classic translation (%s: %s)", type(error).__name__, error)
            agent_summary = {"mode": "agent", "status": "failed", "error": type(error).__name__}

    page_indices = range(start, stop + 1)
    context_glossary_entries = normalize_glossary_entries([*glossary_entries, *agent_book_terms])
    abbreviation_entries = [] if is_agent_engine else _extract_document_abbreviations(data, page_indices)
    translation_context = build_translation_context_from_policy(
        policy_config,
        glossary_entries=context_glossary_entries,
        abbreviation_entries=abbreviation_entries,
        model=request.model,
        base_url=request.base_url,
        context_mode="off" if is_agent_engine else request.context_mode,
        glossary_mode=request.glossary_mode,
        memory_mode=request.memory_mode,
        force_full_reprocess=request.force_full_reprocess,
    )
    provider_family = classify_provider_family(base_url=request.base_url, model=request.model)
    run_diagnostics = TranslationRunDiagnostics(
        provider_family=provider_family,
        model=request.model,
        base_url=request.base_url,
        configured_workers=max(1, request.workers),
        configured_batch_size=max(1, request.batch_size),
        configured_classify_batch_size=max(1, request.classify_batch_size),
    )
    effective_workers = max(1, request.workers)
    initial_concurrency_limit = provider_adaptive_initial_limit(
        workers=effective_workers,
        provider_family=provider_family,
    )
    run_diagnostics.configure_adaptive_concurrency(
        initial_limit=initial_concurrency_limit,
        floor_limit=adaptive_floor_limit(effective_workers),
        warmup=prefix_cache_warmup_enabled(provider_family),
    )
    run_diagnostics.set_effective_settings(
        translation_workers=effective_workers,
        policy_workers=effective_workers,
        continuation_workers=min(effective_workers, 8),
        mixed_split_workers=min(effective_workers, 4),
        translation_batch_size=effective_translation_batch_size(
            batch_size=request.batch_size,
            model=request.model,
            base_url=request.base_url,
            translation_context=translation_context,
        ),
    )
    return TranslationExecutionPlan(
        data=data,
        start=start,
        stop=stop,
        page_indices=range(start, stop + 1),
        policy_config=policy_config,
        translation_context=translation_context,
        run_diagnostics=run_diagnostics,
        glossary_entries=glossary_entries,
        fixed_translations=fixed_translations,
        agent_book_terms=agent_book_terms,
        agent_summary=agent_summary,
        geometry_migration_report=geometry_migration_report,
    )
