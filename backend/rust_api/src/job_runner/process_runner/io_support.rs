use std::collections::{HashSet, VecDeque};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};

use anyhow::Result;
use tokio::io::{AsyncBufReadExt, BufReader};
use tokio::sync::RwLock;

use crate::job_events::persist_runtime_job_with_resources;
use crate::models::domain::{now_iso, JobRuntimeState};

use crate::job_runner::JobPersistDeps;

use super::super::cancel_registry::is_cancel_requested_any;
use super::super::runtime_state::apply_job_stdout_line;
use super::result_support::MAX_PERSISTED_PROCESS_OUTPUT_BYTES;

const STDOUT_PERSIST_INTERVAL: Duration = Duration::from_millis(500);

/// Bounded UTF-8 output accumulator that retains both the head and the tail of
/// a worker stream so memory stays capped during verbose runs while preserving
/// startup banners and trailing structured failure diagnostics.
pub(super) struct BoundedOutputBuffer {
    head_limit: usize,
    tail_limit: usize,
    head: Vec<u8>,
    tail: VecDeque<u8>,
    truncated: bool,
    omitted_bytes: usize,
}

impl BoundedOutputBuffer {
    pub(super) fn new(max_bytes: usize) -> Self {
        let marker_reserve = 64usize.min(max_bytes);
        let usable = max_bytes.saturating_sub(marker_reserve);
        let head_limit = usable / 2;
        let tail_limit = usable - head_limit;
        Self {
            head_limit,
            tail_limit,
            head: Vec::with_capacity(head_limit.min(8 * 1024)),
            tail: VecDeque::new(),
            truncated: false,
            omitted_bytes: 0,
        }
    }

    pub(super) fn push_line(&mut self, line: &str) {
        self.push_bytes(line.as_bytes());
        self.push_bytes(b"\n");
    }

    fn push_bytes(&mut self, mut bytes: &[u8]) {
        if !self.truncated {
            let remaining = self.head_limit.saturating_sub(self.head.len());
            if bytes.len() <= remaining {
                self.head.extend_from_slice(bytes);
                return;
            }
            self.head.extend_from_slice(&bytes[..remaining]);
            bytes = &bytes[remaining..];
            self.truncated = true;
        }
        if self.tail_limit == 0 {
            self.omitted_bytes += bytes.len();
            return;
        }
        if bytes.len() >= self.tail_limit {
            self.omitted_bytes += self.tail.len() + (bytes.len() - self.tail_limit);
            self.tail.clear();
            self.tail
                .extend(&bytes[bytes.len() - self.tail_limit..]);
            return;
        }
        let overflow = (self.tail.len() + bytes.len()).saturating_sub(self.tail_limit);
        if overflow > 0 {
            self.tail.drain(..overflow);
            self.omitted_bytes += overflow;
        }
        self.tail.extend(bytes);
    }

    pub(super) fn finish(self) -> String {
        if !self.truncated {
            return String::from_utf8_lossy(&self.head).into_owned();
        }
        let head_str = valid_utf8_prefix(&self.head);
        let tail_bytes: Vec<u8> = self.tail.into_iter().collect();
        let tail_str = valid_utf8_suffix(&tail_bytes);
        let dropped_utf8_boundary =
            (self.head.len() - head_str.len()) + (tail_bytes.len() - tail_str.len());
        let total_omitted = self.omitted_bytes + dropped_utf8_boundary;
        if total_omitted == 0 {
            let mut combined = String::with_capacity(head_str.len() + tail_str.len());
            combined.push_str(head_str);
            combined.push_str(tail_str);
            return combined;
        }
        format!(
            "{head_str}\n... [truncated {total_omitted} bytes] ...\n{tail_str}"
        )
    }
}

fn valid_utf8_prefix(bytes: &[u8]) -> &str {
    match std::str::from_utf8(bytes) {
        Ok(text) => text,
        Err(err) => std::str::from_utf8(&bytes[..err.valid_up_to()]).unwrap_or(""),
    }
}

fn valid_utf8_suffix(bytes: &[u8]) -> &str {
    let mut start = 0usize;
    while start < bytes.len() {
        if let Ok(text) = std::str::from_utf8(&bytes[start..]) {
            return text;
        }
        start += 1;
    }
    ""
}

async fn read_lossy_line<R>(
    reader: &mut BufReader<R>,
    buf: &mut Vec<u8>,
) -> std::io::Result<Option<String>>
where
    R: tokio::io::AsyncRead + Unpin,
{
    buf.clear();
    let read = reader.read_until(b'\n', buf).await?;
    if read == 0 {
        return Ok(None);
    }
    if buf.ends_with(b"\n") {
        buf.pop();
        if buf.ends_with(b"\r") {
            buf.pop();
        }
    }
    Ok(Some(String::from_utf8_lossy(buf).into_owned()))
}

pub(super) async fn read_stream<R>(reader: R) -> Result<String>
where
    R: tokio::io::AsyncRead + Unpin,
{
    let mut reader = BufReader::new(reader);
    let mut buf = Vec::new();
    let mut out = BoundedOutputBuffer::new(MAX_PERSISTED_PROCESS_OUTPUT_BYTES);
    while let Some(line) = read_lossy_line(&mut reader, &mut buf).await? {
        out.push_line(&line);
    }
    Ok(out.finish())
}

