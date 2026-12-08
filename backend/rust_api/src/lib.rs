pub mod app;
pub mod auth;
pub mod config;
pub mod db;
pub mod error;
pub mod job_events;
pub mod job_failure;
pub mod job_runner;
pub mod models;
pub mod ocr_provider;
pub mod routes;
pub mod runtime_assets;
pub mod services;
pub mod storage_paths;
pub mod worker_command;

#[cfg(test)]
mod api_tests;

pub use app::{
    build_app, build_simple_app, build_state, run_servers, run_servers_with_shutdown,
    spawn_servers, AppState, RunningServers,
};
