# Reader AI API

当前首页与新阅读器使用 `POST /api/v1/ai/ask`，由 Rust 代理到 retainpdf-ai 的 `POST /v1/ask`，沿用 `X-API-Key`。旧 job 级 Reader AI Chat 作为兼容接口保留，说明见本文后半部分。

## 当前问答请求

```json
{
  "question": "这篇论文的核心贡献是什么？",
  "job_id": "job-id",
  "conversation_id": "conversation-id",
  "stream": true,
  "llm_api_key": "sk-...",
  "llm_model": "deepseek-chat",
  "llm_base_url": "https://api.deepseek.com/v1",
  "llm_url": "",
  "force_compress": false
}
```

- `question`：必填，1–4000 字符。
- `document_id` / `job_id`：可选，限定文档；历史 job 也由服务端解析所属文档。都不传时进行全库检索。
- `conversation_id`：可选，续接已有会话；缺省时服务端尝试自动创建，并在结果中返回。历史消息由 Rust 持久化。
- `stream`：默认 `false`；为 `true` 时使用 SSE。
- `llm_api_key` / `llm_model` / `llm_base_url` / `llm_url`：按请求覆盖启动配置。`llm_url` 为 Full URL，非空时直接作为端点；`llm_base_url` 自动补全 `/chat/completions`。显式提供 Base URL 且 Full URL 为空时清除该请求继承的服务端 Full URL；请求覆盖不修改全局配置。
- `force_compress`：默认 `false`。为 `true` 时在回答前尝试压缩当前会话历史；仍需非空 `question`，并继续执行本次问答。压缩是否产生摘要取决于历史内容。
- `parent_id`、`regenerate`、`user_message_id`、`assistant_message_id`：用于消息树分支、重新生成与稳定消息 ID。

前端在「API 设置」中可启用独立 AI 模型；关闭时复用翻译配置。独立模式不继承翻译 Key 或翻译 Full URL，空 Key 在前端阻止请求；直接 API 调用中留空字段仍可回退服务端启动配置。

## 当前响应

非流式返回正常 `{code, message, data}`，`data` 包含 `answer`、`citations`、`tool_trace`、`rounds`、`conversation_id`、`memory`、`persisted`。引用使用 `document_id`、`job_id`、零基 `page_idx`、`block_id` 锚点。

流式响应为 `text/event-stream`，以 `data: {json}` 逐行传输：

| `type` | 用途 |
| --- | --- |
| `tool` | 工具调用过程。 |
| `answer_delta` | 最终回答的文字增量。 |
| `compress` | 产生历史摘要时的压缩信息。 |
| `done` | 权威全文、引用、会话 ID、memory 和持久化结果。 |
| `error` | 请求执行失败信息。 |

`done.persisted=false` 表示本轮未成功写入历史，前端应展示提示。使用流式 fetch 携带认证头；SSE 不再外包 JSON envelope。

首页和阅读器的「压缩历史记忆」动作携带当前 conversation 和 `force_compress=true`；空会话或请求进行中禁用。压缩请求失败会展示错误，不以本地 Markdown 回答替代服务端压缩结果。

相关实现见 [AskInput 与处理器](../../../backend/ai_service/retainpdf_ai/app.py)、[前端 AI API](../../../frontend/src/js/api/ai.ts)、[会话与压缩设计记录](../ai-runtime/SESSION_AND_MEMORY.md)。

## 兼容接口：job 级 Reader AI Chat

`fetchReaderAiChat` 和 data-port 中旧聊天出口已标记 deprecated，无生产消费者；下述 HTTP 路由仍存在，供旧客户端使用。新功能接入上面的 `/ai/ask`。兼容接口允许请求凭据，也可回退其独立的服务端环境配置。

## Endpoint

`POST /api/v1/jobs/{job_id}/reader/ai/chat`

## Request

