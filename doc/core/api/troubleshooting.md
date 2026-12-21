# 错误排查

更细的任务详情、事件流、失败协议和阶段时间线，请优先看 [Rust API 说明](../rust_api/README.md)。

## 优先看什么

任务失败时按这个顺序排查：

1. `GET /api/v1/jobs/{job_id}`
2. `failure`
3. `failure_diagnostic`
4. `log_tail`
5. `GET /api/v1/jobs/{job_id}/events`
6. `runtime.stage_history`

`failure` 是结构化失败真源；`failure_diagnostic` 是给旧前端和简化展示保留的兼容视图。

## 常用命令

桌面端运行时端口由动态 bind 探测决定，请先从 `%APPDATA%\retain-pdf-desktop\runtime-ports.json` 读取实际 `api_base`（本地手动启动默认为 `41000`）：

```bash
curl http://127.0.0.1:41000/health

curl -H "X-API-Key: your-key" \
  http://127.0.0.1:41000/api/v1/jobs/{job_id}

curl -H "X-API-Key: your-key" \
  "http://127.0.0.1:41000/api/v1/jobs/{job_id}/events?limit=200"

curl -H "X-API-Key: your-key" \
  http://127.0.0.1:41000/api/v1/jobs/{job_id}/artifacts-manifest
```

## 任务目录

重点看：

- `DATA_ROOT/jobs/{job_id}/logs/pipeline_events.jsonl`
- `DATA_ROOT/jobs/{job_id}/ocr/`
- `DATA_ROOT/jobs/{job_id}/translated/`
- `DATA_ROOT/jobs/{job_id}/rendered/`
- `DATA_ROOT/jobs/{job_id}/artifacts/`

历史任务可能使用 `logs/events.jsonl`。

## 下载按钮不可用

不要只看 `status`。应检查：

- `actions.download_pdf.enabled`
- `actions.open_markdown.enabled`
- `actions.open_markdown_raw.enabled`
- `actions.download_bundle.enabled`
- `artifacts.pdf.ready`
- `artifacts.markdown.ready`
- `artifacts.bundle.ready`
- `artifacts-manifest.items[].ready`

如果 `ready=false` 或 `enabled=false`，不要自行拼接下载链接强行访问。

## Provider 错误

常见原因：

- `mineru_token`、`paddle_token`、`api_key` 缺失或无效。
- PDF 超过上游 Provider 限制。
- 后端宿主机 DNS、代理或网络异常。
- 上游接口短时断连。

优先看：

- `provider_trace_id`
- `failure.provider`
- `failure.root_cause`
- `failure.suggestion`
- `log_tail` 里的 `CAUSE[n]`

## 翻译调试

翻译阶段异常时查看：

- `GET /api/v1/jobs/{job_id}/translation/diagnostics`
- `GET /api/v1/jobs/{job_id}/translation/items`
- `GET /api/v1/jobs/{job_id}/translation/items/{item_id}`
- `POST /api/v1/jobs/{job_id}/translation/items/{item_id}/replay`

这些接口面向开发和排障，不建议作为普通用户主流程依赖。

## 常见错误码与典型诊断码

HTTP / 业务错误码（定义见 `backend/rust_api/src/error.rs`）：

- `40000`（HTTP 400）：请求错误，如字段缺失、JSON 结构不符合契约；若附带 `error.code = "encrypted_credential_rejected"`，表示误将 Electron `safe:v1:` 密文当作 API Key/Token 传入，应改用白名单 `credential_ref` 或明文运行凭证。
- `40100`（HTTP 401）：缺少或错误的 `X-API-Key`。
- `40400`（HTTP 404）：任务、artifact 或资源不存在。
- `40900`（HTTP 409）：任务状态冲突（如任务运行中拒绝原地重渲染或未开启对应运行资产下载策略）。
- `42900` / `50200`：上游模型或外部服务限流 / 失败。
- `50000`（HTTP 500）：后端内部错误。

任务级高频失败码（见 `failure.failure_code` 与主日志 `ERROR job terminal failure ...`）：

- `translation_unresolved_items`：翻译导出闸门检测到未译阻塞片段（已自动重试失败片段一次仍失败）；可检查账户余额/网络后重试，或仅在明确接受原文回退时开启 `translation.options.allow_partial_export=true`（同时写出 `artifacts/translation_partial_export.json`）。
- `worker_process_missing` / `worker_orphaned_after_restart`：服务重启时 `app/state_recovery.rs` 回收了遗留 `running` 或 `queued` 任务（含终止孤儿进程），需重新提交或手动重试。
- 流式翻译偶发坏帧排障时，可临时设置 `RETAIN_TRANSLATION_SSE_READER=legacy` 对比验证默认 UTF-8 原始字节流读取器。
