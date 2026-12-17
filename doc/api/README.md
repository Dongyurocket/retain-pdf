> Status: Canonical | Scope: 对外 HTTP API 分场景参数与契约详表 | Code Truth: `backend/rust_api/src/app/router.rs`

# RetainPDF API Wiki

本目录面向前端、桌面端和第三方集成方，按场景提供对外 HTTP API 的详细字段与事件契约。

**单一事实源分工**：
- 总览、鉴权、5 位业务错误码、图书馆与最新路由全清单 → [RetainPDF 后端 API 总入口](../core/api/index.md)
- 分场景任务/OCR/翻译/渲染/阶段重试/诊断参数详表 → 本目录
- `backend/rust_api/API_SPEC.md` 仅作后端工程备忘与历史参考，不再作为接入首读。

## 基础约定

- Base URL：`/api/v1`；健康检查：`GET /health`（免鉴权）。
- 业务接口默认需 `X-API-Key`，返回 `{ code, message, data }` JSON 包装（文件下载与 AI 问答 SSE 除外）。

## 按场景查阅

- **响应包装、鉴权与错误码** → [响应格式](00-约定/01-响应格式.md)、[认证与错误](00-约定/02-认证与错误.md)
- **创建、查询与列举任务** → [创建任务](01-任务/01-创建任务.md)、[查询任务详情](01-任务/02-查询任务详情.md)、[任务列表](01-任务/03-任务列表.md)
- **消费进度事件、`display_stage` 与 `lane`** → [事件总览](02-进度事件/01-事件总览.md)、[display_stage 与 lane](02-进度事件/02-display-stage与lane.md)
- **OCR Provider 能力、OCR-only 任务与命令插件** → [OCR Provider 列表](03-OCR/01-provider列表.md)、[OCR-only 任务](03-OCR/02-OCR-only任务.md)、[local_command 插件](03-OCR/04-local-command插件.md)、[remote_command 插件](03-OCR/05-remote-command插件.md)
- **查询运行能力探针、运行资产与 AI 问答** → [能力与运行资产](../core/api/index.md#能力与运行资产)、[Reader AI API](../core/api/reader-ai-chat.md)、[图书馆数据层 API](../core/frontend/frontend-library-api.md)
- **配置翻译参数、并发、术语表、记忆模式与 Stage Spec** → [翻译参数](04-翻译/01-翻译参数.md)、[并发与批次](04-翻译/02-并发与批次.md)、[术语表](04-翻译/03-术语表.md)、[上下文术语记忆模式](04-翻译/04-上下文术语记忆模式.md)、[translate.stage.v1](04-翻译/05-translate-stage-spec.md)、[翻译工作流](04-翻译/06-翻译工作流.md)、[翻译事件](04-翻译/07-翻译事件.md)
- **配置渲染引擎与 `source_cleanup` 策略** → [渲染参数](05-渲染/01-渲染参数.md)、[source_cleanup 策略](05-渲染/02-source-cleanup策略.md)
- **阶段操作、断点恢复与带参数重试/原地重渲染** → [stage-actions](06-阶段操作/01-stage-actions.md)、[retry-stage](06-阶段操作/02-retry-stage.md)
- **产物清单与文件下载** → [下载总览](07-产物下载/01-下载总览.md)
- **失败结构与翻译单条回放调试** → [失败结构](08-调试诊断/01-失败结构.md)、[Translation Debug API](08-调试诊断/02-translation-debug.md)

## 前端读取契约（硬约束）

- 主状态读取 `display_stage`，子阶段读取 `substage`；`message` 与 `stage_detail` 仅作展示文案，不参与状态机判断。
- 主线进度消费 `lane=main` 的事件或详情快照；`lane=background` 仅用于后台预处理、预热与缓存辅助状态。
- 文件、预览图与封面展示统一使用 API 返回的下载 URL，不在客户端拼接本地磁盘路径。
