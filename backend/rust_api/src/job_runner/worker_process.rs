#[cfg(windows)]
use std::collections::HashMap;
#[cfg(unix)]
use std::io;
use std::ops::{Deref, DerefMut};
#[cfg(windows)]
use std::os::windows::process::CommandExt;
#[cfg(windows)]
use std::process::Command as StdCommand;
use std::process::Stdio;
#[cfg(windows)]
use std::sync::{Mutex, OnceLock};
use std::time::Instant;

#[cfg(windows)]
use anyhow::anyhow;
use anyhow::{Context, Result};
use tokio::process::{Child, Command};
use tokio::time::{sleep, Duration};

use crate::config::WorkerProcessRuntimeConfig;
use crate::models::domain::JobRuntimeState;
use crate::ocr_provider::{
    configured_provider_credential_env, is_configured_command_provider, provider_token,
    provider_token_env_name, require_supported_provider,
};

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;
#[cfg(windows)]
const TASKKILL_TIMEOUT: Duration = Duration::from_secs(10);

/// Handle to a spawned worker process that keeps any OS process-tree guard
/// (e.g. Windows Job Object with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`) alive
/// for the lifetime of the child.
pub(super) struct WorkerChild {
    child: Child,
    pid_created_at: Option<u64>,
    #[cfg(windows)]
    _job_object: Option<windows_process::WindowsJobObject>,
}

impl WorkerChild {
    pub(super) fn pid_created_at(&self) -> Option<u64> {
        self.pid_created_at
    }
}

impl Deref for WorkerChild {
    type Target = Child;

    fn deref(&self) -> &Self::Target {
        &self.child
    }
}

impl DerefMut for WorkerChild {
    fn deref_mut(&mut self) -> &mut Self::Target {
        &mut self.child
    }
}

pub(super) fn spawn_worker_process(
    config: &WorkerProcessRuntimeConfig<'_>,
    job: &JobRuntimeState,
) -> Result<WorkerChild> {
    let mut command = Command::new(&job.command[0]);
    command
        .args(&job.command[1..])
        .env("RUST_API_DATA_ROOT", config.data_root)
        .env("RUST_API_OUTPUT_ROOT", config.output_root)
        .env("OUTPUT_ROOT", config.output_root)
        .env("PYTHONUNBUFFERED", "1")
        .current_dir(config.project_root)
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    apply_job_credentials(&mut command, job);
    configure_child_process(&mut command);

    let program = job.command.first().cloned().unwrap_or_default();
    let mut child = command
        .spawn()
        .with_context(|| format!("failed to spawn python worker: {program}"))?;

    #[cfg(windows)]
    let (pid_created_at, job_object) = match child.raw_handle() {
        Some(handle) => {
            let mut recorded_creation_time = None;
            if let Some(pid) = child.id() {
                if let Some(creation_time) = windows_process::handle_creation_time(handle)
                    .or_else(|| windows_process::process_status(pid).and_then(|(_, t)| t))
                {
                    windows_process::register_worker_creation_time(pid, creation_time);
                    recorded_creation_time = Some(creation_time);
                }
            }
            let job_obj = match windows_process::WindowsJobObject::attach_process_handle(handle) {
                Ok(job_obj) => Some(job_obj),
                Err(err) => {
                    // If the child already exited before assignment, no orphan
                    // process exists. Otherwise refuse to leave an unguarded
                    // process tree running: kill and reap immediately.
                    if matches!(child.try_wait(), Ok(Some(_))) {
                        tracing::debug!(
                            "worker pid={:?} exited before Windows Job Object attachment: {err:#}",
                            child.id()
                        );
                        None
                    } else {
                        let _ = child.start_kill();
                        let _ = child.try_wait();
                        return Err(err.context(format!(
                            "failed to attach worker pid={:?} to Windows Job Object",
                            child.id()
                        )));
                    }
                }
            };
            (recorded_creation_time, job_obj)
        }
        None => (None, None),
    };
    #[cfg(not(windows))]
    let pid_created_at: Option<u64> = None;

    Ok(WorkerChild {
        child,
        pid_created_at,
        #[cfg(windows)]
        _job_object: job_object,
    })
}

