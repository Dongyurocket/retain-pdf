from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.append(str(Path(__file__).resolve().parents[2]))

from foundation.shared.job_dirs import job_dirs_from_explicit_args
from foundation.shared.stage_specs import build_stage_invocation_metadata
from foundation.shared.stage_specs import resolve_credential_ref
from foundation.shared.stage_specs import TranslateStageSpec
from foundation.shared.structured_errors import TranslationUnresolvedItemsError
from foundation.config.render_options import apply_worker_render_options
from foundation.shared.tee_output import enable_job_log_capture
from services.document_schema import build_normalization_summary
from services.document_schema import build_validation_report_from_path
from services.document_schema import DOCUMENT_SCHEMA_REPORT_FILE_NAME
from services.document_schema import load_normalization_report
from services.pipeline_shared.contracts import format_stdout_kv
from services.pipeline_shared.contracts import PIPELINE_SUMMARY_FILE_NAME
from services.pipeline_shared.contracts import STDOUT_LABEL_JOB_ROOT
from services.pipeline_shared.contracts import STDOUT_LABEL_LAYOUT_JSON
from services.pipeline_shared.contracts import STDOUT_LABEL_NORMALIZATION_REPORT_JSON
from services.pipeline_shared.contracts import STDOUT_LABEL_NORMALIZED_DOCUMENT_JSON
from services.pipeline_shared.contracts import STDOUT_LABEL_SOURCE_JSON_USED
from services.pipeline_shared.contracts import STDOUT_LABEL_SOURCE_PDF
from services.pipeline_shared.contracts import STDOUT_LABEL_EVENTS_JSONL
from services.pipeline_shared.contracts import STDOUT_LABEL_SUMMARY
from services.pipeline_shared.contracts import STDOUT_LABEL_TRANSLATIONS_DIR
from services.pipeline_shared.events import emit_artifact_published
from services.pipeline_shared.events import emit_stage_transition
from services.pipeline_shared.events import PipelineEventWriter
from services.pipeline_shared.events import pipeline_event_writer_scope
from services.pipeline_shared.io import save_json
from services.translation.artifacts import write_translation_debug_index
from services.translation.artifacts import write_translation_diagnostics
from services.translation.artifacts import blocking_untranslated_items
from services.translation.artifacts.item_summary import raw_excerpt_from_diagnostics
from services.translation.llm.shared.provider_runtime import DEFAULT_BASE_URL
from services.translation.llm.shared.provider_runtime import get_api_key
from services.translation.llm.shared.provider_runtime import active_llm_config_scope
from services.translation.llm.shared.provider_runtime import normalize_base_url
from services.translation.services.terms import parse_glossary_json
from runtime.pipeline.render_preprocess import run_post_translation_render_prewarm
from runtime.pipeline.translation_stage import translate_book_pipeline


from services.translation.llm.shared.stage_options import translation_options_extra_body


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Translate from normalized OCR document.v1.json and stop before rendering.",
    )
    parser.add_argument("--spec", type=str, required=True, help="Path to translate stage spec JSON.")
    return parser.parse_args()


def _args_from_spec(spec: TranslateStageSpec) -> SimpleNamespace:
    job_dirs = spec.job_dirs
    return SimpleNamespace(
        job_root=str(job_dirs.root),
        source_dir=str(job_dirs.source_dir),
        ocr_dir=str(job_dirs.ocr_dir),
        translated_dir=str(job_dirs.translated_dir),
        rendered_dir=str(job_dirs.rendered_dir),
        artifacts_dir=str(job_dirs.artifacts_dir),
        logs_dir=str(job_dirs.logs_dir),
        source_json=str(spec.inputs.source_json),
        source_pdf=str(spec.inputs.source_pdf),
        layout_json=str(spec.inputs.layout_json or ""),
        start_page=spec.params.start_page,
        end_page=spec.params.end_page,
        batch_size=spec.params.batch_size,
        workers=spec.params.workers,
        mode=spec.params.mode,
        math_mode=spec.params.math_mode,
        skip_title_translation=spec.params.skip_title_translation,
        classify_batch_size=spec.params.classify_batch_size,
        rule_profile_name=spec.params.rule_profile_name,
        custom_rules_text=spec.params.custom_rules_text,
        glossary_id=spec.params.glossary_id,
        glossary_name=spec.params.glossary_name,
        glossary_resource_entry_count=spec.params.glossary_resource_entry_count,
        glossary_inline_entry_count=spec.params.glossary_inline_entry_count,
        glossary_overridden_entry_count=spec.params.glossary_overridden_entry_count,
        glossary_json=parse_glossary_json_json(spec.params.glossary_entries),
        context_mode=spec.params.context_mode,
        glossary_mode=spec.params.glossary_mode,
        memory_mode=spec.params.memory_mode,
        api_key=resolve_credential_ref(spec.params.credential_ref),
        model=spec.params.model,
        base_url=spec.params.base_url,
        url=spec.params.url,
        temperature=spec.params.temperature,
        top_p=spec.params.top_p,
        timeout_seconds=spec.params.timeout_seconds,
        max_retries=spec.params.max_retries,
        reasoning_effort=spec.params.reasoning_effort,
        options=spec.params.options,
        render_prewarm_output_pdf_path=spec.params.render_prewarm_output_pdf_path,
        render_prewarm_mode=spec.params.render_prewarm_mode,
        render_prewarm_pdf_compress_dpi=spec.params.render_prewarm_pdf_compress_dpi,
        render_prewarm_source_cleanup_strategy=spec.params.render_prewarm_source_cleanup_strategy,
    )


