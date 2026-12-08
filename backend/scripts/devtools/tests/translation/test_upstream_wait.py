"""Structured provider-wait stage events."""

from __future__ import annotations

import json
import sys
from datetime import datetime
from datetime import timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from services.pipeline_shared.events import PipelineEventWriter
from services.pipeline_shared.events import pipeline_event_writer_scope
from services.pipeline_shared.events import emit_stage_progress
from services.pipeline_shared.upstream_wait import build_wait_info
from services.pipeline_shared.upstream_wait import upstream_wait_scope
from services.pipeline_shared.upstream_wait import vendor_for_base_url
from services.pipeline_shared.upstream_wait import wait_reason


def _records(writer: PipelineEventWriter) -> list[dict]:
    return [
        json.loads(line)
        for line in writer.path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_wait_start_end_and_normal_progress_clear_wait(tmp_path: Path) -> None:
    writer = PipelineEventWriter("job-wait", tmp_path, tmp_path)
    with pipeline_event_writer_scope(writer):
        emit_stage_progress(
            stage="translation_batches",
            substage="batch_translate",
            message="正在翻译",
            progress_current=3,
            progress_total=10,
            payload={"user_stage": "translation", "progress_unit": "batch"},
        )
        with upstream_wait_scope(
            provider="deepseek",
            http_status=429,
            wait_s=7.5,
            attempt=2,
            max_attempts=4,
            wait_source="retry_after",
            user_stage="translation",
            code="rate_limit_exceeded",
        ):
            emit_stage_progress(
                stage="translation_batches",
                substage="batch_translate",
                message="翻译进度仍在推进",
                progress_current=3,
                progress_total=10,
                payload={"user_stage": "translation", "progress_unit": "batch"},
            )
        emit_stage_progress(
            stage="translation_batches",
            substage="batch_translate",
            message="继续翻译",
            progress_current=4,
            progress_total=10,
            payload={"user_stage": "translation", "progress_unit": "batch"},
        )

    records = _records(writer)
    transitions = [
        record
        for record in records
        if record["payload"].get("upstream_wait_transition") in {"started", "ended"}
    ]
    assert [record["payload"]["upstream_wait_transition"] for record in transitions] == [
        "started",
        "ended",
    ]
    wait = transitions[0]["payload"]["upstream_wait"]
    assert wait["provider"] == "deepseek"
    assert wait["http_status"] == 429
    assert wait["reason"] == "rate_limited"
    assert wait["code"] == "rate_limit_exceeded"
    assert wait["retry_after_s"] == 7.5
    assert wait["wait_source"] == "retry_after"
    assert wait["attempt"] == 2 and wait["max_attempts"] == 4
    assert transitions[1]["payload"]["upstream_wait"] is None
    assert records[-1]["payload"].get("upstream_wait") is None


def test_concurrent_waits_emit_one_start_end_pair(tmp_path: Path) -> None:
    writer = PipelineEventWriter("job-concurrent-wait", tmp_path, tmp_path)
    with pipeline_event_writer_scope(writer):
        with upstream_wait_scope(
            provider="custom",
            http_status=503,
            wait_s=1,
            attempt=1,
            max_attempts=3,
            wait_source="backoff",
            user_stage="ocr",
        ):
            with upstream_wait_scope(
                provider="custom",
                http_status=503,
                wait_s=2,
                attempt=2,
                max_attempts=3,
                wait_source="backoff",
                user_stage="ocr",
            ):
                pass

    transitions = [
        record["payload"].get("upstream_wait_transition")
        for record in _records(writer)
        if record["payload"].get("upstream_wait_transition")
    ]
    assert transitions == ["started", "ended"]


def test_wait_helpers_limit_statuses_and_classify_provider() -> None:
    fixed_now = datetime(2026, 12, 8, tzinfo=timezone.utc)
    info = build_wait_info(
        provider="custom",
        http_status=503,
        wait_s=2,
        attempt=1,
        max_attempts=2,
        wait_source="backoff",
        now=fixed_now,
    )
    assert info["started_at"] == "2026-12-08T00:00:00.000Z"
    assert info["until"] == "2026-12-08T00:00:02.000Z"
    assert wait_reason(429) == "rate_limited"
    assert wait_reason(503) == "unavailable"
    assert wait_reason(500) is None
    assert vendor_for_base_url("https://api.deepseek.com/v1") == "deepseek"
    assert vendor_for_base_url("https://proxy.example/v1") == "custom"
