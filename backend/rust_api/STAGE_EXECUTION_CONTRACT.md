> Status: Canonical | Scope: Rust API 与 Python Worker 的 Stage Spec 执行契约 | Code Truth: `backend/rust_api/src/worker_command/`

# Stage Execution Contract

这份文档只回答一个问题：

**`job_runner` 现在是怎么驱动各个 stage 的，哪些语义是稳定契约。**

相关文档：

- 总体架构边界：
  [`RUST_API_ARCHITECTURE.md`](./RUST_API_ARCHITECTURE.md)
- 当前运行主链：
  [`CURRENT_API_MAP.md`](./CURRENT_API_MAP.md)
- OCR provider 边界：
  [`OCR_PROVIDER_CONTRACT.md`](./OCR_PROVIDER_CONTRACT.md)

## 1. 目标

`job_runner` 负责把 Rust 侧 job 状态机和 Python worker 执行链连接起来。

它不负责：

- HTTP 请求解析
- job view 组装
- OCR provider transport 细节定义

它负责：

- 选择执行链
- 写 stage spec
- 启动 Python worker
- 消费 stdout/stderr
- 更新 job runtime 状态
- 处理 timeout / cancel / failure

## 2. 当前 stage family

当前运行链分成 4 类：

1. OCR provider transport
2. `normalize`
3. `translate`
4. `render`

对应正式 spec：

- `normalize.stage.v1`
- `translate.stage.v1`
- `render.stage.v1`

`provider.stage.v1` 仍保留给 legacy/local `run_provider_case.py` wrapper；当前生产主链的 OCR provider
transport 由 Rust `ocr_flow` 直接编排，然后只把 normalize 交给 Python worker。

## 3. workflow 到 stage chain 的映射

### 3.1 `workflow=book`

链路：

```text
OCR child job
  -> provider transport
  -> normalize
parent job
  -> translate
  -> render
```

这里的 provider transport 是 Rust 运行时逻辑，不是 `run_provider_case.py`。

入口代码：

- [translation_flow.rs](./src/job_runner/translation_flow.rs)

### 3.2 `workflow=translate`

链路：

```text
OCR child job
  -> provider transport
  -> normalize
parent job
  -> translate
```

不进入 render。

### 3.3 `workflow=render`

链路：

```text
reuse source.artifact_job_id
  -> render
```

入口代码：

- [render_flow.rs](./src/job_runner/render_flow.rs)

### 3.4 `workflow=ocr`

链路：

```text
provider transport
  -> normalize
```

入口代码：

- [ocr_flow/mod.rs](./src/job_runner/ocr_flow/mod.rs)

当前额外约束：

- `ocr_flow/mod.rs`
  是 OCR 子流程唯一 orchestrator
- 只有它可以：
  - 选择 local upload / remote url transport 分支
  - 组装 provider client 并分发到具体 transport helper
  - 组装 normalize stage command
  - 把 OCR 子流程交回通用 `process_runner`
- `ocr_flow/*` 其他子模块只负责：
  - provider transport
  - workspace/path 准备
  - provider result/raw artifact 处理
  - source pdf 恢复
  - 已准备上传文件或远程 source pdf 的叶子 helper

## 4. 运行时主模块

### 4.1 `lifecycle`

文件：

- [lifecycle.rs](./src/job_runner/lifecycle.rs)

职责：

- 任务进入队列
- 获取执行槽位
- cancel 短路与 queued 持久化
- 根据 workflow 分发到：
  - `ocr_flow`
  - `translation_flow`
  - `render_flow`

当前约定：

- `lifecycle.rs` 只保留 runner 顶层编排
- `should_skip_job_execution(...)`
  负责 cancel / canceled 短路
- `persist_queued_job(...)`
  负责 queued 状态持久化
- `dispatch_workflow(...)`
  负责 workflow -> runner flow 分发
- `persist_failed_job(...)`
  负责失败收尾
- `clear_job_cancel_request(...)`
  负责统一清理 cancel registry

### 4.2 stage command factory

文件：

- [worker_command.rs](./src/worker_command.rs)
- [worker_command/stage_specs.rs](./src/worker_command/stage_specs.rs)
- [worker_command/entrypoints.rs](./src/worker_command/entrypoints.rs)

职责：

- 写 stage spec
- 选 Python 入口
- 生成最终命令

### 4.3 `worker_process`

文件：

- [worker_process.rs](./src/job_runner/worker_process.rs)

职责：

- 启动 Python worker
- 注入 env
- 终止进程树

