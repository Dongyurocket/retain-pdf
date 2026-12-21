> Status: Canonical | Scope: 对外 HTTP API 总览、鉴权、错误码与最新路由入口 | Code Truth: `backend/rust_api/src/app/router.rs`

# RetainPDF 后端 API 总入口

这份文档是前端接入、第三方调用和后端联调的总览入口。完整参数与专题说明见 [API Wiki](../../api/README.md)，工程契约见 [Rust API Spec](../../../backend/rust_api/API_SPEC.md)。

## 1. 基础约定

- 完整 API 默认端口：`41000`
- multipart 异步提交 API 默认端口：`42000`
- 健康检查：`GET /health`
- 业务前缀：`/api/v1`
- 除 `GET /health` 外，业务 API 默认需要 `X-API-Key`

成功响应：

```json
{
  "code": 0,
  "message": "ok",
  "data": {}
}
```

错误响应（结构化错误额外返回 `error` 对象，如误传 Electron `safe:v1:` 密文时返回 HTTP 400 / `code: 40000` / `error.code: "encrypted_credential_rejected"`）：

```json
{
  "code": 40000,
  "message": "Encrypted desktop credentials cannot be used as API credentials",
  "error": {
    "code": "encrypted_credential_rejected",
    "details": { "reason": "encrypted_credential_rejected" }
  }
}
```

常见错误码：

- `40000`：请求错误
- `40100`：鉴权失败
- `40400`：资源不存在
- `40900`：状态冲突
- `42900`：模型或外部服务限流
- `50200`：模型或外部服务失败
- `50000`：内部错误

`X-API-Key` 是访问 Rust API 的后端白名单 key，不是 OCR Provider token，也不是模型 API key。

## 2. 推荐前端接入路径

图书馆页面优先使用“书籍语义”接口：

- `GET /api/v1/library/books`
- `GET /api/v1/library/books/{job_id}`
- `DELETE /api/v1/library/books/{job_id}`
- `POST /api/v1/library/books/delete`
- `GET /api/v1/library/books/{job_id}/cover`
- `GET /api/v1/library/books/{job_id}/thumbnail`

任务创建和执行仍走 job API：

1. `POST /api/v1/uploads`
2. `POST /api/v1/jobs`
3. `GET /api/v1/jobs/{job_id}`
4. `GET /api/v1/jobs/{job_id}/events`
5. 根据 `actions` / `artifacts` / `artifacts_display` 下载产物
6. 阅读器和首页问答使用 `POST /api/v1/ai/ask`，携带 `document_id` 或 `job_id` 限定文档；旧 `/jobs/{job_id}/reader/ai/chat` 仅作兼容。

### 能力与运行资产

`GET /api/v1/capabilities` 使用正常 `X-API-Key` 鉴权与响应包装。以下为 `data` 示例：

```json
{
  "supports_desktop_credential_ref": true,
  "desktop_credentials": {
    "has_paddle_token": true,
    "has_mineru_token": false,
    "has_translation_api_key": true,
    "ocr_env_refs": {
      "paddle": "env:RETAIN_PADDLE_API_TOKEN",
      "mineru": "env:RETAIN_MINERU_API_TOKEN"
    },
    "translation_env_ref": "env:RETAIN_TRANSLATION_API_KEY"
  },
  "render_engines": {
    "rpr_fit": { "available": true, "node_version": "22.8.0" }
  },
  "ocr": {
    "scan_ocr_installed": false,
    "scan_ocr_reason": "",
    "providers": {
      "mineru": { "max_bytes": 209715200, "max_pages": 600, "supports_auto_chunking": false },
      "paddle": { "max_bytes": 104857600, "max_pages": 999, "supports_auto_chunking": true }
    }
  },
  "runtime_assets": { "downloads_enabled": false, "assets": [] }
}
```

