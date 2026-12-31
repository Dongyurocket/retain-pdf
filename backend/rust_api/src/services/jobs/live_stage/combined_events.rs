use std::path::Path;

use serde_json::{json, Value};

use crate::db::Db;
use crate::error::AppError;
use crate::models::api::JobEventRecord;
use crate::models::domain::JobSnapshot;

use super::canonical_events::canonicalize_job_event;
use super::records::load_pipeline_event_records;

pub(crate) fn list_combined_job_events(
    db: &Db,
    data_root: &Path,
    job: &JobSnapshot,
) -> Result<Vec<JobEventRecord>, AppError> {
    list_combined_job_events_inner(db, data_root, job, None)
}

pub(crate) fn list_recent_combined_job_events(
    db: &Db,
    data_root: &Path,
    job: &JobSnapshot,
    tail_limit: u32,
) -> Result<Vec<JobEventRecord>, AppError> {
    list_combined_job_events_inner(db, data_root, job, Some(tail_limit))
}

fn list_combined_job_events_inner(
    db: &Db,
    data_root: &Path,
    job: &JobSnapshot,
    db_tail_limit: Option<u32>,
) -> Result<Vec<JobEventRecord>, AppError> {
    let mut db_items: Vec<(i64, JobEventRecord)> = match db_tail_limit {
        Some(limit) => db.list_recent_job_events_with_rowids(&job.job_id, limit)?,
        None => db.list_all_job_events_with_rowids(&job.job_id)?,
    };
    for (rowid, item) in &mut db_items {
        annotate_event_identity(item, "db", &job.job_id, item.seq, Some(*rowid));
    }

    let base_seq = db_items.iter().map(|(_, item)| item.seq).max().unwrap_or(0);
    let mut file_items = load_pipeline_event_records(job, data_root, base_seq);
    for (idx, item) in file_items.iter_mut().enumerate() {
        annotate_event_identity(
            item,
            "pipeline_jsonl",
            &job.job_id,
            (idx + 1) as i64,
            None,
        );
    }

    append_ocr_child_events(
        db,
        data_root,
        job,
        db_tail_limit,
        &mut db_items,
        &mut file_items,
    )?;

    // DB events (parent + OCR child) keep their exact SQLite append order (`rowid`),
    // so late-arriving child events with an earlier wall-clock timestamp append after
    // previously paged DB events instead of shifting earlier page indices.
    db_items.sort_by_key(|(rowid, _)| *rowid);
    file_items.sort_by(|left, right| {
        left.ts
            .cmp(&right.ts)
            .then_with(|| left.seq.cmp(&right.seq))
            .then_with(|| left.event.cmp(&right.event))
    });

    // Two-way merge preserves `rowid` order among DB events and chronological order
    // for file events relative to DB events.
    let mut items = Vec::with_capacity(db_items.len() + file_items.len());
    let mut db_iter = db_items.into_iter().map(|(_, item)| item).peekable();
    let mut file_iter = file_items.into_iter().peekable();
    while let (Some(db_ev), Some(file_ev)) = (db_iter.peek(), file_iter.peek()) {
        if file_ev.ts < db_ev.ts {
            items.push(file_iter.next().unwrap());
        } else {
            items.push(db_iter.next().unwrap());
        }
    }
    items.extend(db_iter);
    items.extend(file_iter);

    for (index, item) in items.iter_mut().enumerate() {
        let source_kind = item
            .payload
            .as_ref()
            .and_then(|payload| payload.get("raw_source_kind"))
            .and_then(|value| value.as_str())
            .unwrap_or("db")
            .to_string();
        item.seq = (index + 1) as i64;
        canonicalize_job_event(item, &source_kind);
    }
    Ok(items)
}

fn append_ocr_child_events(
    db: &Db,
    data_root: &Path,
    parent_job: &JobSnapshot,
    db_tail_limit: Option<u32>,
    db_items: &mut Vec<(i64, JobEventRecord)>,
    file_items: &mut Vec<JobEventRecord>,
) -> Result<(), AppError> {
    let Some(ocr_job_id) = parent_job
        .artifacts
        .as_ref()
        .and_then(|artifacts| artifacts.ocr_job_id.as_ref())
        .map(String::as_str)
        .filter(|value| !value.trim().is_empty() && *value != parent_job.job_id)
    else {
        return Ok(());
    };
    let Ok(ocr_job) = db.get_job(ocr_job_id) else {
        return Ok(());
    };
    let child_db_items = match db_tail_limit {
        Some(limit) => db.list_recent_job_events_with_rowids(ocr_job_id, limit)?,
        None => db.list_all_job_events_with_rowids(ocr_job_id)?,
    };
    let base_seq = db_items
        .iter()
        .map(|(_, item)| item.seq)
        .max()
        .unwrap_or(0)
        + child_db_items.len() as i64;
    for (rowid, item) in child_db_items {
        let orig_seq = item.seq;
        let mirrored = mirror_child_event(
            parent_job,
            ocr_job_id,
            item,
            format!("ocr_child_db:{ocr_job_id}:{orig_seq}"),
            orig_seq,
        );
        db_items.push((rowid, mirrored));
    }
    let child_file_items = load_pipeline_event_records(&ocr_job, data_root, base_seq);
    for (idx, item) in child_file_items.into_iter().enumerate() {
        let orig_seq = (idx + 1) as i64;
        file_items.push(mirror_child_event(
            parent_job,
            ocr_job_id,
            item,
            format!("ocr_child_file:{ocr_job_id}:{orig_seq}"),
            orig_seq,
        ));
    }
    Ok(())
}

fn annotate_event_identity(
    item: &mut JobEventRecord,
    source_kind: &str,
    source_job_id: &str,
    source_seq: i64,
    rowid: Option<i64>,
) {
    let event_id = format!("{source_kind}:{source_job_id}:{source_seq}");
    let payload = item
        .payload
        .get_or_insert_with(|| Value::Object(Default::default()));
    if let Some(obj) = payload.as_object_mut() {
        obj.entry("event_id".to_string())
            .or_insert_with(|| json!(event_id));
        obj.entry("source_seq".to_string())
            .or_insert_with(|| json!(source_seq));
        if let Some(rowid) = rowid {
            obj.entry("db_rowid".to_string())
                .or_insert_with(|| json!(rowid));
        }
    }
}

fn mirror_child_event(
    parent_job: &JobSnapshot,
    source_job_id: &str,
    mut item: JobEventRecord,
    event_id: String,
    source_seq: i64,
) -> JobEventRecord {
    let original_payload = item
        .payload
        .take()
        .unwrap_or(Value::Object(Default::default()));
    item.job_id = parent_job.job_id.clone();
    item.user_stage = item.user_stage.or_else(|| Some("ocr".to_string()));
    item.payload = Some(json!({
        "raw_source_kind": "ocr_child",
        "event_id": event_id,
        "source_job_id": source_job_id,
        "source_seq": source_seq,
        "source_event": original_payload,
    }));
    item
}
