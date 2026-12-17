> Status: Canonical | Scope: 全栈测试命令入口、回归样本与测试 PR 规范 | Code Truth: `backend/python-tests/run_python_tests.py`

# 测试贡献指南

本文提供 RetainPDF 各子系统的标准测试命令与回归样本提交规范。

## 标准测试命令

### Rust API

前置条件：Windows 下使用 PowerShell 或 VS Developer PowerShell（Git Bash 的 `link.exe` 会抢占 MSVC 链接器导致编译失败）。

```powershell
python backend/rust_api/scripts/check_architecture.py
cargo test --manifest-path backend/rust_api/Cargo.toml
```

### Python 流水线

前置条件：先可编辑安装两个本地包，避免手动拼接 `PYTHONPATH`：

```powershell
python -m pip install -e backend/packages/retainpdf-core
python -m pip install -e backend/packages/retainpdf-devtools --no-build-isolation
```

执行全量或指定路径测试与架构门禁（规则详见 [backend/python-tests/README.md](../../../backend/python-tests/README.md)）：

```powershell
python backend/python-tests/run_python_tests.py
python backend/python-tests/run_python_tests.py backend/scripts/devtools/tests/rendering
python backend/scripts/devtools/check_pipeline_architecture.py
```

新增产品回归测试放到 `backend/python-tests/<area>/`，直接 import 已安装的 `foundation`、`runtime`、`services`。

### 生产前端（`frontend/`）与桌面端（`desktop/`）

```powershell
npm --prefix frontend run typecheck
npm --prefix frontend test
npm --prefix frontend run build
npm --prefix frontend run visual:check
npm --prefix desktop test
```

修改 `frontend/src/**` 后，提交前同步桌面端 bundle 并跑同步验收：

```powershell
npm --prefix desktop run sync-frontend
npm --prefix desktop run verify-frontend-sync
```

### 前端端到端状态 Smoke（需真实后端与凭据）

前置条件：本地 Rust API 已启动，且备妥 OCR Token、翻译模型 API Key 与脱敏样本 PDF。

```powershell
cd frontend
npm run smoke:status -- --file ../data/temPDF/test1.pdf
```

## 可贡献的测试内容

- 公开或已脱敏的 1–3 页最小复现 PDF 样本，附页码、bbox、截图与期望行为。
- OCR 归一化、翻译一致性、公式保护、渲染、下载、阅读器、图书馆与断点恢复的自动化回归用例。
- 大样本（100 / 500 / 1000 页）阶段耗时、内存与输出体积基准（附机器环境、命令与波动范围）。
- 桌面端首次启动、动态端口自愈、Docker 升级、断网重试、取消与原地重渲染的端到端验收记录。

## 测试 PR 约束

- 严禁提交私有 Token、真实未脱敏用户文件、`data/db/jobs.db`、`data/jobs/*` 或大体积临时输出。
- 仅把自动化测试必需的最小 fixture 提交入库；大样本与 benchmark 输出放入 `experiments/` 或外部链接。
- 每个新增测试必须在 PR 描述中说明其保护的缺陷、模块或用户路径。

## 测试 Issue 模板

```md
## 环境
- RetainPDF 版本（以 desktop/package.json 或 Releases 为准）：
- 运行方式：Windows 桌面端 / Docker / 本地开发
- 系统与浏览器：
- OCR provider / 翻译模型 provider：

## 样本
- 是否可公开 / 页数 / 相关页码与 bbox / job_id：

## 复现步骤
1. ...

## 期望结果与实际结果
- 期望：
- 实际：
- 附件（截图 / 脱敏 PDF / 事件流片段）：
```