fn apply_job_credentials(command: &mut Command, job: &JobRuntimeState) {
    if !job.request_payload.translation.api_key.trim().is_empty() {
        command.env(
            "RETAIN_TRANSLATION_API_KEY",
            job.request_payload.translation.api_key.trim(),
        );
    }
    if let Ok(provider_kind) = require_supported_provider(&job.request_payload.ocr.provider) {
        if is_configured_command_provider(&job.request_payload.ocr.provider) {
            apply_configured_provider_credential(command, job);
            return;
        }
        let token = provider_token(&provider_kind, &job.request_payload.ocr);
        if !token.is_empty() {
            if let Some(env_name) = provider_token_env_name(&provider_kind) {
                command.env(env_name, token);
            }
        }
    }
}

fn apply_configured_provider_credential(command: &mut Command, job: &JobRuntimeState) {
    let Some(env_name) = configured_provider_credential_env(&job.request_payload.ocr.provider)
    else {
        return;
    };
    let token = configured_provider_token(job);
    if token.is_empty() {
        return;
    }
    command.env(&env_name, &token);
    command.env("RETAIN_OCR_CREDENTIAL", token);
}

fn configured_provider_token(job: &JobRuntimeState) -> String {
    for key in ["credential", "token", "api_key"] {
        let Some(value) = job.request_payload.ocr.options.get(key) else {
            continue;
        };
        if let Some(text) = value
            .as_str()
            .map(str::trim)
            .filter(|item| !item.is_empty())
        {
            return text.to_string();
        }
    }
    std::env::var(
        configured_provider_credential_env(&job.request_payload.ocr.provider).unwrap_or_default(),
    )
    .unwrap_or_default()
    .trim()
    .to_string()
}

#[cfg(unix)]
fn configure_child_process(command: &mut Command) {
    unsafe {
        command.pre_exec(|| {
            if libc::setpgid(0, 0) != 0 {
                return Err(io::Error::last_os_error());
            }
            Ok(())
        });
    }
}

#[cfg(windows)]
fn configure_child_process(command: &mut Command) {
    command.creation_flags(CREATE_NO_WINDOW);
}

/// Checks whether a process with the given pid is still alive.
///
/// Uses `kill(pid, 0)` (POSIX signal 0), which sends no signal but still
/// performs existence/permission checks: it returns success (or `EPERM`,
/// meaning the process exists but is owned by someone else) when the pid is
/// alive, and `ESRCH` when it is not. This works identically on Linux and
/// macOS, unlike checking for a `/proc/{pid}` entry (macOS has no `/proc`,
/// so that check always reported processes as dead).
#[cfg(unix)]
fn is_linux_zombie_process(pid: u32) -> bool {
    let Ok(stat) = std::fs::read_to_string(format!("/proc/{pid}/stat")) else {
        return false;
    };
    let Some(close_paren) = stat.rfind(')') else {
        return false;
    };
    matches!(
        stat[close_paren + 1..].trim_start().as_bytes().first(),
        Some(b'Z' | b'X' | b'x')
    )
}

#[cfg(unix)]
pub(crate) fn worker_process_exists(pid: u32) -> bool {
    let raw_pid = pid as libc::pid_t;
    if unsafe { libc::kill(raw_pid, 0) } == 0 {
        return !is_linux_zombie_process(pid);
    }
    // EPERM means the process exists (owned by someone else); ESRCH means
    // no such process. Any other errno is treated conservatively as "does
    // not exist" so we don't get stuck if something else goes wrong.
    io::Error::last_os_error().raw_os_error() == Some(libc::EPERM)
}

#[cfg(windows)]
pub(crate) fn restore_worker_creation_time(pid: u32, creation_time: u64) {
    windows_process::register_worker_creation_time(pid, creation_time);
}

#[cfg(not(windows))]
pub(crate) fn restore_worker_creation_time(_pid: u32, _creation_time: u64) {}

#[cfg(all(test, windows))]
pub(crate) fn query_process_creation_time(pid: u32) -> Option<u64> {
    windows_process::process_status(pid).and_then(|(alive, ts)| alive.then_some(ts).flatten())
}

#[cfg(all(test, windows))]
pub(crate) fn unregister_worker_creation_time_for_test(pid: u32) {
    windows_process::unregister_worker_creation_time(pid);
}

#[cfg(windows)]
pub(crate) fn worker_process_exists(pid: u32) -> bool {
    matches!(
        windows_process::verify_worker_identity(pid),
        windows_process::WorkerProcessIdentity::AliveVerified
            | windows_process::WorkerProcessIdentity::AliveUnregistered
    )
}

