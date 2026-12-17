> Status: Accepted

# 0007 Rust API 与 Python 流水线通过只读 Stage Spec 文件解耦子进程

## 背景

RetainPDF 的控制面（HTTP API、鉴权、SQLite 持久化、任务状态机、事件流广播、产物下载）由 Rust 实现，而数据面（OCR 归一化、LLM 翻译编排、PDF 内容流删字、Typst/rpr 排版渲染）由 Python 与外部工具链实现。如果 Rust 通过长命令行参数或零散环境变量传参，参数会快速膨胀、凭据易在进程列表中泄露，且单阶段重跑与离线复现困难。

## 决策

Rust API 与 Python Worker 之间采用**只读 Stage Spec 文件 + 独立子进程**协议：

- Rust 负责参数默认值解析与校验，写出 `DATA_ROOT/jobs/<job-id>/specs/<stage>.spec.json`（`provider`/`normalize`/`translate`/`render`/`book`），并通过 `python -u <entrypoint> --spec <path>` 启动短生命周期子进程。
- 敏感凭据（翻译 Key、OCR Token）不落盘进 spec，仅以 `credential_ref=env:...` 引用，由 Rust 在启动子进程时注入环境，Python 侧解析读取。
- 共享 API 进程不修改全局环境状态；单任务级开关在独立 worker 进程边界内生效，任务结束或取消时按进程树回收。

## 后果

- 任何阶段均可脱离 Rust API 直接用 `--spec` 在本地精确复现和回归测试。
- 新增渲染或翻译参数必须同步修改 Rust 输入校验、Stage Spec 写入与 Python loader（参见 `backend/rust_api/STAGE_EXECUTION_CONTRACT.md` 与 `RENDER_OPTIONS_CONTRACT.md`）。
- 进程间通过结构化 stdout 事件与文件产物通信，带来轻微启动开销，换取内存隔离（长 PDF 渲染后完整释放内存）与清晰的故障边界。

## 被拒替代方案

- **PyO3 进程内嵌入 Python**：GIL、多任务并发取消、PyMuPDF/pikepdf C 扩展内存泄漏与崩溃会直接拖垮 Rust HTTP 服务。
- **常驻 Python RPC 服务**：状态残留与并发环境变量隔离复杂，不如按阶段独立子进程干净可控。