### 4.4 `process_runner`

文件：

- [process_runner.rs](./src/job_runner/process_runner.rs)
- [process_runner/startup.rs](./src/job_runner/process_runner/startup.rs)
- [process_runner/execution.rs](./src/job_runner/process_runner/execution.rs)
- [process_runner/result_support.rs](./src/job_runner/process_runner/result_support.rs)
- [process_runner/timeout_support.rs](./src/job_runner/process_runner/timeout_support.rs)
- [process_runner/failure_ai_diagnosis.rs](./src/job_runner/process_runner/failure_ai_diagnosis.rs)
- [process_runner/io_support.rs](./src/job_runner/process_runner/io_support.rs)

职责：

- `process_runner.rs`
  只保留 orchestrator
- `startup.rs`
  启动 worker、写入 running 初始状态
- `execution.rs`
  读取 stdout/stderr、等待进程结束、处理 timeout 分支
- `result_support.rs`
  回填 `ProcessResult`
- `timeout_support.rs`
  timeout 落态和持久化
- `failure_ai_diagnosis.rs`
  AI failure diagnosis
- `io_support.rs`
  stdout/stderr 消费策略；叶子 helper 只拿 `JobPersistDeps + canceled_jobs`

### 4.5 `runtime_state`

文件：

- [runtime_state.rs](./src/job_runner/runtime_state.rs)

职责：

- 维护 artifacts/runtime/failure 的运行态变更

## 5. 运行态状态语义

当前 job status：

- `queued`
- `running`
- `succeeded`
- `failed`
- `canceled`

当前常见 stage：

- `queued`
- `ocr_submitting`
- `ocr_upload`
- `mineru_processing`
- `normalizing`
- `translating`
- `rendering`
- `finished`
- `failed`
- `canceled`

规则：

- `status` 是最终态分类
- `stage` 是当前执行阶段
- `stage_detail` 是给人看的运行态说明

不要把业务判断塞进 `stage` 文本里。

## 6. stdout contract

Python worker 通过 stdout 回传运行线索。

当前重要标签在：

- [stdout_parser/mod.rs](./src/job_runner/stdout_parser/mod.rs)

例如：

- `job root`
- `source pdf`
- `layout json`
- `normalized document json`
- `normalization report json`
- `translations dir`
- `output pdf`
- `summary`

规则：

- 新增 Rust 侧需要消费的 worker 产物时，优先走 stdout label contract
- 不要让 route/service 层直接猜 Python 输出目录

## 7. timeout / cancel / recovery contract

### 7.1 cancel 与启动恢复

当前 cancel 与恢复机制：

- cancel registry 与统一状态转换：`cancel_registry.rs` 的 `is_job_canceled`（合查内存注册表与 DB 状态，含父任务 ID）和 `mark_job_canceled`
- process termination：`worker_process.rs` 终止整棵进程树
- 启动恢复：`src/app/state_recovery.rs`

模块：

- [cancel_registry.rs](./src/job_runner/cancel_registry.rs)
- [worker_process.rs](./src/job_runner/worker_process.rs)
- [state_recovery.rs](./src/app/state_recovery.rs)

语义：

- 父任务取消会通过 `parent_job_id` / `extra_cancel_job_ids` 传播到 OCR 子任务与 `execute_process_job`；`translation_flow` 在 OCR 完成后、`startup.rs` 写入 `Running` 前以及 `wait_for_runtime_assets` 返回后均会复核取消状态，防止已取消任务复活。
- `cancel_submission` 返回落库后的真实任务状态（若任务在竞态窗口内已终态完成，清理 cancel registry 且不伪造为 `canceled`）；`stage_view.rs` 将已取消任务的前置已完成阶段保留为 `completed`，其余投影为 `pending` 而非 `failed`。
- `normalizing` 阶段允许有限继续，以便收尾。
- 服务启动时 `state_recovery.rs` 会同步回收滞留的 `running`（终止仍存活的孤儿进程树）与 `queued` 孤立任务，标为可重试失败（`worker_orphaned_after_restart` / `worker_process_missing`）。

### 7.2 timeout

语义：

- timeout 秒数来自 `request_payload.runtime.timeout_seconds`（默认 `1800` 秒），并由 `timeout_support.rs` 的 `effective_worker_timeout_secs` 计算生效值：
  - 若旧请求误把前端单次 LLM 超时（`60..=300` 秒）复制到 `runtime.timeout_seconds`，先回退默认 `1800` 秒；
  - `book` / `translate` 工作流在默认 `1800` 秒且源 PDF 超过 40 页时，自动放宽至 `min(page_count * 45, 14400)` 秒；
  - 其余显式自定义进程超时原样保留。