#[cfg(not(any(unix, windows)))]
pub(crate) fn worker_process_exists(_pid: u32) -> bool {
    false
}

#[cfg(windows)]
mod windows_process {
    use std::ffi::c_void;
    use std::mem::size_of;
    use std::ptr::null_mut;

    use anyhow::{anyhow, Result};

    type Handle = *mut c_void;
    #[repr(C)]
    #[derive(Default)]
    struct FileTime {
        low: u32,
        high: u32,
    }

    #[repr(C)]
    #[derive(Default)]
    struct JobObjectBasicLimitInformation {
        per_process_user_time_limit: i64,
        per_job_user_time_limit: i64,
        limit_flags: u32,
        minimum_working_set_size: usize,
        maximum_working_set_size: usize,
        active_process_limit: u32,
        affinity: usize,
        priority_class: u32,
        scheduling_class: u32,
    }

    #[repr(C)]
    #[derive(Default)]
    struct IoCounters {
        read_operation_count: u64,
        write_operation_count: u64,
        other_operation_count: u64,
        read_transfer_count: u64,
        write_transfer_count: u64,
        other_transfer_count: u64,
    }

    #[repr(C)]
    #[derive(Default)]
    struct JobObjectExtendedLimitInformation {
        basic_limit_information: JobObjectBasicLimitInformation,
        io_info: IoCounters,
        process_memory_limit: usize,
        job_memory_limit: usize,
        peak_process_memory_used: usize,
        peak_job_memory_used: usize,
    }

    #[link(name = "kernel32")]
    extern "system" {
        fn OpenProcess(access: u32, inherit: i32, pid: u32) -> Handle;
        fn GetExitCodeProcess(process: Handle, exit_code: *mut u32) -> i32;
        fn GetProcessTimes(
            process: Handle,
            creation: *mut FileTime,
            exit: *mut FileTime,
            kernel: *mut FileTime,
            user: *mut FileTime,
        ) -> i32;
        fn CreateJobObjectW(attributes: *mut c_void, name: *const u16) -> Handle;
        fn SetInformationJobObject(
            job: Handle,
            info_class: u32,
            info: *const c_void,
            info_length: u32,
        ) -> i32;
        fn AssignProcessToJobObject(job: Handle, process: Handle) -> i32;
        fn CloseHandle(object: Handle) -> i32;
        fn GetLastError() -> u32;
    }

    const PROCESS_QUERY_LIMITED_INFORMATION: u32 = 0x1000;
    const STILL_ACTIVE: u32 = 259;
    const ERROR_ACCESS_DENIED: u32 = 5;
    const JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS: u32 = 9;
    const JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE: u32 = 0x0000_2000;

    pub(super) struct WindowsJobObject {
        handle: Handle,
    }

    // SAFETY: Win32 kernel Job Object handles are process-wide and safe to move
    // across threads and close from any thread.
    unsafe impl Send for WindowsJobObject {}
    unsafe impl Sync for WindowsJobObject {}

    impl Drop for WindowsJobObject {
        fn drop(&mut self) {
            if !self.handle.is_null() {
                // SAFETY: handle was returned by CreateJobObjectW and is closed once.
                unsafe {
                    CloseHandle(self.handle);
                }
            }
        }
    }

    impl WindowsJobObject {
        pub(super) fn attach_process_handle(process_handle: Handle) -> Result<Self> {
            // SAFETY: null security attributes and unnamed job object are valid.
            let job = unsafe { CreateJobObjectW(null_mut(), std::ptr::null()) };
            if job.is_null() {
                let err = unsafe { GetLastError() };
                return Err(anyhow!("CreateJobObjectW failed (win32 error {err})"));
            }
            let guard = Self { handle: job };
            let mut info = JobObjectExtendedLimitInformation::default();
            info.basic_limit_information.limit_flags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
            // SAFETY: `info` matches JOBOBJECT_EXTENDED_LIMIT_INFORMATION and its exact byte size.
            let set_ok = unsafe {
                SetInformationJobObject(
                    guard.handle,
                    JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS,
                    (&info as *const JobObjectExtendedLimitInformation).cast::<c_void>(),
                    size_of::<JobObjectExtendedLimitInformation>() as u32,
                )
            };
            if set_ok == 0 {
                let err = unsafe { GetLastError() };
                return Err(anyhow!("SetInformationJobObject failed (win32 error {err})"));
            }
            // SAFETY: `guard.handle` is a valid job handle and `process_handle` is a live process handle.
            let assign_ok = unsafe { AssignProcessToJobObject(guard.handle, process_handle) };
            if assign_ok == 0 {
                let err = unsafe { GetLastError() };
                return Err(anyhow!(
                    "AssignProcessToJobObject failed (win32 error {err})"
                ));
            }
            Ok(guard)
        }
    }