- `supports_desktop_credential_ref` / `desktop_credentials`：返回脱敏凭证就绪状态与允许的 `env:` 凭证引用名，严格不含明文密钥。
- `rpr_fit.available=false` 时提供 `reason`；可用时提供 `node_version`。探针复用渲染运行时解析器，检查 rendering-engine、npm 依赖与 Node ≥22.8。
- `scan_ocr_installed` 表示已按当前 Python ABI 发现 `rapidocr` 与 `onnxruntime`；不可用时 `scan_ocr_reason` 返回诊断原因（如 `python_abi_mismatch`）。
- `ocr.providers` 以当前 Provider 目录为键，限额来自生效配置；`0` 表示未配置限额，非内置 Provider 默认返回零限额且无自动分片。Paddle 在 `book` / `translate` 本地上传、无选页、无自定义 Paddle API URL 且 `options.transport != "official_cli"` 时支持自动分片并豁免整文件字节限制（页数限制仍生效）。
- 探针只读、离线，子进程超时 6 秒；失败时返回不可用状态，并保留 Provider 限额、凭证摘要与资产状态，不安装依赖或触发下载。

运行资产独立接口：

- `GET /api/v1/runtime-assets`：与 `capabilities.runtime_assets` 相同视图，含 `downloads_enabled` 和 `assets[]`。
- `POST /api/v1/runtime-assets/download`：触发后台补齐，正常鉴权，可选请求体 `{"asset_ids": ["rpr_fit"]}`；省略请求体时补齐缺失的核心资产。
- 资产项含 `id`、`title`、`version`、`optional`、`downloadable`、`source`、`state`、`bytes_done`、`bytes_total`、`error`（`state` 为 `bundled` / `ready` / `missing` / `downloading` / `failed`）。核心资产（`fonts`、`typst`）需 `RETAIN_PDF_RUNTIME_ASSETS=download`；可选资产（`rpr_fit`、`scan_ocr`）需 `RETAIN_PDF_OPTIONAL_ASSETS=on_demand`（桌面端默认启用）且显式请求。下载由服务端固定清单与校验控制，不接收客户端 URL 或路径。

## 3. 图书馆接口

列表：

`GET /api/v1/library/books?limit=20&offset=0&q=physics`

查询参数：

- `limit` / `offset`：分页。
- `q`：可选，全库搜索书名、源文件名、job_id、源 URL 和状态文本。

返回 `data.items[]`：

```json
{
  "id": "job-id",
  "job_id": "job-id",
  "title": "book title",
  "display_name": "book title",
  "source_file_name": "source.pdf",
  "authors": null,
  "page_count": 533,
  "status": "succeeded",
  "stage": "finished",
  "stage_detail": "done",
  "progress": {
    "current": 533,
    "total": 533,
    "percent": 100.0
  },
  "cover_url": "/api/v1/library/books/job-id/cover",
  "thumbnail_url": "/api/v1/library/books/job-id/thumbnail",
  "output_pdf_ready": true,
  "markdown_ready": true,
  "bundle_ready": true,
  "created_at": "2026-05-16T00:00:00Z",
  "updated_at": "2026-05-16T00:10:00Z"
}
```

详情：

`GET /api/v1/library/books/{job_id}`

返回重点字段：

- `id`
- `job_id`
- `title`
- `authors`
- `source_file_name`
- `page_count`
- `source_language`
- `target_language`
- `file_size_bytes`
- `status`
- `stage`
- `progress`
- `cover_url`
- `thumbnail_url`
- `artifacts`

删除：

- `DELETE /api/v1/library/books/{job_id}`
- `DELETE /api/v1/library/books/{job_id}?force=true`
- `POST /api/v1/library/books/delete`

删除行为：

- 删除主 job 记录
- 删除关联 `artifacts` / `job_artifact_entries` / `events`
- 删除 `DATA_ROOT/jobs/{job_id}`
- 删除 `DATA_ROOT/downloads/{job_id}.zip`
- 如果存在 `{job_id}-ocr` 子任务，一并删除
- 默认不删除 `uploads` 源文件
- `queued` / `running` 默认拒绝删除，除非传 `force=true`

## 4. 上传接口

`POST /api/v1/uploads`

`multipart/form-data`：

- `file`：必填，PDF
- `developer_mode`：可选，`true/false`

返回重点字段：

- `upload_id`
- `filename`
- `bytes`
- `page_count`
- `uploaded_at`

## 5. 创建任务

`POST /api/v1/jobs`

只接受 grouped JSON，不接受旧扁平 JSON。

顶层结构：

