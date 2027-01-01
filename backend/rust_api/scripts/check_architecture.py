#!/usr/bin/env python3
from __future__ import annotations

from pathlib import Path
import re
import sys


REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = REPO_ROOT / "src"

ALLOWED_APPSTATE_FILES = {
    Path("src/app/mod.rs"),
    Path("src/app/jobs.rs"),
    Path("src/app/router.rs"),
    Path("src/app/state.rs"),
    Path("src/auth.rs"),
    Path("src/lib.rs"),
    Path("src/routes/glossaries.rs"),
    Path("src/routes/health.rs"),
    Path("src/routes/common.rs"),
    Path("src/routes/jobs/control.rs"),
    Path("src/routes/jobs/create.rs"),
    Path("src/routes/jobs/download.rs"),
    Path("src/routes/jobs/query.rs"),
    Path("src/routes/jobs/translation_debug.rs"),
    Path("src/routes/providers.rs"),
    Path("src/routes/uploads.rs"),
    Path("src/services/glossaries.rs"),
    Path("src/services/jobs/creation/context.rs"),
    Path("src/services/jobs/facade.rs"),
    Path("src/services/jobs/creation/tests.rs"),
    Path("src/services/jobs/support.rs"),
    Path("src/job_runner/ocr_flow/failure_regression_tests.rs"),
}

APPSTATE_GUARDED_DIRS = [
    Path("src/services"),
    Path("src/job_runner"),
    Path("src/ocr_provider"),
]

ROUTE_RUNNER_IMPORT_ALLOWLIST = {
    Path("src/routes/health.rs"),
    Path("src/routes/providers.rs"),
    Path("src/routes/common.rs"),
}

ROUTE_STATE_RESOURCE_ALLOWLIST = {
    Path("src/routes/common.rs"),
}

ROUTE_SERVICE_IMPORT_ALLOWLIST = {
    Path("src/routes/glossaries.rs"): (
        "crate::services::glossary_api::",
    ),
    Path("src/routes/library.rs"): (
        "crate::services::library_api::",
    ),
    # Library thick routes migrate to library_api in PR2–PR5; allowlist is
    # ready so partial moves do not require revisiting this file each PR.
    Path("src/routes/library_data.rs"): (
        "crate::services::library_api::",
    ),
    Path("src/routes/library_extras.rs"): (
        "crate::services::library_api::",
    ),
    Path("src/routes/collections.rs"): (
        "crate::services::library_api::",
    ),
    Path("src/routes/uploads.rs"): (
        "crate::services::upload_api::",
    ),
    Path("src/routes/common.rs"): (
        "crate::app::{build_jobs_facade_from_state, AppState}",
        "crate::services::jobs::JobsFacade",
        "crate::services::library::LibraryDeps",
    ),
    Path("src/routes/download_response/files.rs"): (
        "crate::services::jobs::FileDownload",
        "crate::services::jobs::{DocumentDownloadKind, FileDownload}",
    ),
    Path("src/routes/jobs/download.rs"): (
        "crate::services::jobs::DocumentDownloadKind",
    ),
    Path("src/routes/download_response/markdown.rs"): (
        "crate::services::jobs::MarkdownDownload",
    ),
    Path("src/routes/download_response.rs"): (
        "crate::services::jobs::{FileDownload, MarkdownDownload}",
    ),
    Path("src/routes/providers.rs"): (
        "crate::services::provider_probe::",
    ),
    Path("src/routes/capabilities.rs"): (
        "crate::services::capabilities::",
    ),
}

ARTIFACT_BOUNDARY_FILES = {
    Path("src/storage_paths.rs"),
    Path("src/services/artifacts/mod.rs"),
    Path("src/services/artifacts/bundle.rs"),
    Path("src/services/artifacts/registry.rs"),
    Path("src/services/artifacts/response.rs"),
    Path("src/routes/jobs/download.rs"),
}

PROVIDER_RAW_INTERNAL_TOKENS = (
    "layoutParsingResults",
    "prunedResult",
    "block_label",
)
OCR_FLOW_ROOT = SRC_ROOT / "job_runner" / "ocr_flow"
OCR_FLOW_ORCHESTRATOR_FILE = Path("src/job_runner/ocr_flow/mod.rs")
OCR_FLOW_ALLOWED_RAW_TOKEN_FILES = {
    Path("src/job_runner/ocr_flow/paddle_markdown.rs"),
}
DOWNLOADS_ROOT = SRC_ROOT / "services" / "jobs" / "downloads"
STAGE_VIEW_CONSUMER_ROOTS = (
    SRC_ROOT / "services" / "jobs" / "presentation",
    SRC_ROOT / "services" / "book_projection",
)
WORKER_COMMAND_FACADE = SRC_ROOT / "worker_command.rs"

def rel(path: Path) -> Path:
    return path.relative_to(REPO_ROOT)


def scan_rs_files(root: Path) -> list[Path]:
    return sorted(
        path
        for path in root.rglob("*.rs")
        if path.is_file() and ".ipynb_checkpoints" not in path.parts
    )


def check_appstate_boundaries(errors: list[str]) -> None:
    for guarded_dir in APPSTATE_GUARDED_DIRS:
        for path in scan_rs_files(REPO_ROOT / guarded_dir):
            rel_path = rel(path)
            if rel_path in ALLOWED_APPSTATE_FILES:
                continue
            text = route_source_without_tests(path)
            if "AppState" in text:
                errors.append(
                    f"{rel_path}: forbidden AppState usage outside route/app assembly or test whitelist"
                )


