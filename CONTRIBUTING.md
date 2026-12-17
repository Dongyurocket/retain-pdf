# 贡献指南

感谢你愿意参与 RetainPDF。这个项目包含 Rust API、数据库、Python OCR/翻译/渲染流水线、三页 React SPA、Windows 桌面端和 Linux 服务器 Docker 交付。贡献时最重要的是：边界清楚、改动可验证、问题可复现。

## 贡献方向

- 前端与桌面端：任务状态、对照阅读、术语表 UI、下载体验和 Electron bundle 同步。
- Rust API：任务管理、图书馆接口、产物下载、事件流、reader、断点恢复和权限边界。
- 数据库与持久化：job/artifact/event/glossary 记录、schema 兼容、旧数据恢复和存储路径。
- Python 流水线：OCR 归一化、翻译一致性、公式保护、渲染、PDF 处理和失败诊断。
- 专业测试：真实样本回归、边界用例、fixture、自动化脚本、性能基准和验收清单。
- AI 辅助开发：推荐使用 Codex 或 Claude Code，按项目边界拆任务、生成测试、做代码审查和文档更新。
- Docker、CI、文档和维护者发布流程。

## 按任务选择指南

| 任务场景 | 必读文档 |
| :--- | :--- |
| 改前端页面、设置中心或桌面端 bundle 同步 | [前端与桌面端贡献指南](doc/core/contributing/frontend.md)、[前端专题索引](doc/core/frontend/README.md) |
| 改 Rust API 路由、任务状态、下载或权限边界 | [Rust API 贡献指南](doc/core/contributing/backend.md)、[backend/rust_api/README.md](backend/rust_api/README.md) |
| 改 SQLite schema、持久化或旧数据恢复 | [数据库与持久化贡献指南](doc/core/contributing/database.md)、[存储结构](doc/core/api/storage.md) |
| 改 Python OCR / 翻译 / 渲染流水线或依赖 | [Python 流水线贡献指南](doc/core/contributing/python-pipeline.md)、[backend/scripts/README.md](backend/scripts/README.md) |
| 写回归测试、fixture 或跑全量验证 | [测试贡献指南](doc/core/contributing/testing.md)、[backend/python-tests/README.md](backend/python-tests/README.md) |
| 用 AI 辅助拆分任务与代码审查 | [AI 辅助开发指南](doc/core/contributing/ai-development.md) |
| 提 Issue / PR、代码风格与发布流程 | [Issue、PR、代码风格与发布说明](doc/core/contributing/process-and-style.md) |
| 查对外 HTTP 接口、本地环境变量与动态端口 | [API 总入口](doc/core/api/index.md)、[API Wiki](doc/api/README.md)、[本地启动与配置](doc/core/api/local-dev.md) |
| 查全仓文档分类与架构决策（ADR） | [文档目录](doc/README.md)、[主线文档](doc/core/README.md)、[ADR 说明](doc/adr/README.md) |

所有文档统一放在 `doc/` 或对应子模块根目录下，新增内部链接一律使用仓库相对路径。

## 本地最小启动

后端（Windows 使用 PowerShell / VS Developer PowerShell，避免 Git Bash 的 `link.exe` 抢占 Rust 链接器）：

```powershell
cd backend/rust_api
$env:RUST_API_BIND_HOST = "0.0.0.0"
$env:RUST_API_DATA_ROOT = [IO.Path]::GetFullPath("../../data")
$env:RUST_API_SCRIPTS_DIR = [IO.Path]::GetFullPath("../scripts")
cargo run
```

前端：

```bash
npm --prefix frontend run build
cd frontend
python -m http.server 40001 --bind 0.0.0.0
```

默认端口：

- Rust API：`41000`
- multipart 异步提交 API：`42000`
- Web 前端：`40001`

Docker 交付也默认使用同一组端口。如果本机已经启动 Docker Web，本地静态前端可以临时换成其他未占用端口；换端口只影响浏览器访问入口，不改变 Rust API 默认端口。

## 提交前最低要求

- 说明改了什么、为什么改、影响哪些模块。
- 根据改动范围跑对应测试或检查。
- 如果有检查没跑，在 PR 描述里说明原因。
- 不提交本地密钥、token、真实用户文件、`data/db/jobs.db`、`data/jobs/*`、`tmp/*` 或大体积实验输出。
- 改动 API、事件、数据库 schema、产物结构、模块边界或部署方式时，同步更新文档。
- 新增设置必须贯通 Web / Desktop 持久化和提交链路；能力探针、翻译 / 渲染参数、原地重试与服务端收藏的现行契约见上述专题入口。
- 文档改动检查相对链接与 `git diff --check`，并从仓库根运行 `python backend/scripts/devtools/check_docs_health.py`；架构检查运行 `python backend/rust_api/scripts/check_architecture.py` 和 `python backend/scripts/devtools/check_pipeline_architecture.py`。

维护者发布、Docker 交付和线上运维流程不放在普通贡献者主线里，相关记录见 [运维与过程记录](doc/ops/README.md) 和 Docker 文档。