    const WORKER_START_TIME_CACHE_LIMIT: usize = 1024;

    fn registered_worker_start_times() -> &'static super::Mutex<super::HashMap<u32, u64>> {
        static REGISTRY: super::OnceLock<super::Mutex<super::HashMap<u32, u64>>> =
            super::OnceLock::new();
        REGISTRY.get_or_init(|| super::Mutex::new(super::HashMap::new()))
    }

    pub(super) fn register_worker_creation_time(pid: u32, creation_time: u64) {
        if pid == 0 || creation_time == 0 {
            return;
        }
        let mut map = registered_worker_start_times()
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        if map.len() >= WORKER_START_TIME_CACHE_LIMIT && !map.contains_key(&pid) {
            if let Some(evict_pid) = map.keys().next().copied() {
                map.remove(&evict_pid);
            }
        }
        map.insert(pid, creation_time);
    }

    #[cfg(test)]
    pub(super) fn unregister_worker_creation_time(pid: u32) {
        let mut map = registered_worker_start_times()
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        map.remove(&pid);
    }

    fn expected_worker_creation_time(pid: u32) -> Option<u64> {
        let map = registered_worker_start_times()
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        map.get(&pid).copied()
    }

    #[derive(Debug, Clone, Copy, PartialEq, Eq)]
    pub(super) enum WorkerProcessIdentity {
        NotRunning,
        AliveVerified,
        AliveUnregistered,
        PidReused,
    }

    pub(super) fn verify_worker_identity(pid: u32) -> WorkerProcessIdentity {
        let Some((alive, actual_start)) = process_status(pid) else {
            return WorkerProcessIdentity::NotRunning;
        };
        if !alive {
            return WorkerProcessIdentity::NotRunning;
        }
        match expected_worker_creation_time(pid) {
            Some(expected) => {
                if actual_start == Some(expected) {
                    WorkerProcessIdentity::AliveVerified
                } else {
                    WorkerProcessIdentity::PidReused
                }
            }
            None => WorkerProcessIdentity::AliveUnregistered,
        }
    }

    pub(super) fn handle_creation_time(handle: Handle) -> Option<u64> {
        if handle.is_null() {
            return None;
        }
        let mut creation = FileTime::default();
        let mut exit = FileTime::default();
        let mut kernel = FileTime::default();
        let mut user = FileTime::default();
        let ok = unsafe {
            GetProcessTimes(handle, &mut creation, &mut exit, &mut kernel, &mut user)
        } != 0;
        let ticks = (u64::from(creation.high) << 32) | u64::from(creation.low);
        (ok && ticks != 0).then_some(ticks)
    }

    pub(super) fn process_status(pid: u32) -> Option<(bool, Option<u64>)> {
        if pid == 0 {
            return Some((false, None));
        }
        // SAFETY: OpenProcess receives a PID and a documented access mask.
        let handle = unsafe { OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid) };
        if handle.is_null() {
            // SAFETY: GetLastError reads the error from the immediately preceding failed call.
            return (unsafe { GetLastError() } == ERROR_ACCESS_DENIED).then_some((true, None));
        }
        let mut code = 0;
        let mut creation = FileTime::default();
        let mut exit = FileTime::default();
        let mut kernel = FileTime::default();
        let mut user = FileTime::default();
        // SAFETY: the opened handle is valid and all output pointers refer to initialized storage.
        let code_ok = unsafe { GetExitCodeProcess(handle, &mut code) } != 0;
        // SAFETY: same valid handle and writable FILETIME outputs.
        let times_ok =
            unsafe { GetProcessTimes(handle, &mut creation, &mut exit, &mut kernel, &mut user) }
                != 0;
        // SAFETY: handle was returned by OpenProcess and is closed exactly once.
        unsafe {
            CloseHandle(handle);
        }
        let start = times_ok.then_some((u64::from(creation.high) << 32) | u64::from(creation.low));
        Some((
            !code_ok || code == STILL_ACTIVE,
            start.filter(|ticks| *ticks != 0),
        ))
    }
}