- 超时后 runner 负责 kill worker，并把 job 标为 `failed`。

当前 detail：

- `normalizing` -> `normalization timeout`
- 其他 provider transport 阶段 -> `provider timeout`

## 8. 成功与失败的判定

`process_runner` 当前把进程结果归成 4 类：

- `Canceled`
- `Succeeded`
- `SucceededWithShutdownNoise`
- `Failed`

也就是：

- 进程退出码不是唯一标准
- 如果 artifacts 已经完整写出，某些 Python shutdown noise 会被视为成功

这部分规则集中在：

- [process_runner.rs](./src/job_runner/process_runner.rs)

## 9. artifacts contract

`job_runner` 当前依赖的核心 artifacts 字段包括：

- `job_root`
- `source_pdf`
- `layout_json`
- `normalized_document_json`
- `normalization_report_json`
- `translations_dir`
- `output_pdf`
- `summary`
- `provider_raw_dir`
- `provider_zip`
- `provider_summary_json`

规则：

- stage 切换时，尽量通过 artifacts 传递下游输入
- 不要让下游重新猜路径
- Rust 侧 readiness 判断集中在：
  - [stage_contract.rs](./src/job_runner/stage_contract.rs)
  - [process_contract.rs](./src/job_runner/process_contract.rs)
- `stage_contract.rs` 决定跨 stage 是否可以继续：
  - OCR -> translate 需要 `source_pdf`、`normalized_document_json`
  - translate -> render 需要 `source_pdf`、`translations_dir`、`translation-manifest.json`
- `process_contract.rs` 决定 Python worker 成功退出后是否真的成功（`WorkerContract::from_command` 会跳过 `-u` 等 Python 标志并识别 Console 入口含 `.exe` 后缀）：
  - normalize worker 需要 `normalized_document_json`、`normalization_report_json`
  - translate worker 需要 `translations_dir`、`translation-manifest.json`、`summary`
  - render worker 需要 `output_pdf`、`summary`
- job detail API 会通过 `data.contracts` 暴露这些 readiness 检查，供前端展示和调试。
- job events API 会在失败态 `failure_classified` / `job_terminal` 事件的 `payload.contracts`
  中附带同一份 readiness 结构，避免前端在失败展示时额外请求 detail。
- Python worker 发布 artifact 时应优先输出结构化 stdout JSON：
  `{"event_type":"artifact_published","payload":{"artifact_key":"...","path":"..."}}`。
  Rust `stdout_parser` 会消费该结构化事件并更新 `JobArtifacts`；旧的 `xxx: path`
  标签仍保留为兼容路径。

## 10. 团队协作红线

### 红线 1

新增 stage 字段时，先改：

- `worker_command/stage_specs.rs`

不要先改 route 参数。

### 红线 2

新增 worker 入口时，先改：

- `worker_command/entrypoints.rs`

不要在 `process_runner` 里拼临时命令。

### 红线 3

新增取消/超时语义时，优先改：

- `cancel_registry.rs`
- `worker_process.rs`
- `process_runner.rs`

不要在 `translation_flow` / `render_flow` 里各自补一份。

### 红线 4

新增 artifacts 路径语义时：

- worker 产出 -> stdout label contract
- Rust 消费 -> `stdout_parser` + `runtime_state`

不要在 route/service 层直接解析 Python 目录结构。

## 11. 推荐改动路径

### 场景 1：新增一个 Python stage

顺序：

1. `worker_command/stage_specs.rs`
2. `worker_command/entrypoints.rs`
3. 对应 flow 模块
4. `stdout_parser`
5. `runtime_state`

### 场景 2：调整 OCR child -> parent 交接字段

顺序：

1. `ocr_flow/mod.rs`
2. `translation_flow.rs`
3. `runtime_state.rs`

### 场景 3：调整 render-only 输入来源

顺序：

1. `render_flow.rs`
2. `storage_paths`
3. 必要时补 presentation summary

## 12. 一句话约束

`job_runner` 的稳定边界应该是：

- 上游给它 `JobRuntimeState`
- 它通过 spec 驱动 Python worker
- 它通过 stdout/artifacts 回收运行结果
- 它把 job 状态更新回 Rust 持久层

除此之外的职责，都不应该继续往这里堆。