```json
{
  "message": "这篇文章的核心贡献是什么？",
  "scope": "document",
  "provider": "deepseek",
  "model": "deepseek-chat",
  "api_key": "sk-...",
  "base_url": "https://api.deepseek.com/v1",
  "context": {
    "page": 3,
    "selection": {
      "page": 3,
      "rect": { "left": 120, "top": 240, "width": 300, "height": 180 }
    },
    "mode": "compare"
  },
  "history": [
    { "role": "user", "content": "先总结一下" },
    { "role": "assistant", "content": "..." }
  ]
}
```

当前第一版只支持 `scope=document`。`context` 和 `history` 可选；`context.page` / `selection.page` 会作为检索加权线索。

模型配置字段可选：

- `provider`: 可选，默认 `deepseek`，支持 `deepseek` / `openai`。
- `model`: 可选，DeepSeek 默认 `deepseek-chat`。
- `api_key`: 可选，前端直接传入时优先使用。后端不会写入 job snapshot、events 或返回体。
- `base_url`: 可选，DeepSeek 默认 `https://api.deepseek.com/v1`。

## Response

```json
{
  "code": 0,
  "message": "ok",
  "data": {
    "answer": "这篇文章主要提出了...",
    "citations": [
      {
        "title": "Introduction",
        "page": 1,
        "snippet": "..."
      }
    ],
    "used_context": {
      "source": "markdown",
      "scope": "document"
    }
  }
}
```

## Backend Behavior

第一版流程：

1. 根据 `job_id` 优先读取本地结构化翻译产物：`jobs/{job_id}/translated/translation-manifest.json` 以及它引用的逐页 payload。
2. 从逐页 payload 提取 `page_idx/page_number`、标题角色和 `render_markdown/translated_text` 生成 page-aware chunks。
3. 如果结构化翻译产物不存在或为空，再 fallback 到已发布 Markdown：`jobs/{job_id}/md/full.md`，按标题和段落切 chunk。
4. 根据用户问题选择检索策略：
   - 普通问题：轻量关键词检索，取 top 8 chunk。
   - 泛总结问题：从 Abstract / Introduction / Methods / Results / Discussion / Conclusion 等章节优先取代表 chunk，并对全文做均匀采样，避免只命中第一页。
5. 将 chunk、用户问题和有限历史发送给阅读问答模型。
6. 返回模型答案和后端检索到的引用片段。

注意：优先使用 `translation-manifest.json` 时，`citations[].page` 来自逐页 payload 的 `page_number` 或 `page_idx + 1`。只有 fallback 到 `full.md` 时，页码才需要从 Markdown 文本中尝试推导，无法推导则为 `null`。

## Configuration

前端可以在请求体直接传 `api_key`。如果请求体没有传，后端再读取服务端环境变量：

```bash
RETAINPDF_AI_PROVIDER=deepseek
RETAINPDF_AI_MODEL=deepseek-chat
DEEPSEEK_API_KEY=...
```

可选：

```bash
RETAINPDF_AI_BASE_URL=https://api.deepseek.com/v1
RETAINPDF_AI_API_KEY=...
```

优先级：

1. 请求体里的 `provider/model/api_key/base_url`
2. 服务端环境变量 `RETAINPDF_AI_PROVIDER/RETAINPDF_AI_MODEL/RETAINPDF_AI_API_KEY/RETAINPDF_AI_BASE_URL`
3. provider 默认值

默认 provider 是 `deepseek`，也支持 `openai`。`RETAINPDF_AI_API_KEY` 是通用环境变量覆盖项；不设置时，`deepseek` 读取 `DEEPSEEK_API_KEY`，`openai` 读取 `OPENAI_API_KEY`。

## Error Codes

- `404`: job 不存在，或 Markdown 不存在/不可读。
- `409`: 任务还未完成，Markdown 未 ready。
- `429`: 模型服务限流。
- `502`: 模型服务失败或返回无效响应。
- `500`: 后端内部错误，例如 AI provider 未配置。