#[cfg(all(test, windows))]
mod windows_tests {
    use super::{evaluate_taskkill_result, worker_process_exists};

    #[test]
    fn current_process_is_alive_and_has_start_time() {
        let (alive, started) = super::windows_process::process_status(std::process::id()).unwrap();
        assert!(alive);
        assert!(started.is_some());
    }

    #[test]
    fn exited_child_process_is_dead() {
        let mut child = std::process::Command::new("cmd")
            .args(["/C", "exit 0"])
            .spawn()
            .unwrap();
        let pid = child.id();
        child.wait().unwrap();
        assert!(!worker_process_exists(pid));
    }

    #[test]
    fn windows_job_object_terminates_assigned_child_on_drop() {
        use std::os::windows::io::AsRawHandle;
        use std::os::windows::process::CommandExt;

        let mut child = std::process::Command::new("cmd")
            .args(["/C", "ping -n 30 127.0.0.1 >nul"])
            .creation_flags(super::CREATE_NO_WINDOW)
            .spawn()
            .expect("spawn child");
        let pid = child.id();
        let job_obj =
            super::windows_process::WindowsJobObject::attach_process_handle(child.as_raw_handle())
                .expect("attach child to Windows Job Object");
        assert!(worker_process_exists(pid));

        // Dropping the Job Object handle must kill the assigned child tree.
        drop(job_obj);
        let status = child.wait().expect("reap child");
        assert!(!status.success() || !worker_process_exists(pid));
        assert!(!worker_process_exists(pid));
    }

    #[test]
    fn taskkill_exit_128_succeeds_only_when_process_is_verified_dead() {
        assert!(evaluate_taskkill_result(4242, Some(0), "", false).is_ok());
        assert!(evaluate_taskkill_result(4242, Some(128), "not found", false).is_ok());
        let err = evaluate_taskkill_result(4242, Some(128), "Access is denied", true)
            .expect_err("exit 128 with still-alive pid must NOT be swallowed");
        assert!(err.to_string().contains("128"));
        assert!(err.to_string().contains("Access is denied"));

        let perm_err = evaluate_taskkill_result(4242, Some(1), "Access is denied", true)
            .expect_err("permission failure with live pid must error");
        assert!(perm_err.to_string().contains("Access is denied"));
    }

    #[tokio::test]
    async fn mismatched_creation_time_refuses_to_kill_reused_pid() {
        use std::os::windows::process::CommandExt;

        let mut child = std::process::Command::new("cmd")
            .args(["/C", "ping -n 30 127.0.0.1 >nul"])
            .creation_flags(super::CREATE_NO_WINDOW)
            .spawn()
            .expect("spawn unrelated process");
        let pid = child.id();
        let (alive, actual_start) = super::windows_process::process_status(pid).unwrap();
        assert!(alive);
        let actual_start = actual_start.expect("actual creation time");

        // Register a mismatched creation time to simulate PID reuse.
        super::windows_process::register_worker_creation_time(pid, actual_start.wrapping_add(1));
        assert_eq!(
            super::windows_process::verify_worker_identity(pid),
            super::windows_process::WorkerProcessIdentity::PidReused
        );
        assert!(
            !worker_process_exists(pid),
            "reused PID must not be treated as our original worker"
        );
        super::terminate_job_process_tree(pid, 1, 50)
            .await
            .expect("pid reuse should skip termination cleanly");

        // The unrelated process must STILL be alive!
        assert!(child.try_wait().expect("try_wait").is_none());

        // Now register the real creation time and verify termination succeeds.
        super::windows_process::register_worker_creation_time(pid, actual_start);
        assert!(worker_process_exists(pid));
        super::terminate_job_process_tree(pid, 2, 50)
            .await
            .expect("verified process must be terminated");
        let _ = child.wait();
        assert!(!worker_process_exists(pid));
        super::windows_process::unregister_worker_creation_time(pid);
    }

