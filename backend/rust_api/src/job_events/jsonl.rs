use std::fs::OpenOptions;
use std::io::{Read, Seek, SeekFrom, Write};
use std::path::Path;

use anyhow::Result;

use crate::models::api::JobEventRecord;
use crate::models::domain::JobSnapshot;
use crate::storage_paths::resolve_data_path;

const EVENTS_FILE_NAME: &str = "events.jsonl";

pub(super) fn append_event_jsonl(
    data_root: &Path,
    output_root: &Path,
    job: &JobSnapshot,
    event: &JobEventRecord,
) -> Result<()> {
    let logs_dir = job
        .artifacts
        .as_ref()
        .and_then(|artifacts| artifacts.job_root.as_ref())
        .and_then(|job_root| resolve_data_path(data_root, job_root).ok())
        .map(|root| root.join("logs"))
        .unwrap_or_else(|| output_root.join(&job.job_id).join("logs"));
    std::fs::create_dir_all(&logs_dir)?;
    let path = logs_dir.join(EVENTS_FILE_NAME);
    repair_trailing_jsonl(&path)?;
    let mut file = OpenOptions::new().create(true).append(true).open(path)?;
    serde_json::to_writer(&mut file, event)?;
    file.write_all(b"\n")?;
    Ok(())
}

pub(crate) fn repair_trailing_jsonl(path: &Path) -> Result<()> {
    if !path.exists() {
        return Ok(());
    }
    let mut file = OpenOptions::new().read(true).write(true).open(path)?;
    let mut bytes = Vec::new();
    file.read_to_end(&mut bytes)?;
    let mut valid_end = 0usize;
    for (index, line) in bytes.split_inclusive(|byte| *byte == b'\n').enumerate() {
        let payload = line.strip_suffix(b"\n").unwrap_or(line);
        if serde_json::from_slice::<serde_json::Value>(payload).is_err() {
            tracing::warn!(path = %path.display(), line = index + 1, "truncating invalid trailing JSONL data");
            break;
        }
        valid_end += line.len();
    }
    if valid_end != bytes.len() {
        file.set_len(valid_end as u64)?;
        file.seek(SeekFrom::Start(valid_end as u64))?;
    } else if !bytes.is_empty() && !bytes.ends_with(b"\n") {
        file.seek(SeekFrom::End(0))?;
        file.write_all(b"\n")?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::repair_trailing_jsonl;
    use std::fs;

    #[test]
    fn repair_preserves_valid_events_and_removes_torn_tail_before_append() {
        let path =
            std::env::temp_dir().join(format!("retainpdf-jsonl-{}.jsonl", fastrand::u64(..)));
        let valid = b"{\"event\":\"one\"}\n{\"event\":\"two\"}\n";
        fs::write(&path, [valid.as_slice(), b"{\"event\":"].concat()).expect("write fixture");
        repair_trailing_jsonl(&path).expect("repair");
        let mut repaired = fs::read(&path).expect("read repaired");
        assert_eq!(repaired, valid);
        repaired.extend_from_slice(b"{\"event\":\"three\"}\n");
        fs::write(&path, repaired).expect("append fixture");
        let text = fs::read_to_string(&path).expect("read appended");
        assert_eq!(text.lines().count(), 3);
        assert!(text
            .lines()
            .all(|line| serde_json::from_str::<serde_json::Value>(line).is_ok()));
        fs::remove_file(path).ok();
    }

    #[test]
    fn repair_removes_invalid_complete_final_line() {
        let path =
            std::env::temp_dir().join(format!("retainpdf-jsonl-{}.jsonl", fastrand::u64(..)));
        fs::write(&path, b"{\"event\":\"one\"}\nnot-json\n").expect("write fixture");
        repair_trailing_jsonl(&path).expect("repair");
        assert_eq!(
            fs::read(&path).expect("read repaired"),
            b"{\"event\":\"one\"}\n"
        );
        fs::remove_file(path).ok();
    }
}
