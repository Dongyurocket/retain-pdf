# backend 目录说明

`backend/` 同时包含后端源码、发布字体资源与本地忽略的运行时产物。整理或迁移路径前先确认下列边界，避免把运行时目录当纯源码整体搬迁。

## 按任务触发路由

| 触发场景 | 权威入口 |
| :--- | :--- |
| 改 Rust HTTP API、任务状态机、事件流或进程编排 | [rust_api/README.md](./rust_api/README.md) |
| 改 Python OCR / 翻译 / 渲染流水线或 Stage Spec 入口 | [scripts/README.md](./scripts/README.md) |
| 跑 Python 包化测试与回归套件 | [python-tests/README.md](./python-tests/README.md) |
| 改 `rpr_fit` Node 排版引擎与 fit-model | [rendering-engine/README.md](./rendering-engine/README.md) |
| 改整本 AI 问答后端服务 `retainpdf-ai` | [ai_service/README.md](./ai_service/README.md) |
| 改独立 Agent 子包（翻译/表格/目录修复） | [translation-agent/README.md](./translation-agent/README.md)、[table-agent/README.md](./table-agent/README.md)、[toc-agent/README.md](./toc-agent/README.md) |

## 目录职责与边界

- **入库源码与发布资源**：
  - `rust_api/`：Rust API 服务源码（Docker、桌面端与系统服务通过 `RUST_API_ROOT` 或固定路径定位）。
  - `scripts/`：Python 流水线源码（CI、Docker、桌面端打包与测试直接引用）。
  - `packages/`：可编辑安装的 Python 包定义（`retainpdf-core`、`retainpdf-devtools`）。
  - `fonts/`：打包和 Docker 复制的中文字体资源（正式发布资源，非缓存）。
  - `rendering-engine/`、`ai_service/`、`*-agent/`：独立排版、AI 问答与 Agent 服务源码。
- **本地忽略的运行时产物与敏感文件（严禁入库）**：
  - `rust_api/target/`（Rust 构建产物）、`python/`（Windows 桌面端打包用 Python runtime）、`typst-win32/bin/`（Windows Typst 二进制）、`scripts/.env/*.env`、`rust_api/auth.local.json`。
  - `workspace/`：历史临时工作区，不再作为源码或文档入口扩展。

## 跨层边界与架构门禁

- Rust API 负责任务状态、stage spec、事件、artifact 引用与进程编排。
- Python `scripts/runtime/pipeline/` 仅做阶段编排；翻译走 `services.translation.workflow` facade；渲染源预处理走 `services.rendering.source.*` / `services.rendering.source_cleanup.*`。
- OCR 原始产物先归一化为 `ocr/normalized/document.v1.json`，翻译与渲染只消费 normalized document 与 translation artifacts。

新增跨层依赖前执行：

```bash
python backend/rust_api/scripts/check_architecture.py
python backend/scripts/devtools/check_pipeline_architecture.py
python backend/scripts/devtools/check_stage_specs_contract.py data/jobs
```

## 未来迁移运行时目录的前置清单

如后续将 `python/`、`typst-win32/` 归档到根目录 `local-runtime/`，必须同步更新：`desktop/scripts/prepare-app.mjs`、`.github/workflows/release-desktop.yml`、`docker/Dockerfile.app` 及相关测试路径。