    #[tokio::test]
    async fn unregistered_process_is_rejected_by_both_async_and_blocking_termination() {
        use std::os::windows::process::CommandExt;

        let mut child = std::process::Command::new("cmd")
            .args(["/C", "ping -n 30 127.0.0.1 >nul"])
            .creation_flags(super::CREATE_NO_WINDOW)
            .spawn()
            .expect("spawn unregistered process");
        let pid = child.id();
        super::windows_process::unregister_worker_creation_time(pid);

        assert_eq!(
            super::windows_process::verify_worker_identity(pid),
            super::windows_process::WorkerProcessIdentity::AliveUnregistered
        );
        let async_err = super::terminate_job_process_tree(pid, 1, 50)
            .await
            .expect_err("async termination must refuse AliveUnregistered");
        assert!(async_err.to_string().contains("ownership cannot be verified"));
        let blocking_err = super::terminate_job_process_tree_blocking(pid, 1, 50)
            .expect_err("blocking termination must refuse AliveUnregistered");
        assert!(blocking_err
            .to_string()
            .contains("ownership cannot be verified"));

        // Process must STILL be alive!
        assert!(child.try_wait().expect("try_wait").is_none());
        let _ = child.kill();
        let _ = child.wait();
    }
}

pub async fn terminate_job_process_tree(
    pid: u32,
    grace_secs: u64,
    poll_interval_ms: u64,
) -> Result<()> {
    #[cfg(windows)]
    {
        if !worker_process_exists(pid) {
            return Ok(());
        }
        terminate_job_process_tree_windows_async(pid).await?;
        let deadline = Instant::now() + Duration::from_secs(grace_secs.max(1));
        let poll_interval = Duration::from_millis(poll_interval_ms.clamp(20, 500));
        while Instant::now() < deadline {
            if !worker_process_exists(pid) {
                return Ok(());
            }
            sleep(poll_interval).await;
        }
        Ok(())
    }

    #[cfg(unix)]
    {
        let send_signal = |sig: libc::c_int| {
            let group_pid = -(pid as i32);
            if unsafe { libc::kill(group_pid, sig) } != 0 {
                let _ = unsafe { libc::kill(pid as libc::pid_t, sig) };
            }
        };
        let deadline = Instant::now() + Duration::from_secs(grace_secs);
        let poll_interval = Duration::from_millis(poll_interval_ms);
        send_signal(libc::SIGTERM);
        while Instant::now() < deadline {
            if !worker_process_exists(pid) {
                return Ok(());
            }
            sleep(poll_interval).await;
        }
        send_signal(libc::SIGKILL);
        let kill_deadline = Instant::now() + Duration::from_secs(2);
        while Instant::now() < kill_deadline {
            if !worker_process_exists(pid) {
                return Ok(());
            }
            sleep(poll_interval).await;
        }
        Ok(())
    }
}

/// Synchronous counterpart to [`terminate_job_process_tree`] for callers
/// that run before/outside the async runtime (e.g. startup state
/// reconciliation). Sends SIGTERM to the process group, polls for exit with
/// a blocking sleep, and escalates to SIGKILL once the grace period elapses.
pub(crate) fn terminate_job_process_tree_blocking(
    pid: u32,
    grace_secs: u64,
    poll_interval_ms: u64,
) -> Result<()> {
    #[cfg(windows)]
    {
        let _ = (grace_secs, poll_interval_ms);
        terminate_job_process_tree_windows_blocking(pid)
    }

    #[cfg(unix)]
    {
        let send_signal = |sig: libc::c_int| {
            let group_pid = -(pid as i32);
            if unsafe { libc::kill(group_pid, sig) } != 0 {
                let _ = unsafe { libc::kill(pid as libc::pid_t, sig) };
            }
        };
        let deadline = Instant::now() + Duration::from_secs(grace_secs);
        let poll_interval = Duration::from_millis(poll_interval_ms);
        send_signal(libc::SIGTERM);
        while Instant::now() < deadline {
            if !worker_process_exists(pid) {
                return Ok(());
            }
            std::thread::sleep(poll_interval);
        }
        send_signal(libc::SIGKILL);
        Ok(())
    }
}

#[cfg(windows)]
fn evaluate_taskkill_result(
    pid: u32,
    exit_code: Option<i32>,
    stderr: &str,
    process_still_alive: bool,
) -> Result<()> {
    if exit_code == Some(0) {
        return Ok(());
    }
    let detail = stderr.trim();
    if !process_still_alive {
        tracing::debug!(
            "taskkill exited with {:?} for pid={pid}, verified process is no longer alive",
            exit_code
        );
        return Ok(());
    }
    tracing::warn!(
        "taskkill failed while pid={pid} is still alive (exit_code={:?}): {}",
        exit_code,
        if detail.is_empty() { "<no stderr>" } else { detail }
    );
    Err(anyhow!(
        "taskkill failed for pid={pid} (exit_code={:?}): {}",
        exit_code,
        if detail.is_empty() {
            "process still alive"
        } else {
            detail
        }
    ))
}

