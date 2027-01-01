from __future__ import annotations

import logging
import re
from collections import Counter
from typing import TYPE_CHECKING

from services.translation.artifacts import aggregate_payload_diagnostics
from services.translation.artifacts import blocking_untranslated_items
from services.translation.artifacts import translation_run_diagnostics_scope
from services.translation.services.agents.review_artifact import build_translation_review
from services.translation.core.payload import write_translation_manifest
from services.translation.services.terms import summarize_glossary_usage
from services.translation.workflow.translation_workflow import default_page_translation_name

if TYPE_CHECKING:
    from services.translation.workflow.execution import TranslationExecutionRequest
    from services.translation.workflow.execution_plan import TranslationExecutionPlan


_LOG = logging.getLogger(__name__)

_REQUEST_ID_RE = re.compile(r',?\s*"request_id"\s*:\s*"[^"]*"')


def dominant_failure_cause(translated_pages_map: dict[int, list[dict]]) -> str:
    blocking = blocking_untranslated_items(translated_pages_map)
    failed_ids = {str(item.get("item_id", "") or "") for item in blocking}
    causes: Counter[str] = Counter()
    samples: dict[str, str] = {}
    for items in translated_pages_map.values():
        for item in items:
            if str(item.get("item_id", "") or "") not in failed_ids:
                continue
            diagnostics = item.get("translation_diagnostics") or {}
            text = str(
                diagnostics.get("final_recovery_error")
                or diagnostics.get("agent_repair_error")
                or ""
            ).strip()
            if not text:
                trace = diagnostics.get("error_trace") or []
                if trace and isinstance(trace[-1], dict):
                    entry = trace[-1]
                    text = f"{entry.get('code', '')}: {entry.get('message', '')}".strip(": ")
            if not text:
                continue
            key = text.split(" | ", 1)[0].strip()
            causes[key] += 1
            samples.setdefault(key, _REQUEST_ID_RE.sub("", text))
    if not causes:
        return ""
    key, count = causes.most_common(1)[0]
    return f"{samples[key]} ({count}/{len(blocking)} failed translatable items)"