def parse_glossary_json_json(entries: list[dict]) -> str:
    import json

    return json.dumps(entries, ensure_ascii=False)


def _write_document_geometry_migration(path: Path, report: dict, *, job_id: str) -> bool:
    if int(report.get("blocks_repaired", 0) or 0) <= 0:
        return False
    save_json(
        path,
        {
            **report,
            "job_id": job_id,
        },
    )
    return True


def _unresolved_items_payload(
    blocked_items: list[dict[str, object]],
    translated_pages_map: dict[int, list[dict]],
) -> list[dict[str, object]]:
    diagnostics_by_key: dict[tuple[int, str], dict] = {}
    for page_idx, page_items in (translated_pages_map or {}).items():
        for item in page_items or []:
            if not isinstance(item, dict):
                continue
            try:
                item_page = int(item.get("page_idx", page_idx) or page_idx)
            except (TypeError, ValueError):
                item_page = int(page_idx)
            item_id = str(item.get("item_id", "") or "")
            raw_diagnostics = item.get("translation_diagnostics")
            diagnostics_by_key[(item_page, item_id)] = (
                raw_diagnostics if isinstance(raw_diagnostics, dict) else {}
            )
    payload: list[dict[str, object]] = []
    for entry in blocked_items:
        try:
            page_idx = int(entry.get("page_idx", 0) or 0)
        except (TypeError, ValueError):
            page_idx = 0
        item_id = str(entry.get("item_id", "") or "")
        diagnostics = diagnostics_by_key.get((page_idx, item_id), {})
        payload.append(
            {
                "item_id": item_id,
                "page": page_idx + 1,
                "reason": str(entry.get("reason", "") or "untranslated"),
                "raw_excerpt": raw_excerpt_from_diagnostics(diagnostics),
            }
        )
    return payload