#[cfg(windows)]
async fn terminate_job_process_tree_windows_async(pid: u32) -> Result<()> {
    match windows_process::verify_worker_identity(pid) {
        windows_process::WorkerProcessIdentity::NotRunning => return Ok(()),
        windows_process::WorkerProcessIdentity::PidReused => {
            tracing::warn!(
                "refusing to terminate pid={pid}: process creation time no longer matches spawned worker (PID reused)"
            );
            return Ok(());
        }
        windows_process::WorkerProcessIdentity::AliveUnregistered => {
            tracing::warn!(
                "refusing to terminate pid={pid}: worker process ownership cannot be verified (unregistered)"
            );
            anyhow::bail!("worker process ownership cannot be verified for pid={pid}");
        }
        windows_process::WorkerProcessIdentity::AliveVerified => {}
    }
    let mut cmd = Command::new("taskkill");
    cmd.args(["/PID", &pid.to_string(), "/T", "/F"])
        .creation_flags(CREATE_NO_WINDOW)
        .kill_on_drop(true)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    let output = tokio::time::timeout(TASKKILL_TIMEOUT, cmd.output())
        .await
        .map_err(|_| anyhow!("taskkill timed out for pid={pid}"))?
        .context("failed to invoke taskkill")?;
    let stderr = String::from_utf8_lossy(&output.stderr);
    evaluate_taskkill_result(pid, output.status.code(), &stderr, worker_process_exists(pid))
}

#[cfg(windows)]
fn terminate_job_process_tree_windows_blocking(pid: u32) -> Result<()> {
    match windows_process::verify_worker_identity(pid) {
        windows_process::WorkerProcessIdentity::NotRunning => return Ok(()),
        windows_process::WorkerProcessIdentity::PidReused => {
            tracing::warn!(
                "refusing to terminate pid={pid} (blocking): process creation time no longer matches spawned worker (PID reused)"
            );
            return Ok(());
        }
        windows_process::WorkerProcessIdentity::AliveUnregistered => {
            tracing::warn!(
                "refusing to terminate pid={pid} (blocking): worker process ownership cannot be verified (unregistered)"
            );
            anyhow::bail!("worker process ownership cannot be verified for pid={pid}");
        }
        windows_process::WorkerProcessIdentity::AliveVerified => {}
    }
    let mut child = StdCommand::new("taskkill")
        .args(["/PID", &pid.to_string(), "/T", "/F"])
        .creation_flags(CREATE_NO_WINDOW)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::piped())
        .spawn()
        .context("failed to invoke taskkill")?;
    let deadline = Instant::now() + TASKKILL_TIMEOUT;
    let status = loop {
        if let Some(status) = child.try_wait().context("poll taskkill status")? {
            break status;
        }
        if Instant::now() >= deadline {
            let _ = child.kill();
            let _ = child.wait();
            return Err(anyhow!("blocking taskkill timed out for pid={pid}"));
        }
        std::thread::sleep(Duration::from_millis(50));
    };
    let mut stderr_buf = Vec::new();
    if let Some(mut stderr_pipe) = child.stderr.take() {
        use std::io::Read;
        let _ = stderr_pipe.read_to_end(&mut stderr_buf);
    }
    let stderr = String::from_utf8_lossy(&stderr_buf);
    evaluate_taskkill_result(pid, status.code(), &stderr, worker_process_exists(pid))
}

#[cfg(all(test, unix))]
mod tests {
    use super::worker_process_exists;

    #[test]
    fn worker_process_exists_true_for_current_process() {
        // The current process is always alive, and this must work without
        // /proc (e.g. on macOS), so it's a direct regression test for the
        // `kill(pid, 0)`-based existence check.
        assert!(worker_process_exists(std::process::id()));
    }

    #[test]
    fn worker_process_exists_false_for_absurd_pid() {
        // 999_999 is well above the default max pid on both Linux and
        // macOS and matches the value used by the state_recovery
        // "dead pid" tests, so it's exceedingly unlikely to collide with a
        // real running process in CI.
        assert!(!worker_process_exists(999_999));
    }
}