```json
{
  "workflow": "book",
  "source": {
    "upload_id": "upload-id"
  },
  "ocr": {
    "provider": "paddle",
    "paddle_token": "paddle-access-token",
    "language": "ch",
    "page_ranges": ""
  },
  "translation": {
    "mode": "sci",
    "math_mode": "direct_typst",
    "model": "deepseek-flash",
    "base_url": "https://api.deepseek.com/v1",
    "api_key": "sk-xxxx",
    "batch_size": 1,
    "workers": 0,
    "options": {
      "engine": "classic",
      "tables": "off",
      "toc": "off",
      "toc_context": "off",
      "agent_structure": "section",
      "read_first": true,
      "review": true,
      "repair_profile": "fast"
    }
  },
  "render": {
    "engine": "typst",
    "toc_mode": "reflow",
    "symbol_replace": true,
    "rpr_font_weight": 300,
    "render_mode": "auto",
    "compile_workers": 8
  },
  "runtime": {
    "timeout_seconds": 1800
  }
}
```

`workflow`：

- `book`：OCR -> Normalize -> Translate -> Render
- `translate`：OCR -> Normalize -> Translate
- `render`：基于已有任务 artifact 重跑渲染

跨层默认值已统一为 `ocr.provider="paddle"`、`render.render_mode="auto"`、`translation.mode="sci"`、`translation.batch_size=1`、`body_font_size_factor=0.95`、`body_leading_factor=1.08`。`translation.workers=0`（自动）按目标地址解析：官方 `api.deepseek.com` 为 `64`，公网第三方/中转站为 `16`，本地/私网地址为 `4`。`translation.reasoning_effort` 经白名单校验（`auto`/`disabled`/`none`/`low`/`medium`/`high`），`disabled` 在翻译客户端按模型族映射而非直发非法字面量。5 项死配置/负收益项（`classify_batch_size`、`translation.mode="precise"`、`toc_context="rules"`、MinerU `extra_formats`、`compile_workers`）已从前端 UI 退场，仅保留 API 向后兼容。`translation.mode` 默认为 `sci`（开启领域推断），与 `options.engine=classic|agent` 独立。`translation.url` 支持 Full URL，`base_url` 与 `url` 至少提供一个。`ocr.credential_ref` 与 `translation.credential_ref` 支持白名单 `env:` 凭证引用（如 `env:RETAIN_PADDLE_API_TOKEN`、`env:RETAIN_MINERU_API_TOKEN`、`env:RETAIN_TRANSLATION_API_KEY`），服务端解析后不会在 `jobs.db` 落盘明文密钥，并拒绝传入 `safe:v1:` 桌面密文。`runtime.timeout_seconds` 默认 `1800`，对超过 40 页的 `book` / `translate` 任务按 `min(page_count * 45, 14400)` 自动放宽。完整选项见 [翻译参数](../../api/04-翻译/01-翻译参数.md)。

`render.engine=typst|rpr_fit` 与 `render_mode` 分开配置，清理策略支持 `typst_fill`。`toc_mode`、`symbol_replace`、`rpr_font_weight` 缺省分别继承 worker 的 `RETAIN_TOC_MODE`、`RETAIN_SYMBOL_REPLACE`、`RETAIN_RPR_PDF_FONT_WEIGHT`，无环境覆盖时为 `reflow` / `true` / `300`；显式 `false` 保留。详见 [渲染参数](../../api/05-渲染/01-渲染参数.md) 与 [权威契约](../../../backend/rust_api/RENDER_OPTIONS_CONTRACT.md)。

任务取消与阶段恢复：

- `POST /api/v1/jobs/{job_id}/cancel`：请求取消排队或运行中的任务，并向 OCR 子任务传播取消；返回落库后的真实任务状态（若任务在竞态窗口内已进入终态，不伪造为 `canceled`）。
- `POST /api/v1/jobs/{job_id}/rerun` / `POST /api/v1/jobs/{job_id}/resume` / `GET /api/v1/jobs/{job_id}/resume-plan`：按可复用产物从断点恢复；有 `translations_dir + source_pdf` 时复用原 `job_id` 原地重渲染（备份上一版 PDF 为 `*.previous.pdf`），仅有 `normalized_document_json + source_pdf` 时创建新的 `book` 恢复任务。
- `GET /api/v1/jobs/{job_id}/stage-actions` / `POST /api/v1/jobs/{job_id}/retry-stage`：主动按阶段重试。`stage="render"` + `create_new_job=false` + `overrides.render` 执行原地重渲染；`stage="translate"` 支持传 `bypass_cache=true`（或 `overrides.translation.options.bypass_cache=true`）跳过旧翻译缓存；`stage="ocr"` + `create_new_job=true` + `force_full_reprocess=true` 执行彻底重跑（强制 `ocr.no_cache=true` 与 `translation.options.bypass_cache=true`，恢复原始选页范围 `original_page_ranges`），支持 `mode="from_stage"`（按原任务快照）与 `mode="current_settings"`（传入完整 `overrides.{ocr,translation,render}` 按当前设置重跑）。完整请求示例见 [stage-actions](../../api/06-阶段操作/01-stage-actions.md) 与 [retry-stage](../../api/06-阶段操作/02-retry-stage.md)。
- 复用已有产物新建任务：`workflow=translate|book|render` 配合 `source.artifact_job_id`。

