use crate::models::api::JobEventRecord;
use crate::models::domain::{job_stage_rank, JobStatusKind, UpstreamWaitView};

use super::LiveStageSnapshot;

pub(super) fn select_live_stage_snapshot(
    items: &[JobEventRecord],
    status: &JobStatusKind,
) -> Option<LiveStageSnapshot> {
    let selected = select_main_stage_event(items, status)?;
    let page_progress = latest_render_page_progress(items);
    let fallback_progress = latest_progress(items);
    let selected_stage = selected
        .stage
        .as_deref()
        .map(str::to_string)
        .unwrap_or_default();
    let progress_stage = fallback_progress
        .and_then(|item| item.stage.as_deref().map(str::to_string))
        .unwrap_or_default();
    let should_keep_progress_stage = progress_current(selected).is_none()
        && selected_stage.trim() == "failed"
        && !progress_stage.trim().is_empty();
    let progress_event = display_progress_event(selected, page_progress);
    Some(LiveStageSnapshot {
        display_stage: if should_keep_progress_stage {
            fallback_progress.and_then(|item| item.display_stage.clone())
        } else {
            selected.display_stage.clone()
        },
        stage: if should_keep_progress_stage {
            fallback_progress.and_then(|item| item.stage.clone())
        } else {
            selected.stage.clone()
        },
        substage: if should_keep_progress_stage {
            fallback_progress.and_then(|item| item.substage.clone())
        } else {
            selected.substage.clone()
        },
        lane: if should_keep_progress_stage {
            fallback_progress.and_then(|item| item.lane.clone())
        } else {
            selected.lane.clone()
        },
        stage_detail: if should_keep_progress_stage {
            fallback_progress.and_then(|item| item.stage_detail.clone())
        } else {
            selected.stage_detail.clone()
        },
        progress_current: progress_event
            .and_then(progress_current)
            .or_else(|| fallback_progress.and_then(progress_current)),
        progress_total: progress_event
            .and_then(progress_total)
            .or_else(|| fallback_progress.and_then(progress_total)),
        progress_unit: progress_event
            .and_then(progress_unit)
            .or_else(|| fallback_progress.and_then(progress_unit)),
        upstream_wait: selected_upstream_wait(selected),
        background_stages: latest_background_stages(items),
    })
}

fn select_main_stage_event<'a>(
    items: &'a [JobEventRecord],
    status: &JobStatusKind,
) -> Option<&'a JobEventRecord> {
    let candidates: Vec<&JobEventRecord> = items
        .iter()
        .filter(|item| item_is_selectable_main_stage(item))
        .collect();
    if matches!(status, JobStatusKind::Running | JobStatusKind::Queued) {
        let non_terminal: Vec<&JobEventRecord> = candidates
            .iter()
            .copied()
            .filter(|item| !item_is_terminal_done_stage(item))
            .collect();
        if !non_terminal.is_empty() {
            return latest_by_time(non_terminal.into_iter());
        }
    }
    candidates.into_iter().max_by(|left, right| {
        job_stage_rank(left.stage.as_deref())
            .cmp(&job_stage_rank(right.stage.as_deref()))
            .then_with(|| left.ts.cmp(&right.ts))
            .then_with(|| left.seq.cmp(&right.seq))
    })
}

fn item_is_selectable_main_stage(item: &JobEventRecord) -> bool {
    if item.lane.as_deref().map(str::trim).unwrap_or("") != "main" {
        return false;
    }
    let raw_event_type = item
        .raw_event_type
        .as_deref()
        .or(item.event_type.as_deref())
        .map(str::trim)
        .unwrap_or("");
    let stage = item.stage.as_deref().map(str::trim).unwrap_or("");
    raw_event_type != "artifact_published" && !stage.is_empty()
}

fn item_is_terminal_done_stage(item: &JobEventRecord) -> bool {
    let display_stage = item.display_stage.as_deref().map(str::trim).unwrap_or("");
    let stage = item.stage.as_deref().map(str::trim).unwrap_or("");
    let raw_event_type = item
        .raw_event_type
        .as_deref()
        .or(item.event_type.as_deref())
        .map(str::trim)
        .unwrap_or("");
    display_stage == "done"
        || matches!(
            stage,
            "finished" | "done" | "succeeded" | "failed" | "canceled"
        )
        || raw_event_type == "job_terminal"
}

fn latest_background_stages(items: &[JobEventRecord]) -> Vec<LiveStageSnapshot> {
    let mut selected: Vec<&JobEventRecord> = Vec::new();
    for item in items.iter().filter(|item| {
        item.lane.as_deref().map(str::trim).unwrap_or("") == "background"
            && item.display_stage.as_deref().map(str::trim).is_some()
            && item.substage.as_deref().map(str::trim).is_some()
    }) {
        let key = background_key(item);
        if let Some(existing_index) = selected
            .iter()
            .position(|existing| background_key(existing) == key)
        {
            let existing = selected[existing_index];
            if event_is_newer(item, existing) {
                selected[existing_index] = item;
            }
        } else {
            selected.push(item);
        }
    }
    selected
        .into_iter()
        .map(snapshot_from_background_event)
        .collect()
}

fn background_key(item: &JobEventRecord) -> String {
    format!(
        "{}\u{1f}{}\u{1f}{}",
        item.display_stage.as_deref().map(str::trim).unwrap_or(""),
        item.stage.as_deref().map(str::trim).unwrap_or(""),
        item.substage.as_deref().map(str::trim).unwrap_or("")
    )
}

fn event_is_newer(left: &JobEventRecord, right: &JobEventRecord) -> bool {
    left.ts
        .cmp(&right.ts)
        .then_with(|| left.seq.cmp(&right.seq))
        .is_gt()
}

