use crate::config::WorkerCommandRuntimeConfig;
use std::path::Path;

use super::command_builder::{CommandBuilder, PythonEntrypoint};

#[cfg(test)]
pub(super) fn provider_case_command(
    config: &WorkerCommandRuntimeConfig<'_>,
    spec_path: &Path,
) -> Vec<String> {
    let mut cmd = CommandBuilder::new(
        config.python_bin,
        config.python_entrypoint_mode,
        &PythonEntrypoint::new(
            config.run_provider_case_script,
            "retainpdf-run-provider-case",
        ),
        true,
    );
    cmd.path_arg("--spec", spec_path);
    cmd.finish()
}

pub(super) fn provider_ocr_command(
    config: &WorkerCommandRuntimeConfig<'_>,
    spec_path: &Path,
) -> Vec<String> {
    let mut cmd = CommandBuilder::new(
        config.python_bin,
        config.python_entrypoint_mode,
        &PythonEntrypoint::new(config.run_provider_ocr_script, "retainpdf-run-provider-ocr"),
        true,
    );
    cmd.path_arg("--spec", spec_path);
    cmd.finish()
}

pub(super) fn translate_only_command(
    config: &WorkerCommandRuntimeConfig<'_>,
    spec_path: &Path,
) -> Vec<String> {
    let mut cmd = CommandBuilder::new(
        config.python_bin,
        config.python_entrypoint_mode,
        &PythonEntrypoint::new(
            config.run_translate_only_script,
            "retainpdf-run-translate-only",
        ),
        true,
    );
    cmd.path_arg("--spec", spec_path);
    cmd.finish()
}

pub(super) fn render_only_command(
    config: &WorkerCommandRuntimeConfig<'_>,
    spec_path: &Path,
) -> Vec<String> {
    let mut cmd = CommandBuilder::new(
        config.python_bin,
        config.python_entrypoint_mode,
        &PythonEntrypoint::new(config.run_render_only_script, "retainpdf-run-render-only"),
        true,
    );
    cmd.path_arg("--spec", spec_path);
    cmd.finish()
}

pub(super) fn normalize_ocr_command(
    config: &WorkerCommandRuntimeConfig<'_>,
    spec_path: &Path,
) -> Vec<String> {
    let mut cmd = CommandBuilder::new(
        config.python_bin,
        config.python_entrypoint_mode,
        &PythonEntrypoint::new(
            config.run_normalize_ocr_script,
            "retainpdf-run-normalize-ocr",
        ),
        false,
    );
    cmd.path_arg("--spec", spec_path);
    cmd.finish()
}

pub(super) fn domain_prewarm_command(
    config: &WorkerCommandRuntimeConfig<'_>,
    script_path: &Path,
    spec_path: &Path,
) -> Vec<String> {
    vec![
        config.python_bin.to_string(),
        "-u".to_string(),
        script_path.to_string_lossy().to_string(),
        "--spec".to_string(),
        spec_path.to_string_lossy().to_string(),
    ]
}

pub(super) fn split_paddle_chunks_command(
    config: &WorkerCommandRuntimeConfig<'_>,
    spec: &Path,
) -> Vec<String> {
    vec![
        config.python_bin.to_string(),
        "-u".into(),
        config
            .scripts_dir
            .join("entrypoints/run_split_paddle_chunks.py")
            .to_string_lossy()
            .into_owned(),
        "--spec".into(),
        spec.to_string_lossy().into_owned(),
    ]
}