def run_translation_execution_plan(
    request: TranslationExecutionRequest,
    plan: TranslationExecutionPlan,
) -> dict:
    # Import lazily to keep services.translation.workflow importable without pulling runtime.pipeline.
    from services.translation.workflow.book_flow import translate_book_with_global_continuations

    glossary_entries = plan.glossary_entries

    options = request.options if isinstance(request.options, dict) else {}
    engine = str(options.get("engine", "classic") or "classic").strip().lower()
    translation_agent_summary = None
    with translation_run_diagnostics_scope(plan.run_diagnostics):
        if engine == "agent":
            # Import the adapter only after explicit opt-in; the classic path retains its original call.
            from services.translation.services.agents.translation_agent_stage import run_translation_agent_stage

            translated_pages_map, summaries, translation_agent_summary = run_translation_agent_stage(
                data=plan.data,
                output_dir=request.output_dir,
                page_indices=plan.page_indices,
                api_key=request.api_key,
                workers=max(1, request.workers),
                model=request.model,
                base_url=request.base_url,
                mode=request.mode,
                classify_batch_size=max(1, request.classify_batch_size),
                skip_title_translation=request.skip_title_translation,
                sci_cutoff_page_idx=plan.policy_config.sci_cutoff_page_idx,
                sci_cutoff_block_idx=plan.policy_config.sci_cutoff_block_idx,
                policy_config=plan.policy_config,
                translation_context=plan.translation_context,
                run_diagnostics=plan.run_diagnostics,
                glossary_entries=plan.glossary_entries,
                fixed_translations=plan.fixed_translations,
                options=options,
                force_full_reprocess=request.force_full_reprocess,
                source_pdf_path=request.source_pdf_path,
            )
        else:
            translated_pages_map, summaries = translate_book_with_global_continuations(
                data=plan.data,
                output_dir=request.output_dir,
                page_indices=plan.page_indices,
                api_key=request.api_key,
                batch_size=request.batch_size,
                workers=max(1, request.workers),
                model=request.model,
                base_url=request.base_url,
                mode=request.mode,
                classify_batch_size=max(1, request.classify_batch_size),
                skip_title_translation=request.skip_title_translation,
                sci_cutoff_page_idx=plan.policy_config.sci_cutoff_page_idx,
                sci_cutoff_block_idx=plan.policy_config.sci_cutoff_block_idx,
                policy_config=plan.policy_config,
                domain_guidance=plan.policy_config.domain_guidance,
                translation_context=plan.translation_context,
                run_diagnostics=plan.run_diagnostics,
                fixed_translations=plan.fixed_translations,
            )

    table_agent_summary = None
    options = request.options if isinstance(request.options, dict) else {}
    if str(options.get("tables", "off") or "off").strip().lower() == "agent":
        try:
            from services.translation.services.agents.tables_stage import translate_tables

            table_agent_summary = translate_tables(
                document=plan.data,
                output_dir=request.output_dir,
                api_key=request.api_key,
                model=request.model,
                base_url=request.base_url,
                glossary_entries=plan.glossary_entries,
                mode="agent",
                force_full_reprocess=request.force_full_reprocess,
            )
        except Exception as error:  # noqa: BLE001 - the original table stays available to rendering.
            _LOG.warning("table-agent stage failed; retaining original tables (%s: %s)", type(error).__name__, error)
            table_agent_summary = {"mode": "agent", "status": "failed", "error": type(error).__name__}

    total_items = sum(item["total_items"] for item in summaries)
    translated_items = sum(item["translated_items"] for item in summaries)
    if total_items and translated_items == 0 and blocking_untranslated_items(translated_pages_map):
        cause = dominant_failure_cause(translated_pages_map)
        if cause:
            raise RuntimeError(
                f"Translation finished with zero translated items; most frequent upstream error: {cause}"
            )
    glossary_summary = summarize_glossary_usage(
        entries=glossary_entries,
        translated_pages_map=translated_pages_map,
        glossary_id=request.glossary_id,
        glossary_name=request.glossary_name,
        resource_entry_count=request.glossary_resource_entry_count,
        inline_entry_count=request.glossary_inline_entry_count,
        overridden_entry_count=request.glossary_overridden_entry_count,
    )
    _, diagnostics_summary = aggregate_payload_diagnostics(translated_pages_map)
    review_summary = build_translation_review(
        translated_pages_map=translated_pages_map,
        translation_context=plan.translation_context,
    )
    write_translation_manifest(
        request.output_dir,
        {
            page_idx: request.output_dir / default_page_translation_name(page_idx)
            for page_idx in translated_pages_map
        },
        glossary=glossary_summary,
        summary={
            "math_mode": request.math_mode,
            "force_full_reprocess": request.force_full_reprocess,
            **diagnostics_summary,
            "review_issue_count": review_summary.get("issue_count", 0),
            "review_has_errors": review_summary.get("has_errors", False),
            **({"invocation": request.invocation} if request.invocation else {}),
            **({"toc_agent": plan.agent_summary} if plan.agent_summary else {}),
            **({"translation_agent": translation_agent_summary} if translation_agent_summary is not None else {}),
            **({"table_agent": table_agent_summary} if table_agent_summary is not None else {}),
        },
    )
    result = {
        "output_dir": request.output_dir,
        "start_page": plan.start,
        "end_page": plan.stop,
        "page_count": len(summaries),
        "total_items": total_items,
        "translated_items": translated_items,
        "translated_pages_map": translated_pages_map,
        "summaries": summaries,
        "domain_context": plan.policy_config.domain_context,
        "rule_profile_name": plan.policy_config.rule_profile_name,
        "custom_rules_text": plan.policy_config.custom_rules_text,
        "glossary": glossary_summary,
        "diagnostics_summary": diagnostics_summary,
        "translation_review": review_summary,
        "invocation": request.invocation or {},
        "math_mode": request.math_mode,
        "translation_context": plan.translation_context,
        "translation_run_diagnostics": plan.run_diagnostics,
    }
    if plan.agent_summary:
        result["toc_agent"] = plan.agent_summary
    if translation_agent_summary is not None:
        result["translation_agent"] = translation_agent_summary
    if table_agent_summary is not None:
        result["table_agent"] = table_agent_summary
    return result