fn snapshot_from_background_event(item: &JobEventRecord) -> LiveStageSnapshot {
    LiveStageSnapshot {
        display_stage: item.display_stage.clone(),
        stage: item.stage.clone(),
        substage: item.substage.clone(),
        lane: item.lane.clone(),
        stage_detail: item.stage_detail.clone(),
        progress_current: progress_current(item),
        progress_total: progress_total(item),
        progress_unit: progress_unit(item),
        upstream_wait: selected_upstream_wait(item),
        background_stages: Vec::new(),
    }
}

fn selected_upstream_wait(item: &JobEventRecord) -> Option<UpstreamWaitView> {
    let value = item
        .payload
        .as_ref()
        .and_then(|payload| payload.get("upstream_wait"))?;
    serde_json::from_value(value.clone()).ok()
}

fn latest_render_page_progress(items: &[JobEventRecord]) -> Option<&JobEventRecord> {
    latest_by_time(items.iter().filter(|item| {
        item.lane.as_deref().map(str::trim).unwrap_or("") == "main"
            && progress_unit(item).as_deref().map(str::trim) == Some("page")
            && (item.display_stage.as_deref().map(str::trim) == Some("render")
                || item.stage.as_deref().map(str::trim) == Some("rendering"))
            && (progress_current(item).is_some() || progress_total(item).is_some())
    }))
}

fn latest_progress(items: &[JobEventRecord]) -> Option<&JobEventRecord> {
    latest_by_time(items.iter().filter(|item| {
        item.lane.as_deref().map(str::trim).unwrap_or("") == "main"
            && (progress_current(item).is_some() || progress_total(item).is_some())
    }))
}

fn latest_by_time<'a>(
    items: impl Iterator<Item = &'a JobEventRecord>,
) -> Option<&'a JobEventRecord> {
    items.max_by(|left, right| {
        left.ts
            .cmp(&right.ts)
            .then_with(|| left.seq.cmp(&right.seq))
    })
}

fn display_progress_event<'a>(
    selected: &'a JobEventRecord,
    page_progress: Option<&'a JobEventRecord>,
) -> Option<&'a JobEventRecord> {
    if progress_unit(selected).as_deref().map(str::trim) == Some("page") {
        return Some(selected);
    }
    let selected_stage = selected.stage.as_deref().map(str::trim).unwrap_or("");
    let selected_display_stage = selected
        .display_stage
        .as_deref()
        .map(str::trim)
        .unwrap_or("");
    if selected_display_stage == "render" || selected_stage == "rendering" {
        return page_progress.or(Some(selected));
    }
    Some(selected)
}

fn progress_current(item: &JobEventRecord) -> Option<i64> {
    item.progress
        .as_ref()
        .and_then(|progress| progress.current)
        .or(item.progress_current)
}

fn progress_total(item: &JobEventRecord) -> Option<i64> {
    item.progress
        .as_ref()
        .and_then(|progress| progress.total)
        .or(item.progress_total)
}

fn progress_unit(item: &JobEventRecord) -> Option<String> {
    item.progress
        .as_ref()
        .and_then(|progress| progress.unit.clone())
        .or_else(|| item.progress_unit.clone())
}

#[cfg(test)]
mod tests {
    use crate::models::api::JobEventRecord;
    use crate::models::domain::JobStatusKind;

    use super::select_live_stage_snapshot;

    fn progress_event(seq: i64, ts: &str, payload: serde_json::Value) -> JobEventRecord {
        JobEventRecord {
            job_id: "job-wait".to_string(),
            seq,
            ts: ts.to_string(),
            created_at: ts.to_string(),
            level: "info".to_string(),
            user_stage: Some("translation".to_string()),
            lane: Some("main".to_string()),
            display_stage: Some("translation".to_string()),
            stage: Some("translating".to_string()),
            substage: Some("translation_batches".to_string()),
            stage_detail: Some("翻译中".to_string()),
            provider: Some("deepseek".to_string()),
            provider_stage: None,
            event: "stage_progress".to_string(),
            event_type: Some("progress".to_string()),
            raw_event_type: Some("stage_progress".to_string()),
            raw: None,
            progress: None,
            message: "progress".to_string(),
            progress_current: Some(2),
            progress_total: Some(10),
            progress_unit: Some("batch".to_string()),
            retry_count: None,
            elapsed_ms: None,
            payload: Some(payload),
        }
    }

    #[test]
    fn live_stage_reads_wait_info_and_clears_it_on_null_transition() {
        let wait = serde_json::json!({
            "provider": "deepseek",
            "http_status": 429,
            "reason": "rate_limited",
            "retry_after_s": 3.0,
            "attempt": 1,
            "max_attempts": 3,
            "started_at": "2026-12-08T00:00:00Z",
            "until": "2026-12-08T00:00:03Z"
        });
        let started = progress_event(
            1,
            "2026-12-08T00:00:00Z",
            serde_json::json!({"upstream_wait": wait}),
        );
        let snapshot = select_live_stage_snapshot(&[started.clone()], &JobStatusKind::Running)
            .expect("live snapshot");
        assert_eq!(
            snapshot
                .upstream_wait
                .as_ref()
                .map(|value| value.http_status),
            Some(429)
        );

        let ended = progress_event(
            2,
            "2026-12-08T00:00:03Z",
            serde_json::json!({"upstream_wait": null, "upstream_wait_transition": "ended"}),
        );
        let snapshot = select_live_stage_snapshot(&[started, ended], &JobStatusKind::Running)
            .expect("cleared live snapshot");
        assert!(snapshot.upstream_wait.is_none());
    }
}