## 6. 任务查询、事件与诊断

任务查询：

- `GET /api/v1/jobs?limit=20&offset=0&status=&workflow=&provider=`
- `GET /api/v1/jobs/{job_id}`：返回任务快照（核心字段：`job_id`、`workflow`、`status`、`display_stage`、`stage`、`stage_detail`、`progress`、`stage_snapshot`、`background_snapshots`、`stages`、`timestamps`、`request_payload`、`actions`、`artifacts`、`artifacts_display`、`book_summary`、`contracts`、`ocr_job`、`runtime`、`failure`、`failure_diagnostic`、`normalization_summary`、`glossary_summary`、`invocation`、`log_tail`）。

事件流：

- `GET /api/v1/jobs/{job_id}/events?limit=200&offset=0`（主任务事件流会合并 OCR 子任务页进度，完成后保留历史事件）。
- 前端稳定读取规则：主状态读 `display_stage`（`ocr` / `translation` / `render`）且仅消费 `lane="main"`（`background` / `artifact` / `diagnostic` 不覆盖主状态卡）；子阶段读 `substage`；进度条读 `progress.{unit,current,total,percent}`；排序优先 `seq`；`stage` 为后端内部阶段名，`message` / `stage_detail` 仅作展示文案。完整事件与子阶段枚举见 [事件总览](../../api/02-进度事件/01-事件总览.md)、[display_stage 与 lane](../../api/02-进度事件/02-display-stage与lane.md) 和 [阶段事件与失败协议](../rust_api/11-%E9%98%B6%E6%AE%B5%E4%BA%8B%E4%BB%B6%E4%B8%8E%E5%A4%B1%E8%B4%A5%E5%8D%8F%E8%AE%AE.md)。

失败诊断与断点恢复计划：

- `GET /api/v1/jobs/{job_id}/diagnostics`：返回结构化失败摘要（`failed_stage`、`failed_substage`、`summary`、`detail`、`suggestion`、`retryable`、`resume_available`）以及可选 `render_diagnostics`（记录物理删字失败后走 Typst 白底兜底的页与 block，不表示任务失败）。详见 [失败结构](../../api/08-调试诊断/01-失败结构.md)。
- `GET /api/v1/jobs/{job_id}/resume-plan` / `POST /api/v1/jobs/{job_id}/resume`：查询可复用的阶段与产物并触发断点恢复。

## 7. 产物与下载

产物接口：

- `GET /api/v1/jobs/{job_id}/artifacts`
- `GET /api/v1/jobs/{job_id}/artifacts-manifest`
- `GET /api/v1/jobs/{job_id}/artifacts/{artifact_key}`
- `GET /api/v1/jobs/{job_id}/pdf`
- `GET /api/v1/jobs/{job_id}/markdown`
- `GET /api/v1/jobs/{job_id}/markdown/document`
- `GET /api/v1/jobs/{job_id}/markdown?raw=true`
- `GET /api/v1/jobs/{job_id}/markdown/images/*path`
- `GET /api/v1/jobs/{job_id}/download`
- `GET /api/v1/jobs/{job_id}/normalized-document`
- `GET /api/v1/jobs/{job_id}/normalization-report`

前端按钮状态优先读：

- `actions.*.enabled`
- `artifacts.*.ready`
- `artifacts_display[].ready`
- `artifacts-manifest.items[].ready`

Markdown 注意：

