use serde_json::Value;

use crate::models::domain::{JobSnapshot, UpstreamWaitView};

pub(super) fn apply_wait_line(job: &mut JobSnapshot, line: &str) {
    let Ok(event) = serde_json::from_str::<Value>(line) else {
        return;
    };
    let event_type = event
        .get("event_type")
        .or_else(|| event.get("event"))
        .and_then(Value::as_str)
        .unwrap_or_default();
    if !matches!(event_type, "stage_progress" | "stage_transition") {
        return;
    }
    let payload = event.get("payload").and_then(Value::as_object);
    let wait = payload
        .and_then(|payload| payload.get("upstream_wait"))
        .and_then(|value| serde_json::from_value::<UpstreamWaitView>(value.clone()).ok());
    job.runtime
        .get_or_insert_with(Default::default)
        .upstream_wait = wait;
}