pub(super) async fn read_stdout(
    persist: JobPersistDeps,
    canceled_jobs: Arc<RwLock<HashSet<String>>>,
    mut job: JobRuntimeState,
    stdout: tokio::process::ChildStdout,
    extra_cancel_job_ids: Vec<String>,
    in_normalizing_stage: Arc<AtomicBool>,
) -> Result<(String, JobRuntimeState)> {
    let mut out = BoundedOutputBuffer::new(MAX_PERSISTED_PROCESS_OUTPUT_BYTES);
    let mut reader = BufReader::new(stdout);
    let mut buf = Vec::new();
    let mut last_persisted_at: Option<Instant> = None;
    let mut last_progress_at = Instant::now();
    let mut last_stall_warning_at: Option<Instant> = None;
    let mut dirty = false;
    let mut canceled = false;

    in_normalizing_stage.store(should_continue_after_cancel(&job), Ordering::Release);

    loop {
        let line = match tokio::time::timeout(
            Duration::from_secs(60),
            read_lossy_line(&mut reader, &mut buf),
        )
        .await
        {
            Ok(line) => line?,
            Err(_) => {
                if last_progress_at.elapsed() >= Duration::from_secs(600)
                    && last_stall_warning_at
                        .is_none_or(|instant| instant.elapsed() >= Duration::from_secs(600))
                {
                    job.append_log(&format!(
                        "{{\"event\":\"worker_stall_warning\",\"idle_seconds\":{},\"action\":\"continue\"}}",
                        last_progress_at.elapsed().as_secs()
                    ));
                    last_stall_warning_at = Some(Instant::now());
                    job.updated_at = now_iso();
                    persist_runtime_job_with_resources(
                        persist.db.as_ref(),
                        &persist.data_root,
                        &persist.output_root,
                        &job,
                    )?;
                }
                continue;
            }
        };
        let Some(line) = line else { break };
        if is_cancel_requested_any(&canceled_jobs, &job.job_id, &extra_cancel_job_ids).await
            && !should_continue_after_cancel(&job)
        {
            canceled = true;
            break;
        }
        out.push_line(&line);
        let prev_status = job.status.clone();
        let prev_stage = job.stage.clone();
        let prev_stage_detail = job.stage_detail.clone();
        let prev_progress = (job.progress_current, job.progress_total);
        apply_job_stdout_line(&mut job, &line);
        if (job.progress_current, job.progress_total) != prev_progress {
            last_progress_at = Instant::now();
            last_stall_warning_at = None;
        }
        in_normalizing_stage.store(should_continue_after_cancel(&job), Ordering::Release);
        if is_cancel_requested_any(&canceled_jobs, &job.job_id, &extra_cancel_job_ids).await
            && !should_continue_after_cancel(&job)
        {
            canceled = true;
            break;
        }

        let state_changed = job.status != prev_status
            || job.stage != prev_stage
            || job.stage_detail != prev_stage_detail
            || (job.progress_current, job.progress_total) != prev_progress;
        let throttle_elapsed =
            last_persisted_at.is_none_or(|instant| instant.elapsed() >= STDOUT_PERSIST_INTERVAL);

        if state_changed || throttle_elapsed {
            job.updated_at = now_iso();
            persist_runtime_job_with_resources(
                persist.db.as_ref(),
                &persist.data_root,
                &persist.output_root,
                &job,
            )?;
            last_persisted_at = Some(Instant::now());
            dirty = false;
        } else {
            dirty = true;
        }
    }

    if dirty && !canceled {
        job.updated_at = now_iso();
        persist_runtime_job_with_resources(
            persist.db.as_ref(),
            &persist.data_root,
            &persist.output_root,
            &job,
        )?;
    }

    Ok((out.finish(), job))
}

pub(super) fn should_continue_after_cancel(job: &JobRuntimeState) -> bool {
    matches!(job.stage.as_deref(), Some("normalizing"))
}

#[cfg(test)]
mod tests {
    use super::{read_stream, BoundedOutputBuffer, MAX_PERSISTED_PROCESS_OUTPUT_BYTES};

    #[test]
    fn bounded_output_buffer_caps_output_and_preserves_head_and_tail() {
        let mut buf = BoundedOutputBuffer::new(MAX_PERSISTED_PROCESS_OUTPUT_BYTES);
        buf.push_line("START_BANNER_开始");
        for idx in 0..8_000 {
            buf.push_line(&format!("日志行-{idx:05}-abcdefghijklmnopqrstuvwxyz"));
        }
        buf.push_line("FINAL_STRUCTURED_FAILURE_结束");

        let rendered = buf.finish();
        assert!(rendered.len() <= MAX_PERSISTED_PROCESS_OUTPUT_BYTES);
        assert!(rendered.starts_with("START_BANNER_开始\n"));
        assert!(rendered.ends_with("FINAL_STRUCTURED_FAILURE_结束\n"));
        assert!(rendered.contains("[truncated "));
    }

    #[tokio::test]
    async fn read_stream_handles_non_utf8_bytes_lossily_without_error() {
        // Simulated GBK/non-UTF-8 bytes interleaved with valid ASCII lines and CRLF.
        let raw: &[u8] = b"line1-ok\r\ngbk-\xb4\xed\xce\xf3-line2\nlast-line-\xff\xfe";
        let output = read_stream(raw).await.expect("non-UTF-8 stream must not fail");
        assert!(output.contains("line1-ok\n"));
        assert!(output.contains("gbk-"));
        assert!(output.contains("-line2\n"));
        assert!(output.contains("last-line-"));
        assert!(output.contains('\u{FFFD}'));
    }
}
