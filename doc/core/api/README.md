# API 文档索引

对外 HTTP API 的单一事实源由两处互补组成：

- **查总览、鉴权、错误码、图书馆与最新全量路由** → [RetainPDF 后端 API 总入口](./index.md)（Reference · Canonical）
- **查任务/OCR/翻译/渲染/阶段重试分场景参数详表** → [API Wiki](../../api/README.md)（Reference · Canonical）

## 专题与操作手册

| 触发场景 | 权威文档 | 文体 (Diátaxis) |
| :--- | :--- | :--- |
| 本地启动后端/前端、配置环境变量与桌面动态端口 | [本地启动与配置](./local-dev.md) | How-to |
| 理解 `DATA_ROOT`、`jobs/<job-id>` 与数据库落盘结构 | [存储结构](./storage.md) | Reference |
| 接入或调试整本 AI 问答 `/api/v1/ai/ask` 与旧接口兼容 | [Reader AI API](./reader-ai-chat.md) | Reference |
| 排查鉴权、端口、任务状态或下载异常 | [错误排查](./troubleshooting.md) | How-to |
| 改 Rust API 内部实现、事件协议与 `job_runner` 边界 | [Rust API 说明](../rust_api/README.md) | Reference |

> 历史兼容说明：[backend.md](./backend.md) 与 [endpoints.md](./endpoints.md) 仅为旧链接跳转壳（已标记 `Status: Archived`），新增接口一律更新 [index.md](./index.md) 与 [API Wiki](../../api/README.md)。