def check_route_runner_dependency(errors: list[str]) -> None:
    for path in scan_rs_files(SRC_ROOT / "routes"):
        rel_path = rel(path)
        if rel_path in ROUTE_RUNNER_IMPORT_ALLOWLIST:
            continue
        text = path.read_text(encoding="utf-8")
        if "crate::job_runner::" in text:
            errors.append(f"{rel_path}: routes must not depend directly on crate::job_runner")


def check_jobs_route_deps_dedup(errors: list[str]) -> None:
    jobs_dir = SRC_ROOT / "routes" / "jobs"
    for path in scan_rs_files(jobs_dir):
        rel_path = rel(path)
        if rel_path == Path("src/routes/common.rs"):
            continue
        text = path.read_text(encoding="utf-8")
        if re.search(r"\bfn\s+route_deps\s*\(", text):
            errors.append(
                f"{rel_path}: local jobs route_deps helper is forbidden; use build_jobs_route_deps"
            )


def route_source_without_tests(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    return text.split("\n#[cfg(test)]", 1)[0]


def check_route_state_resource_access(errors: list[str]) -> None:
    for path in scan_rs_files(SRC_ROOT / "routes"):
        rel_path = rel(path)
        if rel_path in ROUTE_STATE_RESOURCE_ALLOWLIST:
            continue
        text = route_source_without_tests(path)
        if "state.db" in text or "state.config" in text:
            errors.append(
                f"{rel_path}: routes must not access state.db/state.config directly; use route deps builders"
            )


def check_route_service_imports(errors: list[str]) -> None:
    pattern = re.compile(r"^use crate::services::[^\n;]+", re.MULTILINE)
    for path in scan_rs_files(SRC_ROOT / "routes"):
        rel_path = rel(path)
        text = route_source_without_tests(path)
        imports = pattern.findall(text)
        if not imports:
            continue
        allowed_prefixes = ROUTE_SERVICE_IMPORT_ALLOWLIST.get(rel_path, ())
        for item in imports:
            service_path = item.removeprefix("use ").strip()
            if any(service_path.startswith(prefix) for prefix in allowed_prefixes):
                continue
            errors.append(
                f"{rel_path}: routes must not import internal services directly ({service_path})"
            )


def check_route_model_boundary(errors: list[str]) -> None:
    internal_model_tokens = (
        "JobSnapshot",
        "JobRuntimeState",
        "JobRecord",
        "ResolvedJobSpec",
        "JobArtifacts",
        "JobFailureInfo",
    )
    model_import_pattern = re.compile(r"^use crate::models::([^\n;]+)", re.MULTILINE)
    for path in scan_rs_files(SRC_ROOT / "routes"):
        rel_path = rel(path)
        text = route_source_without_tests(path)
        for line in re.findall(r"^use crate::models(?:::|::\{)[^\n;]+", text, re.MULTILINE):
            if not any(
                allowed in line
                for allowed in (
                    "crate::models::api",
                    "crate::models::domain",
                    "crate::models::request",
                )
            ):
                errors.append(
                    f"{rel_path}: routes must import models through models::api/domain/request facades ({line})"
                )
        for imported in model_import_pattern.findall(text):
            for token in internal_model_tokens:
                if re.search(rf"\b{re.escape(token)}\b", imported):
                    errors.append(
                        f"{rel_path}: routes must not import internal job model {token}; use API view DTOs or services facade"
                    )
        if "crate::storage_paths::resolve_" in text:
            errors.append(
                f"{rel_path}: routes must not choose storage path resolvers directly; use service download kinds/facades"
            )


def check_service_model_facade_boundaries(errors: list[str]) -> None:
    scoped_roots = (
        SRC_ROOT / "services" / "artifacts",
        SRC_ROOT / "services" / "derived_artifacts",
        SRC_ROOT / "services" / "derived_artifacts.rs",
        SRC_ROOT / "job_events",
        SRC_ROOT / "job_events.rs",
        SRC_ROOT / "db",
        SRC_ROOT / "db.rs",
        SRC_ROOT / "storage_paths",
        SRC_ROOT / "storage_paths.rs",
        SRC_ROOT / "worker_command",
        SRC_ROOT / "worker_command.rs",
        SRC_ROOT / "app" / "state.rs",
        SRC_ROOT / "app" / "state_recovery.rs",
        SRC_ROOT / "ocr_provider",
        SRC_ROOT / "job_runner" / "mod.rs",
        SRC_ROOT / "job_runner" / "lifecycle.rs",
        SRC_ROOT / "job_runner" / "process_runner",
        SRC_ROOT / "job_runner" / "process_runner.rs",
        SRC_ROOT / "job_runner" / "stdout_parser",
        SRC_ROOT / "job_runner" / "process_contract.rs",
        SRC_ROOT / "job_runner" / "stage_contract.rs",
        SRC_ROOT / "job_runner" / "runtime_state.rs",
        SRC_ROOT / "job_runner" / "worker_process.rs",
        SRC_ROOT / "job_runner" / "execution_queue.rs",
        SRC_ROOT / "job_runner" / "translation_flow.rs",
        SRC_ROOT / "job_runner" / "translation_flow_artifacts.rs",
        SRC_ROOT / "job_runner" / "translation_flow_child.rs",
        SRC_ROOT / "job_runner" / "translation_flow_executor.rs",
        SRC_ROOT / "job_runner" / "translation_flow_stage.rs",
        SRC_ROOT / "job_runner" / "translation_flow_support.rs",
        SRC_ROOT / "job_runner" / "render_flow.rs",
        SRC_ROOT / "job_runner" / "render_flow_artifacts.rs",
        SRC_ROOT / "job_runner" / "ocr_flow" / "mod.rs",
        SRC_ROOT / "job_runner" / "ocr_flow" / "bundle_download.rs",
        SRC_ROOT / "job_runner" / "ocr_flow" / "bundle_download_retry.rs",
        SRC_ROOT / "job_runner" / "ocr_flow" / "bundle_events.rs",
        SRC_ROOT / "job_runner" / "ocr_flow" / "bundle_ready_wait.rs",
        SRC_ROOT / "job_runner" / "ocr_flow" / "mineru.rs",
        SRC_ROOT / "job_runner" / "ocr_flow" / "mineru_polling.rs",
        SRC_ROOT / "job_runner" / "ocr_flow" / "mineru_retry.rs",
        SRC_ROOT / "job_runner" / "ocr_flow" / "mineru_status_handlers.rs",
        SRC_ROOT / "job_runner" / "ocr_flow" / "paddle.rs",
        SRC_ROOT / "job_runner" / "ocr_flow" / "paddle_errors.rs",
        SRC_ROOT / "job_runner" / "ocr_flow" / "provider_result.rs",
        SRC_ROOT / "job_runner" / "ocr_flow" / "provider_transport.rs",
        SRC_ROOT / "job_runner" / "ocr_flow" / "status.rs",
        SRC_ROOT / "job_runner" / "ocr_flow" / "support.rs",
        SRC_ROOT / "job_runner" / "ocr_flow" / "transport.rs",
        SRC_ROOT / "job_runner" / "ocr_flow" / "workspace.rs",
        SRC_ROOT / "job_failure.rs",
        SRC_ROOT / "job_failure_support.rs",
        SRC_ROOT / "job_failure_structured.rs",
        SRC_ROOT / "services" / "glossary_api.rs",
        SRC_ROOT / "services" / "glossaries.rs",
        SRC_ROOT / "services" / "job_snapshot_factory.rs",
        SRC_ROOT / "services" / "job_validation.rs",
        SRC_ROOT / "services" / "job_launcher.rs",
        SRC_ROOT / "services" / "jobs" / "downloads",
        SRC_ROOT / "services" / "jobs" / "creation",
        SRC_ROOT / "services" / "jobs" / "presentation",
        SRC_ROOT / "services" / "jobs" / "control.rs",
        SRC_ROOT / "services" / "jobs" / "debug",
        SRC_ROOT / "services" / "jobs" / "facade.rs",
        SRC_ROOT / "services" / "jobs" / "facade" / "query",
        SRC_ROOT / "services" / "jobs" / "facade" / "command" / "creation.rs",
        SRC_ROOT / "services" / "jobs" / "facade" / "command" / "control.rs",
        SRC_ROOT / "services" / "jobs" / "facade" / "command" / "rerun.rs",
        SRC_ROOT / "services" / "jobs" / "facade" / "command" / "stage_retry.rs",
        SRC_ROOT / "services" / "jobs" / "facade" / "command" / "stage_retry_overrides.rs",
        SRC_ROOT / "services" / "jobs" / "facade" / "command" / "stage_retry_request.rs",
        SRC_ROOT / "services" / "jobs" / "facade" / "command" / "stage_retry_view.rs",
        SRC_ROOT / "services" / "jobs" / "live_stage",
        SRC_ROOT / "services" / "jobs" / "live_stage.rs",
        SRC_ROOT / "services" / "jobs" / "reader_regions",
        SRC_ROOT / "services" / "jobs" / "reader_regions.rs",
        SRC_ROOT / "services" / "jobs" / "query.rs",
        SRC_ROOT / "services" / "jobs" / "stage_plan.rs",
        SRC_ROOT / "services" / "jobs" / "stage_view.rs",
        SRC_ROOT / "services" / "jobs" / "summary_loaders",
        SRC_ROOT / "services" / "jobs" / "summary_loaders.rs",
        SRC_ROOT / "services" / "jobs" / "support.rs",
        SRC_ROOT / "services" / "library",
        SRC_ROOT / "services" / "library_api.rs",
        SRC_ROOT / "services" / "provider_probe.rs",
        SRC_ROOT / "services" / "upload_api.rs",
        SRC_ROOT / "services" / "book_projection",
        SRC_ROOT / "services" / "book_projection.rs",
    )
    for root in scoped_roots:
        paths = [root] if root.is_file() else scan_rs_files(root)
        for path in paths:
            rel_path = rel(path)
            if path.name == "tests.rs":
                continue
            text = route_source_without_tests(path)
            for line in re.findall(r"^use crate::models(?:::|::\{)[^\n;]+", text, re.MULTILINE):
                if not any(
                    allowed in line
                    for allowed in (
                        "crate::models::api",
                        "crate::models::domain",
                        "crate::models::request",
                    )
                ):
                    errors.append(
                        f"{rel_path}: migrated service modules must import models through models::api/domain/request facades ({line})"
                    )


def check_process_runtime_deps_usage(errors: list[str]) -> None:
    legacy_pattern = "ProcessRuntimeDeps::from_state("
    new_pattern = "ProcessRuntimeDeps::new("
    allowed_new_callers = {
        Path("src/app/jobs.rs"),
        Path("src/job_runner/process_runner.rs"),
        Path("src/services/jobs/creation/tests.rs"),
        Path("src/job_runner/ocr_flow/failure_regression_tests.rs"),
    }
    for path in scan_rs_files(SRC_ROOT):
        rel_path = rel(path)
        text = path.read_text(encoding="utf-8")
        if legacy_pattern in text:
            errors.append(
                f"{rel_path}: ProcessRuntimeDeps::from_state is reserved for job_runner internals; use build_process_runtime_deps or narrower deps builders"
            )
        if new_pattern in text and rel_path not in allowed_new_callers:
            errors.append(
                f"{rel_path}: ProcessRuntimeDeps::new must stay in app assembly or explicit tests; do not assemble runtime deps in random modules"
            )


def check_job_persist_deps_usage(errors: list[str]) -> None:
    allowed = {
        Path("src/job_runner/mod.rs"),
        Path("src/job_runner/runtime_deps.rs"),
        Path("src/job_runner/process_runner/execution.rs"),
        Path("src/job_runner/process_runner/io_support.rs"),
        Path("src/job_runner/process_runner/startup.rs"),
        Path("src/job_runner/process_runner/timeout_support.rs"),
    }
    for path in scan_rs_files(SRC_ROOT):
        rel_path = rel(path)
        if rel_path in allowed:
            continue
        text = path.read_text(encoding="utf-8")
        if "JobPersistDeps" in text:
            errors.append(
                f"{rel_path}: JobPersistDeps is a leaf helper boundary; keep it out of unrelated modules"
            )


def check_runtime_deps_module_boundary(errors: list[str]) -> None:
    for path in scan_rs_files(REPO_ROOT / "src" / "job_runner"):
        rel_path = rel(path)
        if rel_path in {
            Path("src/job_runner/mod.rs"),
            Path("src/job_runner/runtime_deps.rs"),
        }:
            continue
        text = path.read_text(encoding="utf-8")
        if "struct ProcessRuntimeDeps" in text or "struct JobPersistDeps" in text:
            errors.append(
                f"{rel_path}: runtime deps structs must live in src/job_runner/runtime_deps.rs"
            )


def check_state_recovery_boundary(errors: list[str]) -> None:
    state_path = REPO_ROOT / "src/app/state.rs"
    text = state_path.read_text(encoding="utf-8")
    if "fn reconcile_stale_running_jobs(" in text:
        errors.append(
            "src/app/state.rs: stale running job recovery must stay in src/app/state_recovery.rs"
        )

    recovery_path = REPO_ROOT / "src/app/state_recovery.rs"
    if recovery_path.exists():
        recovery_text = recovery_path.read_text(encoding="utf-8")
        if "reconcile_stale_running_jobs" not in recovery_text:
            errors.append(
                "src/app/state_recovery.rs: expected reconcile_stale_running_jobs(...) helper is missing"
            )


def check_lifecycle_helper_boundaries(errors: list[str]) -> None:
    path = REPO_ROOT / "src/job_runner/lifecycle.rs"
    text = path.read_text(encoding="utf-8")
    required_helpers = (
        "should_skip_job_execution",
        "persist_queued_job",
        "dispatch_workflow",
        "persist_failed_job",
        "clear_job_cancel_request",
    )
    for helper in required_helpers:
        if helper not in text:
            errors.append(
                f"src/job_runner/lifecycle.rs: expected lifecycle helper '{helper}' is missing"
            )


def check_provider_markdown_fallback(errors: list[str]) -> None:
    allowed = {
        Path("src/storage_paths.rs"),
        Path("src/job_runner/ocr_flow/markdown_bundle.rs"),
        Path("src/job_runner/ocr_flow/bundle_download.rs"),
    }
    for path in scan_rs_files(SRC_ROOT):
        rel_path = rel(path)
        if rel_path in allowed:
            continue
        text = route_source_without_tests(path)
        if "provider_raw_dir" not in text:
            continue
        if '.join("full.md")' in text or '.join("images")' in text:
            errors.append(
                f"{rel_path}: published markdown artifacts must not be reconstructed from provider_raw_dir"
            )


def check_artifact_boundary_layer(errors: list[str]) -> None:
    for rel_path in ARTIFACT_BOUNDARY_FILES:
        path = REPO_ROOT / rel_path
        text = path.read_text(encoding="utf-8")
        if "crate::ocr_provider::" in text:
            errors.append(
                f"{rel_path}: artifact/download boundary must not depend directly on crate::ocr_provider"
            )
        for token in PROVIDER_RAW_INTERNAL_TOKENS:
            if token in text:
                errors.append(
                    f"{rel_path}: artifact/download boundary must not understand provider raw internal token '{token}'"
                )


def check_downloads_do_not_generate_artifacts(errors: list[str]) -> None:
    for path in scan_rs_files(DOWNLOADS_ROOT):
        rel_path = rel(path)
        text = path.read_text(encoding="utf-8")
        if "std::process::Command" in text or "Command::new(" in text:
            errors.append(
                f"{rel_path}: downloads layer must not spawn artifact generators; use services::derived_artifacts"
            )
        if "import fitz" in text or "qpdf" in text:
            errors.append(
                f"{rel_path}: downloads layer must not embed PDF generation scripts; use services::derived_artifacts"
            )

    downloads_facade = SRC_ROOT / "services" / "jobs" / "downloads.rs"
    text = route_source_without_tests(downloads_facade)
    for token in (
        "crate::storage_paths::",
        "crate::services::derived_artifacts",
        "load_supported_job",
        "resolve_source_pdf",
        "resolve_output_pdf",
    ):
        if token in text:
            errors.append(
                f"{rel(downloads_facade)}: downloads facade must stay thin; move concrete download behavior into services/jobs/downloads/* ({token})"
            )


def check_stage_view_projection_boundary(errors: list[str]) -> None:
    allowed = {
        Path("src/services/jobs/presentation/detail_projection.rs"),
        Path("src/services/jobs/presentation/listing.rs"),
        Path("src/services/book_projection/live.rs"),
    }
    forbidden_tokens = (
        "public_stage_for_raw_stage(",
        "build_progress_view(",
        "progress_current",
        "progress_total",
        "background_stages.iter()",
    )
    for root in STAGE_VIEW_CONSUMER_ROOTS:
        for path in scan_rs_files(root):
            rel_path = rel(path)
            text = route_source_without_tests(path)
            if "JobDetailView" not in text and "JobListItemView" not in text and "BookLiveProjection" not in text:
                continue
            if rel_path not in allowed:
                continue
            if "build_job_stage_view(" not in text:
                errors.append(
                    f"{rel_path}: stage/progress presentation must use services::jobs::stage_view::build_job_stage_view"
                )
            for token in forbidden_tokens:
                if token in text:
                    errors.append(
                        f"{rel_path}: stage/progress fallback belongs in services::jobs::stage_view, found '{token}'"
                    )


def check_job_readiness_boundary(errors: list[str]) -> None:
    scoped_roots = (
        SRC_ROOT / "services" / "jobs" / "presentation",
        SRC_ROOT / "services" / "book_projection",
    )
    for root in scoped_roots:
        for path in scan_rs_files(root):
            rel_path = rel(path)
            text = route_source_without_tests(path)
            if re.search(
                r"\breadiness\s*\([^;]*resolve_output_pdf\s*,\s*resolve_markdown_path",
                text,
                re.DOTALL,
            ):
                errors.append(
                    f"{rel_path}: presentation must use services::jobs::job_readiness instead of wiring storage resolvers"
                )


def check_translation_debug_boundary(errors: list[str]) -> None:
    debug_root = SRC_ROOT / "services" / "jobs" / "debug"
    query_translation_debug = SRC_ROOT / "services" / "jobs" / "facade" / "query" / "translation_debug.rs"
    command_translation_debug = SRC_ROOT / "services" / "jobs" / "facade" / "command" / "translation_debug.rs"
    artifact_module = debug_root / "artifacts.rs"
    if not artifact_module.exists():
        errors.append(
            "src/services/jobs/debug/artifacts.rs: expected translation debug artifact reader boundary is missing"
        )
    if not command_translation_debug.exists():
        errors.append(
            "src/services/jobs/facade/command/translation_debug.rs: expected translation debug command facade is missing"
        )

    projection_files = (
        debug_root / "index.rs",
        debug_root / "item.rs",
        debug_root / "diagnostics.rs",
    )
    for path in projection_files:
        rel_path = rel(path)
        text = route_source_without_tests(path)
        if "super::index::load_manifest_pages" in text:
            errors.append(
                f"{rel_path}: debug projection must read manifest pages through debug::artifacts, not debug::index"
            )
        if path.name in {"index.rs", "item.rs"} and "resolve_translation_manifest" in text:
            errors.append(
                f"{rel_path}: translation manifest path resolution belongs in debug/artifacts.rs"
            )
        if path.name == "index.rs" and "resolve_translation_debug_index" in text:
            errors.append(
                f"{rel_path}: translation debug index file resolution belongs in debug/artifacts.rs"
            )

    if query_translation_debug.exists():
        text = route_source_without_tests(query_translation_debug)
        for token in (
            "replay_translation_item",
            "TranslationReplayView",
            "Command::new(",
            "tokio::process::Command",
        ):
            if token in text:
                errors.append(
                    f"{rel(query_translation_debug)}: query facade must not execute replay actions ({token}); use facade/command/translation_debug.rs"
                )


def check_reader_regions_boundary(errors: list[str]) -> None:
    reader_projection = SRC_ROOT / "services" / "jobs" / "reader_regions.rs"
    reader_artifacts = SRC_ROOT / "services" / "jobs" / "reader_regions" / "artifacts.rs"
    if not reader_artifacts.exists():
        errors.append(
            "src/services/jobs/reader_regions/artifacts.rs: expected reader artifact reader boundary is missing"
        )
        return
    text = route_source_without_tests(reader_projection)
    for token in (
        "resolve_translation_manifest",
        "resolve_normalized_document",
        "std::fs::read_to_string",
        "serde_json::from_str",
    ):
        if token in text:
            errors.append(
                f"{rel(reader_projection)}: reader projection must not read/parse source artifacts directly ({token}); use reader_regions/artifacts.rs"
            )


def check_summary_loaders_boundary(errors: list[str]) -> None:
    summary_root = SRC_ROOT / "services" / "jobs" / "summary_loaders"
    shared = summary_root / "shared.rs"
    if not shared.exists():
        errors.append(
            "src/services/jobs/summary_loaders/shared.rs: expected summary artifact reader boundary is missing"
        )
        return
    for name in ("glossary.rs", "invocation.rs"):
        path = summary_root / name
        text = route_source_without_tests(path)
        for token in ("resolve_translation_manifest", "resolve_data_path", "read_json_value("):
            if token in text:
                errors.append(
                    f"{rel(path)}: summary loaders must read shared summary artifacts through summary_loaders/shared.rs ({token})"
                )


def check_ocr_flow_boundaries(errors: list[str]) -> None:
    for path in scan_rs_files(OCR_FLOW_ROOT):
        rel_path = rel(path)
        if rel_path.name.endswith("_tests.rs"):
            continue
        text = path.read_text(encoding="utf-8")

        if rel_path != OCR_FLOW_ORCHESTRATOR_FILE:
            if "build_normalize_ocr_command(" in text:
                errors.append(
                    f"{rel_path}: only src/job_runner/ocr_flow/mod.rs may assemble normalize stage command"
                )
            if "execute_process_job(" in text:
                errors.append(
                    f"{rel_path}: only src/job_runner/ocr_flow/mod.rs may hand OCR child flow back to process runner"
                )
            if "MineruClient::new(" in text or "PaddleClient::new(" in text:
                errors.append(
                    f"{rel_path}: only src/job_runner/ocr_flow/mod.rs may assemble provider clients for OCR flow dispatch"
                )

        if "crate::routes::" in text:
            errors.append(
                f"{rel_path}: ocr_flow must not depend on routes"
            )
        if "crate::services::jobs::presentation" in text:
            errors.append(
                f"{rel_path}: ocr_flow must not depend on jobs presentation layer"
            )
        if "crate::services::artifacts::" in text:
            errors.append(
                f"{rel_path}: ocr_flow must not depend directly on services::artifacts facade"
            )
        if "crate::job_runner::translation_flow" in text or "crate::job_runner::render_flow" in text:
            errors.append(
                f"{rel_path}: ocr_flow must not depend on translation/render runner flows"
            )

        for token in PROVIDER_RAW_INTERNAL_TOKENS:
            if token in text and rel_path not in OCR_FLOW_ALLOWED_RAW_TOKEN_FILES:
                errors.append(
                    f"{rel_path}: only dedicated provider artifact helpers may understand provider raw token '{token}'"
                )


def check_worker_command_boundary(errors: list[str]) -> None:
    text = route_source_without_tests(WORKER_COMMAND_FACADE)
    forbidden_facade_tokens = (
        "enum JobPathArg",
        "enum OcrArg",
        "const JOB_PATH_ARGS",
        "const OCR_ARGS",
        "fn push_job_path_args",
        "fn push_ocr_args",
        "write_normalize_stage_spec(",
        "write_translate_stage_spec(",
        "write_render_stage_spec(",
    )
    for token in forbidden_facade_tokens:
        if token in text:
            errors.append(
                f"src/worker_command.rs: worker command facade must not own OCR args or stage spec assembly ({token})"
            )

    required_modules = (
        SRC_ROOT / "worker_command" / "legacy_ocr.rs",
        SRC_ROOT / "worker_command" / "stage_commands.rs",
        SRC_ROOT / "worker_command" / "stage_specs.rs",
    )
    for path in required_modules:
        if not path.exists():
            errors.append(f"{rel(path)}: expected worker command boundary module is missing")

    job_runner_forbidden_tokens = (
        "build_normalize_ocr_command",
        "build_translate_only_command",
        "build_render_only_command",
    )
    for path in scan_rs_files(SRC_ROOT / "job_runner"):
        rel_path = rel(path)
        text = route_source_without_tests(path)
        for token in job_runner_forbidden_tokens:
            if token in text:
                errors.append(
                    f"{rel_path}: job_runner must request WorkerStageCommand instead of direct {token}"
                )

    snapshot_factory_path = SRC_ROOT / "services" / "job_snapshot_factory.rs"
    snapshot_factory_text = route_source_without_tests(snapshot_factory_path)
    if "crate::worker_command" in snapshot_factory_text or "build_ocr_command" in snapshot_factory_text:
        errors.append(
            "src/services/job_snapshot_factory.rs: snapshot creation must not build worker commands"
        )

    child_creation_path = SRC_ROOT / "job_runner" / "translation_flow_child.rs"
    child_creation_text = route_source_without_tests(child_creation_path)
    if "build_ocr_command" in child_creation_text:
        errors.append(
            "src/job_runner/translation_flow_child.rs: OCR child creation must keep a placeholder command; execute_ocr_job builds provider command"
        )


def check_stdout_parser_provider_isolation(errors: list[str]) -> None:
    parser_root = SRC_ROOT / "job_runner" / "stdout_parser"
    forbidden_patterns = (
        (
            re.compile(r"\bocr_provider::(?:mineru|paddle)\b"),
            "ocr_provider::{mineru,paddle}",
        ),
        (
            re.compile(r"\bocr_provider::\{[^}]*\b(?:mineru|paddle)\b"),
            "ocr_provider::{..., mineru/paddle}",
        ),
        (
            re.compile(r"\b(?:mineru|paddle)::"),
            "mineru:: / paddle::",
        ),
    )
    forbidden_literals = (
        '"MinerU"',
        '"mineru_processing"',
        '"PaddleOCR"',
    )
    for path in scan_rs_files(parser_root):
        rel_path = rel(path)
        text = route_source_without_tests(path)
        for pattern, label in forbidden_patterns:
            if pattern.search(text):
                errors.append(
                    f"{rel_path}: stdout_parser must not reference concrete provider module ({label}); dispatch via crate::ocr_provider facade"
                )
        for token in forbidden_literals:
            if token in text:
                errors.append(
                    f"{rel_path}: stdout_parser must not couple directly to concrete provider token '{token}'; dispatch via crate::ocr_provider facade"
                )


# Exact call-count ratchet baseline for legacy retired library code that has
# not been removed yet. No file in src/services/library/** may add ANY new
# direct `.delete_job(` call; all job deletion must go through JobsFacade.
LIBRARY_DIRECT_DELETE_JOB_BASELINE: dict[Path, int] = {
    Path("src/services/library/books.rs"): 1,
}


def check_library_delete_jobs_via_facade(errors: list[str]) -> None:
    library_root = SRC_ROOT / "services" / "library"
    for path in scan_rs_files(library_root):
        rel_path = rel(path)
        text = route_source_without_tests(path)
        count = text.count(".delete_job(")
        allowed = LIBRARY_DIRECT_DELETE_JOB_BASELINE.get(rel_path, 0)
        if count > allowed:
            errors.append(
                f"{rel_path}: services/library must never add direct db.delete_job calls "
                f"(found {count}, baseline allows {allowed}); delegate job deletion through JobsFacade"
            )


def check_job_artifacts_path_normalization_completeness(errors: list[str]) -> None:
    artifacts_path = SRC_ROOT / "models" / "job" / "artifacts.rs"
    path_ops_path = SRC_ROOT / "storage_paths" / "path_ops.rs"
    artifacts_text = route_source_without_tests(artifacts_path)
    path_ops_text = route_source_without_tests(path_ops_path)

    struct_match = re.search(
        r"pub struct JobArtifacts\s*\{(?P<body>.*?)\n\}",
        artifacts_text,
        re.DOTALL,
    )
    if not struct_match:
        errors.append("src/models/job/artifacts.rs: could not locate pub struct JobArtifacts")
        return

    non_path_string_fields = {
        "ocr_job_id",
        "ocr_trace_id",
        "ocr_provider_trace_id",
        "schema_version",
        "trace_id",
        "provider_trace_id",
    }
    norm_match = re.search(
        r"pub fn normalize_job_artifacts_for_storage\b.*?\n\}",
        path_ops_text,
        re.DOTALL,
    )
    if not norm_match:
        errors.append(
            "src/storage_paths/path_ops.rs: could not locate normalize_job_artifacts_for_storage"
        )
        return
    norm_body = norm_match.group(0)

    for match in re.finditer(
        r"pub\s+(?P<field>[a-z0-9_]+)\s*:\s*Option<String>",
        struct_match.group("body"),
    ):
        field = match.group("field")
        if field in non_path_string_fields:
            continue
        expected_call = f"&mut artifacts.{field}"
        if expected_call not in norm_body:
            errors.append(
                f"src/storage_paths/path_ops.rs: JobArtifacts.{field} is missing from normalize_job_artifacts_for_storage"
            )


def strip_cfg_test_blocks(text: str) -> str:
    """Remove all `#[cfg(...test...)]` items (even if placed mid-file) while preserving production code."""
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        if re.match(r"^\s*#\[cfg\(.*\btest\b.*\)\]", line):
            # Skip attribute + attached item block (mod/fn/struct/impl).
            depth = 0
            saw_brace = False
            i += 1
            while i < n:
                cur = lines[i]
                depth += cur.count("{") - cur.count("}")
                if "{" in cur:
                    saw_brace = True
                i += 1
                if saw_brace and depth <= 0:
                    break
                if not saw_brace and cur.strip().endswith(";"):
                    break
            continue
        out.append(line)
        i += 1
    return "".join(out)


def check_auxiliary_commands_kill_on_drop(errors: list[str]) -> None:
    """Verify every auxiliary tokio::process::Command::new(...) configures both kill_on_drop(true) and timeout."""
    fn_header_re = re.compile(
        r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?fn\s+([a-zA-Z0-9_]+)\b([^{;]*)\{",
        re.M,
    )
    cmd_new_re = re.compile(r"\b(?:tokio::process::)?Command::new\s*\(")
    timeout_re = re.compile(r"\b(?:tokio::time::)?timeout\s*\(")
    timeout_helper_re = re.compile(r"\b[a-zA-Z0-9_]*timeout[a-zA-Z0-9_]*\s*\(")

    # Main worker spawn is governed by WorkerChild + OS Job Object + execution.rs stage timeout.
    exempt_functions = {
        (Path("src/job_runner/worker_process.rs"), "spawn_worker_process"),
    }

    guarded_paths = [
        *scan_rs_files(SRC_ROOT / "job_runner"),
        *scan_rs_files(SRC_ROOT / "services"),
    ]
    for path in guarded_paths:
        if not path.exists():
            continue
        rel_path = rel(path)
        if rel_path.name.endswith("_tests.rs") or rel_path.name == "tests.rs":
            continue
        text = strip_cfg_test_blocks(path.read_text(encoding="utf-8"))
        if "tokio::process" not in text:
            continue
        file_has_tokio_timeout = bool(timeout_re.search(text))
        # Split file into function segments so each Command::new(...) is checked individually.
        fn_matches = list(fn_header_re.finditer(text))
        for idx, match in enumerate(fn_matches):
            fn_name = match.group(1)
            fn_sig = match.group(2)
            if (rel_path, fn_name) in exempt_functions:
                continue
            start = match.start()
            end = fn_matches[idx + 1].start() if idx + 1 < len(fn_matches) else len(text)
            body = text[start:end]
            # Skip `std::process::Command::new` / `StdCommand::new`.
            cmd_hits = [
                m for m in cmd_new_re.finditer(body)
                if not body[max(0, m.start() - 16):m.start()].endswith("std::process::")
                and not body[max(0, m.start() - 3):m.start()].endswith("Std")
            ]
            if not cmd_hits:
                continue
            returns_command_or_child = bool(
                re.search(r"->\s*(?:Result<)?(?:Command|Child)\b", fn_sig)
            )
            for cmd_idx, cmd_hit in enumerate(cmd_hits):
                cmd_end = cmd_hits[cmd_idx + 1].start() if cmd_idx + 1 < len(cmd_hits) else len(body)
                cmd_slice = body[cmd_hit.start():cmd_end]
                if "kill_on_drop(true)" not in cmd_slice:
                    errors.append(
                        f"{rel_path}::{fn_name}: auxiliary tokio::process::Command::new must configure kill_on_drop(true)"
                    )
                has_direct_timeout = bool(timeout_re.search(cmd_slice)) or (
                    bool(timeout_helper_re.search(cmd_slice)) and file_has_tokio_timeout
                )
                has_builder_timeout = returns_command_or_child and file_has_tokio_timeout
                if not (has_direct_timeout or has_builder_timeout):
                    errors.append(
                        f"{rel_path}::{fn_name}: auxiliary tokio::process::Command::new must enforce an explicit timeout(...)"
                    )


# Exact ratchet baseline for retired Classic tables in RetainPDF Lite.
# Retired tables: favorites, collections, collection_documents, blocks_fts,
# ai_conversations, ai_messages. Active Lite code must NEVER add new writes
# or blocking dependencies on these tables (nor increase counts in legacy files).
LITE_RETIRED_TABLES = (
    "favorites",
    "collections",
    "collection_documents",
    "blocks_fts",
    "ai_conversations",
    "ai_messages",
)
LITE_RETIRED_TABLE_SQL_RE = re.compile(
    r"\b(?:INSERT\s+(?:OR\s+\w+\s+)?INTO|UPDATE|DELETE\s+FROM|REPLACE\s+INTO|FROM|JOIN)\s+"
    r"(?P<table>" + "|".join(LITE_RETIRED_TABLES) + r")\b",
    re.IGNORECASE,
)
LITE_RETIRED_TABLE_SQL_BASELINE: dict[Path, dict[str, int]] = {
    Path("src/db/collections.rs"): {"collection_documents": 3, "collections": 7},
    Path("src/db/conversations.rs"): {"ai_conversations": 10, "ai_messages": 5},
    Path("src/db/documents.rs"): {"blocks_fts": 9, "collection_documents": 1, "favorites": 9},
}
LITE_RETIRED_TABLE_EXEMPT_PATHS = {
    Path("src/db/schema.rs"),
}


def check_lite_retired_tables_ratchet(errors: list[str]) -> None:
    for path in scan_rs_files(SRC_ROOT):
        rel_path = rel(path)
        if rel_path in LITE_RETIRED_TABLE_EXEMPT_PATHS:
            continue
        if rel_path.parts[:2] == ("src", "api_tests"):
            continue
        if rel_path.name.endswith("_tests.rs") or rel_path.name == "tests.rs":
            continue
        text = strip_cfg_test_blocks(path.read_text(encoding="utf-8"))
        counts: dict[str, int] = {}
        for match in LITE_RETIRED_TABLE_SQL_RE.finditer(text):
            table = match.group("table").lower()
            counts[table] = counts.get(table, 0) + 1
        if not counts:
            continue
        allowed = LITE_RETIRED_TABLE_SQL_BASELINE.get(rel_path, {})
        for table, actual in sorted(counts.items()):
            limit = allowed.get(table, 0)
            if actual > limit:
                errors.append(
                    f"{rel_path}: Lite retired-table guard failed for '{table}' "
                    f"(found {actual} SQL reference(s), baseline max {limit}); "
                    "do not add new writes or blocking dependencies on retired tables"
                )


def check_protocol_docs(errors: list[str]) -> None:
    path = REPO_ROOT / "API_SPEC.md"
    text = path.read_text(encoding="utf-8")
    forbidden_tokens = (
        "logs/events.jsonl",
        "- `mineru_upload`",
        "- `mineru_processing`",
    )
    for token in forbidden_tokens:
        if token in text:
            errors.append(
                f"API_SPEC.md: stale protocol token '{token}' must not appear in the external API spec"
            )


def main() -> int:
    errors: list[str] = []
    check_appstate_boundaries(errors)
    check_route_runner_dependency(errors)
    check_jobs_route_deps_dedup(errors)
    check_route_state_resource_access(errors)
    check_route_service_imports(errors)
    check_route_model_boundary(errors)
    check_service_model_facade_boundaries(errors)
    check_process_runtime_deps_usage(errors)
    check_job_persist_deps_usage(errors)
    check_runtime_deps_module_boundary(errors)
    check_state_recovery_boundary(errors)
    check_lifecycle_helper_boundaries(errors)
    check_provider_markdown_fallback(errors)
    check_artifact_boundary_layer(errors)
    check_downloads_do_not_generate_artifacts(errors)
    check_stage_view_projection_boundary(errors)
    check_job_readiness_boundary(errors)
    check_translation_debug_boundary(errors)
    check_reader_regions_boundary(errors)
    check_summary_loaders_boundary(errors)
    check_ocr_flow_boundaries(errors)
    check_worker_command_boundary(errors)
    check_stdout_parser_provider_isolation(errors)
    check_library_delete_jobs_via_facade(errors)
    check_job_artifacts_path_normalization_completeness(errors)
    check_auxiliary_commands_kill_on_drop(errors)
    check_lite_retired_tables_ratchet(errors)
    check_protocol_docs(errors)

    if errors:
        print("rust_api architecture check failed:", file=sys.stderr)
        for item in errors:
            print(f"- {item}", file=sys.stderr)
        return 1

    print("rust_api architecture check passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