- `/markdown` 默认返回 JSON 包装
- `/markdown/document` 返回结构化文档视图，包含 `content`、`content_with_absolute_image_urls`、`images[]` 图片直链清单，适合前端预览和 AI 问答
- `/markdown?raw=true` 返回原始 Markdown
- 图片通过 `/markdown/images/*path` 读取

PDF 按需加载：

- `GET /api/v1/jobs/{job_id}/pdf`
- `GET /api/v1/jobs/{job_id}/artifacts/source_pdf`

这两个接口支持 HTTP Range Requests。前端 PDF.js 应优先使用 URL 模式，而不是先 fetch 整个 PDF 到 `ArrayBuffer`。

后端会优先返回线性化 PDF 缓存：

- 如果运行环境存在 `qpdf`，首次下载时会懒生成 `*.linearized.pdf`
- 后续下载复用缓存
- 如果没有 `qpdf`，自动回退到原 PDF，不影响接口可用性

请求示例：

```http
GET /api/v1/jobs/{job_id}/pdf
X-API-Key: your-rust-api-key
Range: bytes=0-65535
```

成功响应：

```http
206 Partial Content
Accept-Ranges: bytes
Content-Range: bytes 0-65535/12345678
Content-Length: 65536
Content-Type: application/pdf
```

跨域读取时，后端会暴露：

- `Accept-Ranges`
- `Content-Range`
- `Content-Length`
- `X-Job-Id`

页级预览：

`GET /api/v1/jobs/{job_id}/preview/pages/{page}?kind=translated`

参数：

- `page`：1-based 页码
- `kind`：`source | translated`，默认 `translated`
- `width`：可选，默认 `1200`，范围 `240..2400`
- `dpi`：可选，优先级高于 `width`，最大 `300`

响应：

```http
200 OK
Content-Type: image/jpeg
Cache-Control: public, max-age=31536000, immutable
ETag: "..."
```

预览图按 job 缓存在 `DATA_ROOT/jobs/{job_id}/artifacts/` 下。前端可先请求第一页预览图实现秒开，再后台加载 PDF.js。

## 8. 对照阅读辅助接口

阅读区域映射：

`GET /api/v1/jobs/{job_id}/reader/regions`

每项包含：

- `item_id`
- `source.page/bbox/unit/origin/text`
- `translated.page/bbox/unit/origin/text`
- `markdown`
- `region_type`
- `status`

坐标单位固定为 PDF point，原点为左上角。前端可用 `item_id` 做译文 hover 到原文 bbox 的映射，也可以直接使用 `text` / `markdown` 做复制菜单。

PDF 元数据：

`GET /api/v1/jobs/{job_id}/reader/metadata`

返回 source / translated 两侧的页数和每页尺寸：

```json
{
  "source": {
    "page_count": 533,
    "pages": [{ "page": 1, "width": 595, "height": 842 }]
  },
  "translated": {
    "page_count": 533,
    "pages": [{ "page": 1, "width": 595, "height": 842 }]
  }
}
```

某一侧 PDF 尚未就绪时，该侧返回 `null`。

### 服务端收藏与摘录

- `POST /api/v1/favorites`：传 `document_id` 或 `job_id`，以及零基 `page_idx`、`block_id` 和 `quote_text`；无 block 匹配时保留页码与选区快照。
- `GET /api/v1/favorites?document_id=...`：查询文档收藏；省略参数查询全部收藏。
- `PATCH /api/v1/favorites/{favorite_id}`：仅更新 `{ "note": "..." }`，空字符串清空备注，保留 ID、引文与锚点。
- `DELETE /api/v1/favorites/{favorite_id}`：删除收藏。

只提供 `document_id` 时锚定其 active job；source-only 文档尚无任务时仍可按文档和页码收藏。首页和阅读器共同读写服务端收藏，本地批注另行保留。

### AI 问答

`POST /api/v1/ai/ask` 经 Rust 代理至 retainpdf-ai `/v1/ask`。请求支持 `question`、`document_id` / `job_id`、`conversation_id`、`stream`、`llm_api_key`、`llm_base_url`、`llm_url`、`llm_model`、`force_compress`。

