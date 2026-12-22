# RetainPDF 项目地图（Proma 维护）

PDF 保留排版翻译全栈项目（扫描/图片型 PDF、复杂行内公式渲染）：Rust API + Python 流水线 + React SPA + Windows Electron 桌面端 + Linux Docker 交付。

<!-- proma:project-map:start -->
## 仓库与平台约束

- 仓库：`origin` = `Dongyurocket/retain-pdf`（Fork 独立迭代）；`upstream` = `wxyhgk/retain-pdf`（定向移植已核验改动，替代整体 merge）。
- 环境：Windows 写文件用 Windows 绝对路径；`cargo build` / `cargo test` 必须在 PowerShell 或 VS Developer PowerShell 执行（Git Bash 的 `link.exe` 会抢占报 `extra operand`）。本机工具路径见 `../memory/local-env.md`。
- 发布：桌面客户端仅面向 Windows 10/11 x64；Docker 仅面向 Linux 服务器本地自建，不发布官方镜像。

## 常用命令（陷阱与入口）

- **Rust API**：`cd backend/rust_api`，以绝对路径设 `RUST_API_DATA_ROOT`、`RUST_API_SCRIPTS_DIR` 后 `cargo run`；改动跑 `python backend/rust_api/scripts/check_architecture.py`。
- **生产前端（`frontend/`）**：`npm --prefix frontend run build`（产出 `dist/css/{home,detail,reader,reader-legacy}.css` + JS + 版本戳；`styles.css` 仅兼容副本）、`typecheck`、`test`、`visual:check`。改 `frontend/src/**` 后执行 `npm --prefix desktop run sync-frontend` 与 `verify-frontend-sync`。
- **Python 测试**：先 `pip install -e backend/packages/retainpdf-core` 与 `-e backend/packages/retainpdf-devtools --no-build-isolation`，再跑 `python backend/python-tests/run_python_tests.py [路径]` 与 `python backend/scripts/devtools/check_pipeline_architecture.py`。
- **桌面端测试**：`cd desktop && npm test`（已接入 `desktop-frontend-sync` 与 `release-desktop` 工作流）。

## 核心架构红线

- **OCR 统一中间表示**：OCR 原始产物先经 adapter 归一化为 `ocr/normalized/document.v1.json`；翻译/渲染只消费 `document.v1.json` 与 `translation-manifest.json`，是否翻译以 `policy.translate` 为唯一入口。
- **Python 分层**：`backend/scripts/runtime/pipeline/` 仅编排阶段（`normalize -> translate -> render`，由 `book.stage.v1` 驱动）；翻译走 `services.translation.workflow` facade；渲染源预处理走 `services.rendering.source.*` / `source_cleanup.*`。
- **敏感与运行时隔离**：密钥（`backend/scripts/.env/*.env`、`backend/rust_api/auth.local.json`、`secrets/`）与运行时产物（`target/`、`backend/python/`、`backend/typst-win32/bin/`、`data/`）仅留本地忽略目录；`backend/` 含发布字体 `fonts/` 与运行时目录，调整路径前先读 `backend/README.md`。

## 上下文路由（按场景按需加载）

- **文档总图 / 术语表 / 区分现行与归档** → `doc/README.md`、`GLOSSARY.md`
- **HTTP API / 鉴权 / 错误码 / 路由** → `doc/core/api/index.md`（参数详表 `doc/api/README.md`）
- **Rust 路由 / `job_runner` / Artifact 四层边界** → `backend/rust_api/README.md`
- **Python 流水线 / Stage Spec / 新接 OCR Provider** → `backend/scripts/README.md`（Schema 见 `backend/scripts/services/document_schema/README.md`）
- **Python 依赖（以 `pyproject.toml` 为真源）** → `doc/core/python/dependency_source_of_truth.md`
- **前端设置中心 / 能力探针 / 重渲染 / CSS 拆包** → `doc/core/frontend/README.md`、`frontend/README.md`
- **AI 问答代理 / 会话压缩 / AI Runtime** → `doc/core/ai-runtime/README.md`
- **本地启动 / 桌面端打包与端口 / Docker / MCP 与 Skills** → `doc/core/api/local-dev.md`、`desktop/README.md`、`docker/delivery/README.md`、`mcp/README.md`、`skills/README.md`
- **测试 / 贡献规范 / 架构决策（ADR）** → `CONTRIBUTING.md`、`backend/python-tests/README.md`、`doc/adr/README.md`
- **本机环境 / 端口排障 / 发版流程** → `../memory/MEMORY.md`（`local-env.md`、`desktop-runtime.md`、`release-flow.md`、`verification-and-ci.md`）
<!-- proma:project-map:end -->

<!-- proma:knowledge-maintenance:start -->
## 协作知识演进（Proma 维护）

- 命令、边界或入口变更时做最小同步；SOP、排障经过与快照下沉到 `../memory/`。
- 有明确证据的 `../memory/` 最小增量可直接写入并说明；大段覆盖、冲突修改或敏感信息先确认。
<!-- proma:knowledge-maintenance:end -->

<!-- proma:memory:start -->
## 记忆路由

- **个人层**：[user_profile.md](<C:\Users\yusen\.proma\memory\user_profile.md>)
- **护栏层**：本文件（≤4000 非空白字符）
- **专题层**：[MEMORY.md](<C:\Users\yusen\.proma\agent-workspaces\retain-pdf\memory\MEMORY.md>)（≤3500 字符）
<!-- proma:memory:end -->
