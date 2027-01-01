use std::collections::HashSet;
use std::fs;
use std::sync::{Arc, Mutex, MutexGuard, OnceLock};

use axum::body::to_bytes;

use crate::app::build_state;
use crate::config::AppConfig;

fn env_var_test_lock() -> &'static Mutex<()> {
    static LOCK: OnceLock<Mutex<()>> = OnceLock::new();
    LOCK.get_or_init(|| Mutex::new(()))
}

/// Process-wide serialized env-var guard for tests that rely on credential
/// rehydration env vars (`RETAIN_TRANSLATION_API_KEY`, `RETAIN_PADDLE_API_TOKEN`).
pub(crate) struct ScopedEnvVars {
    _lock: MutexGuard<'static, ()>,
    saved: Vec<(&'static str, Option<String>)>,
}

impl ScopedEnvVars {
    pub(crate) fn set_many(vars: &[(&'static str, &str)]) -> Self {
        let lock = env_var_test_lock()
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        let mut saved = Vec::with_capacity(vars.len());
        for (name, value) in vars {
            saved.push((*name, std::env::var(name).ok()));
            std::env::set_var(name, value);
        }
        Self { _lock: lock, saved }
    }
}

impl Drop for ScopedEnvVars {
    fn drop(&mut self) {
        for (name, previous) in self.saved.iter().rev() {
            match previous {
                Some(value) => std::env::set_var(name, value),
                None => std::env::remove_var(name),
            }
        }
    }
}
pub(crate) fn test_state(test_name: &str) -> crate::AppState {
    let root = std::env::temp_dir().join(format!(
        "rust-api-query-routes-{test_name}-{}",
        fastrand::u64(..)
    ));
    let data_root = root.join("data");
    let output_root = data_root.join("jobs");
    let downloads_dir = data_root.join("downloads");
    let uploads_dir = data_root.join("uploads");
    let rust_api_root = root.join("rust_api");
    let scripts_dir = root.join("scripts");
    fs::create_dir_all(&output_root).expect("create output root");
    fs::create_dir_all(&downloads_dir).expect("create downloads dir");
    fs::create_dir_all(&uploads_dir).expect("create uploads dir");
    fs::create_dir_all(&rust_api_root).expect("create rust_api root");
    fs::create_dir_all(&scripts_dir).expect("create scripts dir");

    build_state(Arc::new(AppConfig {
        project_root: root.clone(),
        rust_api_root,
        data_root: data_root.clone(),
        scripts_dir: scripts_dir.clone(),
        run_provider_case_script: scripts_dir.join("run_provider_case.py"),
        run_provider_ocr_script: scripts_dir.join("run_provider_ocr.py"),
        run_normalize_ocr_script: scripts_dir.join("run_normalize_ocr.py"),
        run_translate_from_ocr_script: scripts_dir.join("run_translate_from_ocr.py"),
        run_translate_only_script: scripts_dir.join("run_translate_only.py"),
        run_render_only_script: scripts_dir.join("run_render_only.py"),
        run_failure_ai_diagnosis_script: scripts_dir.join("diagnose_failure_with_ai.py"),
        uploads_dir,
        downloads_dir,
        jobs_db_path: data_root.join("db").join("jobs.db"),
        output_root,
        python_bin: if cfg!(windows) {
            "python".to_string()
        } else {
            "python3".to_string()
        },
        python_entrypoint_mode: crate::config::PythonWorkerEntrypointMode::Script,
        bind_host: "127.0.0.1".to_string(),
        port: 41000,
        simple_port: 42000,
        upload_max_bytes: 0,
        upload_max_pages: 0,
        api_keys: HashSet::from(["test-key".to_string()]),
        max_running_jobs: 1,
        provider_limits: crate::config::ProviderLimitsConfig::default(),
        provider_runtime: crate::config::ProviderRuntimeConfig::default(),
        job_runner: crate::config::JobRunnerConfig::default(),
    }))
    .expect("build state")
}

pub(crate) async fn read_json(response: axum::response::Response) -> serde_json::Value {
    serde_json::from_slice(
        &to_bytes(response.into_body(), usize::MAX)
            .await
            .expect("read body"),
    )
    .expect("parse json")
}

pub(crate) fn minimal_pdf_bytes(width: i64, height: i64) -> Vec<u8> {
    let objects = [
        "<< /Type /Catalog /Pages 2 0 R >>".to_string(),
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>".to_string(),
        format!("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width} {height}] >>"),
    ];
    let mut bytes = b"%PDF-1.4\n".to_vec();
    let mut offsets = vec![0usize];
    for (idx, object) in objects.iter().enumerate() {
        offsets.push(bytes.len());
        bytes.extend_from_slice(format!("{} 0 obj\n{}\nendobj\n", idx + 1, object).as_bytes());
    }
    let xref_offset = bytes.len();
    bytes.extend_from_slice(format!("xref\n0 {}\n", offsets.len()).as_bytes());
    bytes.extend_from_slice(b"0000000000 65535 f \n");
    for offset in offsets.iter().skip(1) {
        bytes.extend_from_slice(format!("{offset:010} 00000 n \n").as_bytes());
    }
    bytes.extend_from_slice(
        format!(
            "trailer\n<< /Size {} /Root 1 0 R >>\nstartxref\n{}\n%%EOF\n",
            offsets.len(),
            xref_offset
        )
        .as_bytes(),
    );
    bytes
}