`llm_url` 是直接使用的 Full URL；显式提供 `llm_base_url` 且 Full URL 为空时，会清除该请求继承的服务端 Full URL。`force_compress=true` 在回答前尝试压缩历史记忆，仍需非空问题；流式返回可含 `compress`，`done` 回传 `conversation_id` 和 `persisted`。非流式使用 JSON 包装，流式为 SSE。

前端 `fetchReaderAiChat` 及 data-port 旧出口已标记 deprecated，无生产消费者；旧 HTTP 路由仍保留兼容。详见 [Reader AI API](./reader-ai-chat.md) 和 [图书馆数据层 API](../frontend/frontend-library-api.md)。

## 9. OCR-only 接口

- `POST /api/v1/ocr/jobs`
- `GET /api/v1/ocr/jobs?limit=20&offset=0&status=&provider=`
- `GET /api/v1/ocr/jobs/{job_id}`
- `GET /api/v1/ocr/jobs/{job_id}/events`
- `GET /api/v1/ocr/jobs/{job_id}/artifacts`
- `GET /api/v1/ocr/jobs/{job_id}/artifacts-manifest`
- `GET /api/v1/ocr/jobs/{job_id}/artifacts/{artifact_key}`
- `GET /api/v1/ocr/jobs/{job_id}/normalized-document`
- `GET /api/v1/ocr/jobs/{job_id}/normalization-report`
- `POST /api/v1/ocr/jobs/{job_id}/cancel`

## 10. 术语表接口

- `POST /api/v1/glossaries/parse-csv` / `POST /api/v1/glossaries/parse-xlsx` / `POST /api/v1/glossaries/import`
- `POST /api/v1/glossaries` / `GET /api/v1/glossaries`
- `GET /api/v1/glossaries/{glossary_id}` / `PUT /api/v1/glossaries/{glossary_id}` / `DELETE /api/v1/glossaries/{glossary_id}`
- `GET /api/v1/glossaries/{glossary_id}/export.csv`

支持 `level`（`preserve` 强制保留原文 / `canonical` 强制固定译法 / `preferred` 软性偏好）与 `match_mode`（`exact` / `case_insensitive` / `regex`）；任务提交时通过 `translation.glossary_id` 引用命名术语表或通过 `translation.glossary_entries` 传内联条目。完整条目字段、CSV 中英文表头别名与请求示例见 [术语表](../../api/04-翻译/03-术语表.md)。

> 文档库、合集、全文检索、资产与 AI 会话等图书馆数据层路由（`/api/v1/documents/**`、`/api/v1/collections/**`、`/api/v1/search`、`/api/v1/assets/**`、`/api/v1/ai/conversations/**`）详见 [图书馆数据层 API](../frontend/frontend-library-api.md)。

## 11. Provider 校验

- `POST /api/v1/providers/mineru/validate-token`
- `POST /api/v1/providers/paddle/validate-token`
- `POST /api/v1/providers/deepseek/validate-token`
- `POST /api/v1/providers/deepseek/balance`

推荐返回状态：

- `valid`
- `unauthorized`
- `expired`
- `network_error`
- `provider_error`

## 12. Simple App 入口

`POST /api/v1/translate/bundle`

该接口属于 simple app，通常监听 `42000`。它接受 multipart 扁平字段，适合脚本直接上传 PDF 并创建后台翻译任务。

该接口返回 `ApiResponse<JobSubmissionView>`，不会等待 Python OCR / 翻译 / 渲染完成，也不会同步返回 ZIP。

## 13. 存储与所有权

后端是书籍、PDF、产物和封面的唯一真源，前端不持久化真实文件。数据目录（`DATA_ROOT/{uploads,jobs,downloads,runtime-assets,db/jobs.db}`）、SQLite 表结构及凭证脱敏落盘边界详见 [存储结构](./storage.md)。

## 14. 专题文档

- [本地启动与配置](./local-dev.md)
- [存储结构](./storage.md)
- [错误排查](./troubleshooting.md)
- [Rust API 架构边界](../rust_api/README.md)
- [当前运行主链](../../../backend/rust_api/CURRENT_API_MAP.md)
- [Stage 执行契约](../../../backend/rust_api/STAGE_EXECUTION_CONTRACT.md)
- [OCR Provider 契约](../../../backend/rust_api/OCR_PROVIDER_CONTRACT.md)
- [渲染参数契约](../../../backend/rust_api/RENDER_OPTIONS_CONTRACT.md)
