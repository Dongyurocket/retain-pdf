# Rust API 文档路由

本索引回答一个问题：**改动或接入 `rust_api` 时，按任务场景先读哪一篇唯一权威文档。**

## 按任务触发路由

| 触发场景 | 唯一权威文档 | 文体 (Diátaxis) |
| :--- | :--- | :--- |
| 接对外 HTTP API、图书馆/任务/能力探针/下载接口 | [RetainPDF 后端 API 总入口](../../doc/core/api/index.md)（详表见 [API Wiki](../../doc/api/README.md)） | Reference |
| 快速查路由、Service、Facade、DB 依赖红线 | [BOUNDARIES.md](./BOUNDARIES.md) | Reference |
| 理解完整分层架构与跨模块协作边界 | [RUST_API_ARCHITECTURE.md](./RUST_API_ARCHITECTURE.md) | Reference / Explanation |
| 定位代码落点目录 | [RUST_API_DIRECTORY_MAP.md](./RUST_API_DIRECTORY_MAP.md) | Reference |
| 追踪请求从 Rust 到 Python Worker 的正式主链 | [CURRENT_API_MAP.md](./CURRENT_API_MAP.md) | Reference |
| 改 Rust ↔ Python 的 Stage Spec 执行协议 | [STAGE_EXECUTION_CONTRACT.md](./STAGE_EXECUTION_CONTRACT.md) | Reference |
| 改对外 `render` 参数默认值、校验与 Spec 映射 | [RENDER_OPTIONS_CONTRACT.md](./RENDER_OPTIONS_CONTRACT.md) | Reference |
| 改 `job_runner` 运行态流程与子进程拆分 | [12-job_runner 边界.md](../../doc/core/rust_api/12-job_runner%20%E8%BE%B9%E7%95%8C.md) | Reference |
| 改事件发射、Rust canonicalize 与失败协议 | [11-阶段事件与失败协议.md](../../doc/core/rust_api/11-%E9%98%B6%E6%AE%B5%E4%BA%8B%E4%BB%B6%E4%B8%8E%E5%A4%B1%E8%B4%A5%E5%8D%8F%E8%AE%AE.md) | Reference |
| 守住 `provider raw -> normalized -> published -> download` 四层边界 | [10-Rust 侧 Artifact Boundary.md](../../doc/core/rust_api/10-Rust%20%E4%BE%A7%20Artifact%20Boundary.md) | Reference |
| 改 OCR Provider 抽象、MinerU / Paddle 分发边界 | [OCR_PROVIDER_CONTRACT.md](./OCR_PROVIDER_CONTRACT.md) | Reference |
| 改 PaddleOCR 异步 submit / poll / download 协议与 Markdown 发布边界 | [Paddle API Summary](./src/ocr_provider/paddle/API_SUMMARY.md)、[06_job_artifact_boundary.md](../../doc/core/paddle_ocr_api/06_job_artifact_boundary.md) | Reference |

> 历史备忘说明：[API_SPEC.md](./API_SPEC.md) 保留作历史与工程实现参考，不再作为前端接入首读文档。

## 架构门禁（后端改动默认必跑）

Windows 下请在 PowerShell 或 VS Developer PowerShell 运行 `cargo`（避免 Git Bash 的 `link.exe` 抢占链接器）：

```powershell
python backend/rust_api/scripts/check_architecture.py
cargo build --manifest-path backend/rust_api/Cargo.toml
cargo test --manifest-path backend/rust_api/Cargo.toml --lib job_runner::process_runner::tests::execute_process_job_injects_provider_and_translation_envs
cargo test --manifest-path backend/rust_api/Cargo.toml --lib routes::jobs::query::tests::job_detail_and_events_routes_redact_secrets
```

`check_architecture.py` 机械守住以下高频回退边界：
- `AppState` 回流到 `services/job_runner/ocr_provider`；`routes` 直接依赖 `job_runner`、`state.db`、`state.config` 或绕过 `*_api` / facade 入口；
- `routes/jobs/*` 手写局部 `route_deps(...)`、`ProcessRuntimeDeps::new(...)` 在 `app` 层之外组装、`JobPersistDeps` 外溢；
- `state.rs` 混入 stale running job recovery、`lifecycle.rs` 退化回大函数；
- artifact/download 边界层解析 provider raw 字段，或 published markdown 从 `provider_raw_dir/full.md|images` 反推。
