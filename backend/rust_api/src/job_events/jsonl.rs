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
    ensure_clean_jsonl_tail(&path)?;
    let mut payload = serde_json::to_vec(event)?;
    payload.push(b'\n');
    let mut file = OpenOptions::new().create(true).append(true).open(path)?;
    file.write_all(&payload)?;
    Ok(())
}

/// Fast O(1) tail guard before appending: if the file is empty or already ends
/// with `\n`, do nothing without reading or re-parsing earlier lines. Only when
/// the file ends without a newline (e.g. a crashed torn write) do we inspect
/// and repair the final line alone.
fn ensure_clean_jsonl_tail(path: &Path) -> Result<()> {
    if !path.exists() {
        return Ok(());
    }
    let mut file = OpenOptions::new().read(true).write(true).open(path)?;
    let len = file.metadata()?.len();
    if len == 0 {
        return Ok(());
    }
    file.seek(SeekFrom::End(-1))?;
    let mut last_byte = [0u8; 1];
    file.read_exact(&mut last_byte)?;
    if last_byte[0] == b'\n' {
        return Ok(());
    }

    // Scan backwards in bounded chunks to locate the start of the trailing
    // unterminated line without loading the whole file.
    const CHUNK_SIZE: usize = 4096;
    let mut cursor = len;
    let mut line_start = 0u64;
    let mut buf = [0u8; CHUNK_SIZE];
    while cursor > 0 {
        let read_len = (cursor as usize).min(CHUNK_SIZE);
        cursor -= read_len as u64;
        file.seek(SeekFrom::Start(cursor))?;
        file.read_exact(&mut buf[..read_len])?;
        if let Some(pos) = buf[..read_len].iter().rposition(|byte| *byte == b'\n') {
            line_start = cursor + pos as u64 + 1;
            break;
        }
    }

    file.seek(SeekFrom::Start(line_start))?;
    let mut tail = Vec::with_capacity((len - line_start) as usize);
    file.read_to_end(&mut tail)?;
    if serde_json::from_slice::<serde_json::Value>(&tail).is_ok() {
        file.seek(SeekFrom::End(0))?;
        file.write_all(b"\n")?;
    } else {
        tracing::warn!(
            path = %path.display(),
            truncated_bytes = len - line_start,
            "truncating unterminated invalid trailing JSONL fragment before append"
        );
        file.set_len(line_start)?;
    }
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

    #[test]
    fn ensure_clean_jsonl_tail_fast_paths_newline_terminated_and_repairs_torn_tail() {
        use super::ensure_clean_jsonl_tail;

        // Fast path: already ends with '\n' -> untouched without rescanning earlier lines.
        let clean =
            std::env::temp_dir().join(format!("retainpdf-tail-clean-{}.jsonl", fastrand::u64(..)));
        let raw_clean = b"{\"event\":\"one\"}\n{\"event\":\"two\"}\n";
        fs::write(&clean, raw_clean).expect("write clean");
        ensure_clean_jsonl_tail(&clean).expect("clean check");
        assert_eq!(fs::read(&clean).expect("read clean"), raw_clean);
        fs::remove_file(&clean).ok();

        // Torn unterminated tail -> only the broken trailing fragment is removed.
        let torn =
            std::env::temp_dir().join(format!("retainpdf-tail-torn-{}.jsonl", fastrand::u64(..)));
        fs::write(&torn, b"{\"event\":\"one\"}\n{\"event\":").expect("write torn");
        ensure_clean_jsonl_tail(&torn).expect("repair torn tail");
        assert_eq!(fs::read(&torn).expect("read repaired"), b"{\"event\":\"one\"}\n");
        fs::remove_file(&torn).ok();

        // Valid unterminated final line -> terminated with '\n' without losing it.
        let valid_no_nl = std::env::temp_dir().join(format!(
            "retainpdf-tail-nonl-{}.jsonl",
            fastrand::u64(..)
        ));
        fs::write(&valid_no_nl, b"{\"event\":\"one\"}\n{\"event\":\"two\"}").expect("write");
        ensure_clean_jsonl_tail(&valid_no_nl).expect("terminate valid tail");
        assert_eq!(
            fs::read(&valid_no_nl).expect("read terminated"),
            b"{\"event\":\"one\"}\n{\"event\":\"two\"}\n"
        );
        fs::remove_file(&valid_no_nl).ok();
    }
}