def main() -> None:
    args = parse_args()
    spec = TranslateStageSpec.load(Path(args.spec))
    apply_worker_render_options(spec.params)
    stage_spec_schema_version = spec.schema_version
    args = _args_from_spec(spec)
    job_dirs = job_dirs_from_explicit_args(args)
    enable_job_log_capture(job_dirs.logs_dir, prefix="translate-only")
    event_writer = PipelineEventWriter(
        job_id=spec.job.job_id,
        job_root=job_dirs.root,
        logs_dir=job_dirs.logs_dir,
        workflow=spec.job.workflow,
    )

    source_json_path = Path(args.source_json).resolve()
    source_pdf_path = Path(args.source_pdf).resolve()
    layout_json_path = Path(args.layout_json).resolve() if args.layout_json.strip() else source_json_path
    normalization_report_path = source_json_path.with_name(DOCUMENT_SCHEMA_REPORT_FILE_NAME)
    translations_dir = job_dirs.translated_dir
    summary_path = job_dirs.artifacts_dir / PIPELINE_SUMMARY_FILE_NAME

    with pipeline_event_writer_scope(event_writer):
        emit_stage_transition(
            stage="startup",
            message="translate-only worker 已启动",
        )
        print(format_stdout_kv(STDOUT_LABEL_EVENTS_JSONL, event_writer.path))
        api_key = get_api_key(
            args.api_key,
            required=normalize_base_url(args.base_url) == normalize_base_url(DEFAULT_BASE_URL),
        )
        emit_stage_transition(
            stage="translating",
            substage="translation_batches",
            message="开始准备纯翻译阶段",
        )
        started = time.perf_counter()
        with active_llm_config_scope(
            url=getattr(args, "url", ""),
            temperature=getattr(args, "temperature", None),
            top_p=getattr(args, "top_p", None),
            timeout=getattr(args, "timeout_seconds", None),
            max_attempts=getattr(args, "max_retries", None),
            reasoning_effort=getattr(args, "reasoning_effort", ""),
            extra_body=translation_options_extra_body(getattr(args, "options", None)),
        ):
            result = translate_book_pipeline(
            source_json_path=source_json_path,
            output_dir=translations_dir,
            api_key=api_key,
            start_page=args.start_page,
            end_page=args.end_page,
            batch_size=args.batch_size,
            workers=args.workers,
            mode=args.mode,
            math_mode=args.math_mode,
            classify_batch_size=args.classify_batch_size,
            skip_title_translation=args.skip_title_translation,
            model=args.model,
            base_url=args.base_url,
            source_pdf_path=source_pdf_path,
            rule_profile_name=args.rule_profile_name,
            custom_rules_text=args.custom_rules_text,
            glossary_id=args.glossary_id,
            glossary_name=args.glossary_name,
            glossary_resource_entry_count=args.glossary_resource_entry_count,
            glossary_inline_entry_count=args.glossary_inline_entry_count,
            glossary_overridden_entry_count=args.glossary_overridden_entry_count,
            glossary_entries=parse_glossary_json(args.glossary_json),
            context_mode=args.context_mode,
            glossary_mode=args.glossary_mode,
            memory_mode=args.memory_mode,
            invocation=build_stage_invocation_metadata(
                stage="translate",
                stage_spec_schema_version=stage_spec_schema_version,
            ),
            force_full_reprocess=bool(spec.params.options.get("bypass_cache", False)),
            translation_options=spec.params.options,
        )
        geometry_migration = result.get("document_geometry_migration") or {}
        geometry_migration_path = job_dirs.artifacts_dir / "document_geometry_migration.json"
        geometry_migration_written = _write_document_geometry_migration(
            geometry_migration_path,
            geometry_migration,
            job_id=spec.job.job_id,
        )
        if geometry_migration_written:
            emit_artifact_published(
                artifact_key="document_geometry_migration_json",
                path=geometry_migration_path,
                stage="saving",
                message="旧 OCR 产物几何迁移报告已发布",
            )
            print(
                "legacy geometry migration: "
                f"pages_scanned={geometry_migration.get('pages_scanned', 0)} "
                f"blocks_repaired={geometry_migration.get('blocks_repaired', 0)}",
                flush=True,
            )
        elapsed = time.perf_counter() - started
        diagnostics_path = job_dirs.artifacts_dir / "translation_diagnostics.json"
        diagnostics_summary = write_translation_diagnostics(
            diagnostics_path,
            result.get("translation_run_diagnostics"),
            glossary=result.get("glossary"),
            translated_pages_map=result.get("translated_pages_map"),
        )
        debug_index_path = job_dirs.artifacts_dir / "translation_debug_index.json"
        write_translation_debug_index(
            debug_index_path,
            result.get("translated_pages_map", {}),
        )
        review_path = job_dirs.artifacts_dir / "translation_review.json"
        review_summary = result.get("translation_review", {}) or {}
        save_json(review_path, review_summary)
        emit_artifact_published(
            artifact_key="translation_diagnostics_json",
            path=diagnostics_path,
            stage="saving",
            message="translation diagnostics 已发布",
        )
        emit_artifact_published(
            artifact_key="translation_debug_index_json",
            path=debug_index_path,
            stage="saving",
            message="translation debug index 已发布",
        )
        emit_artifact_published(
            artifact_key="translation_review_json",
            path=review_path,
            stage="saving",
            message="translation review 已发布",
        )

        blocking_untranslated = blocking_untranslated_items(result.get("translated_pages_map", {}))
        if blocking_untranslated:
            print(
                "translation export gate blocked: "
                f"unresolved_translation_count={len(blocking_untranslated)}",
                flush=True,
            )
            raise TranslationUnresolvedItemsError(
                _unresolved_items_payload(
                    blocking_untranslated,
                    result.get("translated_pages_map", {}),
                )
            )
        if review_summary.get("has_errors"):
            print(
                "translation review: errors recorded in translation_review.json; export continues because artifacts are diagnostic",
                flush=True,
            )
        render_prewarm_summary = run_post_translation_render_prewarm(
            source_pdf_path=source_pdf_path,
            output_pdf_path=args.render_prewarm_output_pdf_path or (
                job_dirs.rendered_dir / f"{source_pdf_path.stem}-translated.pdf"
            ),
            artifacts_dir=job_dirs.artifacts_dir,
            translated_pages=result.get("translated_pages_map", {}),
            render_mode=args.render_prewarm_mode,
            start_page=result.get("start_page", args.start_page),
            end_page=result.get("end_page", args.end_page),
            pdf_compress_dpi=args.render_prewarm_pdf_compress_dpi,
            source_cleanup_strategy=args.render_prewarm_source_cleanup_strategy,
        )

        schema_validation = build_validation_report_from_path(source_json_path)
        normalization_report = load_normalization_report(normalization_report_path)
        normalization_summary = build_normalization_summary(normalization_report)
        save_json(
            summary_path,
            {
                "job_root": str(job_dirs.root),
                "source_pdf": str(source_pdf_path),
                "layout_json": str(layout_json_path),
                "normalized_document_json": str(source_json_path),
                "normalization_report_json": str(normalization_report_path),
                "normalization_report": normalization_report,
                "normalization_summary": normalization_summary,
                "source_json_used": str(source_json_path),
                "schema_validation": schema_validation,
                "translations_dir": str(result["output_dir"]),
                "pages_processed": result["page_count"],
                "translated_items_total": result["translated_items"],
                "rule_profile_name": result.get("rule_profile_name", ""),
                "glossary": result.get("glossary", {}),
                "translate_elapsed": elapsed,
                "total_elapsed": elapsed,
                "translation_diagnostics_path": str(diagnostics_path) if diagnostics_summary else "",
                "translation_debug_index_path": str(debug_index_path),
                "translation_review_path": str(review_path),
                "translation_review_issue_count": review_summary.get("issue_count", 0),
                "translation_review_has_errors": review_summary.get("has_errors", False),
                "document_geometry_migration_path": (
                    str(geometry_migration_path) if geometry_migration_written else ""
                ),
                "document_geometry_migration_blocks_repaired": int(
                    geometry_migration.get("blocks_repaired", 0) or 0
                ),
                "translation_provider_family": diagnostics_summary.get("provider_family", ""),
                "translation_peak_inflight_requests": diagnostics_summary.get("concurrency_observed", {}).get(
                    "peak_inflight_all_llm_requests",
                    0,
                ),
                "translation_timeout_attempts": diagnostics_summary.get("request_counts", {}).get(
                    "timeout_attempts",
                    0,
                ),
                "translation_retrying_items": diagnostics_summary.get("retry_summary", {}).get(
                    "retrying_request_labels",
                    0,
                ),
                "render_prewarm": render_prewarm_summary,
                "mode": args.mode,
                "math_mode": args.math_mode,
                "model": args.model,
                "base_url": args.base_url,
                "events_jsonl": str(event_writer.path),
                "invocation": build_stage_invocation_metadata(
                    stage="translate",
                    stage_spec_schema_version=stage_spec_schema_version,
                ),
            },
        )
        emit_artifact_published(
            artifact_key="pipeline_events_jsonl",
            path=event_writer.path,
            stage="saving",
            message="统一事件流已写出",
        )
        emit_stage_transition(
            stage="finished",
            message="translate-only 阶段完成",
        )

        print(format_stdout_kv(STDOUT_LABEL_JOB_ROOT, job_dirs.root))
        print(format_stdout_kv(STDOUT_LABEL_SOURCE_PDF, source_pdf_path))
        print(format_stdout_kv(STDOUT_LABEL_LAYOUT_JSON, layout_json_path))
        print(format_stdout_kv(STDOUT_LABEL_NORMALIZED_DOCUMENT_JSON, source_json_path))
        print(format_stdout_kv(STDOUT_LABEL_NORMALIZATION_REPORT_JSON, normalization_report_path))
        print(format_stdout_kv(STDOUT_LABEL_SOURCE_JSON_USED, source_json_path))
        print(format_stdout_kv(STDOUT_LABEL_TRANSLATIONS_DIR, result["output_dir"]))
        print(format_stdout_kv(STDOUT_LABEL_SUMMARY, summary_path))
        if result.get("rule_profile_name"):
            print(f"rule profile: {result['rule_profile_name']}")
        if result.get("glossary", {}).get("enabled"):
            glossary = result["glossary"]
            print(
                "glossary: "
                f"name={glossary.get('glossary_name') or glossary.get('glossary_id') or '<inline>'} "
                f"entries={glossary.get('entry_count', 0)} "
                f"source_hits={glossary.get('source_hit_entry_count', 0)} "
                f"target_hits={glossary.get('target_hit_entry_count', 0)}"
            )
        print(f"pages processed: {result['page_count']}")
        print(f"translated items: {result['translated_items']}")
        print(f"translation time: {elapsed:.2f}s")
        print(f"total time: {elapsed:.2f}s")
        if diagnostics_summary:
            print(f"translation diagnostics: {diagnostics_path}")
            print(f"translation provider family: {diagnostics_summary.get('provider_family', '')}")


if __name__ == "__main__":
    main()
