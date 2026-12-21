# 存储结构

运行时根目录由 `RUST_API_DATA_ROOT` 决定；下文用 `DATA_ROOT` 代指这个解析后的目录。

## 主要路径

- `DATA_ROOT/uploads/`：上传文件。
- `DATA_ROOT/jobs/{job_id}/`：任务工作目录。
- `DATA_ROOT/downloads/`：下载缓存。
- `DATA_ROOT/runtime-assets/`：按需下载的运行资产缓存（核心字体 / Typst 与可选 `rpr_fit` / `scan_ocr`）。
- `DATA_ROOT/db/jobs.db`：SQLite 数据库。

## 任务目录

标准任务目录：

```text
jobs/{job_id}/
├── source/
├── ocr/
├── translated/
├── rendered/
├── artifacts/
└── logs/
```

常见产物：

- `ocr/`：Provider 原始结果、解包结果、标准化输入。
- `translated/`：翻译中间产物和 `translation-manifest.json`。
- `rendered/`：渲染输出。
- `artifacts/`：对外发布的稳定产物、诊断文件和索引。
- `logs/pipeline_events.jsonl`：当前事件落盘主文件。

历史兼容：

- 老任务可能只有 `logs/events.jsonl`。
- 当前读取逻辑会优先读取 `pipeline_events.jsonl`，再回退到旧文件名。

## SQLite

SQLite 主要承担（表定义见 `backend/rust_api/src/db/schema.rs`）：

- `uploads`：源文件名、存储路径、PDF 大小、页数和上传时间。
- `jobs`：任务状态、阶段、进度、脱敏后的请求/runtime 状态、失败信息和日志尾部（`request_json` 不落盘 OCR Token 与翻译 API Key，仅保留 `credential_ref`，详见 [ADR-0008](../../adr/0008-credential-redaction-and-allowlisted-credential-ref.md)）。
- `artifacts` / `job_artifact_entries`：任务产物索引与规范化 artifact manifest。
- `events`：结构化事件流。
- `glossaries`：命名术语表资源。
- `documents` / `favorites` / `collections` / `collection_documents` / `document_tags` / `assets`：图书馆文档、收藏摘录、合集、标签与附件资源。
- `ai_conversations` / `ai_messages`：整本 AI 问答多轮会话与消息树。
- `idempotency_keys` / `job_derivations`：接口幂等键与任务派生关系。

接口返回和数据库记录尽量使用相对路径，运行时再解析到真实文件，避免把机器路径暴露给前端。

## 边界约定

- Rust 负责分配任务目录和登记 artifacts。
- Python worker 只消费 Rust 传入的路径。
- 前端和外部调用方不应该依赖任务目录内部布局。
- 正式产物发现入口是 `GET /api/v1/jobs/{job_id}/artifacts-manifest`。
